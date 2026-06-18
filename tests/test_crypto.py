from eth_account import Account
from app.crypto import HDWalletManager, wallet_manager
from app.config import settings

def test_hd_wallet_derivation(wallet: HDWalletManager):
    print("SETTINGS MNEMONIC:", settings.MASTER_MNEMONIC)
    print("FIXTURE MNEMONIC:", wallet.mnemonic)
    print("GLOBAL MNEMONIC:", wallet_manager.mnemonic)
    print("FIXTURE TREASURY ADDR:", wallet.get_treasury_address())
    print("GLOBAL TREASURY ADDR:", wallet_manager.get_treasury_address())
    
    treasury_addr = wallet.get_treasury_address()
    treasury_pk = wallet.get_treasury_private_key()
    
    assert treasury_addr.startswith("0x")
    assert len(treasury_addr) == 42
    
    recovered_account = Account.from_key(treasury_pk)
    assert recovered_account.address.lower() == treasury_addr.lower()

def test_distinct_addresses(wallet: HDWalletManager):
    treasury = wallet.derive_address(0)
    gas_funding = wallet.derive_address(1)
    user_1 = wallet.derive_address(10)
    user_2 = wallet.derive_address(11)
    
    assert treasury != gas_funding
    assert gas_funding != user_1
    assert user_1 != user_2
    assert wallet.derive_address(10) == user_1
