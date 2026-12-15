"""
High-level client for on-chain provenance operations.

Provides a facade over ChainProvider, ChainWallet, and DataProvenanceContract
that mirrors the gateway_client.py pattern: simple method calls that handle
gas estimation, signing, broadcasting, and receipt parsing.

Dependencies (web3, eth-account) are included in the default install.
"""

import contextlib
import functools
import logging
import re
import threading
from typing import List, Optional

from .contract import DataStatus
from ..redact import redact_urls, rpc_host
from .provider import is_transport_error
from .exceptions import (
    ChainConfigurationError,
    ChainConnectionError,
    ChainError,
    ChainSpendLimitError,
    ChainTransactionError,
    DataAlreadyRegisteredError,
    DataNotRegisteredError,
    StorageRefAlreadySetError,
    TransformationAlreadyExistsError,
)
from .models import (
    AccessResult,
    AnchorResult,
    ChainProvenanceRecord,
    ChainTransformation,
    ChainWalletInfo,
    DataStatusEnum,
    MergeTransformResult,
    ProvenanceChain,
    TransformResult,
)

logger = logging.getLogger(__name__)

# Guards the (contract, Web3) pair so it is rebuilt and assigned as one step.
# Held only briefly, unlike SWITCH_LOCK, which spans endpoint probes.
_BINDING_LOCK = threading.Lock()

# One lock per (chain id, wallet address). Held from the nonce read until
# send_raw_transaction returns, so parallel writes from one wallet (tool
# calls run in asyncio.to_thread workers) never read the same nonce. Shared
# by every ChainClient in the process that uses the wallet.
_NONCE_LOCKS: dict = {}
_NONCE_LOCKS_GUARD = threading.Lock()


def _nonce_lock(chain_id, address: str) -> threading.Lock:
    """The lock that serializes nonce, sign and send for one wallet."""
    key = (chain_id, str(address).lower())
    with _NONCE_LOCKS_GUARD:
        return _NONCE_LOCKS.setdefault(key, threading.Lock())


def _rpc_host(url: str) -> str:
    """Hostname of an RPC URL for logs: paths and queries can carry API keys."""
    return rpc_host(url, "<rpc>")


def _should_fail_over(e: Exception) -> bool:
    """Whether an error is an unavailable endpoint that another RPC may serve."""
    if isinstance(e, ChainTransactionError):
        # Once broadcast was attempted the tx may be pending — never re-run.
        return not e.broadcast and is_transport_error(e)
    if isinstance(e, ChainError):
        # Domain errors, and ChainConnectionError from a nested call that
        # already exhausted the fallbacks.
        return False
    return is_transport_error(e)


_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")

# get_provenance_chain: why the result is incomplete after the event index
# build failed. Per-node queries look back a fixed window and skip merges.
EVENT_INDEX_FALLBACK_NOTE = (
    "The event index could not be built ({cls}). Links were read with "
    "per-node event queries, which cover only the last 50,000 blocks and do "
    "not include merges, so older links and merge links can be missing."
)


def _exc_class_name(e: BaseException) -> str:
    """The exception class name if it is a plain identifier, else "Exception"."""
    name = type(e).__name__
    return name if _IDENTIFIER.fullmatch(name) else "Exception"


def _read_failure_label(label: str, e: BaseException) -> str:
    """A fixed traversal failure label plus the exception class name.

    The exception text is left out: it can carry RPC URLs or chain data.
    """
    return f"{label} ({_exc_class_name(e)})"


def _traversal_must_raise(e: BaseException) -> bool:
    """Whether a read error during get_provenance_chain must end the call
    instead of being reported as a partial result: the endpoint is
    unavailable (failover can retry), or the client is on the wrong chain."""
    return is_transport_error(e) or isinstance(
        e, (ChainConnectionError, ChainConfigurationError)
    )


def _hash_hex(value) -> str:
    """A hash from the contract as hex: bytes are hex-encoded, others str()."""
    return value.hex() if isinstance(value, bytes) else str(value)


def _rpc_failover(method):
    """
    Re-run a ChainClient operation on the next configured RPC endpoint when
    the current one is unavailable (5xx, rate-limited, timeout, -32011).

    Raises ChainConnectionError when no fallback can serve the request, so
    callers can report it as retryable.
    """

    @functools.wraps(method)
    def wrapper(self, *args, **kwargs):
        failovers = 0
        while True:
            attempt_web3 = self._sync_contract()
            attempt_url = self._provider.rpc_url  # for messages only
            try:
                # Once per endpoint: no read or write on an unchecked chain.
                self._provider.ensure_chain_id(attempt_web3)
                return method(self, *args, **kwargs)
            except Exception as e:
                if not _should_fail_over(e):
                    raise
                failed_url = attempt_url
                max_failovers = len(self._provider._rpc_urls) - 1
                if failovers < max_failovers and self._failover(attempt_web3):
                    failovers += 1
                    logger.warning(
                        "%s: RPC %s unavailable (%s), retrying on %s",
                        method.__name__,
                        _rpc_host(failed_url),
                        self._provider._redact(e),
                        _rpc_host(self._provider.rpc_url),
                    )
                    continue
                raise ChainConnectionError(
                    f"RPC endpoint unavailable and no fallback could serve the "
                    f"request: {self._provider._redact(e)}",
                    rpc_url=failed_url,
                ) from e

    return wrapper


# Node errors that mean the transaction was refused before it entered the
# mempool. Anything else ("already known", "internal error", timeouts,
# unparseable responses...) may mean it was accepted, so it keeps its slot.
_PRE_MEMPOOL_REJECTIONS = (
    "nonce too low",
    "replacement transaction underpriced",
    "insufficient funds",
    "intrinsic gas too low",
    "exceeds block gas limit",
    "invalid sender",
)


def _rejected_by_node(e: Exception) -> bool:
    """Whether send_raw_transaction failed with a definite pre-mempool
    rejection (an allowlist), so the transaction never reached the network."""
    if is_transport_error(e):
        return False
    text = str(e).lower()
    return any(reason in text for reason in _PRE_MEMPOOL_REJECTIONS)


class WalletRequiredError(ChainConfigurationError, AttributeError):
    """A write was attempted on a read-only client.

    Also an AttributeError, so ``hasattr()`` on a read-only wallet is False
    instead of raising.
    """


class _NoWallet:
    """Stands in for ChainWallet in a read-only client: any use raises."""

    def __getattr__(self, name):
        raise WalletRequiredError(
            "This operation requires a wallet. Set PROVENANCE_WALLET_KEY."
        )


