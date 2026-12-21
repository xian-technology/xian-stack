# Monitoring

The stack publishes Prometheus rules, Grafana dashboards and example alert
routing in the signed `xian-monitoring.tar` asset. To package them locally,
run `python3 scripts/package_monitoring.py /absolute/output-directory`.

Use `prometheus/integrated.yml` as a starting point. Configure private scrape
targets for the application (9108), Malachite (26660) and node exporter (9100).
The application reports committed height and BDS health. The consensus
endpoint reports connected peers and local signing activity. Keep its scrape
job name `xian_malachite` and preserve the target labels on all nine signing
series. Enable the cadence rule only on networks
that produce blocks while idle. The peer thresholds assume a multi-node network.

For a host running the node, set `XIAN_PROMETHEUS_CONFIG` to a config file
with both metrics endpoints reachable from the Docker network. The example
uses `host.docker.internal`. On Linux the host gateway cannot access services
bound only to loopback. Use private addresses accessible to Prometheus and
restrict incoming connections to the monitoring network.

```bash
docker compose --profile monitoring -f docker-compose-monitoring.yml up -d
docker compose --profile monitoring -f docker-compose-monitoring.yml down
```

Prometheus and Grafana publish on loopback. Node exporter has read-only
access to the host filesystem and publishes no port.

