import logging
import asyncio
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from app.config import settings
from app.database import SessionLocal
from app.models import Payout, User, LedgerEntry
from app.services.ledger import LedgerEngine, InsufficientFundsError
from app.crypto import wallet_manager
from app.blockchain import blockchain_client, NonceTracker

logger = logging.getLogger("app.payout")

# Fixed withdrawal fees for the MVP
WITHDRAWAL_FEE_ETH = 1000000000000000  # 0.001 ETH (in Wei)
WITHDRAWAL_FEE_USDC = 1000000          # 1.0 USDC (in micro-USDC)

class PayoutService:
    def __init__(self, db_session_factory=SessionLocal):
        self.db_session_factory = db_session_factory
        self.usdc_contract_address = None

    def set_usdc_contract_address(self, address: str):
        self.usdc_contract_address = address

    async def request_payout(self, db: AsyncSession, user_id: int, asset: str, amount_minor: int, destination_address: str) -> Payout:
        """
        Creates a payout request. Deducts the amount + fee from the user's ledger balance.
        Saves the Payout request in PENDING state.
        This is called asynchronously by the API endpoint.
        """
        asset = asset.upper()
        if asset not in ("ETH", "USDC"):
            raise ValueError("Unsupported asset. Must be ETH or USDC.")
            
        destination_address = destination_address.lower()
        fee = WITHDRAWAL_FEE_ETH if asset == "ETH" else WITHDRAWAL_FEE_USDC
        total_deduction = amount_minor + fee

        user_res = await db.execute(select(User).where(User.id == user_id))
        user = user_res.scalar_one_or_none()
        if not user:
            raise ValueError("User not found.")

        # Atomic check and debit from user ledger account to system custody
        # This will raise InsufficientFundsError if user balance is too low
        user_account = f"user:{user.id}"
        
        # We create a pending payout record
        payout = Payout(
            user_id=user.id,
            asset=asset,
            amount_minor=amount_minor,
            destination_address=destination_address,
            status="PENDING"
        )
        db.add(payout)
        await db.flush()  # Allocate ID

        # Ledger debit (double-entry transfer)
        await LedgerEngine.transfer(
            db=db,
            from_account=user_account,
            to_account="system:custody",
            asset=asset,
            amount_minor=total_deduction,
            category="PAYOUT",
            reference_id=f"payout_req:{payout.id}"
        )

        return payout

    async def payout_loop(self):
        """
        Background task polling and processing payouts.
        """
        logger.info("Starting payout service daemon...")
        
        while True:
            try:
                async with self.db_session_factory() as db:
                    await self.tick(db)
            except Exception as e:
                logger.error(f"Error in payout service tick: {e}", exc_info=True)
            
            # Poll every 5 seconds
            await asyncio.sleep(5)

    async def tick(self, db: AsyncSession):
        if not blockchain_client.is_connected():
            return

        # 1. Process PENDING Payouts
        stmt = select(Payout).where(Payout.status == "PENDING")
        res = await db.execute(stmt)
        pending_payouts = res.scalars().all()
        for payout in pending_payouts:
            try:
                # Lock row during execution using with_for_update
                stmt_lock = select(Payout).where(Payout.id == payout.id).with_for_update()
                res_lock = await db.execute(stmt_lock)
                payout_locked = res_lock.scalar_one_or_none()
                if payout_locked and payout_locked.status == "PENDING":
                    await self.execute_payout(db, payout_locked)
            except Exception as e:
                logger.error(f"Failed to execute payout {payout.id}: {e}", exc_info=True)

        # 2. Check status of SUBMITTED payouts
        stmt_submitted = select(Payout).where(Payout.status == "SUBMITTED")
        res_submitted = await db.execute(stmt_submitted)
        submitted_payouts = res_submitted.scalars().all()
        for payout in submitted_payouts:
            try:
                await self.check_payout_status(db, payout)
            except Exception as e:
                logger.error(f"Failed to check payout status for payout {payout.id}: {e}")

    async def execute_payout(self, db: AsyncSession, payout: Payout):
        treasury_addr = wallet_manager.get_treasury_address()
        treasury_pk = wallet_manager.get_treasury_private_key()
        
        # Determine nonce
        nonce = await NonceTracker.get_and_increment_nonce(db, treasury_addr, blockchain_client.w3)
        
        logger.info(f"Submitting payout {payout.id} on-chain. Asset: {payout.asset}, Amount: {payout.amount_minor} minor units")
        
        try:
            if payout.asset == "ETH":
                tx_hash = blockchain_client.send_eth(
                    from_private_key=treasury_pk,
                    to_address=payout.destination_address,
                    amount_wei=payout.amount_minor,
                    nonce=nonce
                )
            else: # USDC
                if not self.usdc_contract_address:
                    logger.warning("USDC contract address not set. Skipping USDC payout...")
                    # Note: since we don't send the tx, we would ideally roll back, but since we didn't raise, we just return.
                    return

                tx_hash = blockchain_client.send_usdc(
                    token_address=self.usdc_contract_address,
                    from_private_key=treasury_pk,
                    to_address=payout.destination_address,
                    amount_usdc_minor=payout.amount_minor,
                    nonce=nonce
                )
                
            payout.tx_hash = tx_hash
            payout.status = "SUBMITTED"
            await db.commit()
            logger.info(f"Payout {payout.id} submitted. tx_hash: {tx_hash}")
        except Exception as e:
            logger.error(f"Failed to broadcast payout tx for payout {payout.id}: {e}")
            await db.rollback()

    async def check_payout_status(self, db: AsyncSession, payout: Payout):
        receipt = blockchain_client.get_transaction_receipt(payout.tx_hash)
        if receipt is None:
            # Transaction is still pending
            return

        status = receipt.get("status", 1)
        fee = WITHDRAWAL_FEE_ETH if payout.asset == "ETH" else WITHDRAWAL_FEE_USDC
        total_deduction = payout.amount_minor + fee

        if status == 1:
            logger.info(f"Payout {payout.id} confirmed successfully! Settling ledger records...")
            
            # Settlement Double-Entry:
            # 1. Deduct payout from treasury pool (since it left treasury on-chain)
            # 2. Deduct fee from custody pool (reducing user custody liability)
            # 3. Record payout sent external (system:external)
            # 4. Record fee collected as platform revenue (system:revenue)
            # 5. Record on-chain gas costs paid by Treasury Wallet
            # Use db.add_all to batch insert all ledger entries
            
            gas_used = receipt.get("gasUsed", 21000)
            gas_price = receipt.get("effectiveGasPrice", blockchain_client.w3.eth.gas_price)
            gas_fee_wei = gas_used * gas_price
            
            entries = [
                LedgerEntry(
                    account_identifier="system:treasury",
                    asset=payout.asset,
                    direction="DEBIT",
                    amount_minor=payout.amount_minor,
                    category="PAYOUT",
                    reference_id=payout.tx_hash
                ),
                LedgerEntry(
                    account_identifier="system:custody",
                    asset=payout.asset,
                    direction="DEBIT",
                    amount_minor=fee,
                    category="FEE",
                    reference_id=payout.tx_hash
                ),
                LedgerEntry(
                    account_identifier="system:external",
                    asset=payout.asset,
                    direction="CREDIT",
                    amount_minor=payout.amount_minor,
                    category="PAYOUT",
                    reference_id=payout.tx_hash
                ),
                LedgerEntry(
                    account_identifier="system:revenue",
                    asset=payout.asset,
                    direction="CREDIT",
                    amount_minor=fee,
                    category="FEE",
                    reference_id=payout.tx_hash
                ),
                LedgerEntry(
                    account_identifier="system:treasury",
                    asset="ETH",
                    direction="DEBIT",
                    amount_minor=gas_fee_wei,
                    category="FEE",
                    reference_id=payout.tx_hash
                ),
                LedgerEntry(
                    account_identifier="system:gas_expense",
                    asset="ETH",
                    direction="CREDIT",
                    amount_minor=gas_fee_wei,
                    category="FEE",
                    reference_id=payout.tx_hash
                )
            ]
            
            db.add_all(entries)
            await db.flush()

            payout.status = "CONFIRMED"
            payout.gas_used_minor = gas_fee_wei
            await db.commit()
            
        else:
            logger.error(f"Payout {payout.id} reverted on-chain! Initiating refund sequence...")
            
            # Refund double-entry ledger transfer: custody back to user
            await LedgerEngine.transfer(
                db=db,
                from_account="system:custody",
                to_account=f"user:{payout.user_id}",
                asset=payout.asset,
                amount_minor=total_deduction,
                category="PAYOUT",
                reference_id=f"payout_refund:{payout.id}"
            )
            
            payout.status = "FAILED"
            payout.error_message = "On-chain transaction reverted."
            await db.commit()

# Global payout service instance
payout_service = PayoutService()
