#!/usr/bin/env bash
# =============================================================================
# kid2tune Installer for Raspberry Pi Zero 2W
# Installs: Lyrion Music Server, Squeezelite, RFID Controller, I2C LCD,
#           GPIO Buttons, Flask Web Interface
# Usage:    sudo bash install.sh
#
# The app files (Python, Templates, CSS) are in the app/ directory
# and will be copied to /opt/lms-controller/.
# =============================================================================

set -euo pipefail
IFS=$'\n\t'

# ── Color Helpers ────────────────────────────────────────────────────────────
RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'; CYAN='\033[0;36m'; NC='\033[0m'
info()  { echo -e "${GREEN}[INFO]${NC}  $*"; }
warn()  { echo -e "${YELLOW}[WARN]${NC}  $*"; }
error() { echo -e "${RED}[ERROR]${NC} $*"; exit 1; }
step()  { echo -e "\n${CYAN}══════════════════════════════════════════${NC}"; echo -e "${CYAN}  $*${NC}"; echo -e "${CYAN}══════════════════════════════════════════${NC}"; }

# ── Version & Configuration ────────────────────────────────────────────────
SWAP_FILE="/var/tmp/install_swap"
BTN_VOL_UP=19
BTN_VOL_DOWN=26
BTN_NEXT=16
BTN_PREV=23
BTN_PAUSE=21
BTN_LCD_BACKLIGHT=20

APP_DIR="/opt/lms-controller"
VENV="$APP_DIR/venv"
PYTHON="$VENV/bin/python"
PIP="$VENV/bin/pip"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
VERSION_FILE="$SCRIPT_DIR/app/version.txt"

[[ -f "$VERSION_FILE" ]] || error "Version file not found: $VERSION_FILE"
VERSION="$(tr -d '\r\n' < "$VERSION_FILE")"
[[ -n "$VERSION" ]] || error "Version file is empty: $VERSION_FILE"

# =============================================================================
# STEP 0: Prerequisites
# =============================================================================
step "Step 0: Prerequisites"

[[ $EUID -eq 0 ]] || error "Please run as root: sudo bash install.sh"
[[ -d "$SCRIPT_DIR/app" ]] || error "app/ directory not found. Please run from the repo directory."

ARCH=$(uname -m)
if [[ "$ARCH" != "aarch64" && "$ARCH" != "armv7l" ]]; then
    warn "Architecture '$ARCH' is unusual for Raspberry Pi – continue?"
    read -r -p "  Continue? [y/N] " ans
    [[ "$ans" =~ ^[jJyY]$ ]] || error "Aborted."
fi

info "Architecture: $ARCH"
info "Hostname: $(hostname)"
info "Version: $VERSION"

# Create temporary swap (Pi Zero 2W has only 512MB RAM)
if ! swapon --show | grep -q "$SWAP_FILE"; then
    info "Creating temporary swap (1GB) for installation (Pi Zero 2W has only 512MB RAM)..."
    # If dd fails (e.g. disk full) the following chmod would abort the whole
    # installer via set -e with a misleading error – so guard the block.
    if dd if=/dev/zero of="$SWAP_FILE" bs=1M count=1024 status=none 2>/dev/null; then
        chmod 600 "$SWAP_FILE"
        mkswap "$SWAP_FILE" >/dev/null 2>&1 || true
        swapon "$SWAP_FILE" 2>/dev/null || true
    else
        warn "Could not create swap file – continuing without extra swap."
        rm -f "$SWAP_FILE"
    fi
fi

# =============================================================================
# STEP 1: Prepare system & install packages
# =============================================================================
step "Step 1: Prepare system & install packages"

export DEBIAN_FRONTEND=noninteractive

# Repair dpkg if a previous installation was interrupted
dpkg --configure -a 2>/dev/null || true

# Remove half-installed LMS packages (they block apt completely)
for pkg in lyrionmusicserver logitechmediaserver; do
    if dpkg -s "$pkg" 2>/dev/null | grep -qE "^Status:.*(half|reinst|unpacked|config)"; then
        warn "$pkg is in a broken state – removing..."
        dpkg --remove --force-remove-reinstreq "$pkg" 2>/dev/null || true
    fi
done

apt-get install -f -y 2>/dev/null || true

# Wait until dpkg lock is free (in case another apt process is running)
while fuser /var/lib/dpkg/lock-frontend >/dev/null 2>&1; do
    warn "dpkg lock busy – waiting 5 seconds..."
    sleep 5
done

apt-get update -qq

apt-get install -y \
    curl wget git \
    python3 python3-pip python3-venv python3-dev \
    i2c-tools python3-smbus \
    alsa-utils \
    build-essential \
    libssl-dev \
    libjpeg-dev \
    cifs-utils \
    iw \
    wireless-tools \
    bluez \
    bluez-tools \
    bluez-alsa-utils \
    libasound2-plugin-bluez \
    python3-lgpio

info "System packages installed."

# =============================================================================
# STEP 2: Install Lyrion Music Server
# =============================================================================
step "Step 2: Install Lyrion Music Server"

LMS_PKG=""
for candidate in lyrionmusicserver logitechmediaserver; do
    if dpkg -s "$candidate" 2>/dev/null | grep -q "^Status: install ok installed"; then
        LMS_PKG="$candidate"
        break
    fi
done

LMS_INSTALLER_KEY=""
case "$(dpkg --print-architecture)" in
    arm64|armhf|armel) LMS_INSTALLER_KEY="debarm" ;;
    amd64) LMS_INSTALLER_KEY="debamd64" ;;
    *) error "No supported LMS Debian package for architecture $(dpkg --print-architecture)." ;;
