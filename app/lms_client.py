"""
lms_client.py – JSON-RPC wrapper for Lyrion Music Server
"""
import json
import os
import re
import time
import socket
import logging
import requests
from urllib.parse import urlsplit

log = logging.getLogger(__name__)

DIR = os.path.dirname(os.path.abspath(__file__))

import config_manager


def _cfg():
    return config_manager.read_config()


def normalize_spotify_url(value: str) -> str:
    """Convert supported Spotify web links to LMS-compatible Spotify URIs."""
    try:
        parsed = urlsplit(value)
    except ValueError:
        return value
    if parsed.scheme not in ("http", "https") or parsed.hostname != "open.spotify.com":
        return value

    parts = [part for part in parsed.path.split("/") if part]
    if parts and parts[0].startswith("intl-"):
        parts = parts[1:]
    if len(parts) != 2 or parts[0] not in {"track", "album", "playlist", "artist"}:
        return value
    if not re.fullmatch(r"[A-Za-z0-9]+", parts[1]):
        return value
    return f"spotify:{parts[0]}:{parts[1]}"


class LMSRpcError(RuntimeError):
    """Raised when an LMS JSON-RPC request fails."""


def _rpc(params: list, timeout: float = 3, strict: bool = False):
    try:
        method = str(params[1][0])
    except (IndexError, TypeError):
        method = "unknown"
    started = time.monotonic()
    try:
        cfg = _cfg()
        url = f"http://{cfg['lms_host']}:{cfg['lms_port']}/jsonrpc.js"
        payload = {"id": 1, "method": "slim.request", "params": params}
        response = requests.post(url, json=payload, timeout=timeout)
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, dict) or data.get("error"):
            raise ValueError(f"Invalid LMS RPC response: {data!r}")
        if "result" not in data:
            raise ValueError("LMS RPC response has no result")
        result = data["result"]
        log.debug("LMS RPC completed method=%s elapsed_ms=%d", method,
                  int((time.monotonic() - started) * 1000))
        return result if isinstance(result, dict) else {}
    except Exception as e:
        log.warning("LMS RPC failed method=%s elapsed_ms=%d: %s", method,
                    int((time.monotonic() - started) * 1000), e)
        if strict:
            raise LMSRpcError(str(e)) from e
        return {}


# ── Player ID Cache ──────────────────────────────────────────────────────────
_cached_player_id = ""
_player_id_time = 0.0
_PLAYER_CACHE_TTL = 60  # seconds


def _get_player_id() -> str:
    """Determines the MAC address of the local player (with caching)."""
    global _cached_player_id, _player_id_time
    now = time.time()
    if _cached_player_id and (now - _player_id_time) < _PLAYER_CACHE_TTL:
        return _cached_player_id

    hostname = socket.gethostname()
    result = _rpc(["", ["players", 0, 50]])
    players = result.get("players_loop", [])
    pid = ""
    for p in players:
        if p.get("name", "").lower() == hostname.lower():
            pid = p.get("playerid", "")
            break
    if not pid and players:
        pid = players[0].get("playerid", "")
    if pid:
        _cached_player_id = pid
        _player_id_time = now
    return pid


def is_local_player_registered() -> bool:
    """True when LMS lists the Squeezelite player running on this host."""
    hostname = socket.gethostname().lower()
    players = _rpc(["", ["players", 0, 50]]).get("players_loop", [])
    return any(p.get("name", "").lower() == hostname for p in players)


def invalidate_player_cache():
    """Reset cache (e.g. after multiroom switch)."""
    global _cached_player_id, _player_id_time
    _cached_player_id = ""
    _player_id_time = 0.0


def _player_cmd(cmd: list):
    pid = _get_player_id()
    if pid:
        return _rpc([pid, cmd])
    return {}


# ── Playback Control ─────────────────────────────────────────────────────────

def play():
    _player_cmd(["play"])


def pause():
    _player_cmd(["pause"])


def toggle_pause():
    status = get_status()
    if status.get("mode") == "play":
        _player_cmd(["pause"])
    else:
        _player_cmd(["play"])


def next_track():
    _player_cmd(["playlist", "index", "+1"])


def prev_track():
    _player_cmd(["playlist", "index", "-1"])


# Last successfully computed volume limit. Used as a conservative fallback if
# reading the config transiently fails, so a glitch never silently unlocks the
# full 100% volume on a children's box. Starts at a safe moderate level.
_LAST_MAX_VOLUME = 60