class ChainClient:
    """High-level client for DataProvenance smart contract operations.

    Wraps provider, wallet, and contract into a single interface for
    anchoring data hashes on-chain, recording transformations and access,
    and querying provenance records.
    """

    _contract_web3 = None  # the Web3 instance _contract was built on
    _spend = None  # SpendGuard; built from the chain id when first needed
    _contract_verified = False  # check_deployed() passed for this address

    def __init__(
        self,
        chain: str = "base-sepolia",
        rpc_url: Optional[str] = None,
        contract_address: Optional[str] = None,
        private_key: Optional[str] = None,
        private_key_env: str = "PROVENANCE_WALLET_KEY",
        gas_limit_multiplier: float = 1.2,
        explorer_url: Optional[str] = None,
        gas_limit: Optional[int] = None,
        rpc_fallbacks: Optional[List[str]] = None,
        read_only: bool = False,
        max_fee_gwei: Optional[float] = None,
        session_budget_eth: Optional[float] = None,
        max_tx_per_session: Optional[int] = None,
        l1_fee_allowance_eth: Optional[float] = None,
    ):
        """
        Initialize the chain client.

        Args:
            chain: Chain name ('base-sepolia' or 'base').
            rpc_url: Custom RPC URL. If None, uses preset.
            contract_address: Custom contract address. If None, uses preset.
            private_key: Wallet private key. If None, reads from env var.
            private_key_env: Environment variable name for private key.
            gas_limit_multiplier: Safety multiplier for gas estimates (default 1.2).
            explorer_url: Custom block explorer URL. If None, uses preset.
            gas_limit: Explicit gas limit. If set, skips estimation and multiplier.
            rpc_fallbacks: Fallback RPC URLs tried in order on failure.
            read_only: Skip wallet loading. Read methods work as usual; write
                methods raise ChainConfigurationError.
            max_fee_gwei: Fee cap (maxFeePerGas). None uses the chain default.
            session_budget_eth: Worst-case spend allowed per session. None
                uses the chain default.
            max_tx_per_session: Transactions allowed per session. None uses
                the chain default.
            l1_fee_allowance_eth: L1 data fee reserved per transaction on
                top of L2 gas. None uses the default.

        Raises:
            ChainConfigurationError: If dependencies missing or config invalid.
        """
        from .provider import ChainProvider
        from .wallet import ChainWallet
        from .contract import DataProvenanceContract

        self._provider = ChainProvider(
            chain=chain,
            rpc_url=rpc_url,
            contract_address=contract_address,
            explorer_url=explorer_url,
            rpc_fallbacks=rpc_fallbacks,
        )
        if read_only:
            self._wallet = _NoWallet()
        else:
            self._wallet = ChainWallet(
                private_key=private_key,
                private_key_env=private_key_env,
            )
        self._contract = DataProvenanceContract(
            web3=self._provider.web3,
            contract_address=self._provider.contract_address,
        )
        self._contract_web3 = self._provider.web3
        self._gas_limit_multiplier = gas_limit_multiplier
        self._gas_limit = gas_limit
        from .spend import SpendGuard

        self._spend = SpendGuard(
            self._provider.chain_id,
            max_fee_gwei=max_fee_gwei,
            budget_eth=session_budget_eth,
            max_txs=max_tx_per_session,
            l1_fee_allowance_eth=l1_fee_allowance_eth,
        )

    @property
    def address(self) -> str:
        """Wallet address."""
        return self._wallet.address

    @property
    def chain(self) -> str:
        """Chain name."""
        return self._provider.chain

    @property
    def contract_address(self) -> str:
        """DataProvenance contract address."""
        return self._provider.contract_address

    @property
    def spend(self):
        """The SpendGuard enforcing the fee cap, budget and tx count."""
        if self._spend is None:
            from .spend import SpendGuard

            self._spend = SpendGuard(self._provider.chain_id)
        return self._spend

    def hold_transactions(self, n: int):
        """
        Set aside ``n`` transaction slots and their worst-case cost (at the
        current fee) before the first is sent. Use with ``using_hold``.

        Raises:
            ChainSpendLimitError: If the fee is above the cap or the
                transactions do not all fit in the session limits.
        """
        from .spend import HOLD_GAS_PER_TX

        _, max_fee = self.spend.fee_fields(self._provider.web3)
        gas = self._gas_limit if self._gas_limit is not None else HOLD_GAS_PER_TX
        return self.spend.hold(n, self.spend.worst_case(gas, max_fee))

    @contextlib.contextmanager
    def using_hold(self, hold):
        """Draw the transactions sent inside this block from ``hold``, and
        give back whatever is unused when it ends."""
        from .spend import ACTIVE_HOLD

        token = ACTIVE_HOLD.set(hold)
        try:
            yield hold
        finally:
            ACTIVE_HOLD.reset(token)
            if hold is not None:
                self.spend.end_hold(hold)

    def fee_quote(self) -> dict:
        """
        Current fee figures and spend limits, for a confirmation prompt.

        Read-only. ``fee_error`` is set instead of the fee figure when the
        current fee is above the cap or could not be read.
        """
        quote = dict(self.spend.summary())
        try:
            _, max_fee = self.spend.fee_fields(self._provider.web3)
            quote["max_fee_per_gas_gwei"] = max_fee / 10**9
            if self._gas_limit is not None:
                quote["max_cost_per_tx_eth"] = self._gas_limit * max_fee / 10**18
        except Exception as e:
            quote["fee_error"] = str(e)
        return quote

    # --- Internal helpers ---

    def _sync_contract(self):
        """
        Rebuild the contract wrapper if the provider switched endpoints.

        The wrapper holds its own Web3 reference. The provider can switch
        outside an operation (``health_check`` fails over too), so this runs
        before every attempt rather than only after ``_failover``.

        Returns:
            The Web3 instance the contract is bound to after the sync — the
            endpoint an attempt that follows will actually use.
        """
        from .contract import DataProvenanceContract

        with _BINDING_LOCK:
            current = self._provider.web3
            if self._contract_web3 is None:
                # Contract set without __init__ (tests inject one): assume current.
                self._contract_web3 = current
            if current is not self._contract_web3:
                self._contract = DataProvenanceContract(
                    web3=current,
                    contract_address=self._provider.contract_address,
                )
                self._contract_web3 = current
            return self._contract_web3

    def _failover(self, failed_web3) -> bool:
        """
        Switch the provider to the next healthy RPC and rebind the contract.

        Args:
            failed_web3: The Web3 instance the failed attempt ran on. If the
                provider has already moved off it (another thread failed over,
                or health_check switched), that switch is reused instead of
                switching away from a healthy endpoint.

        Returns:
            True if the client is now on a different endpoint.
        """
        if not self._provider._fallback_from(failed_web3):
            return False
        self._sync_contract()
        return True

    def verify_contract(self) -> None:
        """
        Require DataProvenance code at the configured address (cached).

        Raises:
            ChainConfigurationError: If the address has no code or the code
                is not a DataProvenance contract.
        """
        if self._contract_verified:
            return
        self._contract.check_deployed()
        self._contract_verified = True

    def probe_contract(self, timeout: float = 5.0) -> None:
        """
        ``verify_contract()`` across all configured RPCs, bounded in time.

        Asks each endpoint in turn (current one first), allowing about
        ``timeout`` seconds per endpoint (two attempts of ``timeout / 2``)
        instead of the client's 30 s request timeout. Fallbacks on another
        chain id are skipped. An endpoint that answers "no code" does not
        decide alone: the others are asked too, and the client switches to
        the first endpoint that has the contract code.

        Raises:
            ChainConfigurationError: Every endpoint that answered reports no
                DataProvenance code at the address.
            ChainConnectionError: No endpoint answered in time.
        """
        from .contract import DataProvenanceContract
        from .provider import _http_provider, _import_web3

        if self._contract_verified:
            return
        Web3 = _import_web3()
        provider = self._provider
        urls = [provider.rpc_url] + [
            u for u in provider._rpc_urls if u != provider.rpc_url
        ]
        no_code = None
        last_error = None
        for url in urls:
            try:
                web3 = Web3(_http_provider(Web3, url, timeout / 2))
                if url != provider.rpc_url and web3.eth.chain_id != provider.chain_id:
                    last_error = "fallback endpoint is on another chain"
                    continue
                DataProvenanceContract(
                    web3=web3, contract_address=provider.contract_address
                ).check_deployed()
            except ChainConfigurationError as e:
                no_code = no_code or e
                continue
            except Exception as e:
                # Not str(e): requests errors quote the URL path.
                last_error = f"{type(e).__name__} from {_rpc_host(url)}"
                continue
            if url != provider.rpc_url:
                self._use_endpoint(url)
            self._contract_verified = True
            return
        if no_code is not None:
            raise no_code
        raise ChainConnectionError(
            f"No RPC endpoint answered the contract check: {last_error}",
            rpc_url=provider.rpc_url,
        )

    def _use_endpoint(self, url: str) -> None:
        """Switch the provider to ``url`` (normal timeout) and rebind."""
        from .provider import SWITCH_LOCK, _http_provider, _import_web3

        Web3 = _import_web3()
        provider = self._provider
        with SWITCH_LOCK:
            if provider.rpc_url != url:
                logger.info(
                    "RPC %s has the contract code; switching from %s",
                    _rpc_host(url),
                    _rpc_host(provider.rpc_url),
                )
                provider._web3 = Web3(
                    _http_provider(Web3, url, provider._request_timeout)
                )
                provider.rpc_url = url
        self._sync_contract()

    def _send_transaction(self, tx: dict, expected_events=()) -> dict:
        """
        Estimate gas, sign, broadcast, and wait for receipt.

        Args:
            tx: Unsigned transaction dict from a build_*_tx method.
            expected_events: ``(event_name, indexed_filters)`` pairs that the
                receipt must contain. A status-1 receipt without them means
                nothing was recorded (for example the address has no
                contract code), so it is reported as a failure.

        Returns:
            Transaction receipt dict.

        Raises:
            ChainConfigurationError: If the contract is not deployed at the
                configured address (checked before signing).
            ChainTransactionError: If transaction fails or an expected event
                is missing.
        """
        # Before any gas is spent: refuse an address without the contract.
        self.verify_contract()

        web3 = self._provider.web3
        broadcast = False

        # Never sign for a chain other than the configured one: ask the
        # endpoint this transaction goes to, every time, before signing.
        # A mismatch raises ChainIdMismatchError (not retried, not failed over).
        self._provider.check_chain_id(web3)

        try:
            # Nonce through broadcast under the wallet lock. The "pending"
            # tag counts transactions still in the mempool. The receipt
            # wait stays outside, so other writes are not held for it.
            with _nonce_lock(self._provider.chain_id, self._wallet.address):
                tx["nonce"] = web3.eth.get_transaction_count(
                    self._wallet.address, "pending"
                )
                tx["chainId"] = self._provider.chain_id

                # Set gas limit: explicit value or estimate with multiplier
                if self._gas_limit is not None:
                    tx["gas"] = self._gas_limit
                    logger.debug("Using explicit gas limit: %d", self._gas_limit)
                else:
                    estimated_gas = web3.eth.estimate_gas(tx)
                    tx["gas"] = int(estimated_gas * self._gas_limit_multiplier)
                    logger.debug(
                        "Estimated gas: %d, limit: %d", estimated_gas, tx["gas"]
                    )

                # Explicit fee fields within the cap (replacing whatever the RPC
                # suggested when the tx was built), then reserve the worst case.
                fee_fields, max_fee = self.spend.fee_fields(web3)
                for key in ("gasPrice", "maxFeePerGas", "maxPriorityFeePerGas"):
                    tx.pop(key, None)
                tx.update(fee_fields)
                reserved = self.spend.reserve(
                    self.spend.worst_case(tx["gas"], max_fee)
                )

                # Sign and send
                try:
                    raw_tx = self._wallet.sign_transaction(tx)
                except Exception:
                    self.spend.release(reserved)
                    raise
                broadcast = True
                try:
                    tx_hash = web3.eth.send_raw_transaction(raw_tx)
                except Exception as send_err:
                    if _rejected_by_node(send_err):
                        # The node refused it: nothing reached the network.
                        self.spend.release(reserved)
                    raise

            logger.debug("Transaction sent: %s", tx_hash.hex())

            # Wait for receipt
            receipt = web3.eth.wait_for_transaction_receipt(tx_hash, timeout=120)
            self.spend.settle(reserved, receipt)

            if receipt["status"] != 1:
                raise ChainTransactionError(
                    "Transaction reverted (status=0)",
                    tx_hash=tx_hash.hex(),
                    broadcast=True,
                )

            for event_name, filters in expected_events:
                if not self._contract.receipt_has_event(receipt, event_name, **filters):
                    raise ChainTransactionError(
                        f"Transaction was mined but the contract emitted no "
                        f"{event_name} event, so nothing was recorded. Check "
                        "CHAIN_CONTRACT and CHAIN_NAME.",
                        tx_hash=tx_hash.hex(),
                        broadcast=True,
                    )

            logger.debug(
                "Transaction confirmed in block %d, gas used: %d",
                receipt["blockNumber"],
                receipt["gasUsed"],
            )

            return receipt

        except (ChainTransactionError, ChainSpendLimitError):
            raise
        except Exception as e:
            tx_hash_str = None
            if "tx_hash" in dir():
                tx_hash_str = tx_hash.hex() if hasattr(tx_hash, "hex") else str(tx_hash)
            raise ChainTransactionError(
                f"Transaction failed: {self._provider._redact(e)}",
                tx_hash=tx_hash_str,
                broadcast=broadcast,
            ) from e

    def _receipt_to_explorer_url(self, receipt: dict) -> Optional[str]:
        """Get explorer URL from a transaction receipt."""
        tx_hash = receipt.get("transactionHash")
        if tx_hash:
            return self._provider.get_explorer_tx_url(tx_hash.hex())
        return None

    # --- Write operations ---

    @_rpc_failover
    def anchor(
        self,
        swarm_hash: str,
        data_type: str = "swarm-provenance",
        storage_ref: Optional[str] = None,
    ) -> AnchorResult:
        """
        Anchor a data hash on-chain by registering it in the DataProvenance contract.

        Args:
            swarm_hash: The data hash (SHA-256 of the data, 64 hex chars).
                The parameter keeps its old name.
            data_type: Data type/category (max 64 chars, default 'swarm-provenance').
            storage_ref: Optional Swarm reference (64 hex chars) to link
                bidirectionally with the data hash. Enables reverse lookup.

        Returns:
            AnchorResult with transaction details.
        """
        logger.debug(
            "Anchor: hash=%s type=%s storage_ref=%s", swarm_hash, data_type, storage_ref
        )

        # Pre-check: avoid wasting gas on already-registered hashes
        try:
            record = self.get(swarm_hash)
            raise DataAlreadyRegisteredError(
                f"Data hash {swarm_hash} is already registered on-chain",
                data_hash=swarm_hash,
                owner=record.owner,
                timestamp=record.timestamp,
                data_type=record.data_type,
                storage_ref=record.storage_ref,
            )
        except DataNotRegisteredError:
            pass  # Not registered -- proceed with anchoring

        if storage_ref:
            tx = self._contract.build_register_data_with_storage_ref_tx(
                data_hash=swarm_hash,
                data_type=data_type,
                storage_ref=storage_ref,
                sender=self._wallet.address,
            )
        else:
            tx = self._contract.build_register_data_tx(
                data_hash=swarm_hash,
                data_type=data_type,
                sender=self._wallet.address,
            )
        expected = [
            ("DataRegistered", {"dataHash": swarm_hash, "owner": self._wallet.address})
        ]
        if storage_ref:
            expected.append(
                (
                    "StorageRefLinked",
                    {"dataHash": swarm_hash, "storageRef": storage_ref},
                )
            )
        try:
            receipt = self._send_transaction(tx, expected)
        except ChainTransactionError as e:
            # Detect "already registered" revert that the pre-check missed
            # (can happen when public RPC serves stale reads)
            if "already registered" in str(e).lower():
                try:
                    record = self.get(swarm_hash)
                    raise DataAlreadyRegisteredError(
                        f"Data hash {swarm_hash} is already registered on-chain",
                        data_hash=swarm_hash,
                        owner=record.owner,
                        timestamp=record.timestamp,
                        data_type=record.data_type,
                        storage_ref=record.storage_ref,
                    ) from e
                except DataNotRegisteredError:
                    pass  # Still not visible — re-raise original
            raise

        return AnchorResult(
            tx_hash=receipt["transactionHash"].hex(),
            block_number=receipt["blockNumber"],
            gas_used=receipt["gasUsed"],
            explorer_url=self._receipt_to_explorer_url(receipt),
            swarm_hash=swarm_hash,
            data_type=data_type,
            owner=self._wallet.address,
            storage_ref=storage_ref,
        )

    @_rpc_failover
    def anchor_for(
        self,
        swarm_hash: str,
        owner: str,
        data_type: str = "swarm-provenance",
        storage_ref: Optional[str] = None,
    ) -> AnchorResult:
        """
        Anchor a data hash on behalf of another owner.

        Caller must be an authorized delegate of the owner.

        Args:
            swarm_hash: The data hash (SHA-256 of the data).
            owner: Address of the actual data owner.
            data_type: Data type/category.
            storage_ref: Optional Swarm reference (64 hex chars) to link
                with the data hash, through the 4-param registerDataFor.

        Returns:
            AnchorResult with transaction details.
        """
        logger.debug(
            "Anchor for: hash=%s owner=%s storage_ref=%s",
            swarm_hash,
            owner,
            storage_ref,
        )

        # Pre-check: avoid wasting gas on already-registered hashes
        try:
            record = self.get(swarm_hash)
            raise DataAlreadyRegisteredError(
                f"Data hash {swarm_hash} is already registered on-chain",
                data_hash=swarm_hash,
                owner=record.owner,
                timestamp=record.timestamp,
                data_type=record.data_type,
                storage_ref=record.storage_ref,
            )
        except DataNotRegisteredError:
            pass  # Not registered -- proceed with anchoring

        build_args = {
            "data_hash": swarm_hash,
            "data_type": data_type,
            "actual_owner": owner,
            "sender": self._wallet.address,
        }
        expected = [("DataRegistered", {"dataHash": swarm_hash, "owner": owner})]
        if storage_ref:
            build_args["storage_ref"] = storage_ref
            expected.append(
                (
                    "StorageRefLinked",
                    {"dataHash": swarm_hash, "storageRef": storage_ref},
                )
            )
        tx = self._contract.build_register_data_for_tx(**build_args)
        try:
            receipt = self._send_transaction(tx, expected)
        except ChainTransactionError as e:
            # Detect "already registered" revert that the pre-check missed
            # (can happen when public RPC serves stale reads)
            if "already registered" in str(e).lower():
                try:
                    record = self.get(swarm_hash)
                    raise DataAlreadyRegisteredError(
                        f"Data hash {swarm_hash} is already registered on-chain",
                        data_hash=swarm_hash,
                        owner=record.owner,
                        timestamp=record.timestamp,
                        data_type=record.data_type,
                        storage_ref=record.storage_ref,
                    ) from e
                except DataNotRegisteredError:
                    pass  # Still not visible — re-raise original
            raise

        return AnchorResult(
            tx_hash=receipt["transactionHash"].hex(),
            block_number=receipt["blockNumber"],
            gas_used=receipt["gasUsed"],
            explorer_url=self._receipt_to_explorer_url(receipt),
            swarm_hash=swarm_hash,
            data_type=data_type,
            owner=owner,
            storage_ref=storage_ref,
        )

    @_rpc_failover
    def batch_anchor(
        self,
        swarm_hashes: List[str],
        data_types: List[str],
    ) -> AnchorResult:
        """
        Anchor multiple data hashes in a single transaction.

        Args:
            swarm_hashes: List of data hashes.
            data_types: List of data type strings (same length).

        Returns:
            AnchorResult for the batch transaction (swarm_hash is first hash).
        """
        logger.debug("Batch anchor: count=%d", len(swarm_hashes))

        tx = self._contract.build_batch_register_data_tx(
            data_hashes=swarm_hashes,
            data_types=data_types,
            sender=self._wallet.address,
        )
        receipt = self._send_transaction(
            tx, [("DataRegistered", {"dataHash": h}) for h in swarm_hashes]
        )

        return AnchorResult(
            tx_hash=receipt["transactionHash"].hex(),
            block_number=receipt["blockNumber"],
            gas_used=receipt["gasUsed"],
            explorer_url=self._receipt_to_explorer_url(receipt),
            swarm_hash=swarm_hashes[0] if swarm_hashes else "",
            data_type=data_types[0] if data_types else "",
            owner=self._wallet.address,
        )

    @_rpc_failover
    def transform(
        self,
        original_hash: str,
        new_hash: str,
        description: str,
    ) -> TransformResult:
        """
        Record a data transformation on-chain.

        Args:
            original_hash: Hash of the original data.
            new_hash: Hash of the transformed data.
            description: Transformation description (max 256 chars).

        Returns:
            TransformResult with transaction details.
        """
        logger.debug(
            "Transform: original=%s new=%s desc=%s",
            original_hash,
            new_hash,
            description,
        )

        # Pre-check: avoid wasting gas on duplicate transformations.
        # Prefer state read on v2 contracts, fall back to event cache.
        if self._contract.supports_transformation_links():
            try:
                links = self._contract.get_transformation_links(original_hash)
                for existing_new, existing_desc in links:
                    existing_hex = (
                        existing_new.hex()
                        if isinstance(existing_new, bytes)
                        else str(existing_new)
                    )
                    if existing_hex == new_hash:
                        raise TransformationAlreadyExistsError(
                            f"Transformation {original_hash[:16]}… → {new_hash[:16]}… already exists",
                            original_hash=original_hash,
                            new_hash=new_hash,
                            existing_description=existing_desc,
                        )
            except TransformationAlreadyExistsError:
                raise
            except Exception as e:
                if is_transport_error(e):
                    raise  # retry on another endpoint, don't truncate
                logger.warning("State-based duplicate check failed: %s", redact_urls(e))
        else:
            deploy_block = self._provider.deploy_block
            if deploy_block is not None:
                try:
                    from .event_cache import get_cache

                    cache = get_cache(
                        self._provider.chain, self._provider.contract_address
                    )
                    current_block = self._provider.web3.eth.block_number
                    forward, _ = cache.get_maps(
                        self._contract, deploy_block, current_block
                    )
                    for existing_new, existing_desc in forward.get(original_hash, []):
                        if existing_new == new_hash:
                            raise TransformationAlreadyExistsError(
                                f"Transformation {original_hash[:16]}… → {new_hash[:16]}… already exists",
                                original_hash=original_hash,
                                new_hash=new_hash,
                                existing_description=existing_desc,
                            )
                except TransformationAlreadyExistsError:
                    raise
                except Exception as e:
                    if is_transport_error(e):
                        raise  # retry on another endpoint, don't truncate
                    logger.warning(
                        "Duplicate check failed, proceeding: %s", redact_urls(e)
                    )

        tx = self._contract.build_record_transformation_tx(
            original_hash=original_hash,
            new_hash=new_hash,
            description=description,
            sender=self._wallet.address,
        )
        receipt = self._send_transaction(
            tx,
            [
                (
                    "DataTransformed",
                    {"originalDataHash": original_hash, "newDataHash": new_hash},
                )
            ],
        )

        return TransformResult(
            tx_hash=receipt["transactionHash"].hex(),
            block_number=receipt["blockNumber"],
            gas_used=receipt["gasUsed"],
            explorer_url=self._receipt_to_explorer_url(receipt),
            original_hash=original_hash,
            new_hash=new_hash,
            description=description,
        )

    @_rpc_failover
    def access(
        self,
        swarm_hash: str,
    ) -> AccessResult:
        """
        Record that data was accessed.

        Args:
            swarm_hash: Hash of the accessed data.

        Returns:
            AccessResult with transaction details.
        """
        logger.debug("Record access: hash=%s", swarm_hash)

        tx = self._contract.build_record_access_tx(
            data_hash=swarm_hash,
            sender=self._wallet.address,
        )
        receipt = self._send_transaction(
            tx,
            [
                (
                    "DataAccessed",
                    {"dataHash": swarm_hash, "accessor": self._wallet.address},
                )
            ],
        )

        return AccessResult(
            tx_hash=receipt["transactionHash"].hex(),
            block_number=receipt["blockNumber"],
            gas_used=receipt["gasUsed"],
            explorer_url=self._receipt_to_explorer_url(receipt),
            swarm_hash=swarm_hash,
            accessor=self._wallet.address,
        )

    @_rpc_failover
    def batch_access(
        self,
        swarm_hashes: List[str],
    ) -> AccessResult:
        """
        Record access to multiple data hashes in a single transaction.

        Args:
            swarm_hashes: List of accessed data hashes.

        Returns:
            AccessResult for the batch transaction.
        """
        logger.debug("Batch access: count=%d", len(swarm_hashes))

        tx = self._contract.build_batch_record_access_tx(
            data_hashes=swarm_hashes,
            sender=self._wallet.address,
        )
        receipt = self._send_transaction(
            tx, [("DataAccessed", {"dataHash": h}) for h in swarm_hashes]
        )

        return AccessResult(
            tx_hash=receipt["transactionHash"].hex(),
            block_number=receipt["blockNumber"],
            gas_used=receipt["gasUsed"],
            explorer_url=self._receipt_to_explorer_url(receipt),
            swarm_hash=swarm_hashes[0] if swarm_hashes else "",
            accessor=self._wallet.address,
        )

    @_rpc_failover
    def set_status(
        self,
        swarm_hash: str,
        status: int,
    ) -> AnchorResult:
        """
        Set the status of a registered data hash.

        Args:
            swarm_hash: Hash of the data.
            status: New status (0=ACTIVE, 1=RESTRICTED, 2=DELETED).

        Returns:
            AnchorResult with transaction details.
        """
        logger.debug(
            "Set status: hash=%s status=%s", swarm_hash, DataStatus(status).name
        )

        tx = self._contract.build_set_data_status_tx(
            data_hash=swarm_hash,
            status=status,
            sender=self._wallet.address,
        )
        receipt = self._send_transaction(
            tx, [("DataStatusChanged", {"dataHash": swarm_hash})]
        )

        return AnchorResult(
            tx_hash=receipt["transactionHash"].hex(),
            block_number=receipt["blockNumber"],
            gas_used=receipt["gasUsed"],
            explorer_url=self._receipt_to_explorer_url(receipt),
            swarm_hash=swarm_hash,
            data_type="",
            owner=self._wallet.address,
        )

    @_rpc_failover
    def batch_set_status(
        self,
        swarm_hashes: List[str],
        statuses: List[int],
    ) -> AnchorResult:
        """
        Set the status of multiple registered data hashes in a single transaction.

        Args:
            swarm_hashes: List of data hashes.
            statuses: List of new statuses (0=ACTIVE, 1=RESTRICTED, 2=DELETED).

        Returns:
            AnchorResult with transaction details.
        """
        logger.debug("Batch set status: count=%d", len(swarm_hashes))

        tx = self._contract.build_batch_set_data_status_tx(
            data_hashes=swarm_hashes,
            statuses=statuses,
            sender=self._wallet.address,
        )
        receipt = self._send_transaction(
            tx, [("DataStatusChanged", {"dataHash": h}) for h in swarm_hashes]
        )

        return AnchorResult(
            tx_hash=receipt["transactionHash"].hex(),
            block_number=receipt["blockNumber"],
            gas_used=receipt["gasUsed"],
            explorer_url=self._receipt_to_explorer_url(receipt),
            swarm_hash=swarm_hashes[0] if swarm_hashes else "",
            data_type="",
            owner=self._wallet.address,
        )

    @_rpc_failover
    def transfer_ownership(
        self,
        swarm_hash: str,
        new_owner: str,
    ) -> AnchorResult:
        """
        Transfer ownership of a data hash to a new address.

        Args:
            swarm_hash: Hash of the data.
            new_owner: Address of the new owner.

        Returns:
            AnchorResult with transaction details.
        """
        logger.debug("Transfer ownership: hash=%s new_owner=%s", swarm_hash, new_owner)

        tx = self._contract.build_transfer_ownership_tx(
            data_hash=swarm_hash,
            new_owner=new_owner,
            sender=self._wallet.address,
        )
        receipt = self._send_transaction(
            tx,
            [
                (
                    "DataOwnershipTransferred",
                    {"dataHash": swarm_hash, "newOwner": new_owner},
                )
            ],
        )

        return AnchorResult(
            tx_hash=receipt["transactionHash"].hex(),
            block_number=receipt["blockNumber"],
            gas_used=receipt["gasUsed"],
            explorer_url=self._receipt_to_explorer_url(receipt),
            swarm_hash=swarm_hash,
            data_type="",
            owner=new_owner,
        )

    @_rpc_failover
    def set_delegate(
        self,
        delegate: str,
        authorized: bool = True,
    ) -> AnchorResult:
        """
        Authorize or revoke a delegate address.

        Args:
            delegate: Address to authorize/revoke.
            authorized: True to authorize, False to revoke.

        Returns:
            AnchorResult with transaction details.
        """
        action = "Authorize" if authorized else "Revoke"
        logger.debug("%s delegate: %s", action, delegate)

        tx = self._contract.build_set_delegate_tx(
            delegate=delegate,
            authorized=authorized,
            sender=self._wallet.address,
        )
        receipt = self._send_transaction(
            tx,
            [
                (
                    "DelegateAuthorized",
                    {"owner": self._wallet.address, "delegate": delegate},
                )
            ],
        )

        return AnchorResult(
            tx_hash=receipt["transactionHash"].hex(),
            block_number=receipt["blockNumber"],
            gas_used=receipt["gasUsed"],
            explorer_url=self._receipt_to_explorer_url(receipt),
            swarm_hash="",
            data_type="",
            owner=self._wallet.address,
        )

    @_rpc_failover
    def set_storage_ref(
        self,
        data_hash: str,
        storage_ref: str,
    ) -> AnchorResult:
        """
        Attach a Swarm reference to an existing on-chain record.

        Set-once: the Swarm reference cannot be changed after it is set.
        Owner-only: only the data owner can call this.

        Args:
            data_hash: Hash of the registered data (64 hex chars).
            storage_ref: Swarm reference to link (64 hex chars), stored in the
                contract's storageRef field.

        Returns:
            AnchorResult with transaction details.

        Raises:
            DataNotRegisteredError: If data_hash is not registered on-chain.
            StorageRefAlreadySetError: If a Swarm reference is already set for
                this data hash.
        """
        logger.debug("Set Swarm reference: hash=%s ref=%s", data_hash, storage_ref)

        # Pre-check: verify hash is registered and no Swarm reference is set yet
        record = self.get(data_hash)
        if record.storage_ref:
            raise StorageRefAlreadySetError(
                f"Swarm reference already set for {data_hash}",
                data_hash=data_hash,
                existing_storage_ref=record.storage_ref,
            )

        tx = self._contract.build_set_storage_ref_tx(
            data_hash=data_hash,
            storage_ref=storage_ref,
            sender=self._wallet.address,
        )
        try:
            receipt = self._send_transaction(
                tx,
                [
                    (
                        "StorageRefLinked",
                        {"dataHash": data_hash, "storageRef": storage_ref},
                    )
                ],
            )
        except ChainTransactionError as e:
            if "already set" in str(e).lower() or "storage ref" in str(e).lower():
                raise StorageRefAlreadySetError(
                    f"Swarm reference already set for {data_hash}",
                    data_hash=data_hash,
                ) from e
            raise

        return AnchorResult(
            tx_hash=receipt["transactionHash"].hex(),
            block_number=receipt["blockNumber"],
            gas_used=receipt["gasUsed"],
            explorer_url=self._receipt_to_explorer_url(receipt),
            swarm_hash=data_hash,
            data_type=record.data_type,
            owner=self._wallet.address,
            storage_ref=storage_ref,
        )

    @_rpc_failover
    def lookup_by_storage_ref(
        self,
        storage_ref: str,
    ) -> Optional[ChainProvenanceRecord]:
        """
        Reverse lookup: find the provenance record by Swarm reference.

        Read-only — no wallet or gas required.

        Args:
            storage_ref: Swarm reference (64 hex chars).

        Returns:
            ChainProvenanceRecord if found, None if no mapping exists.
        """
        logger.debug("Lookup by Swarm reference: %s", storage_ref)

        data_hash_bytes = self._contract.get_data_hash_by_storage_ref(storage_ref)

        # Check if result is zero bytes (no mapping)
        if data_hash_bytes == b"\x00" * 32:
            return None

        data_hash_hex = data_hash_bytes.hex()
        return self.get(data_hash_hex)

    @_rpc_failover
    def merge_transform(
        self,
        source_hashes: List[str],
        new_hash: str,
        description: str,
        new_data_type: str = "merged",
    ) -> MergeTransformResult:
        """
        Record an N-to-1 merge transformation on-chain.

        All source hashes must be registered. The new_hash is registered
        automatically by the contract.

        Args:
            source_hashes: List of original data hashes (2-50).
            new_hash: Hash of the merged data.
            description: Transformation description (max 256 chars).
            new_data_type: Data type for merged result (max 64 chars).

        Returns:
            MergeTransformResult with transaction details.
        """
        logger.debug(
            "Merge transform: sources=%d new=%s desc=%s",
            len(source_hashes),
            new_hash,
            description,
        )

        tx = self._contract.build_record_merge_transformation_tx(
            source_hashes=source_hashes,
            new_hash=new_hash,
            description=description,
            new_data_type=new_data_type,
            sender=self._wallet.address,
        )
        receipt = self._send_transaction(
            tx, [("DataMerged", {"newDataHash": new_hash})]
        )

        return MergeTransformResult(
            tx_hash=receipt["transactionHash"].hex(),
            block_number=receipt["blockNumber"],
            gas_used=receipt["gasUsed"],
            explorer_url=self._receipt_to_explorer_url(receipt),
            source_hashes=source_hashes,
            new_hash=new_hash,
            description=description,
            new_data_type=new_data_type,
        )

    # --- Read operations ---

    @_rpc_failover
    def get(
        self,
        swarm_hash: str,
    ) -> ChainProvenanceRecord:
        """
        Get the on-chain provenance record for a data hash.

        Args:
            swarm_hash: The data hash (SHA-256 of the data).

        Returns:
            ChainProvenanceRecord with full provenance data.

        Raises:
            DataNotRegisteredError: If hash is not registered on-chain.
        """
        logger.debug("Get record: hash=%s", swarm_hash)

        record = self._contract.get_data_record(swarm_hash)

        # record is a tuple — v3+ (with storageRef) returns 8 elements:
        #   (dataHash, owner, timestamp, dataType, storageRef,
        #    transformations, accessors, status)
        # Older contracts return 7 elements (no storageRef).
        if len(record) >= 8:
            (
                data_hash_bytes,
                owner,
                timestamp,
                data_type,
                storage_ref_bytes,
                transformations,
                accessors,
                status,
            ) = record[:8]
        else:
            (
                data_hash_bytes,
                owner,
                timestamp,
                data_type,
                transformations,
                accessors,
                status,
            ) = record[:7]
            storage_ref_bytes = None

        # Check if data is registered (owner is zero address if not)
        zero_address = "0x" + "0" * 40
        if owner == zero_address:
            raise DataNotRegisteredError(
                f"Data hash {swarm_hash} is not registered on-chain",
                data_hash=swarm_hash,
            )

        # Parse transformations — v2 contracts return TransformationLink[]
        # (list of (bytes32, string) tuples), v1 returns string[].
        chain_transformations = []
        for t in transformations:
            if isinstance(t, (tuple, list)) and len(t) >= 2:
                # V2 contract: TransformationLink(newDataHash, description)
                new_hash = t[0].hex() if isinstance(t[0], bytes) else str(t[0])
                chain_transformations.append(
                    ChainTransformation(description=str(t[1]), new_data_hash=new_hash)
                )
            else:
                # V1 contract: plain string description
                chain_transformations.append(ChainTransformation(description=str(t)))

        logger.debug(
            "Record: owner=%s type=%s status=%s accessors=%d",
            owner,
            data_type,
            DataStatus(status).name,
            len(accessors),
        )

        # Parse storage_ref — non-zero bytes32 means a ref is set
        parsed_storage_ref = None
        if storage_ref_bytes and isinstance(storage_ref_bytes, bytes):
            if storage_ref_bytes != b"\x00" * 32:
                parsed_storage_ref = storage_ref_bytes.hex()

        return ChainProvenanceRecord(
            data_hash=(
                data_hash_bytes.hex()
                if isinstance(data_hash_bytes, bytes)
                else str(data_hash_bytes)
            ),
            owner=owner,
            timestamp=timestamp,
            data_type=data_type,
            storage_ref=parsed_storage_ref,
            storage_ref_supported=len(record) >= 8,
            status=DataStatusEnum(status),
            accessors=list(accessors),
            transformations=chain_transformations,
        )

    @_rpc_failover
    def verify(
        self,
        swarm_hash: str,
    ) -> bool:
        """
        Verify that a data hash is registered on-chain.

        Args:
            swarm_hash: The data hash (SHA-256 of the data).

        Returns:
            True if registered, False if not.
        """
        try:
            self.get(swarm_hash)
            return True
        except DataNotRegisteredError:
            return False

    @_rpc_failover
    def balance(self) -> ChainWalletInfo:
        """
        Get wallet balance and chain info.

        Returns:
            ChainWalletInfo with balance and chain details.
        """
        logger.debug("Balance check")

        balance_wei = self._wallet.get_balance(self._provider.web3)
        balance_eth = self._wallet.get_balance_eth(self._provider.web3)

        logger.debug("Address: %s Balance: %s ETH", self._wallet.address, balance_eth)

        return ChainWalletInfo(
            address=self._wallet.address,
            balance_wei=balance_wei,
            balance_eth=balance_eth,
            chain=self._provider.chain,
            contract_address=self._provider.contract_address,
        )

    def health_check(self) -> bool:
        """
        Check if the chain provider is connected and healthy.

        Returns:
            True if healthy.

        Raises:
            ChainConnectionError: If health check fails.
        """
        logger.debug(
            "Chain health check: chain=%s rpc=%s",
            self._provider.chain,
            _rpc_host(self._provider.rpc_url),
        )

        result = self._provider.health_check()
        self._sync_contract()

        logger.debug("Connected, block: %d", self._provider.get_block_number())

        return result

    @_rpc_failover
    def get_provenance_chain(
        self,
        swarm_hash: str,
        max_depth: Optional[int] = None,
    ) -> List[ChainProvenanceRecord]:
        """
        Get the provenance chain for a data hash.

        On v2 contracts, uses state reads (``getTransformationLinks`` /
        ``getTransformationParents``) for traversal — no event scanning.
        On v1 contracts, falls back to the cached event scan path.
        Falls back to per-node event scanning when the deploy block is unknown.

        Args:
            swarm_hash: The data hash to start from.
            max_depth: Maximum traversal depth. None means no limit (capped at 50).

        Returns:
            ProvenanceChain: a list of ChainProvenanceRecord, starting with
            the given hash, that also says whether the lineage is complete.
            A non-transport read failure does not end the call: the node is
            named in ``failed`` (and in its record's ``read_error`` when the
            record was read). This includes the root's child-link and parent
            reads; only an error reading the root record raises. A node the
            depth limit stopped at has ``expanded=False``. ``scan_note`` is
            set when the event index could not be built.

        Raises:
            Transport errors (so ``_rpc_failover`` can retry on another
            endpoint), a chain id mismatch, and an error reading the root
            record.
        """
        logger.debug(
            "Get provenance chain: hash=%s max_depth=%s", swarm_hash, max_depth
        )

        effective_max = max_depth if max_depth is not None else 50

        # Detect contract version — state reads are much faster than event scans
        use_state_reads = False
        try:
            if self._contract.supports_transformation_links():
                use_state_reads = True
        except Exception as e:
            if is_transport_error(e):
                raise

        # Fall back to event cache for v1 contracts
        from .event_cache import get_cache

        forward = {}  # original_hex -> [(new_hex, desc)]
        reverse = {}  # new_hex -> [(original_hex, desc)]
        deploy_block = self._provider.deploy_block
        use_local_index = False
        scan_note = None

        if not use_state_reads and deploy_block is not None:
            try:
                cache = get_cache(self._provider.chain, self._provider.contract_address)
                current_block = self._provider.web3.eth.block_number
                forward, reverse = cache.get_maps(
                    self._contract, deploy_block, current_block
                )
                use_local_index = True
            except Exception as e:
                if is_transport_error(e):
                    raise  # retry on another endpoint, don't truncate
                logger.warning(
                    "Full event scan failed, falling back to per-node queries: %s",
                    redact_urls(e),
                )
                # Per-node queries cannot see older links or merges: say so.
                scan_note = EVENT_INDEX_FALLBACK_NOTE.format(cls=_exc_class_name(e))

        chain = []
        visited = set()
        to_visit = [(swarm_hash, 0)]
        failed = {}  # hash -> label, for every node with a read failure
        cut = {}  # hash -> neighbours not visited because of max_depth

        def note_failure(node, label, e):
            text = _read_failure_label(label, e)
            failed[node] = f"{failed[node]}; {text}" if node in failed else text
            return failed[node]

        def follow(node, neighbour, depth):
            """Queue a neighbour, or note it as cut off by the depth limit."""
            if neighbour in visited:
                return
            if depth + 1 > effective_max:
                cut.setdefault(node, set()).add(neighbour)
            else:
                to_visit.append((neighbour, depth + 1))

        while to_visit:
            current_hash, current_depth = to_visit.pop(0)
            if current_hash in visited:
                continue
            if current_depth > effective_max:
                logger.debug("Depth limit reached at %d", current_depth)
                continue
            visited.add(current_hash)

            try:
                record = self.get(current_hash)
            except DataNotRegisteredError:
                logger.debug("Hash %s not registered, skipping", current_hash)
                continue
            except Exception as e:
                # The root is the caller's own hash: no partial result there.
                if current_hash == swarm_hash or _traversal_must_raise(e):
                    raise
                logger.warning(
                    "Record read failed for %s: %s", current_hash, redact_urls(e)
                )
                note_failure(current_hash, "record read failed", e)
                continue

            parents = []
            parents_ok = True

            if use_state_reads:
                # V2 contract: state-based traversal
                try:
                    links = self._contract.get_transformation_links(current_hash)
                    if links:
                        record.transformations = [
                            ChainTransformation(
                                description=desc, new_data_hash=_hash_hex(nh)
                            )
                            for nh, desc in links
                        ]
                        for nh, _ in links:
                            follow(current_hash, _hash_hex(nh), current_depth)
                except Exception as e:
                    if _traversal_must_raise(e):
                        raise  # retry on another endpoint, don't truncate
                    logger.warning(
                        "State-based forward read failed for %s: %s",
                        current_hash,
                        redact_urls(e),
                    )
                    record.read_error = note_failure(
                        current_hash, "child link read failed", e
                    )
                # Reverse: parents via state
                try:
                    for p in self._contract.get_transformation_parents(current_hash):
                        parents.append(_hash_hex(p))
                except Exception as e:
                    if _traversal_must_raise(e):
                        raise  # retry on another endpoint, don't truncate
                    logger.warning(
                        "State-based reverse read failed for %s: %s",
                        current_hash,
                        redact_urls(e),
                    )
                    parents_ok = False
                    record.read_error = note_failure(
                        current_hash, "parent read failed", e
                    )
            elif use_local_index:
                # V1 contract: use pre-built event cache index
                fwd = forward.get(current_hash, [])
                if fwd:
                    record.transformations = [
                        ChainTransformation(description=desc, new_data_hash=nh)
                        for nh, desc in fwd
                    ]
                    for nh, _ in fwd:
                        follow(current_hash, nh, current_depth)
                # Reverse links (parents)
                for orig_hex, _ in reverse.get(current_hash, []):
                    parents.append(orig_hex)
            else:
                # Per-node event scanning (no deploy block, or the index failed)
                try:
                    events = self._contract.get_transformations_from(current_hash)
                    enriched = []
                    for orig_bytes, new_bytes, desc in events:
                        new_hash = _hash_hex(new_bytes)
                        enriched.append(
                            ChainTransformation(
                                description=desc,
                                new_data_hash=new_hash,
                            )
                        )
                        follow(current_hash, new_hash, current_depth)
                    if enriched:
                        record.transformations = enriched
                except Exception as e:
                    if _traversal_must_raise(e):
                        raise  # retry on another endpoint, don't truncate
                    logger.warning(
                        "Event query failed for %s: %s", current_hash, redact_urls(e)
                    )
                    record.read_error = note_failure(
                        current_hash, "child link read failed", e
                    )
                    for t in record.transformations:
                        if t.new_data_hash:
                            follow(current_hash, t.new_data_hash, current_depth)

                try:
                    reverse_events = self._contract.get_transformations_to(current_hash)
                    for orig_bytes, new_bytes, desc in reverse_events:
                        parents.append(_hash_hex(orig_bytes))
                except Exception as e:
                    if _traversal_must_raise(e):
                        raise  # retry on another endpoint, don't truncate
                    logger.warning(
                        "Reverse event query failed for %s: %s",
                        current_hash,
                        redact_urls(e),
                    )
                    parents_ok = False
                    record.read_error = note_failure(
                        current_hash, "parent read failed", e
                    )

            if parents_ok:
                record.parents = list(dict.fromkeys(parents))  # de-duplicated
                for p in record.parents:
                    follow(current_hash, p, current_depth)

            chain.append(record)

        # A node is not expanded when the depth limit cut off a neighbour
        # that no other path reached.
        for record in chain:
            if cut.get(record.data_hash, set()) - visited:
                record.expanded = False

        logger.debug("Chain length: %d", len(chain))

        return ProvenanceChain(chain, failed=failed, scan_note=scan_note)
