# Monitoring

The stack publishes Prometheus rules, Grafana dashboards and example alert
routing in the signed `xian-monitoring.tar` asset. To package them locally,
run `python3 scripts/package_monitoring.py /absolute/output-directory`.

Use `prometheus/integrated.yml` as a starting point. Configure private scrape
targets for the application (9108), Malachite (26660) and node exporter (9100).
The application reports committed height and BDS health. The consensus
endpoint reports connected peers. Enable the cadence rule only on networks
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

## Alerts

| Alert | Fires when | Severity |
| --- | --- | --- |
| `XianBlockProductionStalled` | Committed height stops advancing for five minutes | critical |
| `XianNoPeers` | 0 connected peers for 2 minutes | critical |
| `XianPeersLow` | fewer than 2 peers for 10 minutes | warning |
| `XianDiskSpaceCritical` / `XianDiskSpaceLow` | a real filesystem has less than 5% (5 min) / 15% (10 min) free | critical / warning |
| `XianDiskFillingUp` | under 25% free and empty within 24 hours at the 6-hour rate | warning |

`./scripts/test-monitoring-rules.sh` (part of `make validate`) runs
`promtool check` and the unit tests in `prometheus/tests/`, and checks the
example Alertmanager file with `amtool`. Add a test case there with every rule
change.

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
