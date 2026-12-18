import { randomBytes } from "node:crypto";
import { createServer } from "node:http";
import { Readable } from "node:stream";
import { setTimeout as sleep } from "node:timers/promises";

const REQUIRED_TABLES = (process.env.POSTGRAPHILE_REQUIRED_TABLES || "blocks,bds_meta")
  .split(",")
  .map((table) => table.trim())
  .filter(Boolean);
const HEX_64 = /^[a-f0-9]{64}$/i;
const PROBE_TIMEOUT_MS = 1500;

function sameBlock(index, sync) {
  return (
    sync?.catching_up === false &&
    Number.isSafeInteger(index.height) &&
    index.height > 0 &&
    String(index.height) === sync.latest_block_height &&
    typeof index.block_hash === "string" &&
    HEX_64.test(index.block_hash) &&
    typeof sync.latest_block_hash === "string" &&
    index.block_hash.toUpperCase() === sync.latest_block_hash.toUpperCase()
  );
}

export function matchesTip(index, status, probe, genesis) {
  return (
    index?.ready === true &&
    index.probe === probe &&
    index.schema_version === 10 &&
    typeof index.genesis_sha256 === "string" &&
    HEX_64.test(index.genesis_sha256) &&
    (!genesis || index.genesis_sha256 === genesis) &&
    typeof index.chain_id === "string" &&
    index.chain_id.length > 0 &&
    index.chain_id === status?.node_info?.network &&
    sameBlock(index, status.sync_info)
  );
}

async function rpcGet(rpc, path, signal) {
  const response = await fetch(new URL(path, rpc), {
    signal,
    redirect: "error",
    cache: "no-store",
  });
  if (!response.ok) throw Error("RPC unavailable");
  const payload = await response.json();
  if (payload.error) throw Error("RPC failed");
  return payload.result;
}

async function readIndex(rpc, probe, signal) {
  const path = encodeURIComponent(JSON.stringify("/bds_readiness/" + probe));
  const result = await rpcGet(rpc, "/abci_query?path=" + path, signal);
  const { code, value } = result.response;
  if (code !== 0 || !value) throw Error("Index unavailable");
  return JSON.parse(Buffer.from(value, "base64").toString("utf8"));
}

async function challenge(client, rpc, genesis, signal) {
  const probe = randomBytes(16).toString("hex");
  signal.throwIfAborted();
  // Only the BDS worker's database can see this live GraphQL reader.
  const result = await client.query({
    text: `SELECT set_config('application_name', $1, false),
      NOT EXISTS (
        SELECT FROM unnest($2::text[]) AS required(name)
        WHERE has_table_privilege(to_regclass(format('public.%I', name)), 'SELECT') IS NOT TRUE
      ) AS readable`,
    values: ["xian-graphql-" + probe, REQUIRED_TABLES],
    query_timeout: 1000,
  });
  if (result.rows[0].readable !== true) return false;
  const [index, status] = await Promise.all([
    readIndex(rpc, probe, signal),
    rpcGet(rpc, "/status", signal),
  ]);
  // The committed block may still be publishing. Never reuse either RPC response.
  if (index?.ready === false && status?.sync_info?.catching_up === false) return null;
  return matchesTip(index, status, probe, genesis);
}

export async function probeReader(pool, rpc, genesis, signal) {
  const client = await pool.connect();
  let discard = false;
  const onError = () => {
    discard = true;
  };
  client.on("error", onError);
  try {
    let verified = await challenge(client, rpc, genesis, signal);
    if (verified === null && !discard) {
      await sleep(100, undefined, { signal });
      verified = await challenge(client, rpc, genesis, signal);
    }
    return !discard && verified === true;
  } finally {
    try {
      await client.query({ text: "RESET application_name", query_timeout: 1000 });
    } catch (error) {
      discard = true;
      throw error;
    } finally {
      client.off("error", onError);
      client.release(discard);
    }
  }
}

async function boundedProbe(run, timeout) {
  const start = performance.now();
  const controller = new AbortController();
  let timer;
  const expired = new Promise((resolve) => {
    timer = setTimeout(() => {
      controller.abort();
      resolve(false);
    }, timeout);
  });
  try {
    const ready = await Promise.race([run(controller.signal), expired]);
    return ready === true && performance.now() - start < timeout;
  } catch {
    return false;
  } finally {
    clearTimeout(timer);
  }
}

// Coalesce concurrent checks, never reuse the last success after it finishes.
export function sharedProbe(run, timeout = PROBE_TIMEOUT_MS) {
  let pending;
  return () =>
    (pending ??= boundedProbe(run, timeout).finally(() => {
      pending = undefined;
    }));
}

// Do not authorize a slow upload on the strength of a probe made at header arrival.
async function readPost(req, limit) {
  const chunks = [];
  let size = 0;
  for await (const chunk of req.iterator({ destroyOnReturn: false })) {
    size += chunk.length;
    if (size > limit) return null;
    chunks.push(chunk);
  }
  const { headers, method, url, httpVersionMajor, httpVersionMinor, socket } = req;
  return Object.assign(Readable.from(chunks), {
    headers,
    method,
    url,
    httpVersionMajor,
    httpVersionMinor,
    socket,
  });
}

export function createProxy(isReady, upstream, maxBodyBytes = 1048576) {
  return createServer(async (req, res) => {
    res.setHeader("Cache-Control", "no-store");
    let request = req;
    let allowed = false;
    try {
      if (req.method === "POST") {
        request = await readPost(req, maxBodyBytes);
        if (!request) {
          res.writeHead(413, { Connection: "close" });
          res.end();
          return;
        }
      }
      allowed = await isReady();
    } catch {
      // A broken readiness provider must never fall through to Grafserv.
    }
    if (allowed !== true) {
      res.writeHead(503, { "Retry-After": "1", "Content-Type": "application/json" });
      res.end('{"errors":[{"message":"Index unavailable"}]}');
      return;
    }
    if (req.url === "/readyz") {
      res.writeHead(200, { "Content-Type": "application/json" });
      res.end('{"ready":true}');
      return;
    }
    // Grafserv is an in-process upstream. It never binds a second port.
    upstream.emit("request", request, res);
  });
}
