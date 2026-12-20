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

The DEX-automation launcher retains bounded stdout and stderr under
`.artifacts/dex-automation/dex-automation.log`. Its capture process owns the
service process group and drains shutdown output. Defaults are seven days,
50 MiB segments and 250 MiB total, configurable with
`XIAN_SERVICE_LOG_RETENTION_DAYS`, `XIAN_SERVICE_LOG_MAX_FILE_MB` and
`XIAN_SERVICE_LOG_MAX_TOTAL_MB`. Limits must be positive and total must cover one
segment. Capture locks prevent concurrent writers to the same file.

Capture rotates hourly or at the size limit, checks idle cleanup every five
minutes, and retains at most 512 archived segments. Age is measured from a
segment's last write, so the retention allowance is up to one segment hour plus
five minutes beyond seven days. Size pressure can remove entries earlier. Only
the active file and its numbered archives belong to this policy; configuration,
wallets, state and incident exports are untouched. The total reserves one active
segment allowance. Stack-managed services do not impose host-wide journald
settings; native systemd deployments need their own scoped journal policy.
