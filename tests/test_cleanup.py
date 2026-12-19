import unittest
from unittest.mock import Mock, patch

from hermes_cli import process_identity as identity
from test_marketplace import load_api


class Cleanup(unittest.TestCase):
    def setUp(self):
        self.api = load_api()
        for name, value in [("_state", None), ("_fresh_vram", 500),
                            ("_client", (Mock(), {"a": "loaded", "b": "unloaded"})),
                            ("_unload", None)]:
            self.start(patch.object(self.api, name, return_value=value))
        self.start(patch("time.sleep"))
        self.start(patch.object(self.api, "_strata_call", return_value={"data": []}))
        self.entries = self.start(patch.object(identity, "ledger_entries", return_value=[]))
        self.dead = self.start(patch.object(identity, "spawner_is_dead", return_value=False))
        self.proc = Mock(pid=354, **{"ppid.return_value": 222, "parents.return_value": []})
        self.start(patch("psutil.Process", side_effect=lambda pid=None:
                         self.proc if pid == 354 else Mock(pid=pid, **{"parents.return_value": []})))
        self.start(patch.object(identity, "process_birth", side_effect=lambda p: 400 if p.pid == 354 else 200))
        self.entry = dict(pid=354, create_time=400, spawner_pid=222, spawner_create=200,
                          purpose="local-eject:aux:embeddings")
        self.entries.return_value = [self.entry]

    def start(self, p):
        self.addCleanup(p.stop)
        return p.start()

    def test_clean_only_models(self):
        self.api._fresh_vram.side_effect = [500, 200]
        result = self.api._gc_execute("clean", False)
        self.assertEqual(result["ejected"], ["a"])
        self.assertEqual(result["vram_after_mb"], 200)
        self.entries.assert_not_called()
        self.proc.terminate.assert_not_called()

    def test_deep_and_preview(self):
        plan = self.api.gc_route(dict(mode="deep", dry_run=True))
        self.entries.assert_called_once_with(verified_only=True)
        self.assertEqual(plan["auxiliaries"][0]["role"], "embeddings")
        self.proc.terminate.assert_not_called()
        self.api._unload.assert_not_called()
        self.assertFalse(self.api.gc_route(dict(mode="deep"))["ok"])
        result = self.api._gc_execute("deep", False, plan["plan"])
        self.assertEqual(result["stopped"], plan["auxiliaries"])
        self.proc.terminate.assert_called_once()

    def test_orphans_only(self):
        self.assertEqual(self.api._aux_plan("zombies"), [])
        self.dead.return_value = True
        self.assertEqual(self.api._aux_plan("deep"), [])
        result = self.api._gc_execute("zombies", False)
        self.assertEqual(result["killed"][0]["pid"], 354)
        self.api._client.assert_not_called()
        self.api._strata_call.assert_not_called()

    def test_uncertain_or_unrelated(self):
        for change in [dict(purpose="mcp-helper"), dict(create_time=401),
                       dict(spawner_pid=223), dict(spawner_create=None)]:
            self.entries.return_value = [{**self.entry, **change}]
            self.assertEqual(self.api._aux_plan("deep"), [])
        self.entries.return_value = [self.entry]
        with patch.object(self.api, "_GC_GRACE_S", 10**12):
            self.assertEqual(self.api._aux_plan("deep"), [])
        self.api._state.return_value = {"pid": 354}
        self.assertEqual(self.api._aux_plan("deep"), [])
        self.api._state.return_value = None
        self.dead.return_value = None
        for mode in ["deep", "zombies"]:
            self.assertEqual(self.api._aux_plan(mode), [])

    def test_changed_targets_abort(self):
        plan = self.api.gc(mode="deep")
        self.entries.return_value = []
        result = self.api._gc_execute("deep", False, plan["plan"])
        self.assertFalse(result["ok"])
        self.api._unload.assert_not_called()

    def test_revalidate_before_signal(self):
        self.entries.side_effect = [[self.entry], []]
        result = self.api._gc_execute("deep", False)
        self.assertFalse(result["ok"])
        self.assertEqual(result["ejected"], ["a"])
        self.proc.terminate.assert_not_called()

    def test_strata_needs_positive_confirmation(self):
        def response(status):
            return {"data": [{"id": "s", "owned_by": "strata", "status": {"value": status}}]}
        for state in ["unknown", "unloaded"]:
            self.api._strata_call.side_effect = [response("loaded"), response("loaded"), {}, response(state)]
            result = self.api._gc_execute("clean", False)
            self.assertEqual(result["ok"], state == "unloaded")
        self.api._unload.reset_mock()
        self.api._strata_call.side_effect = [response("loading")]
        self.assertFalse(self.api._gc_execute("clean", False)["ok"])
        self.api._unload.assert_not_called()
