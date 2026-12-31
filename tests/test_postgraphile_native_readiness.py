"""The native PostGraphile test waits for its isolated services to accept requests.

This runs without the PostGraphile image, unlike the service tests themselves.
"""

from __future__ import annotations

import test_postgraphile_native as native


def test_wait_until_retries_a_connection_reset_while_the_server_starts(monkeypatch):
    """Docker's port proxy accepts a connection before the server listens and then resets it."""
    monkeypatch.setattr(native.time, "sleep", lambda _seconds: None)
    attempts = []

    def read():
        attempts.append(None)
        if len(attempts) == 1:
            raise ConnectionResetError(104, "Connection reset by peer")
        return "ready"

    assert native.wait_until(read) == "ready"
    assert len(attempts) == 2


def test_query_documents_follow_fragment_appends_in_their_own_function(tmp_path):
    source = tmp_path / "consumer.py"
    source.write_text(
        """
FIELDS = " fragment Id on Event { id }"

async def page(first):
    query = "query All { ...Id }"
    if not first:
        query = "query After { ...Id }"
    return await send(query + FIELDS)

def one():
    query = "query One { ...Id }"
    query += FIELDS
    return send(query)

def other():
    query = "query Different { height }"
    return send(query)
"""
    )
    assert sorted(native.query_documents(source)) == [
        "query After { ...Id } fragment Id on Event { id }",
        "query All { ...Id } fragment Id on Event { id }",
        "query Different { height }",
        "query One { ...Id } fragment Id on Event { id }",
    ]
