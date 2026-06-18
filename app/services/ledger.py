from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from app.models import LedgerEntry

class InsufficientFundsError(Exception):
    pass

class LedgerEngine:
    @staticmethod
    async def get_balance(db: AsyncSession, account_identifier: str, asset: str) -> int:
        """
        Calculates the balance of an account for a given asset.
        Balance = SUM(Credits) - SUM(Debits).
        """
        # Sum credits
        credit_stmt = select(func.sum(LedgerEntry.amount_minor)).where(
            LedgerEntry.account_identifier == account_identifier,
            LedgerEntry.asset == asset.upper(),
            LedgerEntry.direction == "CREDIT"
        )
        credit_res = await db.execute(credit_stmt)
        credits = credit_res.scalar() or 0

        # Sum debits
        debit_stmt = select(func.sum(LedgerEntry.amount_minor)).where(
            LedgerEntry.account_identifier == account_identifier,
            LedgerEntry.asset == asset.upper(),
            LedgerEntry.direction == "DEBIT"
        )
        debit_res = await db.execute(debit_stmt)
        debits = debit_res.scalar() or 0

        return credits - debits

    @staticmethod
    async def record_entry(
        db: AsyncSession,
        account_identifier: str,
        asset: str,
        direction: str,
        amount_minor: int,
        category: str,
        reference_id: str
    ) -> LedgerEntry:
        """
        Records a single debit or credit entry in the ledger.
        For DEBITs on user accounts, verifies sufficiency of funds.
        """
        if amount_minor <= 0:
            raise ValueError("Amount must be positive")
        
        direction = direction.upper()
        if direction not in ("CREDIT", "DEBIT"):
            raise ValueError("Direction must be CREDIT or DEBIT")

        asset = asset.upper()

        if direction == "DEBIT" and account_identifier.startswith("user:"):
            current_balance = await LedgerEngine.get_balance(db, account_identifier, asset)
            if current_balance < amount_minor:
                raise InsufficientFundsError(
                    f"Insufficient funds for account '{account_identifier}' and asset '{asset}'. "
                    f"Available: {current_balance}, Required: {amount_minor}"
                )

        entry = LedgerEntry(
            account_identifier=account_identifier,
            asset=asset,
            direction=direction,
            amount_minor=amount_minor,
            category=category.upper(),
            reference_id=str(reference_id),
        )
        db.add(entry)
        await db.flush()
        return entry

    @staticmethod
    async def transfer(
        db: AsyncSession,
        from_account: str,
        to_account: str,
        asset: str,
        amount_minor: int,
        category: str,
        reference_id: str
    ) -> tuple[LedgerEntry, LedgerEntry]:
        """
        Executes an atomic double-entry transfer of funds using batch insertions.
        Creates a DEBIT on from_account and a CREDIT on to_account.
        """
        if amount_minor <= 0:
            raise ValueError("Amount must be positive")
        
        asset = asset.upper()

        if from_account.startswith("user:"):
            current_balance = await LedgerEngine.get_balance(db, from_account, asset)
            if current_balance < amount_minor:
                raise InsufficientFundsError(
                    f"Insufficient funds for account '{from_account}' and asset '{asset}'. "
                    f"Available: {current_balance}, Required: {amount_minor}"
                )

        debit_entry = LedgerEntry(
            account_identifier=from_account,
            asset=asset,
            direction="DEBIT",
            amount_minor=amount_minor,
            category=category.upper(),
            reference_id=str(reference_id)
        )
        
        credit_entry = LedgerEntry(
            account_identifier=to_account,
            asset=asset,
            direction="CREDIT",
            amount_minor=amount_minor,
            category=category.upper(),
            reference_id=str(reference_id)
        )

        db.add_all([debit_entry, credit_entry])
        await db.flush()

        return debit_entry, credit_entry
