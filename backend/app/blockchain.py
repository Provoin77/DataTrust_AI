import json
import os
import time
from decimal import Decimal
from functools import cached_property
from pathlib import Path
from typing import Any

from eth_account import Account
from web3 import Web3
from web3.logs import DISCARD


class BlockchainUnavailable(RuntimeError):
    pass


class BlockchainService:
    def __init__(self) -> None:
        self.rpc_url = os.getenv("BLOCKCHAIN_RPC_URL", "http://localhost:8545")
        self.deployed_path = Path(os.getenv("DEPLOYED_CONTRACTS_PATH", "/shared/deployed.json"))
        self.w3 = Web3(Web3.HTTPProvider(self.rpc_url))

    def wait_until_ready(self, attempts: int = 60, delay: float = 1.0) -> None:
        for _ in range(attempts):
            try:
                if self.w3.is_connected() and self.deployed_path.exists():
                    self.config
                    return
            except Exception:
                pass
            time.sleep(delay)
        raise BlockchainUnavailable("Blockchain node or deployed.json is not ready")

    @cached_property
    def config(self) -> dict[str, Any]:
        if not self.deployed_path.exists():
            raise BlockchainUnavailable(f"Deployment file does not exist: {self.deployed_path}")
        with self.deployed_path.open("r", encoding="utf-8") as file:
            return json.load(file)

    @cached_property
    def token(self):
        token_config = self.config["contracts"]["token"]
        return self.w3.eth.contract(
            address=Web3.to_checksum_address(token_config["address"]),
            abi=token_config["abi"],
        )

    @cached_property
    def marketplace(self):
        marketplace_config = self.config["contracts"]["marketplace"]
        return self.w3.eth.contract(
            address=Web3.to_checksum_address(marketplace_config["address"]),
            abi=marketplace_config["abi"],
        )

    def get_wallet(self, role: str = "buyer"):
        wallets = self.config["demoWallets"]
        if role not in wallets:
            raise ValueError(f"Unknown wallet role '{role}'. Use one of: {', '.join(wallets.keys())}")
        return wallets[role]

    def get_wallet_by_address(self, address: str):
        address_l = address.lower()
        for role, wallet in self.config["demoWallets"].items():
            if wallet["address"].lower() == address_l:
                return wallet | {"role": role}
        raise ValueError("Only demo wallets can sign transactions in local MVP")

    def to_wei_tokens(self, amount_tokens: Decimal | float | str) -> int:
        amount = Decimal(str(amount_tokens))
        return int(amount * Decimal(10**18))

    def from_wei_tokens(self, amount_wei: int) -> float:
        return float(Decimal(amount_wei) / Decimal(10**18))

    def _send_transaction(self, private_key: str, tx: dict[str, Any]) -> dict[str, Any]:
        """Sign and send a transaction in a way that works with Web3.py 7 + Hardhat.

        Web3.py can build EIP-1559 transactions that contain `maxFeePerGas` and
        `maxPriorityFeePerGas`. If we additionally add legacy `gasPrice`,
        eth-account raises: `Unknown kwargs: ['gasPrice']`. Therefore this method
        keeps either EIP-1559 fee fields or legacy gasPrice, but never both.
        """
        account = Account.from_key(private_key)
        tx = dict(tx)
        tx.setdefault("chainId", int(self.config.get("chainId", 31337)))
        tx.setdefault("from", account.address)
        tx.setdefault("nonce", self.w3.eth.get_transaction_count(account.address))

        # Web3.py/Hardhat can put an exact estimated gas value into the
        # transaction returned by build_transaction(). In the moderation flow
        # this sometimes left registerDataset with no headroom, so the local
        # node mined a failed tx and the API returned 400. For this local MVP
        # it is safer to always add a generous buffer to the estimated gas.
        estimated_gas = int(tx.get("gas") or 0)
        tx["gas"] = min(max(estimated_gas * 2, 1_500_000), 10_000_000)

        has_eip1559_fees = "maxFeePerGas" in tx or "maxPriorityFeePerGas" in tx
        if has_eip1559_fees:
            # Dynamic-fee transaction: `gasPrice` is invalid for eth-account.
            tx.pop("gasPrice", None)
            tx.setdefault("maxPriorityFeePerGas", self.w3.to_wei(1, "gwei"))
            latest = self.w3.eth.get_block("latest")
            base_fee = int(latest.get("baseFeePerGas", self.w3.to_wei(1, "gwei")))
            tx.setdefault("maxFeePerGas", base_fee * 2 + int(tx["maxPriorityFeePerGas"]))
        else:
            # Legacy transaction fallback for chains that do not expose EIP-1559 fields.
            tx.setdefault("gasPrice", self.w3.eth.gas_price)

        signed = account.sign_transaction(tx)
        raw_tx = getattr(signed, "raw_transaction", None) or getattr(signed, "rawTransaction")
        tx_hash = self.w3.eth.send_raw_transaction(raw_tx)
        receipt = self.w3.eth.wait_for_transaction_receipt(tx_hash, timeout=120)
        if receipt.status != 1:
            raise RuntimeError(f"Transaction failed: {tx_hash.hex()}")
        return {"tx_hash": tx_hash.hex(), "receipt": receipt}

    def create_wallet(self) -> dict[str, str]:
        account = Account.create()
        return {"address": account.address, "privateKey": account.key.hex()}

    def register_dataset(self, *, seller_role: str, metadata_uri: str, file_hash: str, price_tokens: Decimal, ai_score: int) -> dict[str, Any]:
        wallet = self.get_wallet(seller_role)
        return self.register_dataset_with_wallet(
            private_key=wallet["privateKey"],
            metadata_uri=metadata_uri,
            file_hash=file_hash,
            price_tokens=price_tokens,
            ai_score=ai_score,
        )

    def register_dataset_with_wallet(self, *, private_key: str, metadata_uri: str, file_hash: str, price_tokens: Decimal, ai_score: int) -> dict[str, Any]:
        seller_account = Account.from_key(private_key)
        platform_wallet = self.get_wallet("platform")
        price_wei = self.to_wei_tokens(price_tokens)
        tx = self.marketplace.functions.registerDataset(
            seller_account.address,
            metadata_uri,
            file_hash,
            price_wei,
            int(ai_score),
        ).build_transaction({"from": platform_wallet["address"]})
        result = self._send_transaction(platform_wallet["privateKey"], tx)
        events = self.marketplace.events.DatasetRegistered().process_receipt(result["receipt"], errors=DISCARD)
        onchain_id = int(events[0]["args"]["datasetId"]) if events else None
        if onchain_id is None:
            # Fallback for rare receipt/event decoding issues. The contract increments
            # nextDatasetId immediately before emitting DatasetRegistered.
            onchain_id = int(self.marketplace.functions.nextDatasetId().call())
        return {"tx_hash": result["tx_hash"], "onchain_id": onchain_id, "seller_address": seller_account.address}

    def purchase_dataset(self, *, buyer_role: str, onchain_id: int) -> dict[str, Any]:
        wallet = self.get_wallet(buyer_role)
        return self.purchase_dataset_with_wallet(private_key=wallet["privateKey"], onchain_id=onchain_id)

    def purchase_dataset_with_wallet(self, *, private_key: str, onchain_id: int) -> dict[str, Any]:
        buyer = Account.from_key(private_key)
        ds = self.marketplace.functions.datasets(int(onchain_id)).call()
        price_wei = int(ds[4])

        approve_tx = self.token.functions.approve(
            Web3.to_checksum_address(self.config["contracts"]["marketplace"]["address"]),
            price_wei,
        ).build_transaction({"from": buyer.address})
        approve_result = self._send_transaction(private_key, approve_tx)

        purchase_tx = self.marketplace.functions.purchaseDataset(int(onchain_id)).build_transaction({"from": buyer.address})
        purchase_result = self._send_transaction(private_key, purchase_tx)

        events = self.marketplace.events.DatasetPurchased().process_receipt(purchase_result["receipt"], errors=DISCARD)
        event_args = dict(events[0]["args"]) if events else {}
        return {
            "approve_tx_hash": approve_result["tx_hash"],
            "tx_hash": purchase_result["tx_hash"],
            "buyer_address": buyer.address,
            "price_tokens": self.from_wei_tokens(price_wei),
            "event": {
                key: (value.hex() if hasattr(value, "hex") else value)
                for key, value in event_args.items()
            },
        }

    def review_dataset(self, *, role: str, onchain_id: int, rating: int) -> dict[str, Any]:
        wallet = self.get_wallet(role)
        return self.review_dataset_with_wallet(private_key=wallet["privateKey"], onchain_id=onchain_id, rating=rating)

    def review_dataset_with_wallet(self, *, private_key: str, onchain_id: int, rating: int) -> dict[str, Any]:
        reviewer = Account.from_key(private_key)
        tx = self.marketplace.functions.reviewDataset(int(onchain_id), int(rating)).build_transaction({"from": reviewer.address})
        result = self._send_transaction(private_key, tx)
        return {"tx_hash": result["tx_hash"], "reviewer_address": reviewer.address}

    def has_access(self, *, onchain_id: int, role: str | None = None, address: str | None = None) -> bool:
        if role:
            address = self.get_wallet(role)["address"]
        if not address:
            return False
        return bool(self.marketplace.functions.hasAccess(int(onchain_id), Web3.to_checksum_address(address)).call())

    def has_reviewed(self, *, onchain_id: int, role: str | None = None, address: str | None = None) -> bool:
        if role:
            address = self.get_wallet(role)["address"]
        if not address:
            return False
        return bool(self.marketplace.functions.hasReviewed(int(onchain_id), Web3.to_checksum_address(address)).call())

    def rating_summary(self, *, onchain_id: int) -> dict[str, Any]:
        count = int(self.marketplace.functions.ratingCount(int(onchain_id)).call())
        total = int(self.marketplace.functions.ratingSum(int(onchain_id)).call())
        average = round(total / count, 2) if count else 0.0
        return {"rating_count": count, "average_rating": average}

    def wallet_balance(self, address: str) -> dict[str, Any]:
        checksum = Web3.to_checksum_address(address)
        return {
            "address": address,
            "eth": float(self.w3.from_wei(self.w3.eth.get_balance(checksum), "ether")),
            "dtai": self.from_wei_tokens(self.token.functions.balanceOf(checksum).call()),
        }

    def balances(self) -> dict[str, Any]:
        data = {}
        for role, wallet in self.config["demoWallets"].items():
            data[role] = {"label": wallet["label"], **self.wallet_balance(wallet["address"])}
        data["total_supply_dtai"] = self.from_wei_tokens(self.token.functions.totalSupply().call())
        return data

    def faucet(self, *, role: str, amount: Decimal | float | str) -> dict[str, Any]:
        platform_wallet = self.get_wallet("platform")
        target_wallet = self.get_wallet(role)
        return self.transfer_dtai_from_platform(to_address=target_wallet["address"], amount=amount)

    def transfer_dtai_from_platform(self, *, to_address: str, amount: Decimal | float | str) -> dict[str, Any]:
        platform_wallet = self.get_wallet("platform")
        amount_wei = self.to_wei_tokens(amount)
        tx = self.token.functions.transfer(Web3.to_checksum_address(to_address), amount_wei).build_transaction(
            {"from": platform_wallet["address"]}
        )
        result = self._send_transaction(platform_wallet["privateKey"], tx)
        return {"tx_hash": result["tx_hash"], "to": to_address, "amount": float(amount)}

    def transfer_eth_from_platform(self, *, to_address: str, amount_eth: Decimal | float | str) -> dict[str, Any]:
        platform_wallet = self.get_wallet("platform")
        value = int(Decimal(str(amount_eth)) * Decimal(10**18))
        tx = {
            "from": platform_wallet["address"],
            "to": Web3.to_checksum_address(to_address),
            "value": int(value),
        }
        result = self._send_transaction(platform_wallet["privateKey"], tx)
        return {"tx_hash": result["tx_hash"], "to": to_address, "amount_eth": float(amount_eth)}

    def public_config(self) -> dict[str, Any]:
        cfg = self.config.copy()
        sanitized_wallets = {}
        for role, wallet in cfg["demoWallets"].items():
            sanitized_wallets[role] = {
                "label": wallet["label"],
                "address": wallet["address"],
                "privateKeyPreview": wallet["privateKey"][:10] + "...local-demo"
            }
        cfg["demoWallets"] = sanitized_wallets
        return cfg


blockchain_service = BlockchainService()
