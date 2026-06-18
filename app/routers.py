from typing import List
from decimal import Decimal
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession
from app.database import get_db
from app.models import User, Deposit, Payout, Sweep
from app.services.ledger import LedgerEngine, InsufficientFundsError
from app.services.payout import payout_service
from app.services.scanner import block_scanner
from app.services.sweep import sweep_manager
from app.crypto import wallet_manager
from app.blockchain import blockchain_client
from app.security import hash_password, verify_password, create_access_token, get_current_user
from app.schemas import (
    UserCreate, UserResponse, BalanceResponse,
    PayoutRequest, PayoutResponse, DepositResponse,
    SweepResponse, SystemStatusResponse, TokenResponse
)

router = APIRouter(prefix="/api/v1")

def to_standard_unit(amount_minor: int, asset: str) -> Decimal:
    """Converts minor units to standard decimal units."""
    asset = asset.upper()
    if asset == "ETH":
        return Decimal(amount_minor) / Decimal("1000000000000000000")
    elif asset == "USDC":
        return Decimal(amount_minor) / Decimal("1000000")
    return Decimal(0)

def to_minor_unit(amount_standard: Decimal, asset: str) -> int:
    """Converts standard decimal units to minor integer units."""
    asset = asset.upper()
    if asset == "ETH":
        return int(amount_standard * Decimal("1000000000000000000"))
    elif asset == "USDC":
        return int(amount_standard * Decimal("1000000"))
    return 0


# --- AUTH ENDPOINTS ---