esac

# Use the same stable update metadata as LMS itself. GitHub Releases does not
# publish a `latest` release for every LMS stable update.
LMS_METADATA=$(curl --proto '=https' --proto-redir '=https' -fsSL --max-time 30 \
    "https://lyrion.org/lms-server-repository/servers.json") \
    || error "Could not fetch the official LMS version list."
LMS_RELEASE=$(printf '%s' "$LMS_METADATA" | "$PYTHON" -c '
import json
import re
import sys

data = json.load(sys.stdin)
key = sys.argv[1]
entry = data.get("latest", {}).get(key)
if not isinstance(entry, dict):
    raise SystemExit("No stable LMS package for " + key)
version = str(entry.get("version", ""))
url = str(entry.get("url", ""))
md5 = str(entry.get("md5", "")).lower()
if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version):
    raise SystemExit("Invalid stable LMS version")
if not url.startswith("https://downloads.lms-community.org/"):
    raise SystemExit("Unexpected LMS download host")
if not re.fullmatch(r"[0-9a-f]{32}", md5):
    raise SystemExit("Invalid LMS package checksum")
print(version, url, md5, sep="\t")
' "$LMS_INSTALLER_KEY") || error "Could not read the stable LMS package metadata."
IFS=$'\t' read -r LMS_VERSION LMS_URL LMS_MD5 <<< "$LMS_RELEASE"

LMS_UPDATE_NEEDED=1
if [[ "$LMS_PKG" == "logitechmediaserver" ]]; then
    warn "Legacy logitechmediaserver package detected; leaving it unchanged."
    LMS_UPDATE_NEEDED=0
elif [[ "$LMS_PKG" == "lyrionmusicserver" ]]; then
    LMS_INSTALLED_VERSION=$(dpkg-query -W -f='${Version}' "$LMS_PKG") \
        || error "Could not read the installed LMS package version."
    if dpkg --compare-versions "$LMS_VERSION" le "$LMS_INSTALLED_VERSION"; then
        info "LMS is already current ($LMS_INSTALLED_VERSION)."
        LMS_UPDATE_NEEDED=0
    else
        info "LMS update available: $LMS_INSTALLED_VERSION -> $LMS_VERSION."
    fi
else
    info "Installing LMS $LMS_VERSION."
fi

