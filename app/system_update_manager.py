"""Debian package and Lyrion Music Server core updates."""
import logging
import os
import queue
import re
import subprocess
import tarfile
import threading
import time
import uuid
from collections import deque
from email.parser import Parser
from html.parser import HTMLParser
from urllib.parse import parse_qs, urlparse
from urllib.request import Request, urlopen

log = logging.getLogger(__name__)

LMS_PACKAGES = ("lyrionmusicserver", "logitechmediaserver")
LMS_UPDATE_CACHE_DIR = "/var/lib/squeezeboxserver/cache/updates"
_VERSION_RE = re.compile(r"(?:^|[^0-9])v?(\d+)\.(\d+)\.(\d+)")
_APT_PACKAGE_RE = re.compile(r"^[a-z0-9][a-z0-9+.-]*$")
_APT_UPDATE_RE = re.compile(
    r"^Inst\s+(\S+)(?:\s+\[([^\]]+)\])?\s+\(([^\s)]+)", re.MULTILINE
)
_MAX_OUTPUT_CHARS = 16_000
_JOB_LOCK = threading.Lock()
_STATE_LOCK = threading.Lock()
_STATE = {
    "running": False,
    "action": "",
    "phase": "idle",
    "message": "",
    "result": None,
    "error": "",
    "output": "",
}


class UpdateError(RuntimeError):
    """An update operation could not safely continue."""


class _InstallerLinkParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.paths = []

    def handle_starttag(self, tag, attrs):
        if tag.lower() != "a":
            return
        href = dict(attrs).get("href", "")
        self.paths.extend(parse_qs(urlparse(href).query).get("installerFile", []))


def parse_lms_installer_paths(html: str) -> list:
    """Extract installer paths linked by LMS's update-information page."""
    parser = _InstallerLinkParser()
    parser.feed(html)
    return list(dict.fromkeys(parser.paths))


def parse_apt_simulation(output: str) -> dict:
    """Parse the stable Inst/kept-back lines from `apt-get -s upgrade`."""
    updates = [
        {"name": name, "current": current or "", "available": available}
        for name, current, available in _APT_UPDATE_RE.findall(output)
    ]
    held_back = []
    marker = "The following packages have been kept back:"
    lines = output.splitlines()
    for index, line in enumerate(lines):
        if marker in line:
            for held_line in lines[index + 1:]:
                if not held_line.startswith((" ", "\t")) or not held_line.strip():
                    break
                held_back.extend(held_line.split())
            break
    return {"updates": updates, "held_back": sorted(set(held_back))}


def version_tuple(version: str):
    """Return the upstream X.Y.Z version embedded in an LMS package version."""
    match = _VERSION_RE.search(version or "")
    if not match:
        return None
    return tuple(int(part) for part in match.groups())


def _run(args, timeout=60):
    env = os.environ.copy()
    env.update({"DEBIAN_FRONTEND": "noninteractive", "LC_ALL": "C"})
    try:
        process = subprocess.Popen(
            args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace", bufsize=1, env=env,
        )
    except Exception as exc:
        raise UpdateError(f"Could not run {args[0]}: {exc}") from exc

    output_queue = queue.Queue()

    def read_output():
        try:
            for line in process.stdout:
                output_queue.put(line)
        finally:
            process.stdout.close()
            output_queue.put(None)

    reader = threading.Thread(target=read_output, daemon=True)
    reader.start()
    deadline = time.monotonic() + timeout
    output_tail = deque()
    output_size = 0
    stream_finished = False
    while not stream_finished:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            process.kill()
            process.wait()
            reader.join(timeout=1)
            raise UpdateError(f"{args[0]} timed out after {timeout} seconds")
        try:
            line = output_queue.get(timeout=min(0.2, remaining))
        except queue.Empty:
            if process.poll() is not None and not reader.is_alive():
                break
            continue
        if line is None:
            stream_finished = True
            continue
        output_tail.append(line)
        output_size += len(line)
        while output_size > _MAX_OUTPUT_CHARS and output_tail:
            output_size -= len(output_tail.popleft())
        _append_output(line)

    returncode = process.wait()
    reader.join(timeout=1)
    return subprocess.CompletedProcess(args, returncode, "".join(output_tail), "")


