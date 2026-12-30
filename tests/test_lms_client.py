import sys
from types import ModuleType, SimpleNamespace
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

config_manager = ModuleType("config_manager")
config_manager.read_config = lambda: {"lms_host": "localhost", "lms_port": 9000}
sys.modules["config_manager"] = config_manager
import lms_client
sys.modules.pop("config_manager", None)


class LMSRpcTests(unittest.TestCase):
    def test_spotify_links_normalize_and_other_values_are_preserved(self):
        cases = (
            ("https://open.spotify.com/track/AbC123?si=share", "spotify:track:AbC123"),
            ("https://open.spotify.com/intl-de/album/AbC123/", "spotify:album:AbC123"),
            ("https://open.spotify.com/show/AbC123", "https://open.spotify.com/show/AbC123"),
            ("https://example.com/track/AbC123", "https://example.com/track/AbC123"),
            ("spotify:track:AbC123", "spotify:track:AbC123"),
        )
        for value, expected in cases:
            with self.subTest(value=value):
                self.assertEqual(lms_client.normalize_spotify_url(value), expected)

    @patch.object(lms_client, "_cfg", return_value={"lms_host": "localhost", "lms_port": 9000})
    @patch.object(lms_client.requests, "post", side_effect=lms_client.requests.Timeout("timeout"))
    def test_strict_rpc_raises_on_timeout(self, _post, _config):
        with self.assertRaises(lms_client.LMSRpcError):
            lms_client._rpc(["player", ["playlist", "play", "spotify:track:abc"]], strict=True)

    @patch.object(lms_client, "_cfg", side_effect=OSError("config unavailable"))
    def test_strict_rpc_wraps_configuration_errors(self, _config):
        with self.assertRaises(lms_client.LMSRpcError):
            lms_client._rpc(["player", ["playlist", "play", "spotify:track:abc"]], strict=True)

    @patch.object(lms_client, "_cfg", return_value={"lms_host": "localhost", "lms_port": 9000})
    @patch.object(lms_client.requests, "post", side_effect=lms_client.requests.Timeout("timeout"))
    def test_best_effort_rpc_keeps_empty_result_on_timeout(self, _post, _config):
        self.assertEqual(lms_client._rpc(["", ["players", 0, 5]]), {})

    @patch.object(lms_client, "_cfg", return_value={"lms_host": "localhost", "lms_port": 9000})
    @patch.object(lms_client.requests, "post")
    def test_strict_rpc_accepts_empty_success_result(self, post, _config):
        response = post.return_value
        response.json.return_value = {"result": None}
        self.assertEqual(lms_client._rpc(["player", ["play"]], strict=True), {})

    @patch.object(lms_client, "_get_player_id", return_value="player")
    @patch.object(lms_client, "_rpc", side_effect=lms_client.LMSRpcError("timeout"))
    def test_failed_play_does_not_record_history(self, _rpc, _player):
        record_play = Mock()
        history = SimpleNamespace(record_play=record_play)
        with patch.dict(sys.modules, {"play_history": history}):
            result = lms_client.play_item("url", "spotify:track:abc")

        self.assertEqual(result, (False, "timeout"))
        record_play.assert_not_called()

    @patch.object(lms_client, "_get_player_id", return_value="player")
    @patch.object(lms_client, "_rpc", return_value={})
    def test_accepted_play_records_history(self, _rpc, _player):
        record_play = Mock()
        history = SimpleNamespace(record_play=record_play)
        with patch.dict(sys.modules, {"play_history": history}):
            result = lms_client.play_item("url", "https://open.spotify.com/track/abc?si=share")

        self.assertEqual(result, (True, "submitted"))
        _rpc.assert_called_once_with(["player", ["playlist", "play", "spotify:track:abc"]], strict=True)
        record_play.assert_called_once_with("url", "spotify:track:abc", "")


if __name__ == "__main__":
    unittest.main()