if [[ "$LMS_UPDATE_NEEDED" == "1" ]]; then
    # Keep the package out of /tmp (tmpfs can be too small on Pi Zero 2W),
    # and out of a user-writable home directory.
    LMS_WORK="$(mktemp -d /var/tmp/kid2tune-lms.XXXXXX)"
    chmod 700 "$LMS_WORK"
    trap 'rm -rf "$LMS_WORK"' EXIT
    LMS_DEB="$LMS_WORK/lms_install.deb"
    curl --proto '=https' --proto-redir '=https' -fL --show-error \
        --max-time 300 -o "$LMS_DEB" "$LMS_URL" || error "LMS download failed."
    printf '%s  %s\n' "$LMS_MD5" "$LMS_DEB" | md5sum -c - \
        || error "LMS package checksum verification failed."

    LMS_DEB_CONTROL=$(dpkg-deb -f "$LMS_DEB") \
        || error "Could not read downloaded LMS package metadata."
    mapfile -t LMS_DEB_FIELDS < <(printf '%s\n' "$LMS_DEB_CONTROL" | "$PYTHON" -c '
from email.parser import Parser
import sys

control = Parser().parsestr(sys.stdin.read())
for field in ("Package", "Version", "Architecture"):
    print(control.get(field, ""))
')
    [[ "${#LMS_DEB_FIELDS[@]}" -eq 3 ]] \
        || error "Downloaded LMS package metadata is incomplete."
    [[ "${LMS_DEB_FIELDS[0]}" == "lyrionmusicserver" ]] \
        || error "Unexpected package in LMS download: ${LMS_DEB_FIELDS[0]}."
    [[ "${LMS_DEB_FIELDS[1]}" == "$LMS_VERSION" ]] \
        || error "Downloaded LMS package version does not match the stable version list."
    [[ "${LMS_DEB_FIELDS[2]}" == "all" || "${LMS_DEB_FIELDS[2]}" == "$(dpkg --print-architecture)" ]] \
        || error "Downloaded LMS package architecture is not supported on this box."

    while fuser /var/lib/dpkg/lock-frontend >/dev/null 2>&1; do
        warn "dpkg lock busy – waiting 5 seconds..."
        sleep 5
    done

    apt-get install -y --no-install-recommends --no-remove "$LMS_DEB" \
        || { dpkg -i "$LMS_DEB" 2>/dev/null; apt-get install -f -y --no-remove; } \
        || error "LMS installation/update failed."
    rm -f "$LMS_DEB"
fi

# Hard check: LMS MUST be installed before proceeding
dpkg -s lyrionmusicserver 2>/dev/null | grep -q "^Status: install ok installed" \
    || dpkg -s logitechmediaserver 2>/dev/null | grep -q "^Status: install ok installed" \
    || error "LMS is NOT installed – aborting. Please check manually."
info "LMS installed and verified."

# Install squeezelite AFTER LMS (avoids RAM issues on Pi Zero 2W)
apt-get install -y squeezelite
info "Squeezelite installed."

# Prepare Bluetooth
rfkill unblock bluetooth 2>/dev/null || true
systemctl enable bluetooth 2>/dev/null || true
systemctl start bluetooth  2>/dev/null || true
sed -i 's/^#AutoEnable=true/AutoEnable=true/' /etc/bluetooth/main.conf 2>/dev/null || true
systemctl enable bluealsa 2>/dev/null || true
systemctl start bluealsa  2>/dev/null || true
info "Bluetooth enabled."

# Don't auto-start hostapd/dnsmasq
systemctl stop hostapd   2>/dev/null || true
systemctl stop dnsmasq   2>/dev/null || true
systemctl disable hostapd 2>/dev/null || true
systemctl disable dnsmasq 2>/dev/null || true
systemctl unmask hostapd  2>/dev/null || true
info "hostapd/dnsmasq disabled."

# =============================================================================
# STEP 3: Enable I2C + SPI
# =============================================================================
step "Step 3: Enable I2C + SPI"

if [[ -f /boot/firmware/config.txt ]]; then
    CONFIG_FILE="/boot/firmware/config.txt"
else
    CONFIG_FILE="/boot/config.txt"
fi

enable_dtparam() {
    local param="$1"
    if grep -q "^${param}" "$CONFIG_FILE" 2>/dev/null; then
        info "$param already active."
    elif grep -q "^#${param}" "$CONFIG_FILE" 2>/dev/null; then
        sed -i "s/^#${param}/${param}/" "$CONFIG_FILE"
        info "$param enabled."
    else
        echo "$param" >> "$CONFIG_FILE"
        info "$param added."
    fi
}

enable_dtparam "dtparam=i2c_arm=on"
enable_dtparam "dtparam=spi=on"

grep -q "^i2c-dev" /etc/modules 2>/dev/null || echo "i2c-dev" >> /etc/modules
modprobe i2c-dev   2>/dev/null || true
modprobe spi-bcm2835 2>/dev/null || true
info "I2C + SPI enabled."

# =============================================================================
# STEP 4: Configure USB sound card
# =============================================================================
step "Step 4: Configure USB sound card"

USB_CARD_IDX=$(aplay -l 2>/dev/null | grep -i "usb" | head -1 | grep -o "card [0-9]*" | grep -o "[0-9]*" || echo "1")

cat > /etc/asound.conf << EOF
# Softvol + dmix: reduces CPU noise/EMI compared to direct hw access
pcm.!default {
    type plug
    slave.pcm "softvol"
}

pcm.softvol {
    type softvol
    slave.pcm "dmixer"
    control {
        name "SoftMaster"
        card $USB_CARD_IDX
    }
    min_dB -51.0
    max_dB 0.0
}

pcm.dmixer {
    type dmix
    ipc_key 1024
    slave {
        pcm "hw:$USB_CARD_IDX,0"
        period_time 0
        period_size 1024
        buffer_size 4096
        rate 44100
    }
}

ctl.!default {
    type hw
    card $USB_CARD_IDX
}
EOF
info "ALSA (softvol+dmix) set to card $USB_CARD_IDX."

# Disable onboard audio (Pi Zero 2W has no analog output,
# but the snd_bcm2835 driver can cause EMI interference)
if grep -q "^dtparam=audio=on" "$CONFIG_FILE" 2>/dev/null; then
    sed -i "s/^dtparam=audio=on/dtparam=audio=off/" "$CONFIG_FILE"
    info "Onboard audio disabled (was on)."
elif ! grep -q "^dtparam=audio=" "$CONFIG_FILE" 2>/dev/null; then
    echo "dtparam=audio=off" >> "$CONFIG_FILE"
    info "Onboard audio disabled."
else
    info "Onboard audio already disabled."
fi

# Blacklist snd_bcm2835 kernel module (dtparam alone is not always sufficient)
echo "blacklist snd_bcm2835" > /etc/modprobe.d/blacklist-onboard-audio.conf
info "snd_bcm2835 module blacklisted."

# =============================================================================
# STEP 5: Set up Python environment
# =============================================================================
step "Step 5: Set up Python environment"

mkdir -p "$APP_DIR/templates" "$APP_DIR/static" "$APP_DIR/lang"
python3 -m venv "$VENV"
$PIP install --upgrade pip -q
$PIP install -r "$SCRIPT_DIR/requirements.txt" -q
info "Python packages installed."

# =============================================================================
# STEP 6: Copy app files
# =============================================================================
step "Step 6: Copy app files"

# Python files
cp "$SCRIPT_DIR/app/"*.py "$APP_DIR/"
cp "$SCRIPT_DIR/app/version.txt" "$APP_DIR/"
info "Python files copied."

# Templates
cp "$SCRIPT_DIR/app/templates/"*.html "$APP_DIR/templates/"
info "HTML templates copied."

# Static (CSS). Recursive: the OTA update copies subdirectories too, so a
# non-recursive install would produce a different file set than an update.
if [[ -d "$SCRIPT_DIR/app/static" ]]; then
    cp -r "$SCRIPT_DIR/app/static/." "$APP_DIR/static/"
fi
info "Static files copied."

# Language files
cp "$SCRIPT_DIR/app/lang/"*.json "$APP_DIR/lang/" 2>/dev/null || true
info "Language files copied."

# Config template
cp "$SCRIPT_DIR/app/config.json.template" "$APP_DIR/" 2>/dev/null || true

# Music directory
mkdir -p /home/music
chmod 755 /home/music

# =============================================================================
# STEP 7: Create config.json
# =============================================================================
step "Step 7: Configuration"
AP_PASSWORD="$($PYTHON -c 'import secrets; print(secrets.token_urlsafe(15))')"

if [[ ! -f "$APP_DIR/config.json" ]]; then
    HOSTNAME=$(hostname)
    BOX_ID="${HOSTNAME}-$(cat /etc/machine-id 2>/dev/null | cut -c1-8 || echo unknown)"
    sed -e "s/__VERSION__/$VERSION/" \
        -e "s/__AP_PASSWORD__/$AP_PASSWORD/" \
        -e "s/__BTN_VOL_UP__/$BTN_VOL_UP/" \
        -e "s/__BTN_VOL_DOWN__/$BTN_VOL_DOWN/" \
        -e "s/__BTN_NEXT__/$BTN_NEXT/" \
        -e "s/__BTN_PREV__/$BTN_PREV/" \
        -e "s/__BTN_PAUSE__/$BTN_PAUSE/" \
        -e "s/__BTN_LCD_BACKLIGHT__/$BTN_LCD_BACKLIGHT/" \
        -e "s/__HOSTNAME__/$HOSTNAME/" \
        -e "s/__BOX_ID__/$BOX_ID/" \
        "$SCRIPT_DIR/app/config.json.template" > "$APP_DIR/config.json"
    info "config.json created."
else
    info "config.json already exists – not overwritten."
fi
chmod 600 "$APP_DIR/config.json"

# Bootstrap an AP password, the default adult-area PIN and box-cluster secret.
# Existing PINs/secrets are preserved; generated values are printed once below.
BOOTSTRAP="$("$PYTHON" - "$APP_DIR" "$AP_PASSWORD" <<'PY'
import os
import secrets
import sys
sys.path.insert(0, sys.argv[1])
import config_manager
import security_manager

cfg = config_manager.read_config()
sec = cfg.get("security", {})
pin = ""
if not (sec.get("pin_hash") and sec.get("pin_salt")):
    pin = "1234"
    security_manager.set_pin(pin)
    security_manager.set_enabled(True)

cluster_secret = sec.get("cluster_secret", "")
if not cluster_secret:
    cluster_secret = secrets.token_urlsafe(32)
    def set_cluster_secret(current):
        current.setdefault("security", {})["cluster_secret"] = cluster_secret
    config_manager.update_config(set_cluster_secret)

wifi = cfg.get("wifi", {})
ap_password = wifi.get("ap_password", "")
if not ap_password or ap_password == "Geheim123!":
    ap_password = sys.argv[2]
    def set_ap_password(current):
        current.setdefault("wifi", {})["ap_password"] = ap_password
    config_manager.update_config(set_ap_password)

print(pin)
print(cluster_secret)
print(ap_password)
PY
)"
SETUP_PIN="$(printf '%s\n' "$BOOTSTRAP" | sed -n '1p')"
CLUSTER_SECRET="$(printf '%s\n' "$BOOTSTRAP" | sed -n '2p')"
AP_PASSWORD="$(printf '%s\n' "$BOOTSTRAP" | sed -n '3p')"

