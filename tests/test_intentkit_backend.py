from __future__ import annotations

import base64
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import intentkit_backend


class IntentKitBackendTests(unittest.TestCase):
    def test_v4_uses_private_stable_key_and_separate_settings(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            (root / "docker-compose.yml").touch()
            (root / ".env.example").write_text("ENCRYPTION_KEYS=\n")
            old = root / "deployment" / ".env"
            old.parent.mkdir()
            old.write_text("KEEP=original\n")
            env = {"XIAN_INTENTKIT_DIR": str(root), "XIAN_INTENTKIT_PUBLIC_HOST": "localhost"}

            def generate():
                return intentkit_backend.ensure_intentkit_env(
                    network_id="xian-localnet",
                    chain_id="private-1",
                    rpc_status_url="http://127.0.0.1:26657/status",
                    bind_host="127.0.0.1",
                    frontend_port=38000,
                    api_port=38080,
                    env=env,
                )

            result = generate()
            path = Path(result["intentkit_env_file"])
            self.assertEqual(root.resolve() / "deployment-v4" / "stack.env", path)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            values = intentkit_backend._read_env_mapping(path)
            self.assertEqual(values["APP_BASE_URL"], result["intentkit"])
            self.assertEqual(values["API_BASE_URL"], result["intentkit_api"])
            self.assertEqual(result["intentkit_api_health"], "http://localhost:38080/ready")
            key = values["ENCRYPTION_KEYS"]
            self.assertEqual(len(base64.b64decode(key.split(":")[1], validate=True)), 32)
            env["ENCRYPTION_KEYS"] = ""
            generate()
            self.assertEqual(key, intentkit_backend._read_env_mapping(path)["ENCRYPTION_KEYS"])
            self.assertEqual("KEEP=original\n", old.read_text())
            self.assertNotIn(key, str(result))
            cmd = intentkit_backend._compose_cmd("ps", env=env)
            self.assertIn(str(root.resolve() / "docker-compose.yml"), cmd)
            self.assertIn("xian-intentkit-stack-v4", cmd)

    def test_every_compose_overlay_belongs_to_a_native_node(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            (root / "docker-compose.yml").touch()
            (root / ".env.example").touch()
            used = set()
            for runtime in ("linux", "desktop"):
                env = {"XIAN_INTENTKIT_DIR": str(root), "XIAN_INTENTKIT_RUNTIME": runtime}
                cmd = intentkit_backend._compose_cmd("ps", env=env)
                used |= {Path(arg).name for arg in cmd if "docker-compose-intentkit" in arg}
        shipped = intentkit_backend.STACK_DIR.glob("docker-compose-intentkit*.yml")
        self.assertEqual(used, {path.name for path in shipped})

    def test_runtime_checks_the_v4_worker_and_service_health(self) -> None:
        rows = [
            {"Service": name, "State": "running", "Health": "healthy"}
            for name in ("api", "frontend", "db", "rustfs", "redis", "xian-events")
        ]
        with patch.object(intentkit_backend, "run_intentkit_compose") as compose:

            def status():
                compose.return_value = subprocess.CompletedProcess([], 0, stdout=json.dumps(rows))
                return intentkit_backend.get_intentkit_status()["intentkit_running"]

            self.assertTrue(status())
            rows[0]["Health"] = "unhealthy"
            self.assertFalse(status())
            rows[0]["Health"] = "healthy"
            rows.pop()
            self.assertFalse(status())

    def test_local_mode_rejects_exposed_wallet_api(self) -> None:
        with patch.object(intentkit_backend, "run_intentkit_compose") as compose:
            with self.assertRaisesRegex(ValueError, "loopback"):
                intentkit_backend.start_intentkit_runtime(env={"XIAN_INTENTKIT_HOST": "0.0.0.0"})
            compose.assert_not_called()

    def test_endpoints_bracket_ipv6_hosts(self) -> None:
        endpoints = intentkit_backend.intentkit_endpoints(
            bind_host="::1",
            frontend_port=39000,
            api_port=39080,
            s3_port=39001,
        )

        self.assertEqual("http://[::1]:39000", endpoints["intentkit"])
        self.assertEqual("http://[::1]:39080", endpoints["intentkit_api"])
        self.assertEqual("http://[::1]:39001/static", endpoints["intentkit_static"])

    def test_intentkit_rpc_url_brackets_non_loopback_ipv6_hosts(self) -> None:
        self.assertEqual(
            "http://[2001:db8::1]:26657",
            intentkit_backend._intentkit_rpc_url("http://[2001:db8::1]:26657/status"),
        )

    def test_intentkit_rpc_url_maps_ipv6_loopback_to_native_host(self) -> None:
        self.assertEqual(
            "http://host.docker.internal:26657",
            intentkit_backend._intentkit_rpc_url("http://[::1]:26657/status"),
        )

    def test_intentkit_rpc_url_maps_wildcard_to_native_host(self) -> None:
        self.assertEqual(
            "http://host.docker.internal:26657",
            intentkit_backend._intentkit_rpc_url("http://0.0.0.0:26657/status"),
        )

    def test_ensure_env_uses_stack_s3_port_for_static_url(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            repo_dir = root / "xian-intentkit"
            deployment_dir = repo_dir
            deployment_dir.mkdir(parents=True)
            (deployment_dir / "docker-compose.yml").write_text("services: {}\n", encoding="utf-8")
            (repo_dir / ".env.example").write_text(
                "\n".join(
                    [
                        "APP_BASE_URL=http://localhost:3000",
                        "AWS_S3_CDN_URL=http://localhost:9000/static",
                        "XIAN_AGENT_LOGO_URL=http://localhost:8000/xian.jpg",
                        "XIAN_LOCALNET_RPC_URL=http://localhost:26657",
                        "XIAN_LOCALNET_CHAIN_ID=xian-local",
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            env_file = root / "intentkit.env"

            result = intentkit_backend.ensure_intentkit_env(
                network_id="xian-localnet",
                chain_id="xian-local-test-1",
                rpc_status_url="http://127.0.0.1:26657/status",
                bind_host="127.0.0.1",
                frontend_port=39000,
                api_port=39080,
                env={
                    "XIAN_INTENTKIT_DIR": str(repo_dir),
                    "XIAN_INTENTKIT_ENV_FILE": str(env_file),
                    "XIAN_INTENTKIT_S3_PORT": "39001",
                },
            )

            content = env_file.read_text(encoding="utf-8")
            self.assertIn("APP_BASE_URL=http://127.0.0.1:39000", content)
            self.assertIn("AWS_S3_CDN_URL=http://127.0.0.1:39001/static", content)
            self.assertIn("XIAN_LOCALNET_RPC_URL=http://host.docker.internal:26657", content)
            self.assertEqual("http://127.0.0.1:39001/static", result["intentkit_static"])

    def test_ensure_env_does_not_preserve_stale_derived_only_values(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            repo_dir = root / "xian-intentkit"
            deployment_dir = repo_dir
            deployment_dir.mkdir(parents=True)
            (deployment_dir / "docker-compose.yml").write_text("services: {}\n", encoding="utf-8")
            (repo_dir / ".env.example").write_text(
                "CUSTOM_KEEP=from-template\n",
                encoding="utf-8",
            )
            env_file = root / "intentkit.env"
            env_file.write_text(
                "\n".join(
                    [
                        "CUSTOM_KEEP=from-current",
                        "XIAN_AGENT_LOGO_URL=http://127.0.0.1:38080/skills/xian/xian.jpg",
                    ]
                )
                + "\n",
                encoding="utf-8",
            )

            intentkit_backend.ensure_intentkit_env(
                network_id="xian-localnet",
                chain_id="xian-local-test-1",
                rpc_status_url="http://[::1]:26657/status",
                bind_host="::1",
                frontend_port=39000,
                api_port=39080,
                env={
                    "XIAN_INTENTKIT_DIR": str(repo_dir),
                    "XIAN_INTENTKIT_ENV_FILE": str(env_file),
                    "XIAN_INTENTKIT_S3_PORT": "39001",
                },
            )

            content = env_file.read_text(encoding="utf-8")
            self.assertIn("CUSTOM_KEEP=from-current", content)
            self.assertNotIn("http://127.0.0.1:38080/skills/xian/xian.jpg", content)
            self.assertEqual(content.count("XIAN_AGENT_LOGO_URL="), 1)
            self.assertIn('XIAN_AGENT_LOGO_URL="http://[::1]:39080/tools/xian/xian.jpg"', content)


def test_native_port_bounds_and_storage_collision(monkeypatch):
    import argparse

    import native_intentkit

    monkeypatch.delenv("XIAN_INTENTKIT_S3_PORT", raising=False)
    args = argparse.Namespace(intentkit_port=39000, intentkit_api_port=39001)
    assert native_intentkit._ports(args)["s3_port"] == 39002
    args.intentkit_port, args.intentkit_api_port = 1, 65535
    assert native_intentkit._ports(args)["api_port"] == 65535
    for bad in (0, 65536, 1):
        args.intentkit_api_port = bad
        with pytest.raises(ValueError, match="distinct ports"):
            native_intentkit._ports(args)


def test_native_linux_private_addresses(monkeypatch):
    import native_intentkit

    addresses = {"db": "172.20.0.2", "redis": "172.20.0.3", "rustfs": "172.20.0.4"}

    def compose(*args, env, capture_output=False):
        if args[0] == "up":
            return
        assert capture_output
        assert args[0:2] == ("exec", "-T") and args[3:] == ("hostname", "-i")
        return subprocess.CompletedProcess(args, 0, stdout=f"fd00::1 {addresses[args[2]]}\n")

    env = {}
    monkeypatch.setattr(native_intentkit, "run_intentkit_compose", compose)
    native_intentkit._linux_dependencies(env)
    assert env == {f"INTENTKIT_{k.upper()}_IP": v for k, v in addresses.items()}


if __name__ == "__main__":
    unittest.main()


def test_stack_preserves_extra_profiles_and_keyring(tmp_path):
    (tmp_path / "docker-compose.yml").touch()
    (tmp_path / ".env.example").write_text("ENCRYPTION_KEYS=\n")
    env = {
        "XIAN_INTENTKIT_DIR": str(tmp_path),
        "XIAN_LOCALNET_CHAIN_ID": "ignored",
        "XIAN_LAB_EAST_RPC_URL": "http://lab:27657",
        "XIAN_LAB_EAST_CHAIN_ID": "east-1",
        "XIAN_LAB_EAST_PRICE_STRATEGY": "fixed_usd",
        "XIAN_LAB_EAST_PRICE_FIXED_USD": "2",
        "XIAN_LAB_EAST_PRIVATE_KEY": "unrelated",
        "XIAN_UNPAIRED_RPC_URL": "http://unrelated",
        "XIAN_BAD__ID_RPC_URL": "http://invalid",
        "XIAN_BAD__ID_CHAIN_ID": "invalid",
    }

    def generate():
        result = intentkit_backend.ensure_intentkit_env(
            network_id="xian-localnet",
            chain_id="managed-1",
            rpc_status_url="http://127.0.0.1:27657/status",
            bind_host="127.0.0.1",
            frontend_port=38000,
            api_port=38080,
            env=env,
        )
        return intentkit_backend._read_env_mapping(Path(result["intentkit_env_file"]))

    initial = generate()
    assert initial["XIAN_LAB_EAST_CHAIN_ID"] == "east-1"
    assert initial["XIAN_LAB_EAST_RPC_URL"] == "http://lab:27657"
    assert initial["XIAN_LAB_EAST_PRICE_STRATEGY"] == "fixed_usd"
    assert initial["XIAN_LAB_EAST_PRICE_FIXED_USD"] == "2"
    assert initial["XIAN_LOCALNET_CHAIN_ID"] == "managed-1"
    assert "XIAN_LAB_EAST_PRIVATE_KEY" not in initial
    assert "XIAN_UNPAIRED_RPC_URL" not in initial
    assert "XIAN_BAD__ID_CHAIN_ID" not in initial
    env = {"XIAN_INTENTKIT_DIR": str(tmp_path), "XIAN_LAB_EAST_RPC_URL": "http://new:27657"}
    assert generate() == initial | {"XIAN_LAB_EAST_RPC_URL": "http://new:27657"}


def test_managed_profile_names_are_unambiguous():
    assert intentkit_backend._network_env_prefix("xian-lab-2") == "XIAN_LAB_2"
    for network in ("xian-", "xian-lab_2", "xian-lab--2", "other"):
        with pytest.raises(ValueError):
            intentkit_backend.validate_intentkit_network_id(network)
