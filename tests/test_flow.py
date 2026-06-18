import pytest
from decimal import Decimal
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.config import settings
from app.models import User, Deposit, Sweep, Payout, BlockchainBlock
from app.services.ledger import LedgerEngine
from app.crypto import wallet_manager, HDWalletManager
from app.blockchain import BlockchainClient
from app.services.scanner import block_scanner
from app.services.sweep import sweep_manager
from app.services.payout import payout_service

@pytest.mark.asyncio
async def test_full_money_movement_cycle(test_db: AsyncSession, blockchain: BlockchainClient, wallet: HDWalletManager):
    # --- SETUP SERVICES ---
    # Setup scanner, sweep, and payout contracts
    treasury_pk = wallet.get_treasury_private_key()
    treasury_addr = wallet.get_treasury_address()
    gas_funding_addr = wallet.get_gas_funding_address()

    # Deploy mock USDC
    usdc_contract = blockchain.deploy_mock_usdc(treasury_pk)
    block_scanner.set_usdc_contract_address(usdc_contract)
    sweep_manager.set_usdc_contract_address(usdc_contract)
    payout_service.set_usdc_contract_address(usdc_contract)

    # Seed ledger system ETH balances to match on-chain fixture wallets (5 ETH each)
    await LedgerEngine.record_entry(test_db, "system:treasury", "ETH", "CREDIT", 5 * 10**18, "DEPOSIT", "genesis")
    await LedgerEngine.record_entry(test_db, "system:gas_funding", "ETH", "CREDIT", 5 * 10**18, "DEPOSIT", "genesis")

    # Mint 1000 USDC directly to treasury in database ledger and on-chain to match payout pool
    treasury_usdc_seed = 1000 * 10**6
    blockchain.mint_usdc(usdc_contract, treasury_pk, treasury_addr, treasury_usdc_seed)
    await LedgerEngine.record_entry(test_db, "system:treasury", "USDC", "CREDIT", treasury_usdc_seed, "DEPOSIT", "genesis")
    await test_db.commit()

    # --- 1. USER CREATION ---
    user = User(email="test@user.com", hashed_password="dummy_hashed_password", hd_index=10, deposit_address=wallet.derive_address(10).lower())
    test_db.add(user)
    await test_db.commit()
    await test_db.refresh(user)

    # Verify initial balance is 0
    assert await LedgerEngine.get_balance(test_db, f"user:{user.id}", "ETH") == 0
    assert await LedgerEngine.get_balance(test_db, f"user:{user.id}", "USDC") == 0

    # --- 2. NATIVE ETH DEPOSIT FLOW ---
    # Send 1 ETH on-chain from tester account to user deposit address
    funder = blockchain.w3.eth.accounts[0]
    deposit_amount_eth = blockchain.w3.to_wei(1, "ether")

    tx_hash_eth = blockchain.w3.eth.send_transaction({
        "from": funder,
        "to": blockchain.w3.to_checksum_address(user.deposit_address),
        "value": deposit_amount_eth,
        "gas": 21000,
        "gasPrice": blockchain.w3.eth.gas_price
    }).hex()
    # tester tx is mined instantly, block height becomes current block + 1

    # Run block scanner index tick
    await block_scanner.tick(test_db)

    # Verify Deposit record is indexed as PENDING (confirmations = 0)
    dep_stmt = select(Deposit).where(Deposit.tx_hash == tx_hash_eth)
    dep_res = await test_db.execute(dep_stmt)
    deposit_rec = dep_res.scalar_one_or_none()
    assert deposit_rec is not None
    assert deposit_rec.status == "PENDING"
    assert deposit_rec.asset == "ETH"
    assert deposit_rec.amount_minor == deposit_amount_eth
    assert await LedgerEngine.get_balance(test_db, f"user:{user.id}", "ETH") == 0  # Not credited yet

    # Send transactions to mine blocks (meet confirmation height of 2 blocks)
    blockchain.send_eth(
        from_private_key=wallet.get_treasury_private_key(),
        to_address=blockchain.w3.eth.accounts[1],
        amount_wei=100
    )
    blockchain.send_eth(
        from_private_key=wallet.get_treasury_private_key(),
        to_address=blockchain.w3.eth.accounts[1],
        amount_wei=100
    )

    # Scan again to process confirmations
    await block_scanner.tick(test_db)

    # Reload deposit from DB to get updated status
    await test_db.refresh(deposit_rec)

    # Verify deposit is CONFIRMED and credited in ledger
    assert deposit_rec.status == "CONFIRMED"
    assert await LedgerEngine.get_balance(test_db, f"user:{user.id}", "ETH") == deposit_amount_eth

    # Verify a Sweep record is created in PENDING status
    sw_stmt = select(Sweep).where(Sweep.deposit_id == deposit_rec.id)
    sw_res = await test_db.execute(sw_stmt)
    sweep_rec = sw_res.scalar_one_or_none()
    assert sweep_rec is not None
    assert sweep_rec.status == "PENDING"

    # Run Sweep manager tick
    await sweep_manager.tick(test_db)

    await test_db.refresh(sweep_rec)
    # Verify ETH sweep transaction has been signed and broadcasted (status = SWEEPING or already SWEPT due to instant mining)
    assert sweep_rec.status in ["SWEEPING", "SWEPT"]
    assert sweep_rec.tx_hash is not None

    if sweep_rec.status == "SWEEPING":
        # Mine a block to confirm sweep transaction
        blockchain.send_eth(
            from_private_key=wallet.get_treasury_private_key(),
            to_address=blockchain.w3.eth.accounts[1],
            amount_wei=100
        )

        # Run Sweep manager tick again
        await sweep_manager.tick(test_db)
        await test_db.refresh(sweep_rec)
        await test_db.refresh(deposit_rec)

    # Verify Sweep resolved to SWEPT
    assert sweep_rec.status == "SWEPT"
    assert deposit_rec.status == "SWEPT"

    # Ledger balances verification
    # System treasury ledger balance must have increased by swept amount (deposit minus gas cost)
    treasury_eth_balance = await LedgerEngine.get_balance(test_db, "system:treasury", "ETH")
    assert treasury_eth_balance > 5 * 10**18  # Seeding was 5 ETH

    # --- 3. USDC TOKEN DEPOSIT & GAS REFUELED SWEEP FLOW ---
    # Mint 200 USDC to user deposit address on-chain
    deposit_amount_usdc = 200 * 10**6  # 200 USDC
    blockchain.mint_usdc(
        token_address=usdc_contract,
        minter_private_key=treasury_pk,
        to_address=user.deposit_address,
        amount_usdc_minor=deposit_amount_usdc
    )

    # User deposit address should now have 200 USDC on-chain but 0 ETH (since ETH was swept to treasury!)
    assert blockchain.get_usdc_balance(usdc_contract, user.deposit_address) == deposit_amount_usdc
    assert blockchain.get_eth_balance(user.deposit_address) == 0

    # Scan block
    await block_scanner.tick(test_db)

    # Check deposit record
    usdc_dep_stmt = select(Deposit).where(Deposit.asset == "USDC")
    usdc_dep_res = await test_db.execute(usdc_dep_stmt)
    usdc_deposit = usdc_dep_res.scalar_one_or_none()
    assert usdc_deposit is not None
    assert usdc_deposit.status == "PENDING"

    # Mine confirmation blocks (meet confirmation height of 2 blocks)
    blockchain.send_eth(
        from_private_key=wallet.get_treasury_private_key(),
        to_address=blockchain.w3.eth.accounts[1],
        amount_wei=100
    )
    blockchain.send_eth(
        from_private_key=wallet.get_treasury_private_key(),
        to_address=blockchain.w3.eth.accounts[1],
        amount_wei=100
    )

    # Process confirmation
    await block_scanner.tick(test_db)
    await test_db.refresh(usdc_deposit)
    assert usdc_deposit.status == "CONFIRMED"
    assert await LedgerEngine.get_balance(test_db, f"user:{user.id}", "USDC") == deposit_amount_usdc

    # Verify USDC sweep record created
    usdc_sw_stmt = select(Sweep).where(Sweep.deposit_id == usdc_deposit.id)
    usdc_sw_res = await test_db.execute(usdc_sw_stmt)
    usdc_sweep = usdc_sw_res.scalar_one_or_none()
    assert usdc_sweep is not None
    assert usdc_sweep.status == "PENDING"

    # Trigger sweep tick (should execute Gas Refueling because user address ETH balance is 0)
    await sweep_manager.tick(test_db)
    await test_db.refresh(usdc_sweep)

    # Verify Sweep status transitions to REFUELED and has gas_tx_hash
    assert usdc_sweep.status == "REFUELED"
    assert usdc_sweep.gas_tx_hash is not None

    # Verify ETH gas funds were debited from Gas Funding wallet in the ledger
    gas_funding_eth = await LedgerEngine.get_balance(test_db, "system:gas_funding", "ETH")
    assert gas_funding_eth < 5 * 10**18

    # Mine a block (confirming the refueling transaction)
    blockchain.send_eth(
        from_private_key=wallet.get_treasury_private_key(),
        to_address=blockchain.w3.eth.accounts[1],
        amount_wei=100
    )

    # Trigger sweep tick again: should detect confirmed refuel and execute USDC transfer sweep
    await sweep_manager.tick(test_db)
    await test_db.refresh(usdc_sweep)
    assert usdc_sweep.status in ["SWEEPING", "SWEPT"]
    assert usdc_sweep.tx_hash is not None

    if usdc_sweep.status == "SWEEPING":
        # Mine a block (confirming the USDC sweep)
        blockchain.send_eth(
            from_private_key=wallet.get_treasury_private_key(),
            to_address=blockchain.w3.eth.accounts[1],
            amount_wei=100
        )

        # Trigger sweep tick to confirm completion
        await sweep_manager.tick(test_db)
        await test_db.refresh(usdc_sweep)
        await test_db.refresh(usdc_deposit)

    assert usdc_sweep.status == "SWEPT"
    assert usdc_deposit.status == "SWEPT"

    # Treasury USDC balance should increase by 200 USDC
    treasury_usdc = await LedgerEngine.get_balance(test_db, "system:treasury", "USDC")
    assert treasury_usdc == treasury_usdc_seed + deposit_amount_usdc

    # --- 4. PAYOUT FLOW ---
    # User requests 50 USDC withdrawal to external address
    payout_amount = 50 * 10**6
    dest_address = "0x0000000000000000000000000000000000000d1e"

    payout = await payout_service.request_payout(
        db=test_db,
        user_id=user.id,
        asset="USDC",
        amount_minor=payout_amount,
        destination_address=dest_address
    )
    await test_db.commit()

    # Verify payout created and user USDC balance is debited by amount + fee (50 + 1 USDC)
    assert payout.status == "PENDING"
    user_usdc_bal = await LedgerEngine.get_balance(test_db, f"user:{user.id}", "USDC")
    assert user_usdc_bal == deposit_amount_usdc - (payout_amount + 1000000)  # fee = 1 USDC

    # Process payout service tick (broadcast transaction)
    await payout_service.tick(test_db)
    await test_db.refresh(payout)
    assert payout.status in ["SUBMITTED", "CONFIRMED"]
    assert payout.tx_hash is not None

    if payout.status == "SUBMITTED":
        # Mine block to confirm payout transaction
        blockchain.send_eth(
            from_private_key=wallet.get_treasury_private_key(),
            to_address=blockchain.w3.eth.accounts[1],
            amount_wei=100
        )

        # Process payout service tick to settle
        await payout_service.tick(test_db)
        await test_db.refresh(payout)

    assert payout.status == "CONFIRMED"

    # Verify receiver on-chain USDC balance matches the payout amount
    assert blockchain.get_usdc_balance(usdc_contract, dest_address) == payout_amount

    # Verify ledger double-entry bookkeeping balances
    assert await LedgerEngine.get_balance(test_db, f"user:{user.id}", "USDC") == deposit_amount_usdc - (payout_amount + 1000000)
    assert await LedgerEngine.get_balance(test_db, "system:treasury", "USDC") == treasury_usdc_seed + deposit_amount_usdc - payout_amount
    assert await LedgerEngine.get_balance(test_db, "system:revenue", "USDC") == 1000000  # Fee revenue (1 USDC)
