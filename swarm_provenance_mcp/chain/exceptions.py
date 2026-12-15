"""Custom exceptions for blockchain-related operations.

Standalone exception hierarchy for the chain module. These do not inherit
from any MCP-specific base class, keeping the chain module self-contained.
"""


class ChainError(Exception):
    """Base exception for blockchain-related errors."""

    pass


class ChainConfigurationError(ChainError):
    """Missing dependencies, invalid config, or missing wallet key."""

    pass


class ChainIdMismatchError(ChainConfigurationError):
    """The RPC endpoint reports a different chain id than the configured network.

    Not retryable: the configuration (CHAIN_NAME / CHAIN_RPC_URL) is wrong, or
    the endpoint is misrouted. Nothing is signed while it persists.
    """

    def __init__(self, message: str, rpc_url: str = None):
        super().__init__(message)
        self.rpc_url = rpc_url


class ChainConnectionError(ChainError):
    """Failed to connect to RPC endpoint."""

    def __init__(self, message: str, rpc_url: str = None):
        super().__init__(message)
        self.rpc_url = rpc_url


class ChainTransactionError(ChainError):
    """Transaction reverted, ran out of gas, or otherwise failed.

    ``broadcast`` is True once ``send_raw_transaction`` has been attempted:
    the transaction may be in the mempool, so the operation must not be
    re-run automatically.
    """

    def __init__(self, message: str, tx_hash: str = None, *, broadcast: bool = False):
        super().__init__(message)
        self.tx_hash = tx_hash
        self.broadcast = broadcast

    def __str__(self) -> str:
        # Keep the hash in every message, so a caller that only formats
        # str(e) still tells the user which transaction to look up.
        message = super().__str__()
        if self.tx_hash and self.tx_hash not in message:
            return f"{message} (tx {self.tx_hash})"
        return message


class ChainSpendLimitError(ChainError):
    """A transaction was refused before signing: fee above the cap, or the
    session spend budget or transaction count would be exceeded."""

    pass


class ChainValidationError(ChainError):
    """Input validation failed (hash format, string lengths, batch limits)."""

    pass


class DataNotRegisteredError(ChainError):
    """Data hash not found on-chain."""

    def __init__(self, message: str, data_hash: str = None):
        super().__init__(message)
        self.data_hash = data_hash


class DataAlreadyRegisteredError(ChainError):
    """Data hash is already registered on-chain."""

    def __init__(
        self,
        message: str,
        data_hash: str = None,
        owner: str = None,
        timestamp: int = None,
        data_type: str = None,
        storage_ref: str = None,
    ):
        super().__init__(message)
        self.data_hash = data_hash
        self.owner = owner
        self.timestamp = timestamp
        self.data_type = data_type
        # The record's Swarm reference (None when it has none or it is unknown)
        self.storage_ref = storage_ref


class StorageRefAlreadySetError(ChainError):
    """A Swarm reference is already set for this data hash (set-once)."""

    def __init__(
        self,
        message: str,
        data_hash: str = None,
        existing_storage_ref: str = None,
    ):
        super().__init__(message)
        self.data_hash = data_hash
        self.existing_storage_ref = existing_storage_ref


class TransformationAlreadyExistsError(ChainError):
    """Transformation (original → new) pair is already recorded on-chain."""

    def __init__(
        self,
        message: str,
        original_hash: str = None,
        new_hash: str = None,
        existing_description: str = None,
    ):
        super().__init__(message)
        self.original_hash = original_hash
        self.new_hash = new_hash
        self.existing_description = existing_description
