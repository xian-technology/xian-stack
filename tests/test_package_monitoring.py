from __future__ import annotations

import hashlib
import subprocess
import sys
import tarfile
from pathlib import Path

ROOT = Path(__file__).absolute().parents[1]


def test_monitoring_release_bundle_is_reproducible_and_contains_canonical_assets(tmp_path):
    first = tmp_path / "nested/first"
    second = tmp_path / "second"
    second.mkdir()
    for output in (first, second):
        subprocess.run([sys.executable, ROOT / "scripts/package_monitoring.py", output], check=True)

    archive = first / "xian-monitoring.tar"
    assert archive.read_bytes() == (second / "xian-monitoring.tar").read_bytes()
    checksum = hashlib.sha256(archive.read_bytes()).hexdigest()
    assert archive.with_suffix(".tar.sha256").read_text() == f"{checksum}  {archive.name}\n"

    expected = {
        "alertmanager/alertmanager.example.yml",
        "grafana/dashboards/xian-bds-recovery.json",
        "grafana/dashboards/xian-overview.json",
        "grafana/dashboards/xian-shared-network.json",
        "grafana/dashboards/xian-vm-runtime.json",
        "grafana/provisioning/dashboards/xian.yml",
        "grafana/provisioning/datasources/xian.yml",
        "prometheus/rules/block-cadence.yml",
        "prometheus/rules/shared-network.yml",
    }
    with tarfile.open(archive) as bundle:
        assert bundle.getnames() == sorted(expected)
        for member in bundle.getmembers():
            assert member.isfile()
            assert (member.uid, member.gid, member.mtime, member.mode) == (0, 0, 0, 0o644)
            assert (
                bundle.extractfile(member).read()
                == (ROOT / "monitoring" / member.name).read_bytes()
            )


def test_shared_dashboard_distinguishes_validator_signing_and_clock_metrics_by_instance():
    import json

    dashboard = ROOT / "monitoring/grafana/dashboards/xian-shared-network.json"
    panels = json.loads(dashboard.read_text())["panels"]
    targets = [target for panel in panels for target in panel["targets"]]
    for metric in (
        "node_timex_offset_seconds",
        "node_timex_sync_status",
        "xian:validator_precommit_lag:blocks",
        "xian_validator_head_height",
        "xian_validator_last_prevote_height",
        "xian_validator_last_precommit_height",
        "xian_validator_expected",
        "xian_validator_session_up",
        "xian_validator_remote",
        "xian_validator_catching_up",
        "xian_validator_signing_failures_total",
    ):
        assert any(
            metric in target["expr"] and "{{instance}}" in target.get("legendFormat", "")
            for target in targets
        ), metric


def test_monitoring_uses_native_batch_timings_and_follower_backlog():
    import json

    dashboards = ROOT / "monitoring/grafana/dashboards"
    for name in ("xian-overview", "xian-bds-recovery"):
        panels = json.loads((dashboards / f"{name}.json").read_text())["panels"]
        queries = [target["expr"] for panel in panels for target in panel["targets"]]
        assert any("spool_pending_count|height_lag" in query for query in queries)
        assert not any("queue_depth" in query or "last_enqueue_error" in query for query in queries)
        if name == "xian-overview":
            assert any("tx_native_execute" in query for query in queries)
        else:
            assert 'min(xian_bds_metric{field="retained_history_margin_blocks"})' in queries
            margin = next(panel for panel in panels if "History Margin" in panel["title"])
            assert margin["fieldConfig"]["defaults"]["thresholds"]["steps"] == [
                {"color": "red", "value": None},
                {"color": "green", "value": 0},
            ]


def test_vm_dashboard_distinguishes_nodes_from_timing_coverage():
    import json

    dashboard = ROOT / "monitoring/grafana/dashboards/xian-vm-runtime.json"
    panels = json.loads(dashboard.read_text())["panels"]
    queries = [target["expr"] for panel in panels for target in panel["targets"]]
    assert any("xian_node_info" in query for query in queries)
    assert any(
        "xian_perf_global_metric" in query and "finalize_block" in query for query in queries
    )


def test_stat_colors_require_explicit_health_thresholds():
    import json

    for dashboard in (ROOT / "monitoring/grafana/dashboards").glob("*.json"):
        for panel in json.loads(dashboard.read_text())["panels"]:
            if panel["type"] != "stat":
                continue
            defaults = panel["fieldConfig"]["defaults"]
            if panel["title"].endswith("Target Up"):
                assert defaults["thresholds"]["steps"] == [
                    {"color": "red", "value": None},
                    {"color": "green", "value": 1},
                ]
            elif "thresholds" not in defaults:
                assert panel["options"]["colorMode"] == "none", panel["title"]
