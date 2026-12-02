import os
import sys
from pathlib import Path
import unittest
from unittest.mock import patch
import yaml
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from migration_gate import check_startup
import test_luxe_migration

ROOT=Path(__file__).resolve().parents[1]

class PackagingTests(unittest.TestCase):
    def test_descriptor_and_legacy_schema(self):
        cfg=yaml.safe_load((ROOT/"config.yaml").read_text())
        self.assertEqual(cfg["version"],"v1.0.2")
        workflow=yaml.safe_load((ROOT/".github/workflows/luxe-candidate-image.yml").read_text())
        self.assertEqual(cfg["version"],workflow["env"]["VERSION"])
        self.assertEqual(cfg["slug"],"luxe_sgcc_electricity")
        self.assertEqual(cfg["image"],"ghcr.io/boxzhi/luxe-sgcc-electricity")
        self.assertEqual(set(cfg["arch"]),{"amd64","aarch64"})
        self.assertEqual(cfg["boot"],"manual")
        self.assertEqual(cfg["stage"],"stable")
        self.assertEqual(cfg["options"]["MIGRATION_MODE"],"verify")
        self.assertEqual(cfg["options"]["DB_NAME"],"../config/sgcc/sgcc_usage.db")
        self.assertEqual(cfg["environment"]["LUXE_REQUIRE_MIGRATION"],"1")
        self.assertIn({"type":"homeassistant_config","path":"/config","read_only":False},cfg["map"])
        self.assertIn({"type":"app_config","path":"/migration_input","read_only":True},cfg["map"])
        self.assertFalse(cfg.get("full_access",False))
        self.assertFalse(cfg.get("docker_api",False))
        self.assertFalse(cfg.get("hassio_api",False))
        self.assertFalse(cfg.get("homeassistant_api",False))
        self.assertEqual(set(cfg["options"]),set(cfg["schema"]))

    def test_readonly_input_bundle_import(self):
        f=test_luxe_migration.MigrationTests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        f.run_prepare()
        private=f.root/"private"
        private.mkdir()
        (private/"options.json").write_bytes(f.opt.read_bytes())
        before={p.name:p.read_bytes() for p in f.out.iterdir()}
        try:
            for p in f.out.iterdir():
                p.chmod(0o400)
            f.out.chmod(0o500)
            self.assertFalse(check_startup(private,f.db,input_bundle=f.out))
            self.assertEqual((private/"sgcc_cache.json").read_bytes(),f.cache.read_bytes())
            self.assertEqual(before,{p.name:p.read_bytes() for p in f.out.iterdir()})
        finally:
            f.out.chmod(0o700)
            for p in f.out.iterdir():
                p.chmod(0o600)

    def test_upstream_publish_workflows_removed(self):
        for name in ("docker-image.yml","docker-image-test.yml"):
            self.assertFalse((ROOT/".github/workflows"/name).exists())

    def test_image_does_not_copy_runtime_inputs(self):
        d=(ROOT/"Dockerfile-for-github-action").read_text()
        self.assertNotIn("COPY . ",d)
        self.assertIn("COPY tools/luxe_migration.py",d)
        self.assertIn("LUXE_REQUIRE_MIGRATION=1",d)

    def test_playwright_node_runtime_dependency(self):
        d=(ROOT/"Dockerfile-for-github-action").read_text()
        self.assertIn("libatomic1",d)
        self.assertLess(d.index("libatomic1"),d.index("python -m playwright install"))
