"""A receipt can never lower the session spend below zero.

The receipt comes from the RPC endpoint. A negative gasUsed,
effectiveGasPrice or l1Fee (web3 passes a hex l1Fee through unchanged) is
not a cost: the worst-case reservation is kept, so the remaining budget
never grows past the configured session budget.
"""

import pytest

from swarm_provenance_mcp.chain.exceptions import ChainSpendLimitError
from swarm_provenance_mcp.chain.spend import SpendGuard
from tests.test_spend_limits import BASE_MAINNET, _client, _tx, _web3

RECEIPTS = {
    "negative-hex-l1-fee": {
        "gasUsed": 90_000,
        "effectiveGasPrice": 6_000_000,
        "l1Fee": "-0x2386f26fc10000",
    },
    "negative-int-l1-fee": {
        "gasUsed": 90_000,
        "effectiveGasPrice": 6_000_000,
        "l1Fee": -(10**16),
    },
    "negative-gas-used": {"gasUsed": -(10**9), "effectiveGasPrice": 6_000_000},
    "negative-price": {"gasUsed": 90_000, "effectiveGasPrice": -(10**12)},
}


@pytest.mark.parametrize("name", sorted(RECEIPTS))
def test_negative_receipt_figure_keeps_worst_case(name):
    guard = SpendGuard(BASE_MAINNET)
    reserved = guard.reserve(10**12)
    guard.settle(reserved, RECEIPTS[name])
    assert guard.spent_wei == 10**12
    assert guard.remaining_wei() <= guard.budget_wei


def test_negative_l1_fee_does_not_raise_session_budget():
    w3 = _web3()
    w3.eth.wait_for_transaction_receipt.return_value = dict(
        w3.eth.wait_for_transaction_receipt.return_value, l1Fee="-0x2386f26fc10000"
    )
    # Worst case per transaction: 120_000 gas x 0.011 gwei = 1.32e12 wei;
    # the budget fits one.
    client = _client(w3, budget_eth=1.5e-6)
    client._send_transaction(_tx())
    assert client.spend.spent_wei >= 0
    assert client.spend.remaining_wei() <= client.spend.budget_wei
    with pytest.raises(ChainSpendLimitError, match="budget"):
        client._send_transaction(_tx())
    assert w3.eth.send_raw_transaction.call_count == 1


# A float the endpoint sends that int() cannot read: inf and -inf raise
# OverflowError, nan raises ValueError. Each keeps the worst case.
UNREADABLE = {
    f"{field}-{name}": (field, value)
    for field in ("gasUsed", "l1Fee")
    for name, value in (
        ("inf", float("inf")),
        ("minus-inf", float("-inf")),
        ("nan", float("nan")),
    )
}


def _receipt(field, value):
    receipt = {"gasUsed": 90_000, "effectiveGasPrice": 6_000_000}
    receipt[field] = value
    return receipt


@pytest.mark.parametrize("name", sorted(UNREADABLE))
def test_unreadable_float_figure_keeps_worst_case(name):
    guard = SpendGuard(BASE_MAINNET)
    reserved = guard.reserve(10**12)
    guard.settle(reserved, _receipt(*UNREADABLE[name]))
    assert guard.spent_wei == 10**12


@pytest.mark.parametrize("name", sorted(UNREADABLE))
def test_unreadable_float_figure_does_not_fail_landed_transaction(name):
    w3 = _web3()
    receipt = dict(w3.eth.wait_for_transaction_receipt.return_value)
    field, value = UNREADABLE[name]
    receipt[field] = value
    w3.eth.wait_for_transaction_receipt.return_value = receipt
    client = _client(w3)
    assert client._send_transaction(_tx()) is receipt
    # Worst case: 120_000 gas x 0.011 gwei.
    assert client.spend.spent_wei == 120_000 * 11_000_000
