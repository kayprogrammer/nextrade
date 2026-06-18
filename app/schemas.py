from datetime import datetime
from decimal import Decimal
from typing import Optional, List
from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

# A realistic EVM address used across examples
_EXAMPLE_EVM_ADDRESS = "0xd8dA6BF26964aF9D7eEd9e03E53415D37aA96045"
_EXAMPLE_DEPOSIT_ADDRESS = "0xa251f9b1f365bf1be54b6bda3bbead414f1af763"
_EXAMPLE_TX_HASH = "0x4e3a3754410177e6937ef1f84bba68ea139e8d1a2258c5f85db9f1cd715a1b0"
_EXAMPLE_GAS_TX_HASH = "0x1c746ad056482c07b250a4c7b0f9fa00cf618aa4b62c34245d27602915dc1e8f"
_EXAMPLE_TIMESTAMP = "2026-06-18T14:00:00"


class TokenResponse(BaseModel):
    access_token: str = Field(
        ...,
        examples=["eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxIiwiZW1haWwiOiJyZXZpZXdlckBuZXh0cmFkZS5jb20iLCJleHAiOjE3NTAyNTYwMDB9.abc123"]
    )
    token_type: str = Field(default="bearer", examples=["bearer"])
    expires_in: int = Field(..., description="Token lifetime in seconds", examples=[3600])


class UserCreate(BaseModel):
    email: EmailStr = Field(..., examples=["alice@example.com"])
    password: str = Field(
        ...,
        min_length=6,
        description="Must be at least 6 characters",
        examples=["securepassword123"]
    )


class UserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int = Field(..., examples=[1])
    email: str = Field(..., examples=["alice@example.com"])
    deposit_address: str = Field(..., examples=[_EXAMPLE_DEPOSIT_ADDRESS])
    created_at: datetime = Field(..., examples=[_EXAMPLE_TIMESTAMP])


class BalanceResponse(BaseModel):
    asset: str = Field(..., examples=["USDC"])
    balance_minor: int = Field(..., description="Balance in minor units (wei / micro-USDC)", examples=[100000000])
    balance_standard: Decimal = Field(..., description="Balance in standard units", examples=[100.0])
    formatted_balance: str = Field(..., examples=["100.000000 USDC"])


class PayoutRequest(BaseModel):
    asset: str = Field(
        ...,
        description="Asset to withdraw: `ETH` or `USDC`",
        examples=["USDC"]
    )
    amount: Decimal = Field(
        ...,
        gt=0,
        description="Amount in standard units — e.g. `50.0` for 50 USDC or `0.05` for 0.05 ETH",
        examples=[50.0]
    )
    destination_address: str = Field(
        ...,
        description="Target external EVM wallet address (0x...)",
        examples=[_EXAMPLE_EVM_ADDRESS]
    )

    @field_validator("asset")
    def validate_asset(cls, v):
        v = v.upper()
        if v not in ("ETH", "USDC"):
            raise ValueError("Asset must be ETH or USDC")
        return v

    @field_validator("destination_address")
    def validate_address(cls, v):
        if not v.startswith("0x") or len(v) != 42:
            raise ValueError("Invalid Ethereum address format — must start with 0x and be 42 characters")
        return v.lower()


class PayoutResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int = Field(..., examples=[1])
    user_id: int = Field(..., examples=[1])
    asset: str = Field(..., examples=["USDC"])
    amount_minor: int = Field(..., description="Payout amount in minor units", examples=[50000000])
    amount_standard: Decimal = Field(..., examples=[50.0])
    destination_address: str = Field(..., examples=[_EXAMPLE_EVM_ADDRESS])
    status: str = Field(..., examples=["CONFIRMED"])
    tx_hash: Optional[str] = Field(None, examples=[_EXAMPLE_TX_HASH])
    created_at: datetime = Field(..., examples=[_EXAMPLE_TIMESTAMP])


class DepositResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int = Field(..., examples=[1])
    user_id: int = Field(..., examples=[1])
    asset: str = Field(..., examples=["ETH"])
    amount_minor: int = Field(..., description="Deposit amount in minor units (wei)", examples=[100000000000000000])
    amount_standard: Decimal = Field(..., examples=[0.1])
    tx_hash: str = Field(..., examples=[_EXAMPLE_TX_HASH])
    status: str = Field(..., examples=["SWEPT"], description="One of: PENDING, CONFIRMED, SWEPT")
    confirmations: int = Field(..., examples=[2])
    created_at: datetime = Field(..., examples=[_EXAMPLE_TIMESTAMP])


class SweepResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int = Field(..., examples=[1])
    deposit_id: int = Field(..., examples=[1])
    asset: str = Field(..., examples=["ETH"])
    amount_minor: int = Field(..., description="Swept amount in minor units", examples=[99979000000000000])
    amount_standard: Decimal = Field(..., examples=[0.09997])
    tx_hash: Optional[str] = Field(None, description="Sweep transaction hash", examples=[_EXAMPLE_TX_HASH])
    gas_tx_hash: Optional[str] = Field(
        None,
        description="Gas refueling tx hash (USDC sweeps only — sent before the token transfer)",
        examples=[_EXAMPLE_GAS_TX_HASH]
    )
    status: str = Field(..., examples=["SWEPT"], description="One of: PENDING, REFUELED, SWEEPING, SWEPT")
    created_at: datetime = Field(..., examples=[_EXAMPLE_TIMESTAMP])


class SystemStatusResponse(BaseModel):
    blockchain_connected: bool = Field(..., examples=[True])
    block_number: int = Field(..., examples=[4218])
    usdc_contract: Optional[str] = Field(None, examples=["0xC5273AbFb36550090095B1EDec019216AD21BE6c"])
    treasury_address: str = Field(..., examples=["0x9858EfFD232B4033E47d90003D41EC34EcaEda94"])
    gas_funding_address: str = Field(..., examples=["0x6Fac4D18c912343BF86fa7049364Dd4E424Ab9C0"])
    treasury_balances: List[BalanceResponse]
    gas_funding_balances: List[BalanceResponse]