# config.json holds WiFi/NAS passwords, the PIN hash and the session key
chmod 600 "$APP_DIR/config.json"

# Write the version through config_manager: locked, atomic and fsynced.
# The previous inline truncating write could corrupt config.json when the
# box lost power (or a daemon wrote at the same time) during a re-run.
"$PYTHON" -c "
import sys
sys.path.insert(0, '$APP_DIR')
import config_manager
config_manager.update_config(lambda c: c.__setitem__('version', '$VERSION'))
" || warn "Could not write version into config.json."
info "Version $VERSION set."

# venv: enable system packages for lgpio
sed -i 's/include-system-site-packages = false/include-system-site-packages = true/' "$VENV/pyvenv.cfg" 2>/dev/null || true

# =============================================================================
# STEP 8: Create systemd services
# =============================================================================
step "Step 8: Systemd services"

# v2.3: Only 3 services instead of 6 (RAM optimization)
# - lms-web: Flask + WiFi thread + Bluetooth thread + Alarm + Auto-Standby
# - lms-rfid: RFID reader (isolated due to SPI sensitivity)
# - lms-hardware: LCD + Buttons in one process
for svc_name in rfid hardware web; do
    svc_file="/etc/systemd/system/lms-${svc_name}.service"
    py_file="${svc_name}"
    [[ "$svc_name" == "rfid" ]]     && py_file="rfid_handler"
    [[ "$svc_name" == "hardware" ]] && py_file="hardware_daemon"
    [[ "$svc_name" == "web" ]]      && py_file="web_app"

    restart_sec=5

    cat > "$svc_file" << SVCEOF