def _append_output(text: str):
    with _STATE_LOCK:
        _STATE["output"] = (_STATE.get("output", "") + text)[-_MAX_OUTPUT_CHARS:]


def _require_root():
    if not hasattr(os, "geteuid") or os.geteuid() != 0:
        raise UpdateError("System updates require the root service account.")


def _require_healthy_dpkg():
    result = _run(["dpkg", "--audit"], timeout=30)
    if result.returncode != 0 or result.stdout.strip() or result.stderr.strip():
        detail = (result.stdout + result.stderr).strip()
        raise UpdateError("dpkg needs repair before updates can run: " + detail[:1200])


def _apt_simulation():
    _require_root()
    _require_healthy_dpkg()
    refresh = _run(
        ["apt-get", "-o", "DPkg::Lock::Timeout=60", "update"], timeout=600,
    )
    if refresh.returncode != 0:
        raise UpdateError("APT index refresh failed: " + (refresh.stderr or refresh.stdout)[-2000:])

    simulation = _run(
        ["apt-get", "-s", "-o", "DPkg::Lock::Timeout=60", "upgrade"],
        timeout=180,
    )
    if simulation.returncode != 0:
        raise UpdateError("APT update preview failed: " + (simulation.stderr or simulation.stdout)[-2000:])
    parsed = parse_apt_simulation(simulation.stdout)
    system_updates = [u for u in parsed["updates"] if u["name"] not in LMS_PACKAGES]
    lms_updates = [u for u in parsed["updates"] if u["name"] in LMS_PACKAGES]
    return {
        "updates": system_updates,
        "lms_package_updates": lms_updates,
        "held_back": parsed["held_back"],
    }


def _installed_lms_package():
    for package in LMS_PACKAGES:
        result = _run(
            ["dpkg-query", "-W", "-f=${Version}", package], timeout=15,
        )
        if result.returncode == 0 and result.stdout.strip():
            return package, result.stdout.strip()
    return None, ""


def _lms_update_page():
    try:
        import config_manager
        port = int(config_manager.read_config().get("lms_port", 9000))
        if not 1 <= port <= 65535:
            raise ValueError("invalid LMS port")
        request = Request(
            f"http://127.0.0.1:{port}/updateinfo.html",
            headers={"User-Agent": "kid2tune-updater"},
        )
        with urlopen(request, timeout=20) as response:
            html = response.read(4_000_001)
    except Exception as exc:
        raise UpdateError(f"Could not read the LMS update page: {exc}") from exc
    if len(html) > 4_000_000:
        raise UpdateError("The LMS update page is unexpectedly large.")
    return html.decode("utf-8", errors="replace")


def _cached_lms_package(package: str, installed: str):
    """Find and validate the newer package staged by LMS's own updater."""
    page = _lms_update_page()
    cache_dir = os.path.realpath(LMS_UPDATE_CACHE_DIR)
    candidates = []
    for path in parse_lms_installer_paths(page):
        if not os.path.isabs(path) or os.path.islink(path) or not os.path.isfile(path):
            continue
        if os.path.realpath(os.path.dirname(path)) != cache_dir:
            continue
        if not re.fullmatch(re.escape(package) + r"_[A-Za-z0-9.+~-]+\.deb", os.path.basename(path)):
            continue
        deb_package, deb_version, deb_arch = _deb_fields(path)
        if deb_package != package:
            continue
        architecture = _run(["dpkg", "--print-architecture"], timeout=15)
        if architecture.returncode != 0 or deb_arch not in ("all", architecture.stdout.strip()):
            continue
        if _debian_version_greater(deb_version, installed):
            candidates.append({"path": path, "version": deb_version})

    if not candidates:
        return None
    newest = candidates[0]
    for candidate in candidates[1:]:
        if _debian_version_greater(candidate["version"], newest["version"]):
            newest = candidate
    return newest


