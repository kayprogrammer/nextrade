import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession
from app.database import Base
from app.config import settings
from app.crypto import HDWalletManager
from app.blockchain import BlockchainClient

# Force settings to test/mock defaults
settings.BLOCKCHAIN_PROVIDER_URL = "mock"
settings.DATABASE_URL = "sqlite+aiosqlite:///:memory:"

@pytest_asyncio.fixture(scope="function")
async def test_db():
    """
    Creates an in-memory async SQLite database for each test function.
    """
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False}
    )
    TestingSessionLocal = async_sessionmaker(
        autocommit=False,
        autoflush=False,
        bind=engine,
        class_=AsyncSession,
        expire_on_commit=False
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async with TestingSessionLocal() as db:
        yield db

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)

    await engine.dispose()

@pytest.fixture(scope="session")
def wallet():
    """
    Returns a shared HDWalletManager instance.
    """
    return HDWalletManager(settings.MASTER_MNEMONIC)

@pytest.fixture(scope="function")
def blockchain():
    """
    Returns the shared BlockchainClient instance targeting the tester EVM.
    """
    from app.blockchain import blockchain_client
    return blockchain_client
