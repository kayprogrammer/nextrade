from datetime import datetime
from sqlalchemy import Column, Integer, String, DateTime, ForeignKey
from sqlalchemy.orm import relationship
from app.database import Base

class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    email = Column(String, unique=True, index=True, nullable=False)
    hashed_password = Column(String, nullable=False)
    hd_index = Column(Integer, unique=True, nullable=False)
    deposit_address = Column(String, unique=True, index=True, nullable=False)  # Derived public address (lowercased)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    deposits = relationship("Deposit", back_populates="user")
    payouts = relationship("Payout", back_populates="user")


class LedgerEntry(Base):
    """
    Implements double-entry ledger bookkeeping.
    Balances are computed dynamically by summing CREDITs and subtracting DEBITs for an account_identifier.
    
    Account Identifier conventions:
    - 'user:{user_id}' for custom user balance
    - 'system:treasury' for main corporate vault holdings
    - 'system:gas_funding' for the gas dispenser wallet holdings
    """
    __tablename__ = "ledger_entries"

    id = Column(Integer, primary_key=True, index=True)
    account_identifier = Column(String, index=True, nullable=False)
    asset = Column(String, index=True, nullable=False)  # "ETH" or "USDC"
    direction = Column(String, nullable=False)  # "CREDIT" or "DEBIT"
    amount_minor = Column(Integer, nullable=False)  # Value in minor units (Wei or Micro-USDC)
    category = Column(String, nullable=False)  # "DEPOSIT", "PAYOUT", "SWEEP", "GAS_FUNDING", "FEE"
    reference_id = Column(String, index=True, nullable=False)  # External tx_hash or payout_id
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class Deposit(Base):
    __tablename__ = "deposits"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    asset = Column(String, nullable=False)  # "ETH" or "USDC"
    amount_minor = Column(Integer, nullable=False)
    tx_hash = Column(String, unique=True, index=True, nullable=False)
    block_number = Column(Integer, index=True, nullable=False)
    confirmations = Column(Integer, default=0, nullable=False)
    status = Column(String, default="PENDING", nullable=False)  # "PENDING", "CONFIRMED", "SWEEPING", "SWEPT", "FAILED"
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    user = relationship("User", back_populates="deposits")
    sweeps = relationship("Sweep", back_populates="deposit")


class Sweep(Base):
    __tablename__ = "sweeps"

    id = Column(Integer, primary_key=True, index=True)
    deposit_id = Column(Integer, ForeignKey("deposits.id"), nullable=False)
    asset = Column(String, nullable=False)  # "ETH" or "USDC"
    amount_minor = Column(Integer, nullable=False)
    tx_hash = Column(String, unique=True, index=True, nullable=True)  # Sweep tx hash
    gas_tx_hash = Column(String, unique=True, index=True, nullable=True)  # Gas refuel tx hash (USDC sweeps only)
    status = Column(String, default="PENDING", nullable=False)  # "PENDING", "REFUELED", "SWEEPING", "SWEPT", "FAILED"
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    deposit = relationship("Deposit", back_populates="sweeps")


class Payout(Base):
    __tablename__ = "payouts"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    asset = Column(String, nullable=False)  # "ETH" or "USDC"
    amount_minor = Column(Integer, nullable=False)
    destination_address = Column(String, nullable=False)  # Target external wallet (lowercased)
    tx_hash = Column(String, unique=True, index=True, nullable=True)
    status = Column(String, default="PENDING", nullable=False)  # "PENDING", "SUBMITTED", "CONFIRMED", "FAILED"
    gas_used_minor = Column(Integer, nullable=True)
    error_message = Column(String, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    user = relationship("User", back_populates="payouts")


class BlockchainBlock(Base):
    """
    Tracks processed blocks to survive service crashes and restarts.
    """
    __tablename__ = "blockchain_blocks"

    block_number = Column(Integer, primary_key=True)
    block_hash = Column(String, nullable=False)
    processed_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class NonceLock(Base):
    """
    Table to prevent nonce conflicts under concurrent transaction signing scenarios.
    """
    __tablename__ = "nonce_locks"

    address = Column(String, primary_key=True)
    current_nonce = Column(Integer, default=0, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)
