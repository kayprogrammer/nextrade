from eth_account import Account
from app.config import settings

# Enable HD wallet features in eth_account (required since it is marked as unaudited in python)
Account.enable_unaudited_hdwallet_features()

class HDWalletManager:
    def __init__(self, mnemonic: str = settings.MASTER_MNEMONIC):
        self.mnemonic = mnemonic

    def get_account_from_index(self, index: int) -> Account:
        """
        Derives an Ethereum Account at path m/44'/60'/0'/0/{index}.
        Index mappings:
        - 0: Treasury Wallet (Hot Wallet)
        - 1: Gas Funding Wallet
        - 10+: User Deposit Addresses
        """
        path = f"m/44'/60'/0'/0/{index}"
        return Account.from_mnemonic(self.mnemonic, account_path=path)

    def derive_address(self, index: int) -> str:
        """
        Derives only the public address for a given index.
        """
        return self.get_account_from_index(index).address

    def derive_private_key(self, index: int) -> str:
        """
        Derives the private key for a given index.
        """
        return self.get_account_from_index(index).key.hex()

    def get_treasury_address(self) -> str:
        return self.derive_address(0)

    def get_treasury_private_key(self) -> str:
        return self.derive_private_key(0)

    def get_gas_funding_address(self) -> str:
        return self.derive_address(1)

    def get_gas_funding_private_key(self) -> str:
        return self.derive_private_key(1)

# Singleton wallet manager instance
wallet_manager = HDWalletManager()
