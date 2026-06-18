import logging
import asyncio
from contextlib import asynccontextmanager
from fastapi import FastAPI
from app.config import settings
from app.database import engine, Base, SessionLocal
from app.routers import router
from app.services.scanner import block_scanner
from app.services.sweep import sweep_manager
from app.services.payout import payout_service
from app.services.ledger import LedgerEngine
from app.seeding import seed_default_reviewer, seed_system_balances, deploy_mock_assets

# Configure logger formatting to standard premium output style
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s"
)
logger = logging.getLogger("app.main")

# Store background tasks to allow graceful shutdown
background_tasks = []

@asynccontextmanager
async def lifespan(app: FastAPI):
    # --- STARTUP ACTIONS ---
    logger.info("Initializing database tables...")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async with SessionLocal() as db:
        try:
            await seed_default_reviewer(db, LedgerEngine)
            await seed_system_balances(db, LedgerEngine)
            await deploy_mock_assets(db, LedgerEngine, block_scanner, sweep_manager, payout_service)
        except Exception as e:
            logger.error(f"Critical failure during startup database initialization: {e}", exc_info=True)
            await db.rollback()

    # Launch background daemons
    loop = asyncio.get_event_loop()
    task_scanner = loop.create_task(block_scanner.scan_loop())
    task_sweep = loop.create_task(sweep_manager.sweep_loop())
    task_payout = loop.create_task(payout_service.payout_loop())
    
    background_tasks.extend([task_scanner, task_sweep, task_payout])

    yield

    # --- SHUTDOWN ACTIONS ---
    logger.info("Stopping background tasks...")
    for task in background_tasks:
        task.cancel()
    
    # Wait for cancel completion
    await asyncio.gather(*background_tasks, return_exceptions=True)
    logger.info("Application shut down successfully.")

app = FastAPI(
    title="Nextrade Money Movement Infrastructure MVP",
    description="""
Backend service managing the core money movement lifecycle: deposits, gas refueling sweeps, payouts, and ledger entries.

---

### 🚀 Quick Start

**1. Authorize** — click the 🔒 **Authorize** button (top right), enter the test credentials below, and click **Authorize**.
Swagger will call the login endpoint automatically and attach the token to every request.

> **Test credentials:**
> - Username (email): `reviewer@nextrade.com`
> - Password: `password123`

**2. Call the API** — you're authenticated. Use the `/me` endpoints to interact as the logged-in user:

| # | Action | Endpoint |
|---|--------|----------|
| 1 | Register a new user | `POST /api/v1/users` |
| 2 | View your profile | `GET /api/v1/users/me` |
| 3 | Check your balances | `GET /api/v1/users/me/balances` |
| 4 | View deposit history | `GET /api/v1/users/me/deposits` |
| 5 | Request a payout | `POST /api/v1/payouts` |
| 6 | View payout history | `GET /api/v1/users/me/payouts` |
| 7 | Trigger a processing cycle | `POST /api/v1/admin/sweeps/trigger` |
| 8 | Check system status | `GET /api/v1/system/status` |
""",
    version="1.0.0",
    lifespan=lifespan
)

# Register routes
app.include_router(router)

@app.get("/")
def read_root():
    return {
        "service": "Nextrade Backend MVP API",
        "version": "1.0.0",
        "documentation": "/docs"
    }
