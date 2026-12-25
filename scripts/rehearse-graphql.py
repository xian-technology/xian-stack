"""Rehearse the public image against a disposable native five-validator network."""

import argparse
import asyncio
import json
import os
import secrets
import socket
import sys
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

import aiohttp
import asyncpg
from localnet_chain_checks import (
    STACK,
    agreement,
    broadcast,
    command,
    height,
    prepared,
    query,
    receipt,
    require,
    wait_height,
)
from localnet_malachite_e2e import MalachiteE2EMixin
from xian.node_setup import genesis_sha256

TIP = "{ allBlocks(first: 1, orderBy: HEIGHT_DESC) { nodes { height } } }"


class Rehearsal(MalachiteE2EMixin):
    def __init__(self, root, args):
        self.socket_home = self.output_dir = root
        self.network_path = root / "network.json"
        self.native = self.database = None
        self.args = args

    def extra_ports(self):
        # This standalone rehearsal starts neither an observer nor a private network.
        return ()

    def phases(self):
        # No suite phase runs here, so the network needs none of their accounts.
        return ()

    def read_network_nodes(self):
        self.nodes = [
            SimpleNamespace(index=node.index, moniker=node.name, rpc_url=node.rpc_url)
            for node in self.native.network.nodes
        ]


@asynccontextmanager
async def public_image(runner):
    db = runner.database
    password = secrets.token_hex(24)
    os.environ["XIAN_POSTGRAPHILE_PASSWORD"] = password
    await command(
        "docker",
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
        "XIAN_BDS_PASSWORD_FILE=/run/secrets/xian",
        "-e",
        "XIAN_POSTGRAPHILE_USER=xian_graphql",
        "-e",
        "XIAN_POSTGRAPHILE_PASSWORD",
        db.container,
        "bash",
        input=(STACK / "docker/postgres/init-postgraphile-role.sh").read_text(),
    )
    if sys.platform == "linux":
        host = "127.0.0.1"
        with socket.create_server((host, 0)) as available:
            port = available.getsockname()[1]
        network = [
            "--network",
            "host",
            "-e",
            "POSTGRAPHILE_HOST=" + host,
            "-e",
            f"POSTGRAPHILE_PORT={port}",
        ]
    else:
        host = "host.docker.internal"
        network = ["-p", "127.0.0.1::5000"]
    os.environ["POSTGRAPHILE_CONNECTION"] = (
        f"postgres://xian_graphql:{password}@{host}:{db.port}/xian"
    )
    rpc = runner.nodes[0].rpc_url.replace("127.0.0.1", host)
    genesis = genesis_sha256(json.loads(runner.genesis_path(None).read_bytes()))
    cid = await command(
        "docker",
        "run",
        "-d",
        *network,
        "-e",
        "POSTGRAPHILE_CONNECTION",
        "-e",
        "GRAPHILE_ENV=production",
        "-e",
        f"POSTGRAPHILE_RPC_URL={rpc}",
        "-e",
        f"POSTGRAPHILE_GENESIS_SHA256={genesis}",
        runner.args.image,
    )
    try:
        if sys.platform != "linux":
            port = (await command("docker", "port", cid, "5000")).split(":")[-1]
        yield f"http://127.0.0.1:{port}"
    finally:
        await command("docker", "rm", "-f", cid)


class PublicReads:
    def __init__(self, session, url):
        self.session = session
        self.url = url

    async def blocked(self, reason):
        for path in ("/readyz", "/graphql", "/graphiql"):
            url = self.url + path
            request = (
                self.session.post(url, json={"query": TIP})
                if path == "/graphql"
                else self.session.get(url)
            )
            async with request as response:
                require(response.status == 503, f"{reason} {path} returned {response.status}")
                require(response.headers.get("Cache-Control") == "no-store", "cacheable failure")
                require("data" not in await response.json(), "indexed data leaked")
        print(f"{reason} — 503 on all routes", flush=True)

    async def read(self, document=TIP, expected=200):
        # A block may commit between two successive HTTP calls.
        async with asyncio.timeout(45):
            while True:
                try:
                    async with self.session.post(
                        self.url + "/graphql", json={"query": document}
                    ) as res:
                        if res.status != 503:
                            result = await res.json()
                            require(res.status == expected, str(result))
                            return result
                except aiohttp.ClientConnectionError:
                    pass
                await asyncio.sleep(0.1)

    async def sample(self):
        # Record raw availability across block boundaries, without client retries.
        served = 0
        for _ in range(120):
            async with self.session.post(self.url + "/graphql", json={"query": TIP}) as res:
                result = await res.json()
                if res.status == 200:
                    require("data" in result and "errors" not in result, str(result))
                    served += 1
                else:
                    require(res.status == 503 and "data" not in result, str(result))
            await asyncio.sleep(0.05)
        print(f"Served {served}/120 reads during block production", flush=True)
        require(served > 0, "GraphQL never available during block production")

    async def recovered(self, minimum=1):
        tip = int((await self.read())["data"]["allBlocks"]["nodes"][0]["height"])
        require(tip >= minimum, "stale GraphQL result")
        print(f"GraphQL available at height {tip}", flush=True)


