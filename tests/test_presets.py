import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from test_marketplace import load_api


class PresetDeletion(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.file = root / "presets.ini"
        self.gguf = root / "A.gguf"
        self.gguf.write_bytes(b"keep")
        self.initial = ('# keep\r\n# hermes-decision: {"model_id":"A"}\r\n[A]\r\n'
                        f'model = {self.gguf}\r\nctx-size = 8192\r\n'
                        '# hermes-decision: {"model_id":"B"}\r\n[B]\r\nmodel = missing.gguf\r\n')
        self.file.write_bytes(self.initial.encode("utf-8-sig"))
        self.api = load_api()
        self.client = Mock()
        self.client.models.return_value = {"B": "unloaded"}
        self.models = {"A": "unloaded", "B": "unloaded"}
        for name, value in [("_job_dir", root), ("_presets_path", self.file),
                            ("_client", (self.client, self.models)), ("_state", None),
                            ("strata_models", []), ("_model_dirs", [root])]:
            p = patch.object(self.api, name, return_value=value)
            p.start()
            self.addCleanup(p.stop)
        self.body = dict(model_id="A", confirm=True, revision=self.api._presets()["A"]["revision"])

    def test_remove_one_and_keep_gguf(self):
        self.api.discover(True)
        self.assertTrue(self.api.delete_preset(self.body)["ok"])
        self.client.reload_presets.assert_called_once()
        self.assertEqual(self.gguf.read_bytes(), b"keep")
        self.assertEqual(self.file.read_bytes(), ('# keep\r\n' + self.initial[self.initial.index(
            '# hermes-decision: {"model_id":"B"}'):]).encode("utf-8-sig"))
        self.assertEqual(self.api.discover()["unstaged"], ["A"])
        self.assertEqual(list(self.api._presets()), ["B"])

    def test_missing_and_last_preset(self):
        self.api._client.return_value = (None, None)
        self.assertTrue(self.api.delete_preset(dict(self.body, model_id="B"))["ok"])
        self.body["revision"] = self.api._presets()["A"]["revision"]
        self.assertTrue(self.api.delete_preset(self.body)["ok"])
        self.assertEqual(self.api._presets(), {})

    def test_reject_stale_active_unconfirmed_unknown(self):
        raw = self.file.read_bytes()
        for change in [dict(confirm=False), dict(model_id="../other"), dict(revision="old")]:
            self.assertFalse(self.api.delete_preset(dict(self.body, **change))["ok"])
        self.models["B"] = "loaded"
        self.assertFalse(self.api.delete_preset(self.body)["ok"])
        self.assertEqual(self.file.read_bytes(), raw)
        self.client.reload_presets.assert_not_called()
