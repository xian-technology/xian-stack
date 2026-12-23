# Runtime limits

Apply memory, process and file descriptor limits to the node at the host
or container boundary. Process memory varies with the host and allocator,
so it cannot determine whether a transaction is valid.

## Native localnet

Each validator runs a Malachite node process and a Python application process.
Allow for both when sizing the host. The five-validator qualification suite
also launches a disposable PostgreSQL container. The supervisor captures
`app.log` and `node.log` under each validator home. Check available disk
space before a long soak run and treat the entire home as private.

For Linux installation and service management, see the
[Malachite deployment role](../../xian-deploy/roles/xian_malachite/README.md).

## Operational logs

Stack-managed services do not impose host-wide journald settings; native systemd
deployments need their own scoped journal policy.