Open [Grafana](http://127.0.0.1:3000/dashboards) and select the Xian folder.
Check [Prometheus targets](http://127.0.0.1:9090/targets) first if a panel
is empty. Xian Overview and Xian Shared Network need `XIAN_PERF_ENABLED=true`
on the application for block timings. Xian VM Runtime counts nodes reporting
those timings alongside VM nodes. Xian BDS Recovery needs an enabled indexer.
The alert kinds panel only has samples when BDS reports alerts.

The clock charts on Xian Shared Network show the kernel seen by node
exporter. On Docker Desktop this is the Linux VM. Monitor the validator
host directly when it runs outside that VM.

## Alerts

| Alert | Fires when | Severity |
| --- | --- | --- |
| `XianNodeInfoMissing` | A reachable `xian_abci` target omits node information or committed height for two minutes | critical |
| `XianBlockProductionStalled` | Committed height stops advancing for five minutes | critical |
| `XianValidatorNotSigning` | precommit lag exceeds ten heights for a minute while the local head advances | critical |
| `XianValidatorSignerUnavailable` | active validator lacks a signer session for one minute | critical |
| `XianValidatorSigningFailures` | active validator recorded a signing failure in the last five minutes | warning |
| `XianValidatorMetricsMissing` | live target lacks any of the nine signing metrics for two minutes | warning |
| `XianMalachiteSyncProlonged` | a node stays in catch-up for 15 minutes | warning |
| `XianValidatorSyncFlapping` | at least six catch-up transitions in 15 minutes with head movement and an active validator in that window | warning |
| `XianNoPeers` | 0 connected peers for 2 minutes | critical |
| `XianPeersLow` | fewer than 2 peers for 10 minutes | warning |
| `XianDiskSpaceCritical` / `XianDiskSpaceLow` | a real filesystem has less than 5% (5 min) / 15% (10 min) free | critical / warning |
| `XianDiskFillingUp` | under 25% free and empty within 24 hours at the 6-hour rate | warning |
| `XianNodeExporterDown` | node exporter is unreachable for two minutes | warning |
| `XianClockMetricsMissing` | a reachable exporter omits clock offset or sync status for two minutes | warning |
| `XianBdsAlertsPresent` | the same target reports active BDS alerts for five minutes | warning |
| `XianClockDrift` / `XianClockDriftCritical` | node-exporter's kernel clock offset beyond ±1 s for 5 minutes / ±5 s for 1 minute; peers refuse proposals timed more than 5 s ahead | warning / critical |
| `XianClockUnsynchronised` | the kernel reports the clock unsynchronised for 15 minutes | warning |
| `XianProtocolUpgradeUnsupported` | the schedule's next protocol upgrade is one this build does not implement, for 5 minutes | warning |
| `XianProtocolUpgradeImminent` | that unsupported upgrade activates within 10,000 blocks of the local head | critical |

The protocol alerts read Malachite's `xian_protocol`, `xian_protocol_upgrade_height`
and `xian_protocol_upgrade_supported` gauges (`/status` shows the same values in
`protocol_info`). A node without a release for the scheduled protocol stops after
the height before it, exits with code 86 and logs `protocol stop:`; its restart
policy restarts it into the same stop until the binary is upgraded. Install a
release that supports the protocol before the activation height, as described in
the docs site's node upgrade guide.

`./scripts/test-monitoring-rules.sh` (part of `make validate`) runs
`promtool check` and the unit tests in `prometheus/tests/`, and checks the
example Alertmanager file with `amtool`. Add a test case there with every rule
change.

## Investigate a validator alert

Open **Xian Shared Network** and compare the affected instance with its
peers. The target panels show individual processes, so one healthy endpoint
cannot hide a failed one. `XianMalachiteTargetDown` covers failed scrapes,
including a signer failure that stops the node.

| Metric on the Malachite target | Meaning |
| --- | --- |
| `xian_validator_head_height` | Last locally published height |
| `xian_validator_expected` | 1 at a positive height when the signer is active and the node is outside catch-up |
| `xian_validator_expected_since_height` | Baseline for the current period of active duty |
| `xian_validator_catching_up` | 1 during synchronization |
| `xian_validator_remote` | 1 for a remote signer |
| `xian_validator_session_up` | 1 for an available local signer or connected remote session, 0 for an unsigned replica |
| `xian_validator_last_prevote_height`, `xian_validator_last_precommit_height` | Highest successfully signed local vote of each type since startup, initially zero |
| `xian_validator_signing_failures_total` | Counter of operational signing errors since startup |

The lag rule measures blocks beyond the later of the last successful
precommit and the active-duty baseline. It clamps negative lag to zero.
An active validator starts with ten heights of grace after startup or
roster entry. Brief catch-up pauses alerts and preserves the baseline.
The local head must exceed the lowest head observed in the preceding
two minutes. On a slow chain, the alert can therefore resolve
between blocks. When the local head stops, use block progress and sync
alerts to investigate stalled finality. Replicas and validators outside
active duty have no lag series. Session and failure alerts are also gated
by `xian_validator_expected`. A counter increase between scrapes is visible
only if the process stays up long enough to export it.

Check signer logs and the authoritative signing journal before any handoff.
Never reset signing state to clear an alert. These measurements describe
local signing activity. They do not prove a vote reached peers, and a
missing signature in a quorum certificate cannot establish downtime.
Use these alerts for diagnosis only. They never trigger automatic penalties.

## Delivering Alerts With Alertmanager

Prometheus evaluates the rules and shows them on its Alerts page, but notifies
nobody until it has an Alertmanager. Nothing here points at an external
service; you supply the receivers.

1. Copy `alertmanager/alertmanager.example.yml` and replace the example
   webhook receivers with your own (`webhook_configs`, `email_configs`,
   `slack_configs`, `pagerduty_configs`, ...). Check it with
   `amtool check-config alertmanager.yml`.
2. Run Alertmanager on the monitoring network, for example in a compose file
   of your own next to `docker-compose-monitoring.yml`:

   ```yaml
   services:
     alertmanager:
       profiles: ["monitoring"]
       image: prom/alertmanager:v0.34.2@sha256:<digest>
       command: ["--config.file=/etc/alertmanager/alertmanager.yml"]
       volumes:
         - /srv/xian/alertmanager.yml:/etc/alertmanager/alertmanager.yml:ro
       networks:
         - xian-net
   ```

   Keep its port unpublished, or bind it to `127.0.0.1` and put
   authentication in front of it, like Prometheus and Grafana.
3. Add an `alerting` section to the Prometheus config you run (your copy of
   `integrated.yml`, which already loads
   the rules under `/etc/prometheus/rules/`):

   ```yaml
   alerting:
     alertmanagers:
       - static_configs:
           - targets:
               - alertmanager:9093
   ```

4. Restart Prometheus and confirm that `http://127.0.0.1:9090/api/v1/alertmanagers`
   lists the Alertmanager as active. Send a test alert with
   `amtool alert add XianTestAlert --alertmanager.url=http://alertmanager:9093`
   from a container on the same network and check that your receiver gets it.
