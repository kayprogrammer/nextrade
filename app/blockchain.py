import json
from web3 import Web3
from web3.providers.eth_tester import EthereumTesterProvider
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from app.config import settings
from app.models import NonceLock
from app.crypto import wallet_manager

# Static compilation output of MockUSDC contract (Solidity 0.8.19 compiled with Paris target)
MOCK_USDC_ABI = json.loads('[{"inputs": [], "stateMutability": "nonpayable", "type": "constructor"}, {"anonymous": false, "inputs": [{"indexed": true, "internalType": "address", "name": "owner", "type": "address"}, {"indexed": true, "internalType": "address", "name": "spender", "type": "address"}, {"indexed": false, "internalType": "uint256", "name": "value", "type": "uint256"}], "name": "Approval", "type": "event"}, {"anonymous": false, "inputs": [{"indexed": true, "internalType": "address", "name": "from", "type": "address"}, {"indexed": true, "internalType": "address", "name": "to", "type": "address"}, {"indexed": false, "internalType": "uint256", "name": "value", "type": "uint256"}], "name": "Transfer", "type": "event"}, {"inputs": [{"internalType": "address", "name": "", "type": "address"}, {"internalType": "address", "name": "", "type": "address"}], "name": "allowance", "outputs": [{"internalType": "uint256", "name": "", "type": "uint256"}], "stateMutability": "view", "type": "function"}, {"inputs": [{"internalType": "address", "name": "spender", "type": "address"}, {"internalType": "uint256", "name": "amount", "type": "uint256"}], "name": "approve", "outputs": [{"internalType": "bool", "name": "", "type": "bool"}], "stateMutability": "nonpayable", "type": "function"}, {"inputs": [{"internalType": "address", "name": "", "type": "address"}], "name": "balanceOf", "outputs": [{"internalType": "uint256", "name": "", "type": "uint256"}], "stateMutability": "view", "type": "function"}, {"inputs": [], "name": "decimals", "outputs": [{"internalType": "uint8", "name": "", "type": "uint8"}], "stateMutability": "view", "type": "function"}, {"inputs": [{"internalType": "address", "name": "to", "type": "address"}, {"internalType": "uint256", "name": "amount", "type": "uint256"}], "name": "mint", "outputs": [], "stateMutability": "nonpayable", "type": "function"}, {"inputs": [], "name": "name", "outputs": [{"internalType": "string", "name": "", "type": "string"}], "stateMutability": "view", "type": "function"}, {"inputs": [], "name": "symbol", "outputs": [{"internalType": "string", "name": "", "type": "string"}], "stateMutability": "view", "type": "function"}, {"inputs": [], "name": "totalSupply", "outputs": [{"internalType": "uint256", "name": "", "type": "uint256"}], "stateMutability": "view", "type": "function"}, {"inputs": [{"internalType": "address", "name": "to", "type": "address"}, {"internalType": "uint256", "name": "amount", "type": "uint256"}], "name": "transfer", "outputs": [{"internalType": "bool", "name": "", "type": "bool"}], "stateMutability": "nonpayable", "type": "function"}, {"inputs": [{"internalType": "address", "name": "from", "type": "address"}, {"internalType": "address", "name": "to", "type": "address"}, {"internalType": "uint256", "name": "amount", "type": "uint256"}], "name": "transferFrom", "outputs": [{"internalType": "bool", "name": "", "type": "bool"}], "stateMutability": "nonpayable", "type": "function"}]')

