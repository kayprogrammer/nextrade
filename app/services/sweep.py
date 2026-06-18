import logging
import asyncio
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from app.config import settings
from app.database import SessionLocal
from app.models import Deposit, Sweep, User
from app.services.ledger import LedgerEngine
from app.crypto import wallet_manager
from app.blockchain import blockchain_client, NonceTracker

logger = logging.getLogger("app.sweep")

class SweepManager:
    def __init__(self, db_session_factory=SessionLocal):
        self.db_session_factory = db_session_factory
        self.usdc_contract_address = None

    def set_usdc_contract_address(self, address: str):
        self.usdc_contract_address = address

    async def sweep_loop(self):
        """
        Background task running the sweep queue processor.
        """
        logger.info("Starting sweep manager daemon...")
        
        while True:
            try:
                async with self.db_session_factory() as db:
                    await self.tick(db)
            except Exception as e:
                logger.error(f"Error in sweep manager loop: {e}", exc_info=True)
            
            # Poll every 4 seconds
            await asyncio.sleep(4)

    async def tick(self, db: AsyncSession):
        if not blockchain_client.is_connected():
            return

        # 1. Process PENDING and REFUELED sweeps
        stmt = select(Sweep).where(Sweep.status.in_(["PENDING", "REFUELED"]))
        res = await db.execute(stmt)
        pending_sweeps = res.scalars().all()
        for sweep in pending_sweeps:
            try:
                await self.process_sweep(db, sweep)
            except Exception as e:
                logger.error(f"Failed to process sweep {sweep.id}: {e}", exc_info=True)

        # 2. Check status of ongoing SWEEPING transactions
        stmt_sweeping = select(Sweep).where(Sweep.status == "SWEEPING")
        res_sweeping = await db.execute(stmt_sweeping)
        sweeping_sweeps = res_sweeping.scalars().all()
        for sweep in sweeping_sweeps:
            try:
                await self.check_sweeping_status(db, sweep)
            except Exception as e:
                logger.error(f"Failed to check sweeping status for sweep {sweep.id}: {e}")

    async def process_sweep(self, db: AsyncSession, sweep: Sweep):
        deposit_res = await db.execute(select(Deposit).where(Deposit.id == sweep.deposit_id))
        deposit = deposit_res.scalar_one_or_none()
        if not deposit:
            logger.error(f"Deposit {sweep.deposit_id} not found for sweep {sweep.id}")
            return
            
        user_res = await db.execute(select(User).where(User.id == deposit.user_id))
        user = user_res.scalar_one_or_none()
        if not user:
            logger.error(f"User {deposit.user_id} not found for sweep {sweep.id}")
            return
        
        treasury_addr = wallet_manager.get_treasury_address()
        gas_price = blockchain_client.w3.eth.gas_price

        if sweep.asset == "ETH":
            # Native ETH Sweep Flow
            gas_limit = 21000
            gas_cost_wei = gas_limit * gas_price
            
            # Subtract gas cost from ETH balance to sweep
            sweepable_wei = sweep.amount_minor - gas_cost_wei
            
            # Check if dust
            min_sweep_wei = blockchain_client.w3.to_wei(settings.MIN_SWEEP_AMOUNT_ETH, "ether")
            if sweepable_wei < min_sweep_wei:
                logger.warning(
                    f"ETH Sweep {sweep.id} for user {user.id} is dust (sweepable: {sweepable_wei} wei, min: {min_sweep_wei} wei). "
                    "Marking as failed."
                )
                sweep.status = "FAILED"
                deposit.status = "FAILED"
                await db.commit()
                return

            # Execute transfer
            user_private_key = wallet_manager.derive_private_key(user.hd_index)
            
            # Lock the user's nonce in DB
            nonce = await NonceTracker.get_and_increment_nonce(db, user.deposit_address, blockchain_client.w3)
            
            logger.info(f"Executing ETH sweep of {sweepable_wei} wei from user address {user.deposit_address} to treasury {treasury_addr}")
            try:
                tx_hash = blockchain_client.send_eth(
                    from_private_key=user_private_key,
                    to_address=treasury_addr,
                    amount_wei=sweepable_wei,
                    nonce=nonce
                )
                
                sweep.status = "SWEEPING"
                sweep.tx_hash = tx_hash
                sweep.amount_minor = sweepable_wei  # Update with actual swept amount
                deposit.status = "SWEEPING"
                await db.commit()
            except Exception as e:
                logger.error(f"ETH sweep transaction failed to broadcast: {e}")
                await db.rollback()

        elif sweep.asset == "USDC":
            # USDC Sweep Flow (Gas Refuel needed)
            if not self.usdc_contract_address:
                logger.warning("USDC contract address not set. Skipping USDC sweep...")
                return
                
            gas_limit = 80000  # ERC20 transfer gas limit
            gas_cost_wei = gas_limit * gas_price
            
            # Check if dust
            min_sweep_usdc = int(settings.MIN_SWEEP_AMOUNT_USDC * 10**6)
            if sweep.amount_minor < min_sweep_usdc:
                logger.warning(f"USDC Sweep {sweep.id} is dust ({sweep.amount_minor} micro-USDC). Marking as failed.")
                sweep.status = "FAILED"
                deposit.status = "FAILED"
                await db.commit()
                return

            # Check user address ETH balance to pay for gas
            user_eth_balance = blockchain_client.get_eth_balance(user.deposit_address)
            
            if user_eth_balance < gas_cost_wei:
                # User address doesn't have gas. Need to refuel!
                if sweep.status == "REFUELED":
                    # We already refueled, but the refueling tx has not confirmed yet
                    # We wait for it to be confirmed by the scanner or block check
                    gas_receipt = blockchain_client.get_transaction_receipt(sweep.gas_tx_hash)
                    if gas_receipt and gas_receipt.get("status", 1) == 1:
                        logger.info(f"Gas refueling tx {sweep.gas_tx_hash} confirmed for sweep {sweep.id}. Proceeding to sweep USDC...")
                        # Balance should now be sufficient, run the sweep on the next loop tick
                    return

                # Send refueling transaction from Gas Funding Wallet
                gas_funding_addr = wallet_manager.get_gas_funding_address()
                gas_funding_pk = wallet_manager.get_gas_funding_private_key()
                
                refuel_amount = gas_cost_wei - user_eth_balance
                logger.info(f"Refueling user address {user.deposit_address} with {refuel_amount} wei of ETH from gas dispenser...")
                
                # Lock gas funding wallet nonce
                nonce = await NonceTracker.get_and_increment_nonce(db, gas_funding_addr, blockchain_client.w3)
                
                try:
                    gas_tx_hash = blockchain_client.send_eth(
                        from_private_key=gas_funding_pk,
                        to_address=user.deposit_address,
                        amount_wei=refuel_amount,
                        nonce=nonce
                    )
                    
                    sweep.gas_tx_hash = gas_tx_hash
                    sweep.status = "REFUELED"
                    
                    # Ledger entries: Move refuel_amount from gas_funding to custody
                    # Move funds from gas funding wallet to custody (holding for user to spend on gas)
                    # Use db.add_all for batch insert optimization
                    from app.models import LedgerEntry
                    gas_debit = LedgerEntry(
                        account_identifier="system:gas_funding",
                        asset="ETH",
                        direction="DEBIT",
                        amount_minor=refuel_amount,
                        category="GAS_FUNDING",
                        reference_id=gas_tx_hash
                    )
                    gas_credit = LedgerEntry(
                        account_identifier="system:custody",
                        asset="ETH",
                        direction="CREDIT",
                        amount_minor=refuel_amount,
                        category="GAS_FUNDING",
                        reference_id=gas_tx_hash
                    )
                    db.add_all([gas_debit, gas_credit])
                    await db.flush()
                    await db.commit()
                except Exception as e:
                    logger.error(f"Gas refueling tx failed to broadcast: {e}")
                    await db.rollback()
            else:
                # We have enough ETH gas on the user deposit address! Run the USDC transfer
                user_private_key = wallet_manager.derive_private_key(user.hd_index)
                
                # Lock user address nonce
                nonce = await NonceTracker.get_and_increment_nonce(db, user.deposit_address, blockchain_client.w3)
                
                logger.info(
                    f"Sweeping {sweep.amount_minor} micro-USDC from {user.deposit_address} to treasury {treasury_addr} using {nonce} nonce"
                )
                try:
                    tx_hash = blockchain_client.send_usdc(
                        token_address=self.usdc_contract_address,
                        from_private_key=user_private_key,
                        to_address=treasury_addr,
                        amount_usdc_minor=sweep.amount_minor,
                        nonce=nonce
                    )
                    
                    sweep.tx_hash = tx_hash
                    sweep.status = "SWEEPING"
                    deposit.status = "SWEEPING"
                    await db.commit()
                except Exception as e:
                    logger.error(f"USDC sweep transaction failed to broadcast: {e}")
                    await db.rollback()

    async def check_sweeping_status(self, db: AsyncSession, sweep: Sweep):
        receipt = blockchain_client.get_transaction_receipt(sweep.tx_hash)
        if receipt is None:
            # Transaction is still pending on-chain
            return

        deposit_res = await db.execute(select(Deposit).where(Deposit.id == sweep.deposit_id))
        deposit = deposit_res.scalar_one_or_none()
        if not deposit:
            logger.error(f"Deposit {sweep.deposit_id} not found for sweep status check")
            return

        status = receipt.get("status", 1)

        if status == 1:
            logger.info(f"Sweep {sweep.id} (tx: {sweep.tx_hash}) has completed successfully! Resolving ledger balances...")
            
            # Double-entry ledger update
            # Move funds from system custody (deposit addresses) to system treasury
            from app.models import LedgerEntry
            entries = [
                LedgerEntry(
                    account_identifier="system:custody",
                    asset=sweep.asset,
                    direction="DEBIT",
                    amount_minor=sweep.amount_minor,
                    category="SWEEP",
                    reference_id=sweep.tx_hash
                ),
                LedgerEntry(
                    account_identifier="system:treasury",
                    asset=sweep.asset,
                    direction="CREDIT",
                    amount_minor=sweep.amount_minor,
                    category="SWEEP",
                    reference_id=sweep.tx_hash
                )
            ]

            # For native ETH, record the gas fee spent
            # For USDC, the gas was already spent by the Gas Funding Wallet refueling
            if sweep.asset == "ETH":
                # Gas fee spent = total gas used * gas price
                gas_used = receipt.get("gasUsed", 21000)
                gas_price = receipt.get("effectiveGasPrice", blockchain_client.w3.eth.gas_price)
                gas_fee = gas_used * gas_price
                
                # Record the gas expense in the ledger
                entries.append(
                    LedgerEntry(
                        account_identifier="system:custody",
                        asset="ETH",
                        direction="DEBIT",
                        amount_minor=gas_fee,
                        category="FEE",
                        reference_id=sweep.tx_hash
                    )
                )
                entries.append(
                    LedgerEntry(
                        account_identifier="system:gas_expense",
                        asset="ETH",
                        direction="CREDIT",
                        amount_minor=gas_fee,
                        category="FEE",
                        reference_id=sweep.tx_hash
                    )
                )
            else:
                # USDC sweep. The gas fee was spent in ETH by the user deposit address (using the funded ETH)
                gas_used = receipt.get("gasUsed", 65000)
                gas_price = receipt.get("effectiveGasPrice", blockchain_client.w3.eth.gas_price)
                gas_fee = gas_used * gas_price
                
                # Record gas fee deduction from system custody (where the refueled ETH sat) to gas expense
                entries.append(
                    LedgerEntry(
                        account_identifier="system:custody",
                        asset="ETH",
                        direction="DEBIT",
                        amount_minor=gas_fee,
                        category="FEE",
                        reference_id=sweep.tx_hash
                    )
                )
                entries.append(
                    LedgerEntry(
                        account_identifier="system:gas_expense",
                        asset="ETH",
                        direction="CREDIT",
                        amount_minor=gas_fee,
                        category="FEE",
                        reference_id=sweep.tx_hash
                    )
                )

            db.add_all(entries)
            await db.flush()

            sweep.status = "SWEPT"
            deposit.status = "SWEPT"
            await db.commit()
            
        else:
            logger.error(f"Sweep transaction {sweep.tx_hash} reverted on-chain. Marking sweep as failed.")
            sweep.status = "FAILED"
            deposit.status = "FAILED"
            await db.commit()

# Global sweep manager instance
sweep_manager = SweepManager()
