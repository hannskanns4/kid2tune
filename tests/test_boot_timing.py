import unittest
from unittest.mock import patch

from app import boot_timing


class SpottyReadinessTests(unittest.TestCase):
    @patch.object(boot_timing, "lms_rpc", side_effect=[{"_can": 0}, {"_can": 1}])
    def test_spotify_connect_counts_as_ready(self, rpc):
        self.assertTrue(boot_timing.spotty_ready())
        self.assertEqual(rpc.call_count, 2)

    @patch.object(boot_timing, "lms_rpc", return_value={"_can": 0})
    def test_unavailable_plugins_are_not_ready(self, rpc):
        self.assertFalse(boot_timing.spotty_ready())
        self.assertEqual(rpc.call_count, 2)


if __name__ == "__main__":
    unittest.main()