MOCK_USDC_BYTECODE = '60806040526040518060400160405280600981526020017f4d6f636b20555344430000000000000000000000000000000000000000000000815250600090816200004a919062000432565b506040518060400160405280600481526020017f55534443000000000000000000000000000000000000000000000000000000008152506001908162000091919062000432565b506006600260006101000a81548160ff021916908360ff160217905550348015620000bb57600080fd5b50620000d33364e8d4a51000620000d960201b60201c565b620005b1565b8060036000828254620000ed919062000548565b9250508190555080600460008473ffffffffffffffffffffffffffffffffffffffff1673ffffffffffffffffffffffffffffffffffffffff168152602001908152602001600020600082825462000145919062000548565b925050819055508173ffffffffffffffffffffffffffffffffffffffff16600073ffffffffffffffffffffffffffffffffffffffff167fddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef83604051620001ac919062000594565b60405180910390a35050565b600081519050919050565b7f4e487b7100000000000000000000000000000000000000000000000000000000600052604160045260246000fd5b7f4e487b7100000000000000000000000000000000000000000000000000000000600052602260045260246000fd5b600060028204905060018216806200023a57607f821691505b60208210810362000250576200024f620001f2565b5b50919050565b60008190508160005260206000209050919050565b60006020601f8301049050919050565b600082821b905092915050565b600060088302620002ba7fffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff826200027b565b620002c686836200027b565b95508019841693508086168417925050509392505050565b6000819050919050565b6000819050919050565b6000620003136200030d6200030784620002de565b620002e8565b620002de565b9050919050565b6000819050919050565b6200032f83620002f2565b620003476200033e826200031a565b84845462000288565b825550505050565b600090565b6200035e6200034f565b6200036b81848462000324565b505050565b5b8181101562000393576200038760008262000354565b60018101905062000371565b5050565b601f821115620003e257620003ac8162000256565b620003b7846200026b565b81016020851015620003c7578190505b620003df620003d6856200026b565b83018262000370565b50505b505050565b600082821c905092915050565b60006200040760001984600802620003e7565b1980831691505092915050565b6000620004228383620003f4565b9150826002028217905092915050565b6200043d82620001b8565b67ffffffffffffffff811115620004595762000458620001c3565b5b62000465825462000221565b6200047282828562000397565b600060209050601f831160018114620004aa576000841562000495578287015190505b620004a1858262000414565b86555062000511565b601f198416620004ba8662000256565b60005b82811015620004e457848901518255600182019150602085019450602081019050620004bd565b8683101562000504578489015162000500601f891682620003f4565b8355505b6001600288020188555050505b505050505050565b7f4e487b7100000000000000000000000000000000000000000000000000000000600052601160045260246000fd5b60006200055582620002de565b91506200056283620002de565b92508282019050808211156200057d576200057c62000519565b5b92915050565b6200058e81620002de565b82525050565b6000602082019050620005ab600083018462000583565b92915050565b610f3680620005c16000396000f3fe608060405234801561001057600080fd5b506004361061009e5760003560e01c806340c10f191161006657806340c10f191461015d57806370a082311461017957806395d89b41146101a9578063a9059cbb146101c7578063dd62ed3e146101f75761009e565b806306fdde03146100a3578063095ea7b3146100c157806318160ddd146100f157806323b872dd1461010f578063313ce5671461013f575b600080fd5b6100ab610227565b6040516100b89190610a93565b60405180910390f35b6100db60048036038101906100d69190610b4e565b6102b5565b6040516100e89190610ba9565b60405180910390f35b6100f96103a7565b6040516101069190610bd3565b60405180910390f35b61012960048036038101906101249190610bee565b6103ad565b6040516101369190610ba9565b60405180910390f35b61014761069f565b6040516101549190610c5d565b60405180910390f35b61017760048036038101906101729190610b4e565b6106b2565b005b610193600480360381019061018e9190610c78565b6106c0565b6040516101a09190610bd3565b60405180910390f35b6101b16106d8565b6040516101be9190610a93565b60405180910390f35b6101e160048036038101906101dc9190610b4e565b610766565b6040516101ee9190610ba9565b60405180910390f35b610211600480360381019061020c9190610ca5565b610905565b60405161021e9190610bd3565b60405180910390f35b6000805461023490610d14565b80601f016020809104026020016040519081016040528092919081815260200182805461026090610d14565b80156102ad5780601f10610282576101008083540402835291602001916102ad565b820191906000526020600020905b81548152906001019060200180831161029057829003601f168201915b505050505081565b600081600560003373ffffffffffffffffffffffffffffffffffffffff1673ffffffffffffffffffffffffffffffffffffffff16815260200190815260200160002060008573ffffffffffffffffffffffffffffffffffffffff1673ffffffffffffffffffffffffffffffffffffffff168152602001908152602001600020819055508273ffffffffffffffffffffffffffffffffffffffff163373ffffffffffffffffffffffffffffffffffffffff167f8c5be1e5ebec7d5bd14f71427d1e84f3dd0314c0f7b2291e5b200ac8c7c3b925846040516103959190610bd3565b60405180910390a36001905092915050565b60035481565b600081600460008673ffffffffffffffffffffffffffffffffffffffff1673ffffffffffffffffffffffffffffffffffffffff168152602001908152602001600020541015610431576040517f08c379a000000000000000000000000000000000000000000000000000000000815260040161042890610db7565b60405180910390fd5b81600560008673ffffffffffffffffffffffffffffffffffffffff1673ffffffffffffffffffffffffffffffffffffffff16815260200190815260200160002060003373ffffffffffffffffffffffffffffffffffffffff1673ffffffffffffffffffffffffffffffffffffffff1681526020019081526020016000205410156104f0576040517f08c379a00000000000000000000000000000000000000000000000000000000081526004016104e790610e49565b60405180910390fd5b81600560008673ffffffffffffffffffffffffffffffffffffffff1673ffffffffffffffffffffffffffffffffffffffff16815260200190815260200160002060003373ffffffffffffffffffffffffffffffffffffffff1673ffffffffffffffffffffffffffffffffffffffff168152602001908152602001600020600082825461057c9190610e98565b9250508190555081600460008673ffffffffffffffffffffffffffffffffffffffff1673ffffffffffffffffffffffffffffffffffffffff16815260200190815260200160002060008282546105d29190610e98565b9250508190555081600460008573ffffffffffffffffffffffffffffffffffffffff1673ffffffffffffffffffffffffffffffffffffffff16815260200190815260200160002060008282546106289190610ecc565b925050819055508273ffffffffffffffffffffffffffffffffffffffff168473ffffffffffffffffffffffffffffffffffffffff167fddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef8460405161068c9190610bd3565b60405180910390a3600190509392505050565b600260009054906101000a900460ff1681565b6106bc828261092a565b5050565b60046020528060005260406000206000915090505481565b600180546106e590610d14565b80601f016020809104026020016040519081016040528092919081815260200182805461071190610d14565b801561075e5780601f106107335761010080835404028352916020019161075e565b820191906000526020600020905b81548152906001019060200180831161074157829003601f168201915b505050505081565b600081600460003373ffffffffffffffffffffffffffffffffffffffff1673ffffffffffffffffffffffffffffffffffffffff1681526020019081526020016000205410156107ea576040517f08c379a00000000000000000000000000000000000000000000000000000000081526004016107e190610db7565b60405180910390fd5b81600460003373ffffffffffffffffffffffffffffffffffffffff1673ffffffffffffffffffffffffffffffffffffffff16815260200190815260200160002060008282546108399190610e98565b9250508190555081600460008573ffffffffffffffffffffffffffffffffffffffff1673ffffffffffffffffffffffffffffffffffffffff168152602001908152602001600020600082825461088f9190610ecc565b925050819055508273ffffffffffffffffffffffffffffffffffffffff163373ffffffffffffffffffffffffffffffffffffffff167fddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef846040516108f39190610bd3565b60405180910390a36001905092915050565b6005602052816000526040600020602052806000526040600020600091509150505481565b806003600082825461093c9190610ecc565b9250508190555080600460008473ffffffffffffffffffffffffffffffffffffffff1673ffffffffffffffffffffffffffffffffffffffff16815260200190815260200160002060008282546109929190610ecc565b925050819055508173ffffffffffffffffffffffffffffffffffffffff16600073ffffffffffffffffffffffffffffffffffffffff167fddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef836040516109f79190610bd3565b60405180910390a35050565b600081519050919050565b600082825260208201905092915050565b60005b83811015610a3d578082015181840152602081019050610a22565b60008484015250505050565b6000601f19601f8301169050919050565b6000610a6582610a03565b610a6f8185610a0e565b9350610a7f818560208601610a1f565b610a8881610a49565b840191505092915050565b60006020820190508181036000830152610aad8184610a5a565b905092915050565b600080fd5b600073ffffffffffffffffffffffffffffffffffffffff82169050919050565b6000610ae582610aba565b9050919050565b610af581610ada565b8114610b0057600080fd5b50565b600081359050610b1281610aec565b92915050565b6000819050919050565b610b2b81610b18565b8114610b3657600080fd5b50565b600081359050610b4881610b22565b92915050565b60008060408385031215610b6557610b64610ab5565b5b6000610b7385828601610b03565b9250506020610b8485828601610b39565b9150509250929050565b60008115159050919050565b610ba381610b8e565b82525050565b6000602082019050610bbe6000830184610b9a565b92915050565b610bcd81610b18565b82525050565b6000602082019050610be86000830184610bc4565b92915050565b600080600060608486031215610c0757610c06610ab5565b5b6000610c1586828701610b03565b9350506020610c2686828701610b03565b9250506040610c3786828701610b39565b9150509250925092565b600060ff82169050919050565b610c5781610c41565b82525050565b6000602082019050610c726000830184610c4e565b92915050565b600060208284031215610c8e57610c8d610ab5565b5b6000610c9c84828501610b03565b91505092915050565b60008060408385031215610cbc57610cbb610ab5565b5b6000610cca85828601610b03565b9250506020610cdb85828601610b03565b9150509250929050565b7f4e487b7100000000000000000000000000000000000000000000000000000000600052602260045260246000fd5b60006002820490506001821680610d2c57607f821691505b602082108103610d3f57610d3e610ce5565b5b50919050565b7f45524332303a207472616e7366657220616d6f756e742065786365656473206260008201527f616c616e63650000000000000000000000000000000000000000000000000000602082015250565b6000610da1602683610a0e565b9150610dac82610d45565b604082019050919050565b60006020820190508181036000830152610dd081610d94565b9050919050565b7f45524332303a207472616e7366657220616d6f756e742065786365656473206160008201527f6c6c6f77616e6365000000000000000000000000000000000000000000000000602082015250565b6000610e33602883610a0e565b9150610e3e82610dd7565b604082019050919050565b60006020820190508181036000830152610e6281610e26565b9050919050565b7f4e487b7100000000000000000000000000000000000000000000000000000000600052601160045260246000fd5b6000610ea382610b18565b9150610eae83610b18565b9250828203905081811115610ec657610ec5610e69565b5b92915050565b6000610ed782610b18565b9150610ee283610b18565b9250828201905080821115610efa57610ef9610e69565b5b9291505056fea264697066735822122089898e5ed48771ff77a632e755fa187221141fbd690ffee9f31fa0367ccc153164736f6c63430008130033'

