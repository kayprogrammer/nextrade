import pytest
from sqlalchemy.ext.asyncio import AsyncSession
from app.services.ledger import LedgerEngine, InsufficientFundsError

@pytest.mark.asyncio
async def test_ledger_initial_balance(test_db: AsyncSession):
    balance = await LedgerEngine.get_balance(test_db, "user:1", "USDC")
    assert balance == 0

@pytest.mark.asyncio
async def test_ledger_credit_and_debit(test_db: AsyncSession):
    # Credit user balance
    await LedgerEngine.record_entry(
        db=test_db,
        account_identifier="user:1",
        asset="USDC",
        direction="CREDIT",
        amount_minor=10000000,  # 10 USDC
        category="DEPOSIT",
        reference_id="tx_1"
    )

    assert await LedgerEngine.get_balance(test_db, "user:1", "USDC") == 10000000

    # Debit user balance
    await LedgerEngine.record_entry(
        db=test_db,
        account_identifier="user:1",
        asset="USDC",
        direction="DEBIT",
        amount_minor=4000000,  # 4 USDC
        category="PAYOUT",
        reference_id="tx_2"
    )

    assert await LedgerEngine.get_balance(test_db, "user:1", "USDC") == 6000000

@pytest.mark.asyncio
async def test_ledger_insufficient_funds(test_db: AsyncSession):
    # Try to debit empty account
    with pytest.raises(InsufficientFundsError):
        await LedgerEngine.record_entry(
            db=test_db,
            account_identifier="user:1",
            asset="ETH",
            direction="DEBIT",
            amount_minor=10**18,  # 1 ETH
            category="PAYOUT",
            reference_id="tx_3"
        )

@pytest.mark.asyncio
async def test_ledger_atomic_transfer(test_db: AsyncSession):
    # Seed sender balance
    await LedgerEngine.record_entry(
        db=test_db,
        account_identifier="user:1",
        asset="USDC",
        direction="CREDIT",
        amount_minor=5000000,
        category="DEPOSIT",
        reference_id="seed"
    )

    # Transfer
    await LedgerEngine.transfer(
        db=test_db,
        from_account="user:1",
        to_account="user:2",
        asset="USDC",
        amount_minor=3000000,
        category="PAYMENT",
        reference_id="transfer_1"
    )

    assert await LedgerEngine.get_balance(test_db, "user:1", "USDC") == 2000000
    assert await LedgerEngine.get_balance(test_db, "user:2", "USDC") == 3000000
