"""Exercise actual HTTP requests without touching the user's model server."""
import json
import urllib.request
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import Mock, patch

from test_marketplace import load_api


class Router(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, value):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps(value).encode())

    def do_GET(self):
        assert self.path == "/models"
        self.reply({"data": [{"id": m, "status": {"value": v}}
                             for m, v in self.server.models.items()]})

    def do_POST(self):
        target = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["model"]
        self.server.calls.append((self.path, target))
        if self.path == "/models/load":
            self.server.models[target] = "loading"
            self.server.waiting.set()
            self.server.go.wait(5)
            self.server.models[target] = "loaded"
        elif target != "B":
            self.server.models[target] = "unloaded"
        self.reply({"success": True})


class Actions(unittest.TestCase):
    def setUp(self):
        self.api = load_api()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for name, value in [("_job_dir", self.root), ("_supervisor", None),
                            ("_state", None), ("_vram", None), ("_hooks", Mock()),
                            ("_progress", 42)]:
            obj = patch.object(self.api, name, return_value=value)
            obj.start()
            self.addCleanup(obj.stop)
        self.api._CONFIRM_SECONDS = 0

    def router(self):
        srv = ThreadingHTTPServer(("127.0.0.1", 0), Router)
        srv.models = {"A": "unloaded", "B": "unloaded"}
        srv.calls = []
        srv.waiting, srv.go = threading.Event(), threading.Event()
        # Provide a supervisor-shaped test client backed by our loopback fixture.
        base = "http://127.0.0.1:" + str(srv.server_port)

        class TestSupervisor:
            def models(self, timeout_s):
                with urllib.request.urlopen(base + "/models", timeout=timeout_s) as response:
                    return {m["id"]: m["status"]["value"] for m in json.load(response)["data"]}

            def load_model(self, target, timeout_s):
                self.send("/models/load", target, timeout_s)

            def unload_model(self, target):
                self.send("/models/unload", target, 5)

            def send(self, path, target, timeout):
                body = json.dumps({"model": target}).encode()
                with urllib.request.urlopen(base + path, body, timeout=timeout) as response:
                    response.read()

        self.api._supervisor.return_value = TestSupervisor()
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        self.addCleanup(srv.go.set)
        return srv

    def test_http_loading_progress_exclusion_and_eject(self):
        srv = self.router()
        ack = self.api.mount({"model_id": "A", "background": True})
        self.assertTrue(ack["pending"])
        self.assertNotIn("mounted", ack)
        self.assertTrue(srv.waiting.wait(3))
        self.assertEqual(self.api.operation(ack["id"])["percent"], 42)
        self.assertFalse(self.api.mount({"runtime": "strata", "model_id": "B"})["ok"])
        code = """import sys
from pathlib import Path
from test_marketplace import load_api
m=load_api()
m._job_dir=lambda:Path(sys.argv[1])
assert m._claim() is None
"""
        try:
            subprocess.run([sys.executable, "-c", code, str(self.root)],
                           cwd=Path(__file__).parent, check=True, timeout=10)
        finally:
            srv.go.set()
        for _ in range(100):
            result = self.api.operation(ack["id"])
            if not result["pending"]:
                break
            time.sleep(.04)
        self.assertEqual(result["mounted"], "A")
        self.assertTrue(result["ok"])
        self.assertTrue(self.api.mount({"model_id": "A"})["already"])
        self.assertTrue(self.api.eject({"model_id": "A"})["ok"])
        self.assertEqual(srv.calls, [("/models/load", "A"), ("/models/unload", "A")])
        self.assertEqual(self.api.operation(ack["id"])["mounted"], "A")

    def test_partial_and_unconfirmed(self):
        srv = self.router()
        srv.models = {"A": "loaded", "B": "ready"}
        result = self.api.eject()
        self.assertFalse(result["ok"])
        self.assertEqual(result["ejected"], ["A"])
        self.assertIn("B", result["failed"])
        self.assertFalse(self.api.eject({"model_id": "B"})["ok"])

    def test_cold_start_never_substitutes(self):
        from hermes_cli.local_runtime import bootstrap
        from hermes_cli import config
        sup = Mock()
        sup.models.return_value = {"B": "unloaded"}
        with patch.object(self.api, "_client", return_value=(None, None)), \
             patch.object(config, "load_config", return_value={"local_runtime": {"enabled": True}}), \
             patch.object(bootstrap, "ensure_local_runtime", return_value=sup):
            self.assertFalse(self.api.mount({"model_id": "A"})["ok"])
            self.assertFalse(self.api.mount({})["ok"])
            sup.load_model.assert_not_called()
            sup.start.assert_not_called()
            sup.models.side_effect = [{"A": "unloaded"}, {"A": "ready"}]
            self.assertEqual(self.api.mount({"model_id": "A"})["mounted"], "A")

    def test_offline_and_load_failure(self):
        with patch.object(self.api, "_client", return_value=(None, None)):
            self.assertFalse(self.api.eject()["ok"])
        sup = Mock()
        sup.load_model.side_effect = RuntimeError("out of VRAM")
        with patch.object(self.api, "_client", return_value=(sup, {"A": "unloaded"})):
            result = self.api.mount({"model_id": "A"})
            self.assertFalse(result["ok"])
            self.assertEqual(result["error"], "out of VRAM")
            sup.load_model.side_effect = None
            sup.models.return_value = {"A": "unloaded"}
            self.assertFalse(self.api.mount({"model_id": "A"})["ok"])

    def test_crashed_worker(self):
        self.api._publish({"pending": True, "id": "interrupted"})
        self.assertFalse(self.api.operation()["pending"])
        self.assertFalse(self.api.operation()["ok"])

    def test_unavailable_supervisor_preserves_strata(self):
        from hermes_cli.local_runtime import bootstrap
        self.api._state.return_value = {"unverified": True}
        with patch.object(bootstrap, "ensure_local_runtime") as boot, \
             patch.object(self.api, "_strata_live", return_value={"S": "loaded"}), \
             patch.object(self.api, "_strata_action") as change, \
             patch("urllib.request.urlopen") as request:
            result = self.api.switch_model({"runtime": "llamacpp", "model_id": "A",
                                            "source": {"runtime": "strata", "model_id": "S"}})
            self.assertFalse(result["ok"])
            self.assertIn("supervisor", result["error"])
            self.assertFalse(self.api._stop()["ok"])
            boot.assert_not_called()
            change.assert_not_called()
            request.assert_not_called()

    def test_switch_http_order(self):
        srv = self.router()
        srv.models["A"] = "loaded"
        srv.go.set()
        body = {"model_id": "B", "runtime": "llamacpp",
                "source": {"model_id": "A", "runtime": "llamacpp"}}
        with patch.object(self.api, "_strata_live", return_value={}):
            result = self.api.switch_model(body)
            self.assertTrue(result["ok"], result)
            self.assertEqual(result["ejected"], ["A"])
            self.assertEqual(result["mounted"], "B")
            self.assertTrue(self.api.switch_model(body)["already"])
        self.assertEqual(srv.calls, [("/models/unload", "A"), ("/models/load", "B")])

    def test_switch_does_not_load_after_failed_eject(self):
        srv = self.router()
        srv.models["B"] = "loaded"
        body = {"model_id": "A", "runtime": "llamacpp",
                "source": {"model_id": "B", "runtime": "llamacpp"}}
        with patch.object(self.api, "_strata_live", return_value={}):
            self.assertFalse(self.api.switch_model(dict(body, model_id="missing"))["ok"])
            self.assertFalse(self.api.switch_model(dict(body, source=dict(body["source"], model_id="C")))["ok"])
            self.assertFalse(srv.calls)
            self.assertFalse(self.api.switch_model(body)["ok"])
            self.assertEqual(srv.calls, [("/models/unload", "B")])

    def test_switch_between_engines(self):
        srv = self.router()
        srv.go.set()
        srv.models["A"] = "loaded"
        llama = {"model_id": "A", "runtime": "llamacpp"}
        strata = {"model_id": "S", "runtime": "strata"}
        def act(body, eject=False, **kwargs):
            self.assertEqual(srv.models["A"], "unloaded")
            srv.calls.append(("strata", "eject" if eject else "load"))
            return {"ok": True, "ejected": ["S"]} if eject else {"ok": True, "mounted": "S"}
        with patch.object(self.api, "_strata_live", side_effect=[{}, {"S": "loaded"}]), \
             patch.object(self.api, "_plan_strata", return_value=["--profile", "test"]), \
             patch.object(self.api, "_strata_action", side_effect=act):
            self.assertTrue(self.api.switch_model(dict(strata, source=llama))["ok"])
            self.assertTrue(self.api.switch_model(dict(llama, source=strata))["ok"])
        self.assertEqual(srv.calls, [("/models/unload", "A"), ("strata", "load"),
                                    ("strata", "eject"), ("/models/load", "A")])
