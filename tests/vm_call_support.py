"""Contract calls and transactions for the stack's offline checks, run with
the node's own engine (vm-core's Rust executor)."""

from types import SimpleNamespace


def execute_contract(
    *,
    driver,
    contract_name,
    function_name,
    kwargs,
    context,
    meter=False,
    chi_budget_raw=0,
):
    """One call by the block executor's rules (``xian_vm_core.execute_tx``)
    on a fork of ``driver``'s state, without fees: the effects are returned,
    not staged."""
    from xian_vm_core import NEWEST_RELEASE_PROTOCOL, execute_tx

    environment, overlay = driver.committed_storage()
    return execute_tx(
        environment,
        overlay.snapshot(),
        sender=context.get("signer") or "sys",
        contract_name=contract_name,
        function_name=function_name,
        kwargs=kwargs,
        context=context,
        meter=meter,
        chi_budget=-(-int(chi_budget_raw) // 1000),
        protocol=NEWEST_RELEASE_PROTOCOL,
    )


def process_transaction(driver, tx, fee_policy):
    """``tx`` in a one-transaction block as FinalizeBlock processes it; its
    effects stay staged in ``driver``. Returns the receipt (``tx_result``)."""
    from xian.processor import TxProcessor
    from xian.utils.tx import transaction_bytes
    from xian_vm_core import NEWEST_RELEASE_PROTOCOL

    processor = TxProcessor(
        client=SimpleNamespace(raw_driver=driver), protocol=NEWEST_RELEASE_PROTOCOL
    )
    [response] = processor.process_block([tx], [transaction_bytes(tx)], fee_policy=fee_policy)
    return response["tx_result"]
