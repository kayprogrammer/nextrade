import os
import sys
import asyncio
from decimal import Decimal

# Configure demo database to ensure a clean run
os.environ["DATABASE_URL"] = "sqlite+aiosqlite:///demo.sqlite3"

# Remove any existing demo database file to ensure repeatability
if os.path.exists("demo.sqlite3"):
    try:
        os.remove("demo.sqlite3")
    except Exception:
        pass

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession
from app.main import app
from app.blockchain import blockchain_client
from app.crypto import wallet_manager
from app.database import Base
from app.models import LedgerEntry, User, Deposit, Sweep, Payout

def print_header(title: str):
    print("\n" + "=" * 80)
    print(f" {title.upper()} ".center(80, "="))
    print("=" * 80)

def print_step(step: str):
    print(f"\n👉 [STEP] {step}")

def print_success(msg: str):
    print(f"   ✅ {msg}")

def print_info(msg: str):
    print(f"   ℹ️ {msg}")

def print_warning(msg: str):
    print(f"   ⚠️ {msg}")

def to_standard_unit(amount_minor: int, asset: str) -> Decimal:
    asset = asset.upper()
    if asset == "ETH":
        return Decimal(amount_minor) / Decimal("1000000000000000000")
    elif asset == "USDC":
        return Decimal(amount_minor) / Decimal("1000000")
    return Decimal(0)

def mine_blocks(count=2):
    """
    Simulate block mining by sending small dummy transactions on the test provider.
    """
    for _ in range(count):
        blockchain_client.send_eth(
            from_private_key=wallet_manager.get_treasury_private_key(),
            to_address=blockchain_client.w3.eth.accounts[1],
            amount_wei=100
        )

