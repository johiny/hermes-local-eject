import importlib.util
import os
from pathlib import Path
import unittest
from unittest.mock import patch


class RecoveryPolicy(unittest.TestCase):
    def threads(self, long_lived=True, **env):
        path = Path(__file__).resolve().parents[1] / "runtime_boot.py"
        spec = importlib.util.spec_from_file_location("test_boot_policy", path)
        boot = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(boot)
        with patch.dict(os.environ, env, clear=True), \
             patch.object(boot, "_long_lived_host", return_value=long_lived), \
             patch.object(boot, "_loop_running", return_value=False), \
             patch.object(boot.threading, "Thread") as thread:
            boot.start_once()
            boot.start_once()
            return [call.kwargs["target"].__name__ for call in thread.call_args_list]

    def test_default_starts_only_boot(self):
        self.assertEqual(self.threads(), ["_boot"])
        for value in ("0", "", "false", "unexpected"):
            self.assertEqual(self.threads(LOCAL_EJECT_AUTO_RECOVERY=value), ["_boot"])

    def test_explicit_opt_in_requires_long_lived_host(self):
        self.assertEqual(self.threads(LOCAL_EJECT_AUTO_RECOVERY="1"), ["_boot", "_heal_loop"])
        self.assertEqual(self.threads(False, LOCAL_EJECT_AUTO_RECOVERY="1"), ["_boot"])

    def test_global_disable_takes_precedence(self):
        self.assertEqual(self.threads(LOCAL_EJECT_AUTO_RECOVERY="1",
                                      HERMES_NO_LOCAL_RUNTIME_BOOT="1"), [])