class BlockchainClient:
    def __init__(self, provider_url: str = settings.BLOCKCHAIN_PROVIDER_URL):
        self.provider_url = provider_url
        if provider_url == "mock":
            # Initialize Web3 with the in-memory test provider
            self.w3 = Web3(EthereumTesterProvider())
            # Fund Treasury and Gas Funding addresses with test ETH in mock mode
            self._fund_system_accounts_in_mock()
        else:
            self.w3 = Web3(Web3.HTTPProvider(provider_url))

    def _fund_system_accounts_in_mock(self):
        """
        Seeds Treasury and Gas Funding wallets with 5 ETH each from eth-tester's pre-funded accounts.
        """
        treasury_addr = wallet_manager.get_treasury_address()
        gas_funding_addr = wallet_manager.get_gas_funding_address()
        
        # eth-tester pre-funded accounts are accessible at w3.eth.accounts
        funder = self.w3.eth.accounts[0]
        
        # Send 5 ETH to treasury
        tx_1 = {
            "from": funder,
            "to": treasury_addr,
            "value": self.w3.to_wei(5, "ether"),
            "gas": 21000,
            "gasPrice": self.w3.eth.gas_price
        }
        self.w3.eth.send_transaction(tx_1)

        # Send 5 ETH to gas funding wallet
        tx_2 = {
            "from": funder,
            "to": gas_funding_addr,
            "value": self.w3.to_wei(5, "ether"),
            "gas": 21000,
            "gasPrice": self.w3.eth.gas_price
        }
        self.w3.eth.send_transaction(tx_2)

    def is_connected(self) -> bool:
        return self.w3.is_connected()

    def get_eth_balance(self, address: str) -> int:
        """
        Returns the native ETH balance in Wei.
        """
        return self.w3.eth.get_balance(self.w3.to_checksum_address(address))

    def deploy_mock_usdc(self, deployer_private_key: str) -> str:
        """
        Deploys the Mock USDC ERC20 contract and returns its contract address.
        """
        deployer_account = self.w3.eth.account.from_key(deployer_private_key)
        contract = self.w3.eth.contract(abi=MOCK_USDC_ABI, bytecode=MOCK_USDC_BYTECODE)
        
        # Build deploy transaction
        nonce = self.w3.eth.get_transaction_count(deployer_account.address)
        tx = contract.constructor().build_transaction({
            "from": deployer_account.address,
            "nonce": nonce,
            "gas": 3000000,
            "gasPrice": self.w3.eth.gas_price
        })
        
        # Sign and send
        signed_tx = self.w3.eth.account.sign_transaction(tx, deployer_private_key)
        tx_hash = self.w3.eth.send_raw_transaction(signed_tx.raw_transaction)
        
        # Wait for receipt
        receipt = self.w3.eth.wait_for_transaction_receipt(tx_hash)
        return receipt.contractAddress

    def get_usdc_balance(self, token_address: str, user_address: str) -> int:
        """
        Returns USDC balance in minor units (micro-USDC, 6 decimals).
        """
        contract = self.w3.eth.contract(
            address=self.w3.to_checksum_address(token_address), 
            abi=MOCK_USDC_ABI
        )
        return contract.functions.balanceOf(self.w3.to_checksum_address(user_address)).call()

    def send_eth(self, from_private_key: str, to_address: str, amount_wei: int, nonce: int = None) -> str:
        """
        Sends native ETH from one account to another.
        """
        account = self.w3.eth.account.from_key(from_private_key)
        if nonce is None:
            nonce = self.w3.eth.get_transaction_count(account.address, "pending")
        
        gas_price = self.w3.eth.gas_price
        tx = {
            "from": account.address,
            "to": self.w3.to_checksum_address(to_address),
            "value": amount_wei,
            "gas": 21000,
            "gasPrice": gas_price,
            "nonce": nonce,
            "chainId": self.w3.eth.chain_id if not isinstance(self.w3.provider, EthereumTesterProvider) else None
        }
        
        # In testing provider, sometimes chainId should not be set or set to custom
        if isinstance(self.w3.provider, EthereumTesterProvider):
            tx.pop("chainId", None)
            
        signed_tx = self.w3.eth.account.sign_transaction(tx, from_private_key)
        tx_hash = self.w3.eth.send_raw_transaction(signed_tx.raw_transaction)
        return tx_hash.hex()

    def send_usdc(self, token_address: str, from_private_key: str, to_address: str, amount_usdc_minor: int, nonce: int = None) -> str:
        """
        Sends USDC from one account to another.
        """
        account = self.w3.eth.account.from_key(from_private_key)
        contract = self.w3.eth.contract(
            address=self.w3.to_checksum_address(token_address), 
            abi=MOCK_USDC_ABI
        )
        if nonce is None:
            nonce = self.w3.eth.get_transaction_count(account.address, "pending")

        tx = contract.functions.transfer(
            self.w3.to_checksum_address(to_address), 
            amount_usdc_minor
        ).build_transaction({
            "from": account.address,
            "nonce": nonce,
            "gas": 80000,
            "gasPrice": self.w3.eth.gas_price,
        })
        
        if isinstance(self.w3.provider, EthereumTesterProvider):
            tx.pop("chainId", None)

        signed_tx = self.w3.eth.account.sign_transaction(tx, from_private_key)
        tx_hash = self.w3.eth.send_raw_transaction(signed_tx.raw_transaction)
        return tx_hash.hex()

    def mint_usdc(self, token_address: str, minter_private_key: str, to_address: str, amount_usdc_minor: int, nonce: int = None) -> str:
        """
        Mints USDC directly to a user's address to simulate a deposit.
        """
        account = self.w3.eth.account.from_key(minter_private_key)
        contract = self.w3.eth.contract(
            address=self.w3.to_checksum_address(token_address), 
            abi=MOCK_USDC_ABI
        )
        if nonce is None:
            nonce = self.w3.eth.get_transaction_count(account.address, "pending")

        tx = contract.functions.mint(
            self.w3.to_checksum_address(to_address), 
            amount_usdc_minor
        ).build_transaction({
            "from": account.address,
            "nonce": nonce,
            "gas": 80000,
            "gasPrice": self.w3.eth.gas_price,
        })

        if isinstance(self.w3.provider, EthereumTesterProvider):
            tx.pop("chainId", None)

        signed_tx = self.w3.eth.account.sign_transaction(tx, minter_private_key)
        tx_hash = self.w3.eth.send_raw_transaction(signed_tx.raw_transaction)
        return tx_hash.hex()

    def get_transaction_receipt(self, tx_hash: str):
        try:
            return self.w3.eth.get_transaction_receipt(tx_hash)
        except Exception:
            return None

    def get_block(self, block_number):
        try:
            return self.w3.eth.get_block(block_number, full_transactions=True)
        except Exception:
            return None

    def get_latest_block_number(self) -> int:
        return self.w3.eth.block_number


class NonceTracker:
    @staticmethod
    async def get_and_increment_nonce(db: AsyncSession, address: str, w3: Web3) -> int:
        """
        Thread-safe, database-backed nonce allocation.
        Enforces transaction ordering and prevents collisions.
        """
        address = address.lower()
        
        # Row lock (SELECT FOR UPDATE) on the address nonce record
        stmt = select(NonceLock).where(NonceLock.address == address).with_for_update()
        res = await db.execute(stmt)
        nonce_record = res.scalar_one_or_none()
        
        # Retrieve the current count of pending transactions on chain
        on_chain_nonce = w3.eth.get_transaction_count(w3.to_checksum_address(address), "pending")
        
        if not nonce_record:
            # First time, insert it
            nonce_record = NonceLock(address=address, current_nonce=on_chain_nonce)
            db.add(nonce_record)
            await db.flush()
        else:
            # If our internal tracker fell behind (e.g. restart), align to on-chain pending count
            if nonce_record.current_nonce < on_chain_nonce:
                nonce_record.current_nonce = on_chain_nonce
                
        allocated_nonce = nonce_record.current_nonce
        nonce_record.current_nonce += 1
        await db.flush()
        
        return allocated_nonce

# Global singleton client
blockchain_client = BlockchainClient()
