"""Real PostgreSQL/PostGraphile contract; enabled by the image built in CI."""

from __future__ import annotations

import asyncio
import json
import os
import re
import secrets
import subprocess
import sys
import time
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from container_runtime import container_runtime

ROOT = Path(__file__).resolve().parents[1]
IMAGE = os.environ.get("XIAN_POSTGRAPHILE_TEST_IMAGE")
pytestmark = pytest.mark.skipif(not IMAGE, reason="build and set XIAN_POSTGRAPHILE_TEST_IMAGE")


def command(*args, **kwargs):
    return subprocess.run(
        [container_runtime(), *args], check=True, capture_output=True, text=True, **kwargs
    ).stdout.strip()


def wait_until(read):
    for _ in range(100):
        try:
            return read()
        # A reset connection means the server is still starting: Docker's port
        # proxy accepts before the process inside listens.
        except (subprocess.CalledProcessError, URLError, HTTPException, ConnectionError):
            time.sleep(0.2)
    raise AssertionError("isolated database/query service did not become ready")


def port(container, target):
    return command("port", container, target).rsplit(":", 1)[1]


def graphql(url, query, variables=None):
    request = Request(
        url,
        data=json.dumps({"query": query, "variables": variables or {}}).encode(),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urlopen(request, timeout=10) as response:
            result = json.load(response)
    except HTTPError as error:
        if error.code == 400:
            error.add_note(error.read().decode())
        raise
    assert "errors" not in result, result
    return result["data"]


async def seed_database(db_port, password_file, spool):
    from xian.services.bds.bds import BDS
    from xian.services.bds.config import BdsConfig

    bds = BDS(BdsConfig(port=int(db_port), password_file=str(password_file), spool_dir=str(spool)))
    await bds.open_storage()
    try:
        await bds.ensure_schema()
        await bds.db.execute((ROOT / "tests/fixtures/postgraphile.sql").read_text())
    finally:
        await bds.db.close_pool()


@pytest.fixture(scope="module")
def native_graphql(tmp_path_factory):
    directory = tmp_path_factory.mktemp("postgraphile")
    prefix = "xian-graphile-test-" + secrets.token_hex(6)
    database, server = prefix + "-db", prefix + "-http"
    password_file = directory / "password"
    password = secrets.token_hex(24)
    password_file.write_text(password)
    password_file.chmod(0o600)
    env_file = directory / "postgres.env"
    env_file.write_text(
        "POSTGRES_USER=xian\nPOSTGRES_DB=xian\nPOSTGRES_PASSWORD_FILE=/test-password\n"
    )
    env_file.chmod(0o600)
    command("network", "create", prefix)
    try:
        command(
            "run",
            "-d",
            "--name",
            database,
            "--network",
            prefix,
            "--network-alias",
            "postgres",
            "--env-file",
            str(env_file),
            "-v",
            f"{password_file}:/test-password:ro",
            "-p",
            "127.0.0.1::5432",
            "docker.io/library/postgres:18.7",
        )
        # The temporary server that runs init scripts accepts Unix sockets only.
        # Wait for the TCP listener used by the BDS schema installer.
        wait_until(lambda: command("exec", database, "pg_isready", "-h", "127.0.0.1", "-U", "xian"))
        db_port = port(database, "5432/tcp")
        asyncio.run(seed_database(db_port, password_file, directory / "spool"))
        command(
            "exec",
            "-i",
            "-e",
            "PGHOST=localhost",
            "-e",
            "PGPORT=5432",
            "-e",
            "PGDATABASE=xian",
            "-e",
            "PGUSER=xian",
            "-e",
            "XIAN_BDS_PASSWORD_FILE=/test-password",
            "-e",
            "XIAN_POSTGRAPHILE_USER=xian_graphql",
            "-e",
            f"XIAN_POSTGRAPHILE_PASSWORD={password}",
            database,
            "bash",
            input=(ROOT / "docker/postgres/init-postgraphile-role.sh").read_text(),
        )
        env_file.write_text(
            f"PGUSER=xian_graphql\nPGPASSWORD={password}\nPGDATABASE=xian\n"
            "GRAPHILE_ENV=production\nPOSTGRAPHILE_ENFORCE_QUERY_LIMITS=1\n"
            "POSTGRAPHILE_REQUIRE_READY=0\n"  # Isolated fixture with no node.
        )
        command(
            "run",
            "-d",
            "--name",
            server,
            "--network",
            prefix,
            "--env-file",
            str(env_file),
            "-p",
            "127.0.0.1::5000",
            IMAGE,
            "/usr/src/app/start-postgraphile.sh",
        )
        url = f"http://127.0.0.1:{port(server, '5000/tcp')}/graphql"
        wait_until(lambda: graphql(url, "{ __typename }"))
        yield {
            "url": url,
            "database": database,
            "server": server,
            "network": prefix,
            "env_file": env_file,
        }
    finally:
        for container in (server, database):
            subprocess.run([container_runtime(), "rm", "-f", "-v", container], capture_output=True)
        subprocess.run([container_runtime(), "network", "rm", prefix], capture_output=True)


def test_native_ids_json_and_cursor_pagination(native_graphql):
    url = native_graphql["url"]
    first = graphql(
        url,
        """{
      allEvents(first: 1, orderBy: ROW_ID_ASC) {
        edges { cursor node { id rowId data transactionByTxHash { blockHeight } } }
        pageInfo { hasNextPage }
      }
    }""",
    )["allEvents"]
    node = first["edges"][0]["node"]
    assert node["rowId"] == "9007199254740993"
    assert node["id"] != node["rowId"]
    assert node["data"] == {"amount": {"__fixed__": "1.5"}}
    assert node["transactionByTxHash"] == {"blockHeight": "1"}
    assert first["pageInfo"]["hasNextPage"] is True
    second = graphql(
        url,
        """query Next($cursor: Cursor!) {
      allEvents(first: 1, after: $cursor, orderBy: ROW_ID_ASC) { nodes { rowId } }
    }""",
        {"cursor": first["edges"][0]["cursor"]},
    )
    assert second["allEvents"]["nodes"] == [{"rowId": "9007199254740994"}]
    filtered = graphql(
        url,
        """query ToAddress($to: String!) {
      allEvents(first: 10, filter: {dataIndexed: {contains: {to: $to}}}) { nodes { rowId } }
    }""",
        {"to": "bob"},
    )
    assert filtered["allEvents"]["nodes"] == [{"rowId": "9007199254740993"}]


def test_sdk_event_queries_execute_with_precise_after_id(native_graphql):
    from xian_py import XianAsync

    async def events():
        async with XianAsync(native_graphql["url"], chain_id="fixture") as client:
            first = await client._graphql_list_events(
                "currency", "Transfer", limit=1, offset=0, after_id=None
            )
            following = await client._graphql_list_events(
                "currency", "Transfer", limit=2, offset=0, after_id=9007199254740993
            )
            by_tx = await client._graphql_get_events_for_tx("tx-1")
            return first, following, by_tx

    first, following, by_tx = asyncio.run(events())
    assert first[0].id == 9007199254740994
    assert [item.id for item in following] == [9007199254740994]
    assert len(by_tx) == 6
    assert first[0].block_height == 1
    assert first[0].data == {"amount": {"__fixed__": "2.5"}}


def test_catalog_filter_state_relations_and_aggregates(native_graphql):
    result = graphql(
        native_graphql["url"],
        """{
      allContracts(first: 10, condition: {xsc001: true}) { nodes { name } }
      allStates(first: 10, filter: {key: {endsWith: ".balances:bob"}}) { nodes { value } }
      transactionByHash(hash: "tx-1") {
        stateChangesByTxHash(first: 10) { nodes { newValue transactionByTxHash { blockHeight } } }
      }
      allRewards(first: 10, condition: {type: "developer", recipientKey: "alice"}) {
        aggregates { sum { value } }
      }
    }""",
    )
    assert result["allContracts"]["nodes"] == [{"name": "currency"}]
    assert result["allStates"]["nodes"] == [{"value": {"__fixed__": "1.5"}}]
    assert result["transactionByHash"]["stateChangesByTxHash"]["nodes"] == [
        {"newValue": {"__fixed__": "1.5"}, "transactionByTxHash": {"blockHeight": "1"}}
    ]
    assert result["allRewards"]["aggregates"]["sum"]["value"] == "2.5"


def test_readonly_schema_and_request_limit(native_graphql):
    url = native_graphql["url"]
    assert (
        graphql(url, "{ __schema { mutationType { name } } }")["__schema"]["mutationType"] is None
    )
    with urlopen(url.replace("/graphql", "/graphiql"), timeout=5) as response:
        assert response.status == 200
    with pytest.raises(HTTPError) as error:
        graphql(url, "#" + "x" * 1048576 + "\n{ __typename }")
    assert error.value.code == 413
    permissions = command(
        "exec",
        native_graphql["database"],
        "psql",
        "-U",
        "xian",
        "-d",
        "xian",
        "-Atc",
        "SELECT has_table_privilege('xian_graphql', 'events', 'SELECT'), "
        "has_table_privilege('xian_graphql', 'events', 'INSERT')",
    )
    assert permissions == "t|f"


def test_dex_market_and_bounded_candle_page(native_graphql):
    result = graphql(
        native_graphql["url"],
        """{
          dexMarket(tokenA: "currency", tokenB: "con_a") {
            pairId token0 token1 indexedHeight
            latestReserves { reserve0 reserve1 blockHeight }
            stats24H { tradeCount volumeToken0 volumeToken1 }
            trades(first: 1) { nodes { eventId txHash amount0In amount1Out } }
            candles(intervalSeconds: 300, pageSize: 1, before: "2026-01-01T00:15:00Z") {
              indexedHeight nextBefore
              items { open close tradeCount }
            }
          }
        }""",
    )["dexMarket"]
    assert (result["pairId"], result["token0"], result["token1"]) == ("1", "con_a", "currency")
    assert result["trades"]["nodes"] == [
        {"eventId": "9007199254740997", "txHash": "tx-1", "amount0In": "2", "amount1Out": "6"}
    ]
    candles = result["candles"]
    assert result["indexedHeight"] == candles["indexedHeight"] == "2"
    assert result["latestReserves"] == {"reserve0": "20", "reserve1": "30", "blockHeight": "1"}
    assert result["stats24H"] == {"tradeCount": "2", "volumeToken0": "4", "volumeToken1": "10"}
    assert candles["nextBefore"].startswith("2026-01-01T00:05:00")
    assert candles["items"][0]["tradeCount"] == "1"
    assert float(candles["items"][0]["open"]) == float(candles["items"][0]["close"]) == 3


def test_market_history_sdk_paginates_fills_and_candles_independently(native_graphql):
    from xian_py import XianAsync, XianClientConfig

    async def pages():
        config = XianClientConfig(graphql_url=native_graphql["url"])
        async with XianAsync("http://127.0.0.1:26657", chain_id="fixture", config=config) as client:
            first = await client.get_dex_market_history(
                "currency", "con_a", first=1, interval_seconds=300, candle_limit=1
            )
            assert first is not None
            older = await client.get_dex_market_history(
                "con_a",
                "currency",
                first=1,
                after=first.next_after,
                interval_seconds=300,
                candle_limit=1,
                candle_before=first.candles.next_before,
            )
            assert older is not None
            return first, older

    first, older = asyncio.run(pages())
    assert [first.trades[0].event_id, older.trades[0].event_id] == [
        9007199254740997,
        9007199254740996,
    ]
    assert float(first.candles.items[0].close) == 3
    assert float(older.candles.items[0].close) == 2
    assert older.candles.next_before is None
    assert older.next_after is None


@pytest.mark.parametrize(
    ("query", "variables"),
    [
        ("{ allEvents { nodes { rowId } } }", {}),
        ("query Events($n: Int!) { allEvents(first: $n) { nodes { rowId } } }", {"n": 1001}),
        (
            "{ allBlocks(first: 1000) { nodes { "
            "transactionsByBlockHeight(first: 1000) { nodes { hash } } } } }",
            {},
        ),
        (
            "{ allEvents(first: 1000) { ...Expensive } } "
            "fragment Expensive on EventConnection { "
            "nodes { transactionByTxHash { eventsByTxHash(first: 1000) { totalCount } } } }",
            {},
        ),
        # The schema answers each copy with 70 KB. 2,000 of them ended the process.
        pytest.param(
            "{" + " ".join(f"a{i}: __schema {{ ...Types }}" for i in range(100)) + "} "
            "fragment Types on __Schema { types { fields { type { fields { name } } } } }",
            {},
            id="introspection",
        ),
    ],
)
def test_public_queries_enforce_operation_limits(native_graphql, query, variables):
    request = Request(
        native_graphql["url"],
        data=json.dumps({"query": query, "variables": variables}).encode(),
        headers={"Content-Type": "application/json"},
    )
    try:
        response = urlopen(request, timeout=10)
    except HTTPError as error:
        response = error
    with response:
        result = json.load(response)
    assert result["errors"][0]["extensions"]["code"] == "QUERY_LIMIT", result


def test_public_answer_size_is_limited(native_graphql):
    """Few fields can repeat a large text column often enough to exhaust the server."""
    command(
        "exec",
        native_graphql["database"],
        "psql",
        "-U",
        "xian",
        "-d",
        "xian",
        "-c",
        "INSERT INTO contracts"
        "(name, last_tx_hash, submitted_at_block, submitted_at, source, xsc001)"
        " SELECT 'con_large_' || n, 'tx-1', 1, '2026-01-01Z', repeat('x', 1000000), false"
        " FROM generate_series(1, 4) n",
    )

    def answer(copies):
        fields = " ".join(f"a{index}: source" for index in range(copies))
        query = (
            f"{{ allContracts(first: 4, condition: {{xsc001: false}}) {{ nodes {{ {fields} }} }} }}"
        )
        request = Request(
            native_graphql["url"],
            data=json.dumps({"query": query}).encode(),
            headers={"Content-Type": "application/json"},
        )
        try:
            with urlopen(request, timeout=30) as response:
                return response.read()
        except HTTPError as error:
            return error.read()

    allowed = answer(8)
    assert 32_000_000 < len(allowed) < 32 * 1024 * 1024
    assert "errors" not in json.loads(allowed)
    refused = json.loads(answer(9))
    assert refused.get("data") is None
    assert [error["extensions"]["code"] for error in refused["errors"]] == ["QUERY_LIMIT"]


def test_public_schema_introspection_stays_available(native_graphql):
    """The query of GraphiQL and code generators, in the longest form they send."""
    script = (
        'import { getIntrospectionQuery } from "postgraphile/graphql";'
        "process.stdout.write(getIntrospectionQuery({ specifiedByUrl: true, oneOf: true,"
        " directiveIsRepeatable: true, schemaDescription: true, inputValueDeprecation: true }));"
    )
    query = command("exec", native_graphql["server"], "node", "--input-type=module", "-e", script)
    assert graphql(native_graphql["url"], query)["__schema"]["queryType"]["name"] == "Query"


def is_query_literal(node):
    import ast

    return (
        isinstance(node, ast.Assign)
        and isinstance(node.value, (ast.Constant, ast.JoinedStr))
        and any(isinstance(target, ast.Name) and target.id == "query" for target in node.targets)
    )


def query_documents(path):
    """Read actual consumer query literals, including their shared field fragments."""
    import ast

    tree = ast.parse(path.read_text())
    constants = {
        node.targets[0].id: node.value.value
        for node in tree.body
        if isinstance(node, ast.Assign)
        and isinstance(node.targets[0], ast.Name)
        and isinstance(node.value, ast.Constant)
        and isinstance(node.value.value, str)
    }
    yield from scope_documents(tree, constants)


def scope_documents(scope, constants):
    """The SDK appends the same fragment to all query variants in a method."""
    import ast

    pending = list(ast.iter_child_nodes(scope))
    queries = []
    suffix = ""
    for node in pending:
        if isinstance(node, (ast.AsyncFunctionDef, ast.FunctionDef, ast.ClassDef)):
            yield from scope_documents(node, constants)
            continue
        pending.extend(ast.iter_child_nodes(node))
        if is_query_literal(node):
            queries.append(render_query(node.value, constants))
        match node:
            case ast.BinOp(ast.Name("query"), ast.Add(), ast.Name(name)):
                suffix = constants[name]
            case ast.AugAssign(ast.Name("query"), ast.Add(), ast.Name(name)):
                suffix = constants[name]
    for query in queries:
        yield query + suffix


def render_query(value, constants):
    import ast

    if isinstance(value, ast.Constant):
        return value.value
    assert isinstance(value, ast.JoinedStr), ast.dump(value)
    return "".join(
        part.value if isinstance(part, ast.Constant) else constants[part.value.id]
        for part in value.values
    )


def workspace_documents():
    paths = [
        ROOT.parent / "xian-py/src/xian_py/xian_async.py",
        ROOT.parent / "xian-mcp-server/xian_server.py",
    ]
    documents = []
    for path in paths:
        if path.exists():
            documents.extend(
                {"source": str(path), "query": query} for query in query_documents(path)
            )
    bot = ROOT.parent / "xian-tg-bot"
    for path in sorted(bot.glob("plg/*/res/*.gql")):
        documents.append({"source": str(path), "query": path.read_text()})
    docs = ROOT.parent / "xian-docs-web/api/graphql.md"
    if docs.exists():
        documents.extend(
            {"source": str(docs), "query": query}
            for query in re.findall(r"```graphql\n(.*?)```", docs.read_text(), re.DOTALL)
        )
    return documents


def test_workspace_query_documents_validate(native_graphql):
    script = """
      import {
        buildClientSchema, getIntrospectionQuery, parse, validate,
      } from 'postgraphile/graphql';
      let input = '';
      for await (const chunk of process.stdin) input += chunk;
      const documents = JSON.parse(input);
      const response = await fetch('http://127.0.0.1:5000/graphql', {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({query: getIntrospectionQuery()}),
      });
      const {data} = await response.json();
      const schema = buildClientSchema(data);
      const failures = documents.flatMap(({source, query}) =>
        validate(schema, parse(query)).map(error => `${source}: ${error.message}`));
      console.log(JSON.stringify({documents: documents.length, failures}));
    """
    result = json.loads(
        command(
            "exec",
            "-i",
            native_graphql["server"],
            "node",
            "--input-type=module",
            "-e",
            script,
            input=json.dumps(workspace_documents()),
        )
    )
    assert result["documents"] >= 3
    assert result["failures"] == []


@pytest.mark.parametrize("rpc", [(), ("-e", "POSTGRAPHILE_RPC_URL=")])
def test_public_image_requires_the_rpc_of_its_node(rpc):
    connection = "POSTGRAPHILE_CONNECTION=postgres://xian_graphql@127.0.0.1:1/xian"
    result = subprocess.run(
        [container_runtime(), "run", "--rm", "-e", connection, *rpc, IMAGE],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 1
    message = "POSTGRAPHILE_RPC_URL must be set to the RPC of the node"
    assert result.stderr.splitlines()[-1] == message


def test_public_image_fails_closed_before_node_startup(native_graphql):
    """Existing tables must never cause the public launcher to use the private CLI."""
    network = native_graphql["network"]
    container = command(
        "run",
        "-d",
        "--network",
        network,
        "--env-file",
        native_graphql["env_file"],
        "-e",
        "POSTGRAPHILE_REQUIRE_READY=1",
        "-e",
        "POSTGRAPHILE_RPC_URL=http://127.0.0.1:1",
        "-p",
        "127.0.0.1::5000",
        IMAGE,
    )
    try:
        url = f"http://127.0.0.1:{port(container, '5000/tcp')}"

        def unavailable(path):
            with pytest.raises(HTTPError) as error:
                urlopen(url + path, timeout=5)
            assert error.value.code == 503
            assert error.value.headers["Cache-Control"] == "no-store"
            assert json.load(error.value) == {"errors": [{"message": "Index unavailable"}]}

        wait_until(lambda: unavailable("/readyz"))
        unavailable("/graphql")
        unavailable("/graphiql")
    finally:
        command("rm", "-f", container)
