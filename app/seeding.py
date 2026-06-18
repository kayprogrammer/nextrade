import logging
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from app.config import settings
from app.crypto import wallet_manager
from app.blockchain import blockchain_client
from app.models import User
from app.security import hash_password

logger = logging.getLogger("app.seeding")

async def seed_default_reviewer(db: AsyncSession, ledger_engine):
    """
    Seeds default reviewer credentials and pre-loads their account with test balances
    so payout and balance endpoints can be tested in Swagger immediately.

    Test credentials:
      Email: reviewer@nextrade.com
      Password: password123
    """
    test_email = "reviewer@nextrade.com"
    test_pass = "password123"

    stmt = select(User).where(User.email == test_email)
    result = await db.execute(stmt)
    test_user = result.scalar_one_or_none()

    if not test_user:
        logger.info(f"Seeding default test user: {test_email}...")
        hd_index = 10  # Index 10 reserved for first user
        deposit_addr = wallet_manager.derive_address(hd_index).lower()
        hashed = hash_password(test_pass)
        new_user = User(
            email=test_email,
            hashed_password=hashed,
            hd_index=hd_index,
            deposit_address=deposit_addr
        )
        db.add(new_user)
        await db.flush()  # get new_user.id without a full commit

        # Seed test balances so the reviewer can test payouts immediately
        await ledger_engine.transfer(
            db=db,
            from_account="system:genesis",
            to_account=f"user:{new_user.id}",
            asset="USDC",
            amount_minor=int(1000 * 10**6),  # 1,000 USDC
            category="DEPOSIT",
            reference_id="seed_reviewer_usdc"
        )
        await ledger_engine.transfer(
            db=db,
            from_account="system:genesis",
            to_account=f"user:{new_user.id}",
            asset="ETH",
            amount_minor=int(0.5 * 10**18),  # 0.5 ETH
            category="DEPOSIT",
            reference_id="seed_reviewer_eth"
        )
        await db.commit()
        logger.info(
            f"Default test user seeded: {test_email} "
            f"(balance: 1,000 USDC + 0.5 ETH for immediate Swagger testing)"
        )

async def seed_system_balances(db: AsyncSession, ledger_engine):
    """
    Seeds initial system native ETH balances in database ledger.
    """
    # Check if we already seeded them (prevent duplicate seeding on restart)
    seeded = await ledger_engine.get_balance(db, "system:gas_funding", "ETH") > 0
    if not seeded:
        logger.info("Seeding system balances in database ledger...")
        await ledger_engine.transfer(
            db=db,
            from_account="system:genesis",
            to_account="system:treasury",
            asset="ETH",
            amount_minor=int(5 * 10**18),
            category="DEPOSIT",
            reference_id="genesis"
        )
        await ledger_engine.transfer(
            db=db,
            from_account="system:genesis",
            to_account="system:gas_funding",
            asset="ETH",
            amount_minor=int(5 * 10**18),
            category="DEPOSIT",
            reference_id="genesis"
        )
        await db.commit()

async def deploy_mock_assets(db: AsyncSession, ledger_engine, block_scanner, sweep_manager, payout_service):
    """
    Deploys Mock USDC and seeds Treasury with USDC on-chain and in database ledger.
    """
    if settings.BLOCKCHAIN_PROVIDER_URL == "mock":
        logger.info("Local mock mode detected. Deploying Mock USDC token...")
        treasury_pk = wallet_manager.get_treasury_private_key()
        treasury_addr = wallet_manager.get_treasury_address()
        
        # Deploy contract
        usdc_address = blockchain_client.deploy_mock_usdc(treasury_pk)
        logger.info(f"Mock USDC deployed at address: {usdc_address}")
        
        # Register in services
        block_scanner.set_usdc_contract_address(usdc_address)
        sweep_manager.set_usdc_contract_address(usdc_address)
        payout_service.set_usdc_contract_address(usdc_address)

        # Mint 50,000 USDC directly to Treasury to seed payout liquidity
        treasury_usdc_seeded = await ledger_engine.get_balance(db, "system:treasury", "USDC") > 0
        if not treasury_usdc_seeded:
            amount_usdc_minor = int(50000 * 10**6)
            blockchain_client.mint_usdc(
                token_address=usdc_address,
                minter_private_key=treasury_pk,
                to_address=treasury_addr,
                amount_usdc_minor=amount_usdc_minor
            )
            await ledger_engine.transfer(
                db=db,
                from_account="system:genesis",
                to_account="system:treasury",
                asset="USDC",
                amount_minor=amount_usdc_minor,
                category="DEPOSIT",
                reference_id="genesis_usdc"
            )
            await db.commit()
            logger.info("Seeded system treasury with 50,000 Mock USDC.")