[Unit]
Description=kid2tune ${svc_name}
After=network.target
StartLimitIntervalSec=60
StartLimitBurst=5

[Service]
ExecStart=$PYTHON $APP_DIR/${py_file}.py
WorkingDirectory=$APP_DIR
Restart=always
RestartSec=$restart_sec
KillMode=control-group
KillSignal=SIGTERM
TimeoutStopSec=10
User=root
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=multi-user.target
SVCEOF
done

# Disable and remove old services (upgrade from v2.2)
for old_svc in lms-lcd lms-buttons lms-wifi lms-bluetooth; do
    systemctl stop "$old_svc" 2>/dev/null || true
    systemctl disable "$old_svc" 2>/dev/null || true
    rm -f "/etc/systemd/system/${old_svc}.service"
done

# squeezelite service
cat > /etc/systemd/system/squeezelite.service << 'SQEOF'
[Unit]
Description=Squeezelite (Squeezebox Player)
After=sound.target network-online.target lyrionmusicserver.service
Wants=network-online.target
StartLimitIntervalSec=120
StartLimitBurst=5

[Service]
Type=simple
ExecStartPre=/bin/sleep 1
ExecStart=/bin/sh -c '/usr/bin/squeezelite -n $(hostname) -s 127.0.0.1 -o default -b 512:1024 -c flac,pcm,mp3,ogg'
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
SQEOF