def _check_lms_core(apt_updates=None):
    package, installed = _installed_lms_package()
    if not package:
        return {"error": "No supported LMS server package is installed."}
    installed_version = version_tuple(installed)
    if installed_version is None:
        return {
            "package": package,
            "installed": installed,
            "available": "",
            "update_available": False,
            "error": "The installed LMS package version could not be parsed.",
        }
    apt_candidate = next(
        (item for item in (apt_updates or []) if item["name"] == package), None
    )
    if apt_candidate and _debian_version_greater(apt_candidate["available"], installed):
        return {
            "package": package,
            "installed": installed,
            "available": apt_candidate["available"],
            "source": "apt",
            "update_available": True,
        }

    cached = _cached_lms_package(package, installed)
    return {
        "package": package,
        "installed": installed,
        "available": cached["version"] if cached else installed,
        "source": "lms-updater",
        "update_available": cached is not None,
    }


def _check_updates():
    _set_state(phase="apt-check", message="Refreshing package lists and simulating upgrades.")
    debian = _apt_simulation()
    _set_state(phase="lms-check", message="Checking the official LMS stable release.")
    try:
        lms = _check_lms_core(debian["lms_package_updates"])
    except UpdateError as exc:
        lms = {"error": str(exc)}
    return {"debian": debian, "lms_core": lms}


def _apply_debian_updates():
    preview = _apt_simulation()
    package_names = [
        item["name"] for item in preview["updates"]
        if item["name"] not in LMS_PACKAGES
        and _APT_PACKAGE_RE.fullmatch(item["name"])
    ]
    if not package_names:
        return {
            "message": "No Debian package updates are available.",
            "updated": [],
            "held_back": preview["held_back"],
            "reboot_required": os.path.exists("/var/run/reboot-required"),
        }

    _set_state(phase="debian-install", message=f"Installing {len(package_names)} Debian package update(s).")
    result = _run(
        [
            "apt-get", "-y", "--no-install-recommends", "--no-remove",
            "--only-upgrade", "-o", "DPkg::Lock::Timeout=60", "install",
            *package_names,
        ],
        timeout=1800,
    )
    if result.returncode != 0:
        raise UpdateError("Debian package update failed: " + (result.stderr or result.stdout)[-2500:])
    return {
        "message": f"Updated {len(package_names)} Debian package(s).",
        "updated": package_names,
        "held_back": preview["held_back"],
        "reboot_required": os.path.exists("/var/run/reboot-required"),
        "output": (result.stdout or "")[-3000:],
    }


