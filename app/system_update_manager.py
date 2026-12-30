"""Debian package and Lyrion Music Server core updates."""
import json
import logging
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import threading
import time
import uuid
from urllib.request import Request, urlopen

log = logging.getLogger(__name__)

LMS_PACKAGES = ("lyrionmusicserver", "logitechmediaserver")
LMS_RELEASE_API = "https://api.github.com/repos/LMS-Community/slimserver/releases/latest"
LMS_DEB_URL = (
    "https://downloads.lms-community.org/LyrionMusicServer_v{version}/"
    "lyrionmusicserver_{version}_all.deb"
)
_VERSION_RE = re.compile(r"(?:^|[^0-9])v?(\d+)\.(\d+)\.(\d+)")
_APT_PACKAGE_RE = re.compile(r"^[a-z0-9][a-z0-9+.-]*$")
_APT_UPDATE_RE = re.compile(
    r"^Inst\s+(\S+)(?:\s+\[([^\]]+)\])?\s+\(([^\s)]+)", re.MULTILINE
)
_MAX_DEB_SIZE = 512 * 1024 * 1024
_JOB_LOCK = threading.Lock()
_STATE_LOCK = threading.Lock()
_STATE = {
    "running": False,
    "action": "",
    "phase": "idle",
    "message": "",
    "result": None,
    "error": "",
}


class UpdateError(RuntimeError):
    """An update operation could not safely continue."""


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
        return subprocess.run(
            args, capture_output=True, text=True, timeout=timeout, env=env,
            check=False,
        )
    except Exception as exc:
        raise UpdateError(f"Could not run {args[0]}: {exc}") from exc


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


def _latest_lms_release():
    request = Request(
        LMS_RELEASE_API,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "kid2tune-updater",
        },
    )
    try:
        with urlopen(request, timeout=20) as response:
            payload = json.loads(response.read(1_000_000).decode("utf-8"))
    except Exception as exc:
        raise UpdateError(f"Could not check the official LMS release: {exc}") from exc
    version = str(payload.get("tag_name", "")).lstrip("v")
    if version_tuple(version) is None:
        raise UpdateError("The official LMS release returned an invalid version.")
    if payload.get("draft") or payload.get("prerelease"):
        raise UpdateError("The official LMS release is not a stable release.")
    return version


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

    latest = _latest_lms_release()
    latest_version = version_tuple(latest)
    return {
        "package": package,
        "installed": installed,
        "available": latest,
        "source": "official-release",
        "update_available": latest_version > installed_version,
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


def _download_lms_deb(version: str, directory: str):
    url = LMS_DEB_URL.format(version=version)
    request = Request(url, headers={"User-Agent": "kid2tune-updater"})
    path = os.path.join(directory, "lyrionmusicserver.deb")
    total = 0
    try:
        with urlopen(request, timeout=60) as response, open(path, "wb") as target:
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > _MAX_DEB_SIZE:
                    raise UpdateError("The LMS package exceeds the allowed download size.")
                target.write(chunk)
    except UpdateError:
        raise
    except Exception as exc:
        raise UpdateError(f"Could not download the official LMS package: {exc}") from exc
    if total == 0:
        raise UpdateError("The official LMS package download was empty.")
    return path


def _deb_fields(path: str):
    result = _run(
        ["dpkg-deb", "-f", path, "Package", "Version", "Architecture"],
        timeout=30,
    )
    if result.returncode != 0:
        raise UpdateError("The downloaded LMS package is invalid: " + result.stderr[-1000:])
    fields = result.stdout.splitlines()
    if len(fields) != 3:
        raise UpdateError("The downloaded LMS package metadata is incomplete.")
    return tuple(field.strip() for field in fields)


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
            raise UpdateError("LMS was updated, but its service restart failed: " + restart.stderr[-1500:])
        return {
            "message": f"LMS {apt_candidate['available']} installed successfully from APT.",
            "installed": apt_candidate["available"],
        }

    if package != "lyrionmusicserver":
        raise UpdateError("Automatic upstream core updates require the lyrionmusicserver package.")

    version = _latest_lms_release()
    if version_tuple(version) <= version_tuple(installed):
        return {"message": "The LMS server is already on the latest stable release."}

    temp_dir = tempfile.mkdtemp(prefix="kid2tune-lms-update-", dir="/var/tmp")
    os.chmod(temp_dir, 0o700)
    try:
        _set_state(phase="lms-download", message=f"Downloading LMS {version} from the official source.")
        deb_path = _download_lms_deb(version, temp_dir)
        deb_package, deb_version, deb_arch = _deb_fields(deb_path)
        if deb_package != package:
            raise UpdateError(f"Unexpected package in LMS download: {deb_package}.")
        if version_tuple(deb_version) != version_tuple(version):
            raise UpdateError("The LMS package version does not match the stable release tag.")
        architecture = _run(["dpkg", "--print-architecture"], timeout=15)
        if architecture.returncode != 0 or deb_arch not in ("all", architecture.stdout.strip()):
            raise UpdateError(f"The LMS package architecture {deb_arch} is not supported on this box.")
        if not _debian_version_greater(deb_version, installed):
            return {"message": "The installed LMS package is already current."}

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
        restart = _run(["systemctl", "restart", "lyrionmusicserver"], timeout=60)
        if restart.returncode != 0:
            raise UpdateError("LMS was installed, but its service restart failed: " + restart.stderr[-1500:])
        return {
            "message": f"LMS {deb_version} installed successfully.",
            "installed": deb_version,
            "backup": backup_path,
        }
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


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