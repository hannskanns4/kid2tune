import importlib
import sys
import unittest
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

config_manager_stub = ModuleType("config_manager")
config_manager_stub.read_config = lambda: {}
lms_client_stub = ModuleType("lms_client")
cluster_auth_stub = ModuleType("cluster_auth")
cluster_auth_stub.signed_request = None
with patch.dict(sys.modules, {
    "config_manager": config_manager_stub,
    "lms_client": lms_client_stub,
    "cluster_auth": cluster_auth_stub,
}):
    multiroom_manager = importlib.import_module("multiroom_manager")


class MultiroomDiscoveryTests(unittest.TestCase):
    def test_empty_scan_result_is_cached(self):
        response = SimpleNamespace(ok=False)
        with (
            patch.object(multiroom_manager, "get_own_ip", return_value="192.168.1.2"),
            patch.object(multiroom_manager, "_cluster_secret", return_value="secret"),
            patch.object(multiroom_manager, "_discovery_cache", {}),
            patch.object(multiroom_manager.cluster_auth, "signed_request", return_value=response) as probe,
        ):
            self.assertEqual(multiroom_manager.discover_boxes(), [])
            calls_after_first_scan = probe.call_count
            self.assertEqual(calls_after_first_scan, 253)
            self.assertEqual(multiroom_manager.discover_boxes(), [])
            self.assertEqual(probe.call_count, calls_after_first_scan)


if __name__ == "__main__":
    unittest.main()