import logging
import asyncio
from datetime import datetime
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from app.config import settings
from app.database import SessionLocal
from app.models import User, Deposit, Sweep, BlockchainBlock
from app.services.ledger import LedgerEngine
from app.blockchain import blockchain_client
from app.crypto import wallet_manager

logger = logging.getLogger("app.scanner")

# ERC20 Transfer Event signature topic: Transfer(address,address,uint256)
TRANSFER_TOPIC = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"

class BlockScanner:
    def __init__(self, db_session_factory=SessionLocal):
        self.db_session_factory = db_session_factory
        self.usdc_contract_address = None

    def set_usdc_contract_address(self, address: str):
        self.usdc_contract_address = address.lower() if address else None
        logger.info(f"Scanner configured to track USDC at: {self.usdc_contract_address}")

    async def scan_loop(self):
        """
        Background task running block polling.
        """
        logger.info("Starting blockchain scanner daemon...")
        
        while True:
            try:
                async with self.db_session_factory() as db:
                    await self.tick(db)
            except Exception as e:
                logger.error(f"Error in scanner tick loop: {e}", exc_info=True)
            
            # Poll every 3 seconds for new blocks
            await asyncio.sleep(3)

    async def tick(self, db: AsyncSession):
        if not blockchain_client.is_connected():
            logger.warning("Blockchain client is disconnected. Skipping tick...")
            return

        latest_block = blockchain_client.get_latest_block_number()
        
        # Determine starting block
        stmt = select(BlockchainBlock).order_by(BlockchainBlock.block_number.desc()).limit(1)
        res = await db.execute(stmt)
        last_processed_record = res.scalar_one_or_none()
        
        if last_processed_record:
            start_block = last_processed_record.block_number + 1
        else:
            start_block = latest_block

        # Scan blocks sequentially up to latest block
        for block_num in range(start_block, latest_block + 1):
            await self.process_block(db, block_num)

        # Process deposit confirmations
        await self.process_confirmations(db, latest_block)

    async def process_block(self, db: AsyncSession, block_number: int):
        logger.info(f"Scanning block {block_number}...")
        block = blockchain_client.get_block(block_number)
        if not block:
            logger.warning(f"Could not retrieve block {block_number}")
            return

        # --- 1. OPTIMIZED NATIVE ETH SCANNING ---
        tx_candidates = []
        to_addresses = set()
        
        for tx in block.get("transactions", []):
            to_addr = tx.get("to")
            value = tx.get("value", 0)
            from_addr = tx.get("from", "")
            
            # Skip contract creation or zero-value transactions
            if not to_addr or value <= 0:
                continue
                
            # Ignore gas refueling transactions from Gas Funding wallet
            gas_funding_addr = wallet_manager.get_gas_funding_address().lower()
            if from_addr and from_addr.lower() == gas_funding_addr:
                continue
                
            to_addr_lower = to_addr.lower()
            to_addresses.add(to_addr_lower)
            tx_candidates.append(tx)

        if to_addresses:
            # Bulk query to identify which target addresses belong to our users
            user_stmt = select(User).where(User.deposit_address.in_(list(to_addresses)))
            user_res = await db.execute(user_stmt)
            user_map = {u.deposit_address.lower(): u for u in user_res.scalars().all()}

            # Filter candidates to only include txs intended for our users
            user_txs = [tx for tx in tx_candidates if tx["to"].lower() in user_map]
            
            if user_txs:
                # Bulk check for existing indexed deposits
                tx_hashes = [tx["hash"].hex() for tx in user_txs]
                existing_stmt = select(Deposit).where(Deposit.tx_hash.in_(tx_hashes))
                existing_res = await db.execute(existing_stmt)
                existing_hashes = {d.tx_hash for d in existing_res.scalars().all()}

                # Add new deposits to session
                for tx in user_txs:
                    h = tx["hash"].hex()
                    if h not in existing_hashes:
                        user = user_map[tx["to"].lower()]
                        logger.info(f"Detected native ETH deposit of {tx['value']} wei to user {user.id} (tx: {h})")
                        deposit = Deposit(
                            user_id=user.id,
                            asset="ETH",
                            amount_minor=tx["value"],
                            tx_hash=h,
                            block_number=block_number,
                            confirmations=0,
                            status="PENDING"
                        )
                        db.add(deposit)

        # --- 2. OPTIMIZED ERC20 USDC SCANNING ---
        if self.usdc_contract_address:
            try:
                logs = blockchain_client.w3.eth.get_logs({
                    "fromBlock": block_number,
                    "toBlock": block_number,
                    "topics": [TRANSFER_TOPIC]
                })
                
                log_candidates = []
                log_to_addresses = set()
                
                for log in logs:
                    log_contract = log.address.lower()
                    if log_contract != self.usdc_contract_address:
                        continue
                        
                    topics = log.topics
                    if len(topics) < 3:
                        continue
                        
                    to_topic = topics[2].hex()
                    to_addr_decoded = f"0x{to_topic[-40:]}".lower()
                    
                    log_to_addresses.add(to_addr_decoded)
                    log_candidates.append((log, to_addr_decoded))

                if log_to_addresses:
                    # Bulk query users
                    user_stmt = select(User).where(User.deposit_address.in_(list(log_to_addresses)))
                    user_res = await db.execute(user_stmt)
                    user_map = {u.deposit_address.lower(): u for u in user_res.scalars().all()}
                    
                    # Filter candidates
                    user_logs = [(log, to_addr) for log, to_addr in log_candidates if to_addr in user_map]
                    
                    if user_logs:
                        # Bulk query existing deposits
                        tx_hashes = [log.transactionHash.hex() for log, _ in user_logs]
                        existing_stmt = select(Deposit).where(Deposit.tx_hash.in_(tx_hashes))
                        existing_res = await db.execute(existing_stmt)
                        existing_hashes = {d.tx_hash for d in existing_res.scalars().all()}
                        
                        # Add new USDC deposits
                        for log, to_addr in user_logs:
                            h = log.transactionHash.hex()
                            if h not in existing_hashes:
                                user = user_map[to_addr]
                                amount_minor = int.from_bytes(log.data, byteorder="big")
                                logger.info(f"Detected USDC deposit of {amount_minor} micro-USDC to user {user.id} (tx: {h})")
                                deposit = Deposit(
                                    user_id=user.id,
                                    asset="USDC",
                                    amount_minor=amount_minor,
                                    tx_hash=h,
                                    block_number=block_number,
                                    confirmations=0,
                                    status="PENDING"
                                )
                                db.add(deposit)
            except Exception as e:
                logger.error(f"Error scanning USDC transfer logs in block {block_number}: {e}")

        # Update last processed block record
        db.add(BlockchainBlock(
            block_number=block_number,
            block_hash=block["hash"].hex()
        ))
        
        try:
            await db.commit()
        except Exception as e:
            logger.error(f"Failed to commit scanned block {block_number}: {e}")
            await db.rollback()

    async def process_confirmations(self, db: AsyncSession, latest_block: int):
        """
        Scans PENDING deposits. If they meet the required confirmation depth,
        credits the user in the ledger and enqueues a sweep.
        """
        stmt = select(Deposit).where(Deposit.status == "PENDING")
        res = await db.execute(stmt)
        pending_deposits = res.scalars().all()
        
        for deposit in pending_deposits:
            confs = latest_block - deposit.block_number
            if confs >= settings.CONFIRMATIONS_REQUIRED:
                receipt = blockchain_client.get_transaction_receipt(deposit.tx_hash)
                
                if receipt is not None:
                    # check transaction success status
                    status = receipt.get("status", 1)
                    
                    if status == 1:
                        logger.info(f"Deposit {deposit.id} has {confs} confirmations and succeeded. Crediting user ledger...")
                        
                        # Double-entry transfer (external -> user)
                        await LedgerEngine.transfer(
                            db=db,
                            from_account="system:external",
                            to_account=f"user:{deposit.user_id}",
                            asset=deposit.asset,
                            amount_minor=deposit.amount_minor,
                            category="DEPOSIT",
                            reference_id=deposit.tx_hash
                        )
                        
                        deposit.status = "CONFIRMED"
                        deposit.confirmations = confs
                        
                        # Enqueue sweep job
                        sweep_task = Sweep(
                            deposit_id=deposit.id,
                            asset=deposit.asset,
                            amount_minor=deposit.amount_minor,
                            status="PENDING"
                        )
                        db.add(sweep_task)
                        
                    else:
                        logger.warning(f"Deposit {deposit.id} transaction failed on-chain.")
                        deposit.status = "FAILED"
                        deposit.confirmations = confs
        
        await db.commit()

# Global block scanner instance
block_scanner = BlockScanner()