def _backup_lms_preferences():
    preferences = "/var/lib/squeezeboxserver/prefs"
    if not os.path.isdir(preferences):
        return ""
    backup_dir = "/var/backups/kid2tune"
    os.makedirs(backup_dir, mode=0o700, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
    backup_path = os.path.join(backup_dir, f"lms-prefs-{stamp}.tar.gz")
    with tarfile.open(backup_path, "w:gz") as archive:
        archive.add(preferences, arcname="prefs")
    os.chmod(backup_path, 0o600)
    return backup_path


def _deb_fields(path: str):
    result = _run(
        ["dpkg-deb", "-f", path, "Package", "Version", "Architecture"],
        timeout=30,
    )
    if result.returncode != 0:
        raise UpdateError("The LMS update package is invalid: " + (result.stderr or result.stdout)[-1000:])
    control = Parser().parsestr(result.stdout)
    fields = tuple(
        control.get(name, "").strip()
        for name in ("Package", "Version", "Architecture")
    )
    if not all(fields):
        raise UpdateError("The LMS update package metadata is incomplete.")
    return fields


def _debian_version_greater(candidate: str, current: str) -> bool:
    result = _run(["dpkg", "--compare-versions", candidate, "gt", current], timeout=15)
    if result.returncode not in (0, 1):
        raise UpdateError("Could not compare LMS Debian package versions.")
    return result.returncode == 0


def _apply_lms_core_update():
    _require_root()
    _require_healthy_dpkg()
    package, installed = _installed_lms_package()
    if not package:
        raise UpdateError("No supported LMS server package is installed.")

    apt_preview = _apt_simulation()
    apt_candidate = next(
        (item for item in apt_preview["lms_package_updates"] if item["name"] == package),
        None,
    )
    if apt_candidate and _debian_version_greater(apt_candidate["available"], installed):
        _set_state(phase="lms-install", message=f"Installing LMS {apt_candidate['available']} from APT.")
        install = _run(
            [
                "apt-get", "-y", "--no-install-recommends", "--no-remove",
                "--only-upgrade", "-o", "DPkg::Lock::Timeout=60", "install", package,
            ],
            timeout=1800,
        )
        if install.returncode != 0:
            raise UpdateError("LMS APT update failed: " + (install.stderr or install.stdout)[-2500:])
        service = "lyrionmusicserver" if package == "lyrionmusicserver" else "logitechmediaserver"
        restart = _run(["systemctl", "restart", service], timeout=60)
        if restart.returncode != 0:
            raise UpdateError("LMS was updated, but its service restart failed: " + (restart.stderr or restart.stdout)[-1500:])
        return {
            "message": f"LMS {apt_candidate['available']} installed successfully from APT.",
            "installed": apt_candidate["available"],
        }

    cached = _cached_lms_package(package, installed)
    if not cached:
        return {"message": "No newer LMS package is currently offered by the LMS updater."}
    deb_path = cached["path"]
    deb_version = cached["version"]

    simulation = _run(
        ["apt-get", "-s", "--no-install-recommends", "--no-remove", "install", deb_path],
        timeout=180,
    )
    if simulation.returncode != 0 or re.search(r"^Remv\s", simulation.stdout, re.MULTILINE):
        raise UpdateError("APT could not safely resolve the LMS update without removing packages.")

    _set_state(phase="lms-backup", message="Backing up LMS preferences before installation.")
    backup_path = _backup_lms_preferences()
    _set_state(phase="lms-install", message=f"Installing LMS {deb_version}.")
    install = _run(
        [
            "apt-get", "-y", "--no-install-recommends", "--no-remove",
            "-o", "DPkg::Lock::Timeout=60", "install", deb_path,
        ],
        timeout=1800,
    )
    if install.returncode != 0:
        raise UpdateError("LMS core update failed: " + (install.stderr or install.stdout)[-2500:])

    _set_state(phase="lms-restart", message="Restarting the LMS server.")
    service = "lyrionmusicserver" if package == "lyrionmusicserver" else "logitechmediaserver"
    restart = _run(["systemctl", "restart", service], timeout=60)
    if restart.returncode != 0:
        raise UpdateError("LMS was installed, but its service restart failed: " + (restart.stderr or restart.stdout)[-1500:])
    return {
        "message": f"LMS {deb_version} installed successfully.",
        "installed": deb_version,
        "backup": backup_path,
    }


def _set_state(**values):
    with _STATE_LOCK:
        _STATE.update(values)


def _run_job(action: str, job_id: str):
    try:
        if action == "check":
            result = _check_updates()
        elif action == "debian":
            result = _apply_debian_updates()
        else:
            result = _apply_lms_core_update()
        _set_state(
            running=False, phase="complete", message=result.get("message", "Update operation complete."),
            result=result, error="",
        )
    except Exception as exc:
        log.exception("System update job %s failed", action)
        _set_state(running=False, phase="failed", message="Update operation failed.",
                   result=None, error=str(exc)[:2500])
    finally:
        with _STATE_LOCK:
            if _STATE.get("id") == job_id:
                _STATE["finished"] = time.time()
        _JOB_LOCK.release()


def start_job(action: str):
    """Start one serialized check or update job; return (started, status)."""
    if action not in {"check", "debian", "lms"}:
        return False, {"message": "Unknown update action."}
    if not _JOB_LOCK.acquire(blocking=False):
        return False, get_status()

    job_id = uuid.uuid4().hex
    with _STATE_LOCK:
        _STATE.clear()
        _STATE.update({
            "id": job_id,
            "running": True,
            "action": action,
            "phase": "starting",
            "message": "Update job started.",
            "result": None,
            "error": "",
            "output": "",
            "started": time.time(),
            "finished": None,
        })
    try:
        threading.Thread(target=_run_job, args=(action, job_id), daemon=True).start()
    except Exception:
        _JOB_LOCK.release()
        raise
    return True, get_status()


def get_status():
    with _STATE_LOCK:
        return dict(_STATE)