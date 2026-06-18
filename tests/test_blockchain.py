import pytest
from sqlalchemy.ext.asyncio import AsyncSession
from app.crypto import HDWalletManager
from app.blockchain import BlockchainClient, NonceTracker

def test_blockchain_connection(blockchain: BlockchainClient):
    assert blockchain.is_connected()
    assert blockchain.get_latest_block_number() >= 0

def test_mock_usdc_deployment(blockchain: BlockchainClient, wallet: HDWalletManager):
    treasury_pk = wallet.get_treasury_private_key()
    treasury_addr = wallet.get_treasury_address()

    # Deploy contract
    usdc_contract = blockchain.deploy_mock_usdc(treasury_pk)
    assert usdc_contract is not None
    assert usdc_contract.startswith("0x")

    # Check decimals
    decimals = blockchain.get_usdc_balance(usdc_contract, treasury_addr)
    # The deployer gets seeded with 1,000,000 USDC = 1,000,000 * 10^6 minor units
    assert decimals == 1000000 * 10**6

def test_eth_transfer(blockchain: BlockchainClient, wallet: HDWalletManager):
    funder = blockchain.w3.eth.accounts[0]
    receiver = wallet.derive_address(12)  # Index 12

    initial_bal = blockchain.get_eth_balance(receiver)
    assert initial_bal == 0

    # Send ETH
    amount = blockchain.w3.to_wei(2, "ether")
    treasury_pk = wallet.get_treasury_private_key()

    tx_hash = blockchain.send_eth(
        from_private_key=treasury_pk,
        to_address=receiver,
        amount_wei=amount
    )

    assert tx_hash is not None
    assert blockchain.get_eth_balance(receiver) == amount

@pytest.mark.asyncio
async def test_nonce_tracker(blockchain: BlockchainClient, wallet: HDWalletManager, test_db: AsyncSession):
    addr = wallet.derive_address(15)

    # First increment should retrieve on-chain nonce (0)
    nonce1 = await NonceTracker.get_and_increment_nonce(test_db, addr, blockchain.w3)
    assert nonce1 == 0

    # Second increment should return 1 (from DB)
    nonce2 = await NonceTracker.get_and_increment_nonce(test_db, addr, blockchain.w3)
    assert nonce2 == 1

    # Commit and verify persistence
    await test_db.commit()

    # Third increment from same session should return 2
    nonce3 = await NonceTracker.get_and_increment_nonce(test_db, addr, blockchain.w3)
    assert nonce3 == 2
