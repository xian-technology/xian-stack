import { createServer } from "node:http";
import pg from "pg";
import { postgraphile } from "postgraphile";
import { makePgService } from "postgraphile/adaptors/pg";
import { grafserv } from "postgraphile/grafserv/node";
import preset from "./graphile.config.mjs";
import { createProxy, probeReader, sharedProbe } from "./readiness.mjs";

if (!process.env.POSTGRAPHILE_RPC_URL) {
  console.error("POSTGRAPHILE_RPC_URL must be set to the RPC of the node");
  process.exit(1);
}
const rpc = new URL(process.env.POSTGRAPHILE_RPC_URL);
const genesis = process.env.POSTGRAPHILE_GENESIS_SHA256 || "";
const pool = new pg.Pool({
  connectionString: process.env.POSTGRAPHILE_CONNECTION,
  connectionTimeoutMillis: 1000,
});
pool.on("error", () => console.error("GraphQL database connection interrupted"));

const upstream = createServer();
const check = sharedProbe((signal) => probeReader(pool, rpc, genesis, signal));
let building = false;
let serving = false;

async function buildSchema() {
  building = true;
  let instance;
  try {
    instance = postgraphile({
      extends: [preset],
      pgServices: [makePgService({ pool, schemas: ["public"], pubsub: false })],
    });
    await instance.getSchema();
    await instance.createServ(grafserv).addTo(upstream, false);
    serving = true;
  } catch {
    console.error("GraphQL schema unavailable, retrying on next verified request");
    upstream.removeAllListeners("request");
    try {
      await instance?.release();
    } catch {
      /* already unavailable */
    }
  } finally {
    building = false;
  }
}

async function ready() {
  if (building || !(await check())) return false;
  if (serving) return true;
  // Never reuse a success from before schema generation.
  if (!building) void buildSchema();
  return false;
}

const proxy = createProxy(ready, upstream, preset.grafserv.maxRequestLength);
proxy.listen(
  Number(process.env.POSTGRAPHILE_PORT || 5000),
  process.env.POSTGRAPHILE_HOST || "0.0.0.0",
);