info "Service files created."

# Boot-timing measurement service (oneshot at multi-user.target)
mkdir -p /var/lib/lms-controller
cat > /etc/systemd/system/kid2tune-boot-timing.service << 'BTEOF'
[Unit]
Description=kid2tune boot timing measurement
After=multi-user.target

[Service]
Type=oneshot
ExecStart=/usr/bin/python3 /opt/lms-controller/boot_timing.py
RemainAfterExit=no
TimeoutStartSec=300

[Install]
WantedBy=multi-user.target
BTEOF

# =============================================================================
# STEP 9: Enable services
# =============================================================================
step "Step 9: Enable services"

systemctl daemon-reload
update-rc.d squeezelite disable 2>/dev/null || true
systemctl enable kid2tune-boot-timing.service 2>/dev/null || true

# Start LMS first and wait (needs a lot of RAM at startup)
for candidate in lyrionmusicserver logitechmediaserver; do
    if systemctl list-unit-files "${candidate}.service" 2>/dev/null | grep -q "${candidate}"; then
        systemctl enable "$candidate" 2>/dev/null || true
        systemctl restart "$candidate" 2>/dev/null || true
        info "$candidate started – waiting until ready..."
        for i in $(seq 1 30); do
            if curl -sf --max-time 2 "http://127.0.0.1:9000/" >/dev/null 2>&1; then
                info "$candidate is ready."
                break
            fi
            sleep 2
        done
        break
    fi
done

# Start squeezelite (requires running LMS)
systemctl enable squeezelite 2>/dev/null || true
systemctl restart squeezelite 2>/dev/null || true
sleep 3
info "Squeezelite started."

# Start controller services one by one (not all at once -> RAM)
# v2.3: Only 3 services (web contains WiFi+BT, hardware contains LCD+Buttons)
for svc in lms-web lms-rfid lms-hardware; do
    systemctl enable  "$svc" 2>/dev/null || true
    systemctl restart "$svc" 2>/dev/null || warn "$svc failed."
    sleep 2
    info "$svc enabled."
done

# =============================================================================
# STEP 10: Boot Optimization
# =============================================================================
step "Step 10: Boot optimization"

# Disable unnecessary services
mkdir -p /etc/cloud
touch /etc/cloud/cloud-init.disabled
for svc in cloud-init-main cloud-init-local cloud-init-network cloud-config cloud-final ModemManager NetworkManager-wait-online udisks2; do
    systemctl disable "$svc" 2>/dev/null || true
    systemctl mask "$svc" 2>/dev/null || true
done
info "Unnecessary services disabled."

# Boot config
BOOT_CFG=""
[[ -f /boot/firmware/config.txt ]] && BOOT_CFG="/boot/firmware/config.txt"
[[ -z "$BOOT_CFG" && -f /boot/config.txt ]] && BOOT_CFG="/boot/config.txt"
if [[ -n "$BOOT_CFG" ]]; then
    grep -q "gpu_mem=" "$BOOT_CFG" || echo -e "\ngpu_mem=16" >> "$BOOT_CFG"
    grep -q "boot_delay=" "$BOOT_CFG" || echo "boot_delay=0" >> "$BOOT_CFG"
    sed -i 's/^camera_auto_detect=1/camera_auto_detect=0/' "$BOOT_CFG"
    sed -i 's/^display_auto_detect=1/display_auto_detect=0/' "$BOOT_CFG"
    info "Boot config optimized."
fi

