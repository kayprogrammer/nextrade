# Nextrade Backend Engineer Assessment — Money Movement Infrastructure MVP

A functional, production-ready MVP of the core backend infrastructure for a crypto-to-fiat platform, built with FastAPI, SQLAlchemy (async), and Web3.py on a single EVM chain.

---

## 🏗️ Architecture Overview

```
                      ┌─────────────────────────────┐
                      │     FastAPI HTTP Router      │
                      │   JWT Bearer Auth (OAuth2)   │
                      └──────────────┬──────────────┘
                                     │
              ┌──────────────────────┼──────────────────────┐
              ▼                      ▼                       ▼
  ┌─────────────────┐   ┌───────────────────────┐   ┌──────────────────┐
  │  Block Scanner  │   │   Ledger Engine        │   │  Sweep Manager   │
  │  (Background    │   │   (Double-Entry        │   │  (Gas Refueling  │
  │   Daemon)       │   │    Bookkeeping)        │   │   + Token Sweep) │
  └────────┬────────┘   └───────────┬───────────┘   └────────┬─────────┘
           │                        │                         │
           └────────────────────────┼─────────────────────────┘
                                    ▼
                     ┌──────────────────────────┐
                     │   Payout Service         │
                     │   (Background Daemon)    │
                     └──────────────┬───────────┘
                                    ▼
                     ┌──────────────────────────┐
                     │   Blockchain Client      │
                     │   Web3.py + EthTester    │
                     │   (Mock or JSON-RPC)     │
                     └──────────────────────────┘
```

---

## 🔑 Key Design Decisions & Trade-offs

### 1. HD Wallet Key Management (`app/crypto.py`)
All addresses and private keys are derived deterministically from a single **BIP39 master mnemonic** using **BIP44** derivation paths — no keys are ever stored in the database:

| Derivation Path | Purpose |
|---|---|
| `m/44'/60'/0'/0/0` | System Treasury Wallet — collects swept funds, executes payouts |
| `m/44'/60'/0'/0/1` | Gas Funding Wallet — refuels user deposit addresses for USDC sweeps |
| `m/44'/60'/0'/0/{n≥10}` | User Deposit Wallets — unique address per user, never reused |

**Trade-off:** Mnemonic management is a critical single point of failure. In production this would be stored in a KMS (AWS KMS, HashiCorp Vault). For this MVP the mnemonic is in `.env` which is gitignored and never committed.

**Private key safety:** Keys are derived in memory only at transaction signing time, then immediately garbage-collected. No key ever touches the database.

### 2. Double-Entry Bookkeeping Ledger (`app/services/ledger.py`)
Every monetary movement is recorded as a balanced pair of entries (`Credits = Debits`). Balances are computed on-the-fly from ledger history — no mutable balance field exists on any model:

| Operation | Debit | Credit |
|---|---|---|
| User deposit detected | `system:external` | `user:{id}` |
| ETH/USDC sweep to treasury | `system:custody` | `system:treasury` |
| Gas refueling sent | `system:gas_funding` | `system:custody` |
| Payout requested | `user:{id}` | `system:custody` |
| Payout settled on-chain | `system:treasury` + `system:custody` (fee) | `system:external` + `system:revenue` (fee) |

**Trade-off:** `get_balance()` requires two aggregate SQL queries per call. For high-volume production use, a materialized balance cache with event sourcing would be added on top. For this MVP the pattern ensures perfect auditability and prevents balance manipulation.

### 3. Database-Backed Nonce Locking (`app/blockchain.py`)
Under concurrent sweep/payout execution, `eth_getTransactionCount` races cause nonce collisions. The solution: a `NonceLock` table row with `SELECT FOR UPDATE` — only one coroutine can increment the nonce and broadcast at a time.

**Trade-off:** This serializes outbound transactions per wallet, sacrificing throughput for correctness. In production, separate hot wallets with independent nonce sequences would allow horizontal scaling.

### 4. Async Architecture Throughout
The entire stack uses `async/await` — `AsyncSession` (aiosqlite), `asyncio` background tasks, and async FastAPI endpoints. No thread blocking anywhere.

**Trade-off:** Python 3.9 `asyncio` on SQLite is suitable for MVP scale. Production would migrate to PostgreSQL with `asyncpg`.

### 5. Deposit Flow — No API Endpoint by Design
Deposits are **not initiated via an API call**. This is intentional and reflects how real crypto payment infrastructure works:
1. User calls `GET /api/v1/users/me` to retrieve their unique deposit address
2. User sends crypto from any external wallet to that address
3. The `BlockScanner` daemon detects it, waits for confirmations, credits the user's ledger, and enqueues a sweep

There is no "deposit endpoint" because the blockchain is the source of truth — a simulated deposit via API would bypass all the on-chain verification logic.

### 6. Failure Handling
- **Scanner failure:** Stateless block-by-block polling. On restart, resumes from the last processed block.
- **Sweep failure:** Status machine (`PENDING → REFUELED → SWEPT`). Daemon retries any sweep not in a terminal state on every tick.
- **Payout failure:** On-chain failure triggers a full ledger refund to the user. `InsufficientFundsError` is raised atomically before any DB write if the balance is too low.
- **DB write failure:** All operations use `db.flush()` + `db.commit()` with explicit `db.rollback()` on exception.

