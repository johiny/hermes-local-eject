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

    def configured(self, **changes):
        cfg = {**self.api._GC_DEFAULT, "llama": False, "strata": False, **changes}
        self.start(patch.object(self.api, "_gc_settings", return_value=cfg))
        return cfg

    def test_saved_selections(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as root, patch.object(self.api, "_job_dir", return_value=Path(root)):
            cfg = self.api.gc_config()["config"]
            self.assertTrue(cfg["llama"] and cfg["strata"])
            self.assertFalse(cfg["comfy"])
            cfg.update(llama=False, comfy=True)
            self.assertTrue(self.api.gc_save(cfg)["ok"])
            self.assertEqual(self.api.gc_config()["config"], cfg)
            for url in ["file:///x", "http://example.com:80/foo", "http://localhost:0/free",
                        "http://localhost:8090@host/test", "http://127.0.0.1:8188/x?y"]:
                self.assertFalse(self.api.gc_save({**cfg, "comfy_url": url})["ok"])
            self.assertEqual(self.api.gc_config()["config"], cfg)

    def test_gc_preview_and_queue(self):
        cfg = self.configured(comfy=True)
        with patch.object(self.api, "_local_request", return_value={"exec_info":{"queue_remaining": 1}}) as http:
            plan = self.api.gc(mode="configured")
            http.assert_not_called()
            result = self.api._gc_execute("configured", False, plan["plan"])
            self.assertFalse(result["ok"])
            http.assert_called_once_with(8188, "/prompt")
            self.api._client.assert_not_called()
            self.api._strata_call.assert_not_called()
            cfg["free_memory"] = False
            self.assertFalse(self.api._gc_execute("configured", False, plan["plan"])["ok"])
            http.assert_called_once()

    def test_local_http(self):
        import json
        import threading
        from http.server import HTTPServer, BaseHTTPRequestHandler
        seen = []
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass
            def do_GET(self):
                seen.append(self.path)
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"exec_info":{"queue_remaining":0}}')
            def do_POST(self):
                seen.append((self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
                self.send_response(302 if self.path == "/redirect" else 200)
                self.send_header("Location", "/ignored")
                self.end_headers()
        with HTTPServer(("127.0.0.1", 0), Handler) as srv:
            url = "http://127.0.0.1:" + str(srv.server_port)
            self.configured(comfy=True, comfy_url=url+"/free", endpoints=[
                dict(enabled=True, url=url+"/redirect", body={}),
                dict(enabled=False, url=url+"/disabled", body={}),
                dict(enabled=True, url=url+"/custom", body={"value": 3})])
            thread = threading.Thread(target=srv.serve_forever, daemon=True)
            thread.start()
            try:
                plan = self.api.gc(mode="configured")
                self.assertTrue(plan["confirm"])
                self.assertEqual(seen, [])
                result = self.api._gc_execute("configured", False, plan["plan"])
                self.assertEqual(result["accepted"], [url+"/free", url+"/custom"])
                self.assertIn("HTTP 302", result["error"])
                self.assertEqual(seen, ["/prompt", ("/free", {"unload_models":True,"free_memory":True}),
                                        ("/redirect", {}), ("/custom", {"value":3})])
            finally:
                srv.shutdown()
                thread.join()

    def test_configured_helpers(self):
        self.configured(helpers=True, orphans=True)
        plan = self.api.gc(mode="configured")
        self.assertTrue(plan["confirm"])
        self.assertEqual(len(plan["auxiliaries"]), 1)
        self.dead.return_value = True
        self.assertFalse(self.api._gc_execute("configured", False, plan["plan"])["ok"])
        self.proc.terminate.assert_not_called()
