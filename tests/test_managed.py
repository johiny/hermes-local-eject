import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from hermes_cli.local_runtime import bootstrap, supervisor
from test_marketplace import load_api


class ManagedRuntime(unittest.TestCase):
    def setUp(self):
        self.api = load_api()
        self.hooks = self.api._hooks()
        self.native = self.api._native()

    def test_hooks_and_dashboard_use_supervisor(self):
        sup = Mock(base_url="http://127.0.0.1:19876/v1")
        sup.models.return_value = {"A": "loaded", "B": "unloaded", "C": "ready"}
        with patch.object(bootstrap, "get_supervisor", return_value=sup), \
             patch("urllib.request.urlopen") as raw:
            self.assertEqual(self.native._router_port(), 19876)
            self.assertEqual(self.native._statuses(force=True), sup.models.return_value)
            self.assertEqual(self.hooks._resident_models(), {"A", "C"})
            self.assertEqual(self.api._client(), (sup, sup.models.return_value))
            self.assertEqual(sup.models.call_count, 3)
            raw.assert_not_called()

    def test_missing_or_failed_client_is_unknown(self):
        failed = Mock()
        failed.models.side_effect = TimeoutError()
        marker = Mock()
        marker.is_file.return_value = True
        with patch.object(supervisor, "state_path", return_value=marker), \
             patch("urllib.request.urlopen") as raw, patch.object(Path, "read_text") as read:
            for client in (None, failed):
                with patch.object(bootstrap, "get_supervisor", return_value=client):
                    self.assertEqual(self.api._client(), (None, None))
                    self.assertIsNone(self.hooks._resident_models())
                    self.assertIsNone(self.native._statuses(force=True))
                    if client is None:
                        self.assertEqual(self.api._state(), {"unverified": True})
            read.assert_not_called()
            marker.read_text.assert_not_called()
            raw.assert_not_called()