def _get_max_volume() -> int:
    """Reads the volume limit from config.json, with optional day/night schedule."""
    global _LAST_MAX_VOLUME
    try:
        cfg = _cfg()
        base_max = int(cfg.get("volume_max", 100))
        result = base_max

        schedule = cfg.get("volume_schedule")
        if schedule:
            from datetime import datetime
            now = datetime.now().strftime("%H:%M")
            for period in schedule.values():
                start = period.get("from", "00:00")
                end = period.get("to", "23:59")
                limit = int(period.get("max", 100))
                if start <= end:
                    if start <= now < end:
                        result = min(base_max, limit)
                        break
                else:  # Across midnight (e.g. 20:00–06:00)
                    if now >= start or now < end:
                        result = min(base_max, limit)
                        break
        _LAST_MAX_VOLUME = result
        return result
    except Exception:
        # Config read failed: fall back to the last known limit instead of 100%.
        return _LAST_MAX_VOLUME


def set_volume(level: int):
    """Set volume (0 to volume_max)."""
    vmax = _get_max_volume()
    level = max(0, min(vmax, int(level)))
    _player_cmd(["mixer", "volume", str(level)])


def get_volume() -> int:
    result = _player_cmd(["mixer", "volume", "?"])
    try:
        return int(float(result.get("_volume", 0)))
    except Exception:
        return 0


def volume_up(step: int = 5):
    current = get_volume()
    vmax = _get_max_volume()
    new_vol = min(current + step, vmax)
    _player_cmd(["mixer", "volume", str(new_vol)])


def volume_down(step: int = 5):
    _player_cmd(["mixer", "volume", f"-{step}"])


def _artwork_from_track(track: dict) -> str:
    """Artwork path/URL from an LMS track dict.
    Remote streams (Spotify/radio) deliver artwork_url (tag K),
    local tracks a coverid (tag c) / artwork_track_id (tag J)."""
    artwork = (track.get("artwork_url") or "").strip()
    if not artwork:
        cover_id = track.get("coverid") or track.get("artwork_track_id") or ""
        if cover_id:
            artwork = f"/music/{cover_id}/cover.jpg"
    if artwork and not artwork.startswith(("http://", "https://", "/")):
        artwork = "/" + artwork
    return artwork


def get_status() -> dict:
    """Returns the current playback status."""
    result = _player_cmd(["status", "-", 1, "tags:acdltuKJ"])
    pl = result.get("playlist_loop", [{}])
    track = pl[0] if pl else {}
    duration = track.get("duration", 0) or 0
    elapsed = result.get("time", 0) or 0
    artwork = _artwork_from_track(track)
    return {
        "mode":     result.get("mode", "stop"),        # play / pause / stop
        "title":    track.get("title", ""),
        "artist":   track.get("artist", ""),
        "album":    track.get("album", ""),
        "artwork":  artwork,
        "duration": float(duration),
        "elapsed":  float(elapsed),
        "volume":   get_volume(),
    }


def lms_base_url() -> str:
    """Base URL of the LMS HTTP interface (e.g. http://localhost:9000)."""
    cfg = _cfg()
    return f"http://{cfg['lms_host']}:{cfg['lms_port']}"


def get_current_artwork_url() -> str:
    """LMS URL for the cover of the currently playing track.
    Works for local files as well as remote streams (Spotify, radio)."""
    pid = _get_player_id()
    if not pid:
        return ""
    return f"{lms_base_url()}/music/current/cover.jpg?player={pid}"


# ── Library Search ───────────────────────────────────────────────────────────

def search(query: str, search_type: str = "tracks") -> list:
    """
    Searches the LMS library.
    search_type: 'tracks', 'albums', 'playlists'
    The LMS command for songs is 'titles', not 'tracks'.
    """
    cmd_map = {
        "tracks":    "titles",
        "albums":    "albums",
        "playlists": "playlists",
    }
    key_map = {
        "tracks":    "titles_loop",
        "albums":    "albums_loop",
        "playlists": "playlists_loop",
    }
    lms_cmd = cmd_map.get(search_type, "titles")
    result = _rpc(["", [lms_cmd, 0, 50, "search:" + query]])
    items = result.get(key_map.get(search_type, "titles_loop"), [])
    return items


