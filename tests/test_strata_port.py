import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_marketplace import load_api


class StrataPort(unittest.TestCase):
    def setUp(self):
        self.api = load_api()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.api._job_dir = lambda: self.root
        self.api._strata_live = lambda: {}
        env = patch.dict(os.environ, LOCAL_EJECT_STRATA_URL="http://127.0.0.1:8090")
        env.start()
        self.addCleanup(env.stop)

    def test_save_and_reload(self):
        self.assertEqual(self.api._strata_url(), "http://127.0.0.1:8090")
        for port in (1, 65535, 8091):
            self.assertTrue(self.api.save_strata_port({"port": port})["ok"])
            fresh = load_api()
            fresh._job_dir = self.api._job_dir
            self.assertEqual(fresh._strata_url(), f"http://127.0.0.1:{port}")

    def test_reject_invalid_and_busy(self):
        for value in (False, True, 0, -1, 65536, 1.5, None, "8080"):
            self.assertEqual(self.api.save_strata_port({"port": value})["error"], "invalid")
        with patch.object(self.api, "_claim", return_value=None):
            self.assertEqual(self.api.save_strata_port({"port": 8091})["error"], "busy")
        self.api._strata_live = lambda: {"qwen": "loaded"}
        self.assertEqual(self.api.save_strata_port({"port": 8091})["error"], "active")
        self.assertIsNone(self.api._strata_port())

    def test_launch_verifies_profile_after_port_change(self):
        self.api.save_strata_port({"port": 8091})
        def plan(port):
            return {"plan": {"launch": {"source_config": "cfg",
                    "effective": {"host": "127.0.0.1", "port": port}}}}
        replies = [{"models": [{"id": "qwen", "component_status": "present", "source_config": "cfg"}]},
                   {"profiles": [{"id": "hermes-test", "source_config": "cfg"}]},
                   plan(8090), {}, plan(8091)]
        with patch.object(self.api, "_strata_cli", side_effect=replies) as cli:
            self.assertEqual(self.api._plan_strata("qwen"), ["--profile", "hermes-test"])
            cli.assert_any_call("profile", "set", "hermes-test", "port=8091")
        replies[-1] = plan(8090)
        with patch.object(self.api, "_strata_cli", side_effect=replies), self.assertRaises(ValueError):
            self.api._plan_strata("qwen")
