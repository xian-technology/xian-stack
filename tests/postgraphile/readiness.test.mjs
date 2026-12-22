import assert from "node:assert/strict";
import { once } from "node:events";
import { readFileSync } from "node:fs";
import { createServer } from "node:http";
import { test } from "node:test";

import {
  matchesTip,
  sharedProbe,
  createProxy,
  probeReader,
} from "../../docker/postgraphile/readiness.mjs";

// The version that the BDS of the sibling checkout reports, never a copy of it.
const bdsSql = new URL("../../../xian-abci/src/xian/services/bds/sql.py", import.meta.url);
const schema = Number(readFileSync(bdsSql, "utf8").match(/^SCHEMA_VERSION = (\d+)$/m)[1]);
const hash = "1b".repeat(32);
const genesis = "5a".repeat(32);
const probe = "ef".repeat(16);
const ready = {
  ready: true,
  height: 7,
  chain_id: "local",
  block_hash: hash,
  schema_version: schema,
  genesis_sha256: genesis,
  probe,
};
const sync = {
  catching_up: false,
  latest_block_height: "7",
  latest_block_hash: hash.toUpperCase(),
};
const status = { node_info: { network: "local" }, sync_info: sync };

test("only a fresh verified index at the exact RPC tip is eligible", () => {
  const match = (changes = {}, rpc = status, pin = genesis) =>
    matchesTip({ ...ready, ...changes }, rpc, probe, pin);
  assert.equal(match(), true);
  assert.equal(match({}, status, undefined), true);
  for (const change of [
    { ready: false },
    { ready: 1 },
    { chain_id: "another" },
    { schema_version: schema - 1 },
    { schema_version: schema + 1 },
    { genesis_sha256: "" },
    { genesis_sha256: hash },
    { block_hash: genesis },
    { height: null },
    { height: "7" },
    { height: 6 },
    { height: 8 },
    { probe: "stale" },
  ])
    assert.equal(match(change), false, JSON.stringify(change));
  for (const change of [
    { catching_up: true },
    { catching_up: undefined },
    { latest_block_height: null },
    { latest_block_hash: 3 },
    { latest_block_hash: null },
    { latest_block_height: "07" },
  ])
    assert.equal(match({}, { ...status, sync_info: { ...sync, ...change } }), false);
  assert.equal(match({}, {}), false);
  assert.equal(matchesTip(null, null, probe), false);
});

test("in-flight probes coalesce, completed successes never mask failure", async () => {
  let calls = 0;
  const check = sharedProbe(async () => ++calls === 1);
  assert.deepEqual(await Promise.all([check(), check(), check()]), [true, true, true]);
  assert.equal(await check(), false);
  assert.equal(calls, 2);
});

test("a late success or rejected probe is unavailable and cannot leak into recovery", async () => {
  let count = 0;
  const check = sharedProbe(async () => {
    count++;
    if (count === 1) await new Promise((resolve) => setTimeout(resolve, 50));
    if (count === 2) throw Error("database credentials");
    return true;
  }, 10);
  assert.equal(await check(), false);
  assert.equal(await check(), false);
  assert.equal(await check(), true);
});

async function listen(t, server) {
  server.listen(0, "127.0.0.1");
  await once(server, "listening");
  t.after(() => server.close());
  return "http://127.0.0.1:" + server.address().port;
}

test("all public requests fail closed and recovery requires another probe", async (t) => {
  let allowed = false;
  let calls = 0;
  const upstream = createServer((_req, res) => {
    calls++;
    res.end("forwarded");
  });
  const url = await listen(
    t,
    createProxy(async () => allowed, upstream),
  );
  assert.equal(upstream.listening, false);
  for (const path of ["/graphql", "/graphiql", "/graphql?query=foo", "/readyz", "/"]) {
    const response = await fetch(url + path);
    assert.equal(response.status, 503);
    assert.equal(response.headers.get("cache-control"), "no-store");
  }
  assert.equal(calls, 0);
  allowed = true;
  assert.equal((await fetch(url + "/readyz")).status, 200);
  assert.equal(await (await fetch(url + "/graphql", { method: "POST" })).text(), "forwarded");
  allowed = false;
  assert.equal((await fetch(url + "/graphql")).status, 503);
  assert.equal(calls, 1);
});