---

## 🔄 Money Movement Lifecycles

### Deposit (ETH & USDC)
```
User sends ETH/USDC to their deposit address (externally)
  → BlockScanner polls new blocks every few seconds
  → Deposit indexed as PENDING
  → After N confirmations: status → CONFIRMED, user ledger credited
  → Sweep record created and queued
```

### Sweep & Gas Refueling
```
SweepManager picks up PENDING sweep
  ├── ETH: calculate gas, sweep remainder to Treasury
  └── USDC:
        → Check deposit address ETH balance
        → If < gas limit: send refueling ETH from Gas Funding wallet → REFUELED
        → Once refueling confirmed: broadcast ERC20 transfer → SWEPT
```

### Payout
```
User calls POST /api/v1/payouts
  → Ledger balance check (including 1 USDC fee)
  → Atomic debit from user account
  → Payout record created as PENDING
  → PayoutService daemon broadcasts on-chain transaction
  → On confirmation: final ledger settlement (treasury → external)
  → On failure: automatic ledger refund to user
```

---

## 🚀 Getting Started

### Prerequisites
- Python 3.9+

### 1. Setup
```bash
# Create and activate virtual environment
python3 -m venv env
source env/bin/activate  # macOS/Linux

# Install dependencies
pip install -r requirements.txt
```

### 2. Configuration
```bash
# Copy environment template
cp .env.example .env
# Edit .env if needed — defaults work out-of-the-box for local mock mode
```

### 3. Run Database Migrations
```bash
make db-upgrade
# Applies Alembic schema migrations and sets correct file permissions
```

### 4. Start the Server
```bash
make run
# Starts uvicorn with hot-reload on http://127.0.0.1:8000
```

On startup the server automatically:
- Creates all schema tables
- Seeds the test reviewer account (`reviewer@nextrade.com` / `password123`) with **1,000 USDC + 0.5 ETH** test balance
- Deploys the Mock USDC ERC20 contract on the in-memory EVM chain
- Seeds the treasury with 50,000 USDC liquidity
- Launches scanner, sweep, and payout background daemons

### 5. Test the API in Swagger
Open **http://127.0.0.1:8000/docs**

1. Click 🔒 **Authorize** — enter `reviewer@nextrade.com` / `password123` and click Authorize
2. Swagger automatically calls `POST /api/v1/auth/login`, obtains a JWT Bearer token, and attaches it to all requests
3. Use `GET /api/v1/users/me/balances` to verify the pre-seeded balance
4. Use `POST /api/v1/payouts` to test a withdrawal

---

## 🧪 Testing

### Unit & Integration Tests
```bash
make test
# Runs 11 tests covering: wallet derivation, nonce locking,
# ledger atomicity, block scanner, sweep flow, and full money movement cycle
```

### End-to-End Walkthrough Demo
```bash
make demo
# Runs a full scripted lifecycle: deposit → sweep → payout → ledger audit
# Validates Credits - Debits = 0 across all ETH and USDC ledger entries
```

---

## 📁 Project Structure

```
app/
├── main.py           # FastAPI app, lifespan (startup/shutdown)
├── config.py         # Pydantic BaseSettings (reads from .env)
├── database.py       # Async SQLAlchemy engine + session factory
├── models.py         # ORM models: User, Deposit, Sweep, Payout, LedgerEntry, NonceLock
├── schemas.py        # Pydantic request/response schemas with realistic examples
├── routers.py        # All HTTP endpoints
├── security.py       # JWT auth: hash_password, create_access_token, get_current_user
├── blockchain.py     # Web3.py wrapper (mock EVM + JSON-RPC mode), NonceTracker
├── crypto.py         # BIP44 HD wallet derivation
├── seeding.py        # Startup data seeding (test user, system balances, mock USDC)
└── services/
    ├── ledger.py     # Double-entry LedgerEngine (transfer, record_entry, get_balance)
    ├── scanner.py    # BlockScanner daemon — detects on-chain deposits
    ├── sweep.py      # SweepManager daemon — ETH/USDC sweep + gas refueling
    └── payout.py     # PayoutService daemon — broadcasts and settles payouts

migrations/           # Alembic async migration scripts
tests/                # pytest test suite
demo.py               # End-to-end walkthrough script
```

---

## 🔧 Available Make Commands

| Command | Description |
|---|---|
| `make run` | Start uvicorn dev server with hot-reload |
| `make test` | Run full pytest suite |
| `make demo` | Run end-to-end walkthrough demo |
| `make db-upgrade` | Apply Alembic migrations + fix SQLite permissions |
| `make db-downgrade` | Roll back last migration |
| `make db-revision msg="..."` | Generate a new migration revision |

---

## ⚠️ Known Limitations (MVP Scope)

- **SQLite only** — production would use PostgreSQL with asyncpg for true concurrent writes
- **Single-process** — background daemons run as asyncio tasks in-process; production would use Celery or dedicated workers
- **No token refresh** — JWT tokens expire after 60 minutes; production would add refresh token rotation
- **Payout fee is hardcoded** — 1 USDC flat fee; production would use a configurable fee schedule
- **No KMS** — mnemonic lives in `.env`; production would use AWS KMS or HashiCorp Vault