def get_item_artwork(item_type: str, item_id: str) -> str:
    """Artwork for a library item without playing it.
    item_type: 'album', 'playlist', 'track' (LMS id) or 'url' (e.g. file://…).
    Returns an LMS-relative path (/music/…), an absolute URL, or ''."""
    try:
        if item_type == "album":
            result = _rpc(["", ["albums", 0, 1, f"album_id:{item_id}", "tags:j"]])
            loop = result.get("albums_loop", [])
            cover_id = loop[0].get("artwork_track_id", "") if loop else ""
            return f"/music/{cover_id}/cover.jpg" if cover_id else ""
        if item_type == "playlist":
            result = _rpc(["", ["playlists", "tracks", 0, 1,
                                f"playlist_id:{item_id}", "tags:cJK"]])
            loop = result.get("playlisttracks_loop", [])
            return _artwork_from_track(loop[0]) if loop else ""
        if item_type == "track":
            result = _rpc(["", ["songinfo", 0, 100,
                                f"track_id:{item_id}", "tags:cJK"]])
        elif item_type == "url":
            result = _rpc(["", ["songinfo", 0, 100,
                                f"url:{item_id}", "tags:cJK"]])
        else:
            return ""
        # songinfo returns a list of single-key dicts
        merged = {}
        for d in result.get("songinfo_loop", []):
            if isinstance(d, dict):
                merged.update(d)
        return _artwork_from_track(merged)
    except Exception as e:
        log.debug(f"get_item_artwork({item_type}, {item_id}) failed: {e}")
        return ""


def play_item(item_type: str, item_id: str, label: str = "") -> tuple[bool, str]:
    """
    Plays an LMS item.
    item_type: 'track', 'album', 'playlist', 'url'
    item_id:   LMS ID or URL
    label:     optional display name for the history (e.g. RFID card label)
    """
    pid = _get_player_id()
    if not pid:
        return False, "player_not_found"
    item_id = normalize_spotify_url(item_id)
    # Spotify URIs and URLs are always treated as URL type
    if item_id.startswith(("spotify:", "http://", "https://")):
        item_type = "url"
    if item_type == "track":
        params = [pid, ["playlistcontrol", "cmd:load", f"track_id:{item_id}"]]
    elif item_type == "album":
        params = [pid, ["playlistcontrol", "cmd:load", f"album_id:{item_id}"]]
    elif item_type == "playlist":
        params = [pid, ["playlistcontrol", "cmd:load", f"playlist_id:{item_id}"]]
    elif item_type == "url":
        params = [pid, ["playlist", "play", item_id]]
    else:
        return False, "unsupported_item_type"
    try:
        _rpc(params, strict=True)
    except LMSRpcError as e:
        return False, str(e)
    try:
        import play_history
        play_history.record_play(item_type, item_id, label)
    except Exception as e:
        log.debug(f"play_history record failed: {e}")
    return True, "submitted"


def play_local_album(file_paths: list, album_id: str, label: str = ""):
    """Replaces the current queue with local files and starts the album."""
    pid = _get_player_id()
    if not pid or not file_paths:
        return
    from urllib.parse import quote
    _rpc([pid, ["playlist", "clear"]])
    for path in file_paths:
        url = "file://" + quote(os.path.abspath(path), safe="/:\\")
        _rpc([pid, ["playlist", "add", url]])
    _rpc([pid, ["play"]])
    try:
        import play_history
        play_history.record_play("local_album", album_id, label)
    except Exception as e:
        log.debug(f"play_history record failed: {e}")


# ── Multiroom Sync ───────────────────────────────────────────────────────────

def get_all_players() -> list:
    """Returns all players registered with LMS."""
    result = _rpc(["", ["players", 0, 50]])
    return result.get("players_loop", [])


def sync_to(slave_id: str, master_id: str):
    """Synchronizes a slave player with the master.
    LMS sync command: master adds slave to its group."""
    _rpc([master_id, ["sync", slave_id]])


def unsync(player_id: str):
    """Removes a player from the sync group."""
    _rpc([player_id, ["sync", "-"]])


def get_sync_groups() -> list:
    """Returns the current sync groups."""
    result = _rpc(["", ["syncgroups", "?"]])
    return result.get("syncgroups_loop", [])


def is_server_reachable() -> bool:
    """Checks whether the LMS server is reachable."""
    try:
        cfg = _cfg()
        host = cfg.get("lms_host", "localhost")
        port = cfg.get("lms_port", 9000)
        # Direct TCP check on IPv4 (avoids IPv6 timeout)
        import socket as _sock
        s = _sock.socket(_sock.AF_INET, _sock.SOCK_STREAM)
        s.settimeout(2)
        try:
            s.connect((host, int(port)))
        finally:
            s.close()
        return True
    except Exception:
        return False


def is_spotify_available() -> bool:
    """Checks whether the Spotify plugin (Spotty) is active in LMS."""
    try:
        # Method 1: Query plugin list
        result = _rpc(["", ["can", "spotty", "items", "?"]])
        if result.get("_can", 0) == 1:
            return True
        # Method 2: Check Spotify Connect
        result2 = _rpc(["", ["can", "spotifyconnect", "items", "?"]])
        if result2.get("_can", 0) == 1:
            return True
        return False
    except Exception:
        return False