test("the SQL session stays open for the exact ABCI challenge, even across faults", async (t) => {
  let tag;
  let active = false;
  let fault = "";
  const client = {
    on(_event, cb) {
      this.error = cb;
    },
    off() {},
    query: async ({ text, values }) => {
      if (fault === "interrupt") client.error();
      if (text.startsWith("RESET")) active = false;
      else {
        tag = values[0];
        active = true;
      }
      return { rows: [{ readable: fault !== "schema" }] };
    },
    release: () => assert.equal(active, false),
  };
  const rpc = await listen(
    t,
    createServer((req, res) => {
      if (req.url === "/status") return res.end(JSON.stringify({ result: status }));
      assert.equal(active, true);
      const path = JSON.parse(new URL(req.url, "http://localhost").searchParams.get("path"));
      const token = path.split("/").at(-1);
      assert.match(token, /^[a-f0-9]{32}$/);
      assert.equal(path, "/bds_readiness/" + token);
      assert.equal(tag, "xian-graphql-" + token);
      const value = Buffer.from(JSON.stringify({ ...ready, probe: token })).toString("base64");
      const code = fault === "abci" ? 1 : 0;
      if (fault === "http") res.writeHead(500);
      res.end(JSON.stringify({ result: { response: { code, value } } }));
    }),
  );
  const check = sharedProbe((signal) =>
    probeReader({ connect: async () => client }, rpc, genesis, signal),
  );
  assert.equal(await check(), true);
  const old = tag;
  for (fault of ["abci", "http", "schema", "interrupt"]) {
    assert.equal(await check(), false);
    assert.equal(active, false);
    assert.notEqual(tag, old);
  }
});

test("the proxy checks readiness after receiving the body and enforces the byte cap", async (t) => {
  const upstream = createServer(async (req, res) => {
    let payload = "";
    for await (const chunk of req) payload += chunk;
    res.end(payload);
  });
  const url = await listen(
    t,
    createProxy(async () => true, upstream, 4),
  );
  const post = (body) => fetch(url + "/graphql", { method: "POST", body });
  assert.equal(await (await post("1234")).text(), "1234");
  assert.equal((await post("12345")).status, 413);
});

test("a failing provider cannot forward requests", async (t) => {
  const upstream = createServer((_req, res) => res.end("should not run"));
  const url = await listen(
    t,
    createProxy(async () => {
      throw Error("offline");
    }, upstream),
  );
  assert.equal((await fetch(url + "/graphql")).status, 503);
});

test("a block transition allows one new challenge and never accepts continuing lag", async (t) => {
  const tokens = new Set();
  let caughtUp = true;
  const rpc = await listen(
    t,
    createServer((req, res) => {
      if (req.url === "/status") return res.end(JSON.stringify({ result: status }));
      const path = JSON.parse(new URL(req.url, "http://localhost").searchParams.get("path"));
      const token = path.split("/").at(-1);
      tokens.add(token);
      const response =
        caughtUp && tokens.size === 2 ? { ...ready, probe: token } : { ready: false };
      const value = Buffer.from(JSON.stringify(response)).toString("base64");
      res.end(JSON.stringify({ result: { response: { code: 0, value } } }));
    }),
  );
  let dropped;
  const pool = {
    connect: async () => ({
      on() {},
      off() {},
      query: async () => ({ rows: [{ readable: true }] }),
      release: (discard) => {
        dropped = discard;
      },
    }),
  };
  const check = sharedProbe((signal) => probeReader(pool, rpc, genesis, signal));
  assert.equal(await check(), true);
  assert.equal(tokens.size, 2);
  assert.equal(dropped, false);
  caughtUp = false;
  assert.equal(await check(), false);
  assert.equal(tokens.size, 4);
});

test("a broken reader cannot be returned to the pool", async () => {
  let dropped;
  const pool = {
    connect: async () => ({
      on() {},
      off() {},
      query: async () => {
        throw Error("database down");
      },
      release: (discard) => {
        dropped = discard;
      },
    }),
  };
  const check = sharedProbe((signal) => probeReader(pool, "http://localhost", genesis, signal));
  assert.equal(await check(), false);
  assert.equal(dropped, true);
});