# ── RAM Optimization ────────────────────────────────────────────────────────
# Permanent swap (256 MB) as safety net for Pi Zero 2W
PERM_SWAP="/var/swap"
if [[ ! -f "$PERM_SWAP" ]]; then
    if dd if=/dev/zero of="$PERM_SWAP" bs=1M count=256 status=none 2>/dev/null; then
        chmod 600 "$PERM_SWAP"
        mkswap "$PERM_SWAP" >/dev/null 2>&1 || true
        # Only once: a second run would otherwise duplicate the fstab line
        grep -q "^$PERM_SWAP " /etc/fstab || echo "$PERM_SWAP none swap sw 0 0" >> /etc/fstab
        swapon "$PERM_SWAP" 2>/dev/null || true
        info "Permanent swap (256 MB) created."
    else
        warn "Could not create permanent swap file."
        rm -f "$PERM_SWAP"
    fi
else
    info "Permanent swap already exists."
fi

# Reduce swappiness (prefer RAM, only use swap when needed)
echo "vm.swappiness=10" > /etc/sysctl.d/99-musicbox.conf
sysctl -p /etc/sysctl.d/99-musicbox.conf 2>/dev/null || true
info "vm.swappiness=10 set."

# Limit journald storage (saves ~20-50 MB)
mkdir -p /etc/systemd/journald.conf.d
cat > /etc/systemd/journald.conf.d/musicbox.conf << 'EOF'
[Journal]
SystemMaxUse=16M
RuntimeMaxUse=8M
EOF
systemctl restart systemd-journald 2>/dev/null || true
info "journald limited to 16 MB."

# Quiet boot
CMDLINE=""
[[ -f /boot/firmware/cmdline.txt ]] && CMDLINE="/boot/firmware/cmdline.txt"
[[ -z "$CMDLINE" && -f /boot/cmdline.txt ]] && CMDLINE="/boot/cmdline.txt"
[[ -n "$CMDLINE" ]] && ! grep -q "quiet" "$CMDLINE" && sed -i 's/$/ quiet loglevel=3/' "$CMDLINE"

# Disable WiFi power save
mkdir -p /etc/NetworkManager/conf.d
cat > /etc/NetworkManager/conf.d/wifi-powersave-off.conf << 'EOF'
[connection]
wifi.powersave = 2
EOF
iw wlan0 set power_save off 2>/dev/null || true
info "WiFi power save disabled."

# =============================================================================
# STEP 11: Permissions
# =============================================================================
step "Step 11: Permissions"

chmod +x "$APP_DIR/"*.py
chown -R root:root "$APP_DIR"
# 600, not 644: config.json contains the WiFi/NAS passwords, the GitHub token,
# the PIN hash and the Flask session key. World-readable would let any local
# account forge an unlocked adult session.
chmod 600 "$APP_DIR/config.json"
[[ -f "$APP_DIR/config.json.bak" ]] && chmod 600 "$APP_DIR/config.json.bak"
info "Permissions set."

# =============================================================================
# DONE
# =============================================================================
PI_IP=$(hostname -I | awk '{print $1}' || echo "<Pi-IP>")

echo ""
echo -e "${GREEN}╔══════════════════════════════════════════════════════╗${NC}"
echo -e "${GREEN}║     kid2tune v${VERSION} – Installation complete!          ║${NC}"
echo -e "${GREEN}╠══════════════════════════════════════════════════════╣${NC}"
echo -e "${GREEN}║  LMS Web-UI:       http://${PI_IP}:9000              ${NC}"
echo -e "${GREEN}║  Controller-Web:   http://${PI_IP}:80                ${NC}"
echo -e "${GREEN}║  Dashboard:        http://${PI_IP}:80/dashboard      ${NC}"
echo -e "${GREEN}╠══════════════════════════════════════════════════════╣${NC}"
echo -e "${GREEN}║  GPIO: Vol+=${BTN_VOL_UP} Vol-=${BTN_VOL_DOWN} Next=${BTN_NEXT} Prev=${BTN_PREV} Pause=${BTN_PAUSE}   ${NC}"
echo -e "${GREEN}║  AP-Fallback password: ${AP_PASSWORD}   ${NC}"
echo -e "${GREEN}╚══════════════════════════════════════════════════════╝${NC}"
if [[ -n "$SETUP_PIN" ]]; then
    echo -e "${YELLOW}Adult-area PIN (save this now): ${SETUP_PIN}${NC}"
fi
echo "Box cluster secret (configure on every box for updates/multiroom):"
echo "$CLUSTER_SECRET"
echo ""
# Remove temporary swap
if swapon --show | grep -q "$SWAP_FILE"; then
    swapoff "$SWAP_FILE" 2>/dev/null || true
    rm -f "$SWAP_FILE"
    info "Temporary swap removed."
fi

warn "Please reboot now:  sudo reboot"
