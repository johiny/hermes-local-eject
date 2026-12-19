"""Run with the Hermes Python environment using unittest discovery."""
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


def load_api():
    spec = importlib.util.spec_from_file_location("local_eject_test_api", ROOT / "dashboard/plugin_api.py")
    api = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(api)
    return api


class MarketplaceTest(unittest.TestCase):
    def test_package_layout(self):
        manifest = json.loads((ROOT / "dashboard/manifest.json").read_text(encoding="utf8"))
        self.assertEqual(manifest["name"], "local-eject")
        self.assertTrue((ROOT / "dashboard" / manifest["api"]).is_file())
        self.assertTrue((ROOT / "desktop/plugin.js").is_file())
        self.assertTrue((ROOT / "plugin.yaml").is_file())

    def test_shared_server_across_profiles(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "config.yaml").touch()
            for home in (root, root / "profiles/a", root / "profiles/b"):
                home.mkdir(parents=True, exist_ok=True)
                with patch.dict(os.environ, HERMES_HOME=str(home)):
                    api = load_api()
                    self.assertEqual(api._owner_file, root / "local-eject/strata-owner.json")
                    catalog = [{"id": "sample", "name": "Sample", "exists": True}]
                    with patch.object(api, "discover", return_value={"strata": catalog}), \
                         patch.object(api, "_router_state", return_value=dict(models={}, resident=[], enabled=False)), \
                         patch.object(api, "_strata_live", return_value={"sample": "loaded"}):
                        state = api.state()
                        self.assertTrue(state["enabled"])
                        self.assertEqual(state["strata"][0]["status"], "loaded")

    def test_external_server_is_only_unloaded(self):
        api = load_api()
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(api, "_job_dir", return_value=Path(tmp)), \
             patch.object(api, "_owner_file", Path(tmp) / "absent.json"), \
             patch.object(api, "_strata_live", side_effect=[{"sample": "loaded"}, {}]), \
             patch.object(api, "_strata_cli") as cli, patch.object(api, "_strata_call") as http:
            result = api.eject({"runtime": "strata", "model_id": "sample"})
            self.assertTrue(result["ok"])
            cli.assert_not_called()
            self.assertEqual(http.call_args.args[0], "/v1/unload")