def main():
    print_header("Nextrade Money Movement Infrastructure Walkthrough")
    print_info("Starting FastAPI application and EVM test provider...")

    # Using the TestClient as a context manager initiates the FastAPI lifespan (tables, seeding, mock USDC)
    with TestClient(app) as client:
        print_success("FastAPI application and lifespans initialized successfully!")

        # -------------------------------------------------------------------------
        # 1. Fetch System Status
        # -------------------------------------------------------------------------
        print_step("Retrieving System Startup Status")
        res = client.get("/api/v1/system/status")
        assert res.status_code == 200, f"Failed to get system status: {res.text}"
        status_data = res.json()

        usdc_contract_address = status_data["usdc_contract"]
        treasury_addr = status_data["treasury_address"]
        gas_funding_addr = status_data["gas_funding_address"]

        print_info(f"Mock USDC Contract deployed at: {usdc_contract_address}")
        print_info(f"System Treasury Wallet: {treasury_addr}")
        print_info(f"System Gas Funding Wallet: {gas_funding_addr}")
        
        for bal in status_data["treasury_balances"]:
            print_info(f"Treasury Ledger Balance: {bal['formatted_balance']}")
        for bal in status_data["gas_funding_balances"]:
            print_info(f"Gas Funding Ledger Balance: {bal['formatted_balance']}")

        # -------------------------------------------------------------------------
        # 2. User Creation & Address Derivation
        # -------------------------------------------------------------------------
        print_step("Registering new user and deriving HD deposit address")
        user_email = "user@nextrade.com"
        res = client.post("/api/v1/users", json={"email": user_email, "password": "password123"})
        assert res.status_code == 201, f"Failed to create user: {res.text}"
        user_data = res.json()
        
        user_id = user_data["id"]
        user_deposit_address = user_data["deposit_address"]
        print_success(f"User created: ID={user_id}, Email={user_data['email']}")
        print_success(f"Derived Deposit Address: {user_deposit_address}")

        # Log in to obtain a JWT access token (OAuth2 password flow — form data)
        print_info("Logging in to obtain JWT Bearer token...")
        login_res = client.post(
            "/api/v1/auth/login",
            data={"username": user_email, "password": "password123"},  # form-encoded, not JSON
        )
        assert login_res.status_code == 200, f"Login failed: {login_res.text}"
        token = login_res.json()["access_token"]
        auth_headers = {"Authorization": f"Bearer {token}"}
        print_success(f"JWT token obtained (expires in {login_res.json()['expires_in']}s)")

        # Check initial balances
        res = client.get("/api/v1/users/me/balances", headers=auth_headers)
        print_info(f"Initial User balances: {[b['formatted_balance'] for b in res.json()]}")

        # -------------------------------------------------------------------------
        # 3. Native ETH Deposit Flow
        # -------------------------------------------------------------------------
        print_step("Depositing 0.1 ETH to User Deposit Address")
        
        # Send on-chain transaction
        funder = blockchain_client.w3.eth.accounts[0]
        deposit_amount_eth = blockchain_client.w3.to_wei(0.1, "ether")
        
        tx_hash_eth = blockchain_client.w3.eth.send_transaction({
            "from": funder,
            "to": blockchain_client.w3.to_checksum_address(user_deposit_address),
            "value": deposit_amount_eth,
            "gas": 21000,
            "gasPrice": blockchain_client.w3.eth.gas_price
        }).hex()
        
        print_info(f"On-chain transfer submitted. Tx Hash: {tx_hash_eth}")
        
        # 1st scanner tick (detects deposit as PENDING)
        print_info("Triggering scanner loop tick...")
        client.post("/api/v1/admin/sweeps/trigger")
        
        res = client.get("/api/v1/users/me/deposits", headers=auth_headers)
        deposits = res.json()
        assert len(deposits) > 0, "No deposits detected"
        print_info(f"Deposit detected! Status: {deposits[0]['status']}, Confirmations: {deposits[0]['confirmations']}")

        # Mine blocks to confirm the deposit
        print_info("Mining 2 blocks to meet the confirmation requirement...")
        mine_blocks(2)

        # 2nd scanner tick (marks as CONFIRMED, credits user ledger, creates sweep)
        print_info("Triggering scanner loop tick to verify confirmations...")
        client.post("/api/v1/admin/sweeps/trigger")

        res = client.get("/api/v1/users/me/deposits", headers=auth_headers)
        deposits = res.json()
        print_success(f"Deposit status updated: {deposits[0]['status']}, Confirmations: {deposits[0]['confirmations']}")
        
        res = client.get("/api/v1/users/me/balances", headers=auth_headers)
        print_success(f"User Balance after deposit: {[b['formatted_balance'] for b in res.json()]}")

        # 3rd tick (sweep execution)
        print_info("Triggering sweep execution tick...")
        client.post("/api/v1/admin/sweeps/trigger")

        res = client.get("/api/v1/admin/sweeps")
        sweeps = res.json()
        print_success(f"Sweep transaction sent! Hash: {sweeps[0]['tx_hash']}, Status: {sweeps[0]['status']}")

        # 4th tick (settle sweep status)
        mine_blocks(1)
        print_info("Finalizing sweep settlement...")
        client.post("/api/v1/admin/sweeps/trigger")
        
        res = client.get("/api/v1/admin/sweeps")
        sweeps = res.json()
        print_success(f"Sweep status resolved to: {sweeps[0]['status']}")
        
        # Verify treasury received the swept ETH (deposit minus gas fees)
        res = client.get("/api/v1/system/status")
        status_data = res.json()
        print_info(f"Treasury Balance: {status_data['treasury_balances'][0]['formatted_balance']}")

        # -------------------------------------------------------------------------
        # 4. USDC Deposit & Refueled Sweep Flow
        # -------------------------------------------------------------------------
        print_step("Depositing 100 USDC to User (Gas Refueling Sweep Flow)")
        
        # Mint USDC to user deposit address on-chain
        # At this point, the user's deposit address has 0 ETH because it was fully swept!
        deposit_amount_usdc = 100 * 10**6
        treasury_pk = wallet_manager.get_treasury_private_key()
        
        tx_hash_usdc = blockchain_client.mint_usdc(
            token_address=usdc_contract_address,
            minter_private_key=treasury_pk,
            to_address=user_deposit_address,
            amount_usdc_minor=deposit_amount_usdc
        )
        print_info(f"On-chain USDC Mint submitted. Tx Hash: {tx_hash_usdc}")
        print_info(f"User address ETH balance: {blockchain_client.get_eth_balance(user_deposit_address)} Wei")

        # Scan deposit (PENDING)
        client.post("/api/v1/admin/sweeps/trigger")
        mine_blocks(2) # Mine confirmations
        client.post("/api/v1/admin/sweeps/trigger") # CONFIRMED and credit ledger

        res = client.get("/api/v1/users/me/balances", headers=auth_headers)
        print_success(f"User Balance after USDC deposit: {[b['formatted_balance'] for b in res.json()]}")

        # Trigger Sweep Manager (Should detect insufficient gas and trigger refueling)
        print_info("Triggering sweep manager to evaluate USDC deposit...")
        client.post("/api/v1/admin/sweeps/trigger")

        res = client.get("/api/v1/admin/sweeps")
        usdc_sweep = [s for s in res.json() if s["asset"] == "USDC"][0]
        print_warning(f"Sweep status: {usdc_sweep['status']}")
        print_warning(f"Gas refueling transaction submitted: {usdc_sweep['gas_tx_hash']}")

        # Verify Gas Funding wallet ledger updated
        res = client.get("/api/v1/system/status")
        status_data = res.json()
        print_info(f"Gas Funding Wallet balance: {status_data['gas_funding_balances'][0]['formatted_balance']}")

        # Mine 1 block to confirm the gas refueling transaction on-chain
        print_info("Mining 1 block to confirm refueling transaction...")
        mine_blocks(1)

        # Trigger Sweep Manager again to detect confirmed refueling and send USDC sweep
        print_info("Triggering sweep manager to execute the USDC sweep transfer...")
        client.post("/api/v1/admin/sweeps/trigger")

        res = client.get("/api/v1/admin/sweeps")
        usdc_sweep = [s for s in res.json() if s["asset"] == "USDC"][0]
        print_success(f"Sweep transaction sent! Hash: {usdc_sweep['tx_hash']}, Status: {usdc_sweep['status']}")

        # Settle the USDC sweep
        mine_blocks(1)
        client.post("/api/v1/admin/sweeps/trigger")
        res = client.get("/api/v1/admin/sweeps")
        usdc_sweep = [s for s in res.json() if s["asset"] == "USDC"][0]
        print_success(f"USDC Sweep completed! Status: {usdc_sweep['status']}")

        # Check treasury balances
        res = client.get("/api/v1/system/status")
        status_data = res.json()
        print_info(f"Treasury USDC Balance: {status_data['treasury_balances'][1]['formatted_balance']}")

        # -------------------------------------------------------------------------
        # 5. Payout Flow
        # -------------------------------------------------------------------------
        print_step("Requesting Payout: User withdraws 40 USDC (1 USDC fee applies)")
        dest_address = "0x0000000000000000000000000000000000000d1e"
        
        payout_payload = {
            "asset": "USDC",
            "amount": 40.0,
            "destination_address": dest_address
        }
        res = client.post("/api/v1/payouts", json=payout_payload, headers=auth_headers)
        assert res.status_code == 201, f"Failed to create payout: {res.text}"
        payout_data = res.json()
        print_success(f"Payout requested: ID={payout_data['id']}, Asset={payout_data['asset']}, Status={payout_data['status']}")

        # Check user ledger balance is immediately debited
        res = client.get("/api/v1/users/me/balances", headers=auth_headers)
        print_info(f"User Balance after payout request: {[b['formatted_balance'] for b in res.json()]}")

        # Trigger payout worker tick to broadcast payout transaction
        print_info("Triggering payout execution tick...")
        client.post("/api/v1/admin/sweeps/trigger")

        # Mine block to confirm payout transaction
        print_info("Mining 1 block to settle payout...")
        mine_blocks(1)

        # Finalize payout confirmation
        client.post("/api/v1/admin/sweeps/trigger")
        
        res = client.get("/api/v1/users/me/payouts", headers=auth_headers)
        payout_info = res.json()[0]
        print_success(f"Payout settled on-chain! Status: {payout_info['status']}, Tx Hash: {payout_info['tx_hash']}")

        # Verify on-chain balance of recipient address
        rec_onchain_usdc = blockchain_client.get_usdc_balance(usdc_contract_address, dest_address)
        print_success(f"Recipient destination address on-chain USDC: {to_standard_unit(rec_onchain_usdc, 'USDC')} USDC")

        # -------------------------------------------------------------------------
        # 6. Ledger Audit & Balance Sheet
        # -------------------------------------------------------------------------
        print_header("Double-Entry Bookkeeping Ledger Audit")

        async def run_audit():
            """Read all ledger entries from the demo database asynchronously."""
            engine = create_async_engine("sqlite+aiosqlite:///demo.sqlite3")
            AuditSession = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
            async with AuditSession() as db:
                res = await db.execute(select(LedgerEntry).order_by(LedgerEntry.id))
                entries = res.scalars().all()

                # Print a neat tabular format of the double-entry entries
                row_format = "{:<5} | {:<20} | {:<5} | {:<8} | {:<20} | {:<12} | {:<12}"
                print(row_format.format("ID", "Account", "Asset", "Dir", "Amt (Minor)", "Category", "Reference ID"))
                print("-" * 92)

                total_credits = {"ETH": 0, "USDC": 0}
                total_debits = {"ETH": 0, "USDC": 0}

                for entry in entries:
                    print(row_format.format(
                        entry.id,
                        entry.account_identifier,
                        entry.asset,
                        entry.direction,
                        entry.amount_minor,
                        entry.category,
                        entry.reference_id[:10] + "..." if len(entry.reference_id) > 10 else entry.reference_id
                    ))

                    # Accumulate for audit verification
                    if entry.direction == "CREDIT":
                        total_credits[entry.asset] += entry.amount_minor
                    else:
                        total_debits[entry.asset] += entry.amount_minor

                print("-" * 92)
                print_info(f"Total Credits: ETH={total_credits['ETH']} Wei, USDC={total_credits['USDC']} micro-USDC")
                print_info(f"Total Debits:  ETH={total_debits['ETH']} Wei, USDC={total_debits['USDC']} micro-USDC")

                # Verify double entry invariant: total credits minus total debits must equal 0
                net_eth = total_credits["ETH"] - total_debits["ETH"]
                net_usdc = total_credits["USDC"] - total_debits["USDC"]

                print_success("Audit Verification Invariant (Credits - Debits = 0):")
                print_success(f"  * Net ETH balance variance: {net_eth} Wei")
                print_success(f"  * Net USDC balance variance: {net_usdc} micro-USDC")

                assert net_eth == 0, f"ETH ledger variance is non-zero: {net_eth}"
                assert net_usdc == 0, f"USDC ledger variance is non-zero: {net_usdc}"
                print_success("Ledger Audit Check PASSED! System double-entry records are perfectly balanced.")

            await engine.dispose()

        asyncio.run(run_audit())

        print_header("Walkthrough Finished Successfully")

if __name__ == "__main__":
    main()