@router.post("/auth/login", response_model=TokenResponse)
async def login(
    form: OAuth2PasswordRequestForm = Depends(),
    db: AsyncSession = Depends(get_db)
):
    """
    OAuth2 password login. Enter credentials in the Swagger **Authorize** dialog —
    it will call this endpoint automatically and attach the token to all requests.
    """
    res = await db.execute(select(User).where(User.email == form.username))
    user = res.scalar_one_or_none()
    if not user or not verify_password(form.password, user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    token, expires_in = create_access_token(user.id, user.email)
    return TokenResponse(access_token=token, expires_in=expires_in)


# --- USER ENDPOINTS ---

@router.post("/users", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
async def create_user(payload: UserCreate, db: AsyncSession = Depends(get_db)):
    """
    Registers a new user and derives a unique HD deposit address for them.
    """
    existing_res = await db.execute(select(User).where(User.email == payload.email))
    if existing_res.scalar_one_or_none():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="A user with this email address already exists."
        )

    count_res = await db.execute(select(func.count()).select_from(User))
    user_count = count_res.scalar() or 0
    hd_index = 10 + user_count  # Indices 0–9 reserved for system wallets

    hashed = hash_password(payload.password)
    user = User(
        email=payload.email,
        hashed_password=hashed,
        hd_index=hd_index,
        deposit_address=wallet_manager.derive_address(hd_index).lower()
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)
    return user

@router.get("/users/me", response_model=UserResponse)
async def get_me(current_user: User = Depends(get_current_user)):
    """
    Returns the authenticated user's profile.
    """
    return current_user

@router.get("/users/me/balances", response_model=List[BalanceResponse])
async def get_my_balances(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """
    Returns the authenticated user's ledger balances for all supported assets.
    """
    balances = []
    for asset in ("ETH", "USDC"):
        balance_minor = await LedgerEngine.get_balance(db, f"user:{current_user.id}", asset)
        val_standard = to_standard_unit(balance_minor, asset)
        balances.append(BalanceResponse(
            asset=asset,
            balance_minor=balance_minor,
            balance_standard=val_standard,
            formatted_balance=f"{val_standard} {asset}"
        ))
    return balances

@router.get("/users/me/deposits", response_model=List[DepositResponse])
async def get_my_deposits(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """
    Returns all deposit records for the authenticated user.
    """
    stmt = select(Deposit).where(Deposit.user_id == current_user.id).order_by(Deposit.created_at.desc())
    res = await db.execute(stmt)
    deposits = res.scalars().all()

    return [
        DepositResponse(
            id=dep.id,
            user_id=dep.user_id,
            asset=dep.asset,
            amount_minor=dep.amount_minor,
            amount_standard=to_standard_unit(dep.amount_minor, dep.asset),
            tx_hash=dep.tx_hash,
            status=dep.status,
            confirmations=dep.confirmations,
            created_at=dep.created_at
        )
        for dep in deposits
    ]

@router.get("/users/me/payouts", response_model=List[PayoutResponse])
async def get_my_payouts(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """
    Returns all payout records for the authenticated user.
    """
    stmt = select(Payout).where(Payout.user_id == current_user.id).order_by(Payout.created_at.desc())
    res = await db.execute(stmt)
    payouts = res.scalars().all()

    return [
        PayoutResponse(
            id=p.id,
            user_id=p.user_id,
            asset=p.asset,
            amount_minor=p.amount_minor,
            amount_standard=to_standard_unit(p.amount_minor, p.asset),
            destination_address=p.destination_address,
            status=p.status,
            tx_hash=p.tx_hash,
            created_at=p.created_at
        )
        for p in payouts
    ]


# --- MONEY MOVEMENT ENDPOINTS ---

@router.post("/payouts", response_model=PayoutResponse, status_code=status.HTTP_201_CREATED)
async def request_payout(
    payload: PayoutRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """
    Submits a withdrawal payout request. Immediately debits user ledger balance.
    """
    try:
        amount_minor = to_minor_unit(payload.amount, payload.asset)
        payout = await payout_service.request_payout(
            db=db,
            user_id=current_user.id,
            asset=payload.asset,
            amount_minor=amount_minor,
            destination_address=payload.destination_address
        )
        await db.commit()

        amount_std = to_standard_unit(payout.amount_minor, payout.asset)
        return PayoutResponse(
            id=payout.id,
            user_id=payout.user_id,
            asset=payout.asset,
            amount_minor=payout.amount_minor,
            amount_standard=amount_std,
            destination_address=payout.destination_address,
            status=payout.status,
            tx_hash=payout.tx_hash,
            created_at=payout.created_at
        )
    except InsufficientFundsError as e:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(e)
        )
    except ValueError as e:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e)
        )


# --- SYSTEM & ADMINISTRATIVE ENDPOINTS ---

@router.get("/system/status", response_model=SystemStatusResponse)
async def get_system_status(db: AsyncSession = Depends(get_db)):
    """
    Returns blockchain node connectivity, block height, and system wallet ledger balances.
    """
    connected = blockchain_client.is_connected()
    block_num = blockchain_client.get_latest_block_number() if connected else 0

    treasury_balances = []
    gas_funding_balances = []

    for asset in ("ETH", "USDC"):
        t_bal = await LedgerEngine.get_balance(db, "system:treasury", asset)
        t_std = to_standard_unit(t_bal, asset)
        treasury_balances.append(BalanceResponse(
            asset=asset,
            balance_minor=t_bal,
            balance_standard=t_std,
            formatted_balance=f"{t_std} {asset}"
        ))

        g_bal = await LedgerEngine.get_balance(db, "system:gas_funding", asset)
        g_std = to_standard_unit(g_bal, asset)
        gas_funding_balances.append(BalanceResponse(
            asset=asset,
            balance_minor=g_bal,
            balance_standard=g_std,
            formatted_balance=f"{g_std} {asset}"
        ))

    return SystemStatusResponse(
        blockchain_connected=connected,
        block_number=block_num,
        usdc_contract=payout_service.usdc_contract_address,
        treasury_address=wallet_manager.get_treasury_address(),
        gas_funding_address=wallet_manager.get_gas_funding_address(),
        treasury_balances=treasury_balances,
        gas_funding_balances=gas_funding_balances
    )

@router.get("/admin/sweeps", response_model=List[SweepResponse])
async def list_sweeps(db: AsyncSession = Depends(get_db)):
    """
    Admin: lists all sweep records ordered by creation time.
    """
    stmt = select(Sweep).order_by(Sweep.created_at.desc())
    res = await db.execute(stmt)
    sweeps = res.scalars().all()
    return [
        SweepResponse(
            id=s.id,
            deposit_id=s.deposit_id,
            asset=s.asset,
            amount_minor=s.amount_minor,
            amount_standard=to_standard_unit(s.amount_minor, s.asset),
            tx_hash=s.tx_hash,
            gas_tx_hash=s.gas_tx_hash,
            status=s.status,
            created_at=s.created_at
        )
        for s in sweeps
    ]

@router.post("/admin/sweeps/trigger")
async def trigger_sweeps_processing(db: AsyncSession = Depends(get_db)):
    """
    Admin: manually triggers one full scan + sweep + payout processing cycle.
    Useful for testing without waiting for background polling intervals.
    """
    await block_scanner.tick(db)
    await sweep_manager.tick(db)
    await payout_service.tick(db)
    return {"message": "Scanner and Sweep processing cycles executed successfully."}