async def exercise(runner, session, public):
    node = runner.nodes[0]
    db = runner.database
    await public.recovered()
    await public.sample()
    result = await public.read("{allBlocks{nodes{height}}}", 400)
    require(result["errors"][0]["extensions"]["code"] == "QUERY_LIMIT", "missing operation limit")
    settings = dict(
        host="127.0.0.1", port=db.port, user="xian", password=db.password_file.read_text().strip()
    )
    async with asyncpg.create_pool(**settings, database="xian", min_size=1, max_size=2) as pool:
        require(
            await pool.fetchval("SELECT value FROM bds_meta WHERE key='schema_version'") == "11",
            "unexpected BDS schema",
        )
        # A live session in another database on the very same server cannot attest this index.
        token = secrets.token_hex(16)
        other = await asyncpg.connect(
            **settings,
            database="postgres",
            server_settings={"application_name": "xian-graphql-" + token},
        )
        try:
            require(
                await query(session, node, "/bds_readiness/" + token) == {"ready": False},
                "accepted the wrong database",
            )
        finally:
            await other.close()
        await pool.execute("REVOKE SELECT ON events FROM xian_graphql")
        await public.blocked("missing reader permission")
        await pool.execute("GRANT SELECT ON events TO xian_graphql")
        await public.recovered()
        for key, bad in [
            ("schema_version", "9"),
            ("genesis_sha256", "0" * 64),
        ]:
            original = await pool.fetchval("SELECT value FROM bds_meta WHERE key=$1", key)
            update = "UPDATE bds_meta SET value=$2 WHERE key=$1"
            await pool.execute(update, key, bad)
            try:
                await public.blocked(key)
            finally:
                await pool.execute(update, key, original)
            await public.recovered()
        # A SHARE lock permits reads but stalls the indexer's next block projection.
        async with pool.acquire() as connection, connection.transaction():
            await connection.execute("LOCK TABLE blocks IN SHARE MODE")
            target = await connection.fetchval("SELECT MAX(height) FROM blocks") + 2
            await wait_height(session, node, target, timeout=30)
            await public.blocked("live index lag")
        await public.recovered(target)

    await db.stop()
    await public.blocked("PostgreSQL offline")
    tx = prepared(
        runner,
        runner.founder_wallet,
        0,
        "currency",
        "transfer",
        {"to": runner.validator_wallets[0].public_key, "amount": 1},
        chi=500,
    )
    await broadcast(session, node, tx)
    committed = await receipt(session, node, tx)
    await db.restart()
    await public.recovered(int(committed["height"]))
    result = await public.read(
        f'{{transactionByHash(hash:"{tx.tx_hash.upper()}"){{hash success blockHeight}}}}'
    )
    record = result["data"]["transactionByHash"]
    require(
        record["success"]
        and record["hash"] == tx.tx_hash.upper()
        and int(record["blockHeight"]) == int(committed["height"]),
        "missing indexed transfer",
    )
    print("Transfer committed during outage matched GraphQL after catch-up", flush=True)
    await runner.stop_node_runtime(node)
    await public.blocked("RPC offline with readable database")
    await runner.start_node_runtime(
        session, node, target_height=await height(session, runner.nodes[1])
    )
    await public.recovered()
    report = await agreement(session, runner.nodes)
    print("Five validators agreed at heights", [check["height"] for check in report["checks"]])


def arguments(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True)
    parser.add_argument("--malachite-node-bin", type=Path)
    parser.add_argument("--port-offset", type=int, default=-9_900)
    parser.set_defaults(
        build=False,
        malachite_app_bin=None,
        bds_node_index=0,
        log_level="INFO",
        rpc_timeout_seconds=60,
    )
    return parser.parse_args(argv)


async def main():
    args = arguments()
    with tempfile.TemporaryDirectory(dir="/tmp") as directory:
        runner = Rehearsal(Path(directory), args)
        async with aiohttp.ClientSession() as session:
            try:
                await runner.bootstrap(session)
                await runner.await_validator_heights(session, 1)
                rates = [await query(session, n, "/get/chi_cost.S:value") for n in runner.nodes]
                require(rates == [500] * 5, f"unexpected chi rates {rates}")
                print("Verified 500 chi per XIAN on all five validators", flush=True)
                async with public_image(runner) as url:
                    await exercise(runner, session, PublicReads(session, url))
            finally:
                await runner._close_runtime()


if __name__ == "__main__":
    asyncio.run(main())
