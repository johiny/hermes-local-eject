import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from test_marketplace import load_api


class CliEnvironment(unittest.TestCase):
    def setUp(self):
        self.api = load_api()
        self.private = ("OPENAI_API_KEY", "HF_TOKEN", "STRATA_API_KEY",
                        "STRATA_TELEMETRY_KEY", "HTTPS_PROXY", "PYTHONPATH",
                        "HERMES_HOME", "AWS_SECRET_ACCESS_KEY", "UNLISTED")
        env = dict.fromkeys(self.private, "test-only")
        env.update(CUDA_VISIBLE_DEVICES="0", STRATA_REQUIRE_SIGNED_COMPONENTS="1",
                   STRATA_PROFILE_DIR="profiles", LOCALAPPDATA=str(Path.cwd()))
        p = patch.dict(os.environ, env)
        p.start()
        self.addCleanup(p.stop)

    def test_actual_child_and_parent(self):
        for strata in (False, True):
            result = subprocess.run(
                [sys.executable, "-I", "-c",
                 "import os,sys;sys.exit(int(any(k in os.environ for k in sys.argv[1:])))",
                 *self.private], env=self.api._cli_env(strata=strata), timeout=10)
            self.assertEqual(result.returncode, 0)
        for key in self.private:
            self.assertEqual(os.environ[key], "test-only")

    def test_strata_commands_use_filtered_environment(self):
        with patch.object(Path, "is_file", return_value=True), \
             patch("shutil.which", return_value="/bin/strata"), \
             patch("subprocess.run") as run:
            run.return_value = subprocess.CompletedProcess([], 0, '{"ok":true}', "")
            for args in (("models", "list"), ("profile", "list"),
                         ("runtime", "start"), ("runtime", "stop")):
                self.api._strata_cli(*args)
                env = run.call_args.kwargs["env"]
                self.assertTrue(set(self.private).isdisjoint(env))
                self.assertEqual(env["CUDA_VISIBLE_DEVICES"], "0")
                self.assertEqual(env["STRATA_REQUIRE_SIGNED_COMPONENTS"], "1")
                self.assertEqual(env["STRATA_PROFILE_DIR"], "profiles")

    def test_gpu_probe_has_no_strata_or_user_config(self):
        with patch("shutil.which", return_value="nvidia-smi"), patch("subprocess.run") as run:
            run.return_value = subprocess.CompletedProcess([], 0, "32, 128", "")
            self.assertEqual(self.api._vram()["used_mb"], 32)
            env = run.call_args.kwargs["env"]
            self.assertTrue(set(self.private).isdisjoint(env))
            for key in ("PATH", "HOME", "STRATA_PROFILE_DIR", "LOCALAPPDATA"):
                self.assertNotIn(key, env)
            if os.name == "nt" and "PROGRAMFILES" in os.environ:
                self.assertIn("PROGRAMFILES", env)
