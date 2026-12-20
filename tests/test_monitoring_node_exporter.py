"""node-exporter feeds the disk alerts: scraped by every Prometheus config, never published."""

from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).absolute().parents[1]


def service_block(compose: str, name: str) -> str:
    """The lines of one top-level compose service (two-space indented key)."""
    lines = compose.splitlines()
    start = lines.index(f"  {name}:")
    block = [lines[start]]
    for line in lines[start + 1 :]:
        if line.strip() and not line.startswith("    "):
            break
        block.append(line)
    return "\n".join(block)


@pytest.mark.parametrize("config", ["integrated.yml"])
def test_prometheus_scrapes_node_exporter(config):
    source = (ROOT / "monitoring/prometheus" / config).read_text(encoding="utf-8")

    assert "  - job_name: xian_node\n" in source
    assert "          - node-exporter:9100\n" in source


def test_node_exporter_reads_the_host_read_only_and_publishes_no_port():
    compose = (ROOT / "docker-compose-monitoring.yml").read_text(encoding="utf-8")
    block = service_block(compose, "node-exporter")

    assert "image: ${XIAN_NODE_EXPORTER_IMAGE:-" in block
    assert '"--path.rootfs=/host"' in block
    assert "- /:/host:ro\n" in block + "\n"
    assert "ports:" not in block
    assert "- xian-net" in block


def test_monitoring_services_share_a_standalone_profile():
    compose = (ROOT / "docker-compose-monitoring.yml").read_text()
    for name in ("grafana", "prometheus", "node-exporter"):
        block = service_block(compose, name)
        assert 'profiles: ["monitoring"]' in block
        if "ports:" in block:
            assert 'host_ip: "127.0.0.1"' in block


def test_the_node_monitoring_config_evaluates_the_alert_rules():
    config = (ROOT / "monitoring/prometheus/integrated.yml").read_text()
    assert "rule_files:\n  - /etc/prometheus/rules/shared-network.yml\n" in config
