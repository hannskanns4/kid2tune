# Changelog

All notable changes to this project are documented here.
Versioning: **X.Y.Z** — X = major, Y = feature, Z = bugfix.

## [2.16.0] – 2026-12-30

### Fixed
- Debian updates now use APT's safe upgrade resolver, which holds back packages
  requiring removals instead of aborting the whole update.
- LMS Core detection parses the package metadata and uses the update package
  staged by LMS itself; APT-managed LMS packages are handled by the Debian job.
- Update output is streamed to Settings, transient network interruptions are
  retried, and the UI warns against disconnecting power during updates.

## [2.15.0] – 2026-12-30

### Added
- Debian-Systempakete und den LMS-Server-Core getrennt in den Einstellungen
  prüfen und aktualisieren; APT-verwaltete LMS-Pakete laufen mit der sicheren
  Debian-Transaktion, lokale LMS-Updates bleiben separat. APT-Vorschau,
  Live-CLI-Ausgabe und kein automatischer Systemneustart.
- Installer wählt LMS Stable-Version und Architektur über die offizielle
  Update-Metadatenquelle, prüft den Paket-Hash und aktualisiert ältere
  `lyrionmusicserver`-Installationen.
- Neue Installationen erhalten den änderbaren Start-PIN `1234`; vorhandene
  PINs werden nicht überschrieben.

## [2.14.2] – 2026-11-23

### Fixed
- WiFi profiles are now listed, updated and removed through NetworkManager as
  well as the legacy `wpa_supplicant` file. Reconnecting to a saved SSID
  refreshes its credentials instead of silently reusing a stale profile.
- The WiFi daemon retries visible saved NetworkManager profiles before
  switching to the fallback access point.

## [2.14.1] – 2026-11-23

### Security
- Box-to-box endpoints fail closed without a cluster secret. Signed HMAC
  requests bind method, path and body and reject stale/replayed requests.
- Fresh installs generate an adult-area PIN, AP password and cluster secret;
  update tokens are no longer forwarded to other boxes.
- RFID CSV exports neutralize spreadsheet formula prefixes.

### Fixed
- NAS offline-queue and playback-history updates serialize read/modify/write
  operations; Bluetooth scans use process-safe file locking.
- WiFi configuration permissions are re-applied, NAS mounts are no longer
  world-writable, and `/home/music` is no longer world-writable.
- Installer creates `/etc/cloud` before disabling cloud-init and uses Waitress
  instead of Flask's development server (with a compatibility fallback).
- Added CI checks for Python compilation, critical Ruff errors, tests and
  installer ShellCheck.

### Changed
- Box-to-box update and multiroom requests require the shared cluster secret.

## [2.13.0] – 2026-10-04

### Added
- **RFID-Express-Zuweisung**: Vormerkungen und noch nicht zugewiesene lokale
  Audiodateien können der Reihe nach durch Auflegen leerer Karten zugewiesen
  werden; nach jeder Karte springt die Warteschlange automatisch weiter
- **RFID-CSV-Import und Backup**: Leere Vorlage und Backup der Karten samt
  Karten-IDs herunterladen; Links ohne Karten-ID werden vorgemerkt, Zuordnungen
  mit Karten-ID können wiederhergestellt werden. Konflikte erhalten eine
  Vorschau mit Auswahl zum Behalten oder Ersetzen

## [2.13.1] – 2026-10-04

### Fixed
- **Web-Update blockiert**: Einen falsch zugeordneten `else`-Zweig im RFID-
  Handler korrigiert. Der Syntaxfehler hatte die Update-Vorabprüfung gestoppt,
  bevor Dateien installiert werden konnten. Update-Vorabfehler werden jetzt
  protokolliert; parallele Starts werden abgewiesen und temporäre Clones immer
  entfernt.

## [2.12.0] – 2026-07-27

### Added
- **Erwachsenenbereich mit PIN (opt-in)**: Neuer Bereich „Sicherheit" in den
  Einstellungen. Aktiviert man den Schutz, verlangt die Einstellungen-Seite
  eine PIN (4–8 Ziffern); auch die sensiblen APIs (Zeiten, Hostname,
  GitHub-Token, Netzwerk-Update) sind dann gesperrt. Abspielen/Lautstärke
  bleiben für Kinder frei. PIN als PBKDF2-Hash in config.json
  (`security_manager.py`), Session 30 min gültig, Brute-Force-Bremse
  (5 Fehlversuche → 60 s Sperre). Standard: AUS – muss aktiv angeschaltet werden
- **PIN-Reset per CLI**: `sudo python3 /opt/lms-controller/pin_tool.py set <PIN>`
  setzt eine neue PIN, `disable` schaltet den Schutz ab, `status` zeigt den
  Zustand – für den Fall, dass die PIN verloren geht
- **Karten drucken**: Neue Seite `/cards` (Button auf der RFID-Seite) rendert
  alle Mappings + Vormerkungen als Etiketten im Scheckkartenformat
  (85,6 × 53,98 mm, Eckenradius wie echte Karten) mit Cover-Bild und Label –
  zum Ausdrucken und Aufkleben. Cover kommen per Spotify-oEmbed (ohne API-Key)
  oder aus dem Verlaufs-Artwork (`/api/artwork/resolve`); Auswahl per Klick,
  Schnittkanten gestrichelt, 8 Karten pro A4-Seite

## [2.11.2] – 2026-07-27

### Fixed
- **Update lässt keine Dateien mehr aus**: Beide Update-Pfade (GitHub-Update
  und Box-zu-Box-Verteilung) nutzen jetzt dieselbe rekursive Dateiliste
  (`update_manager.iter_code_files`) statt handgepflegter Kategorien. Vorher
  fehlte z. B. `static/` komplett im Box-zu-Box-Paket → Boxen liefen mit
  Versions-Mix (alte rfid.html ohne Vormerkungs-UI trotz neuem Backend)
- **Update-Verifikation**: Nach dem Kopieren wird jede installierte Datei per
  MD5 gegen den Clone geprüft; Python-Dateien werden VOR der Installation
  syntaxgeprüft (kaputter Repo-Stand wird nie installiert); Kopieren jetzt
  atomar pro Datei (temp + rename)
- **Versions-Check**: liest `app/version.txt` vom aktuellen Branch statt
  Git-Tags (Tags standen bei v2.9.1 → Check meldete falsche Versionen)
- **Schutz der Laufzeitdaten**: `play_history.json` (+Lock) zusätzlich zu
  `config.json`/`sync_pending.json` geschützt – auch beim Empfang von
  Box-zu-Box-Paketen (Absender-Filter + Empfänger-Filter)
- **Token-Leak**: GitHub-Token wird aus Fehlermeldungen/Logs des Updaters
  entfernt (stand vorher im Klartext in der Clone-URL-Fehlermeldung)

## [2.11.1] – 2026-07-27

### Fixed
- **Fehlende Übersetzungen**: 5 Keys fehlten in `de.json`/`en.json` → UI zeigte
  rohe Key-Strings: `history.save_card`, `history.saved` (Verlaufsseite),
  `settings.confirm_timeout`, `settings.confirm_timeout_help`,
  `settings.hostname_reboot_notice` (Einstellungen). Vollständiger Key-Scan
  über alle Templates/Python-Dateien – keine weiteren Lücken

## [2.11.0] – 2026-07-27

### Added
- **Cover in der Player-Vorschau**: Die Startseite zeigt jetzt das Titelbild
  des laufenden Titels – Spotify-Albumcover, Senderlogos von Radiostreams,
  Cover lokaler Dateien. Neuer LMS-Cover-Proxy `/api/artwork/current`
  (`/music/current/cover.jpg` des LMS, funktioniert für alle Quellen)
- **Thumbnails im Verlauf**: Verlaufseinträge speichern jetzt das Artwork
  (`play_history` holt es ~3 s nach Abspielstart vom LMS). Startseiten-Vorschau
  und Verlaufsseite zeigen Mini-Cover, Platzhalter (♪) wenn kein Bild vorliegt.
  Neuer Proxy `/api/artwork/lms` für LMS-relative Artwork-Pfade
  (nur `/music/`, `/imageproxy/`, `/html/`, `/plugins/` – kein offener Proxy)

### Changed
- **Verlauf besser lesbar**: hellere Titel-/Artist-Farben statt durchgehend
  `text-muted`, dezente Meta-Zeile, farbige Typ-Badges (Spotify grün, URL blau)
- **Verlauf flackert nicht mehr**: Startseiten-Vorschau und Verlaufsseite
  rendern nur noch bei Datenänderung neu (JSON-Vergleich); dadurch bleibt auch
  der Status des „Als Karte speichern"-Buttons erhalten. Altersanzeige wird
  separat aktualisiert
- **Verlauf-Buttons**: Klick-Handler übergeben jetzt einen Listen-Index statt
  JSON im HTML-Attribut (robust gegen Sonderzeichen in Titeln)

## [2.10.1] – 2026-07-22

### Fixed
- **Netzwerk-Update-Log-Crash**: `update_git_all` verwendete ein undefiniertes
  `log` → `NameError` beim „Alle Boxen updaten". Modulweiter Logger `log`
  (`logging.getLogger("WEB")`) ergänzt
- **Verlauf abspielen für lokale/Bluetooth-Einträge**: `api_history_play`
  konnte nur `url`-Typen abspielen (lokale Dateien/Bluetooth brachen still).
  Läuft jetzt über die gemeinsame `_play_mapping`-Logik
- **Fehlende Übersetzungen auf der Einstellungen-Seite**: 13 JS-Meldungen
  (`settings.msg_*`) hatten keine Sprach-Keys → User sah rohe Key-Strings.
  Keys in `de.json` und `en.json` ergänzt
- **XSS über `innerHTML`**: Karten-Labels (Alarme), Titel/Artist/Hostname/Version
  (Dashboard, Multiroom-Karten) und Bluetooth-MAC wurden ungefiltert eingefügt.
  Werte werden jetzt konsequent HTML-escaped
- **LCD-Backlight-Bug**: Form-Wert `"0"` galt als truthy → Backlight ließ sich
  per Formular nicht ausschalten. String-Werte `"0"/"false"/"off"` zählen nun als aus

### Security
- **Path-Traversal**: Lokale-Datei-Mappings verketteten `value` ungeprüft mit
  `MUSIC_DIR`; ein `../`-Wert hätte LMS beliebige Dateien lesen lassen. Neuer
  `sync_manager.safe_music_path()`-Containment-Check in `_play_mapping` (Web)
  und `rfid_handler`

### Changed
- **Atomare Config-Schreibzugriffe**: `api_volume_max_set`, `rfid_assign`,
  `rfid_edit`, `rfid_delete`, `alarms_save` sowie `sync_manager.save_sync_config`
  und `pull_mappings` nutzen jetzt `config_manager.update_config()` (ein Lock über
  Lesen+Ändern+Schreiben) statt getrenntem `load_config()`/`save_config()` →
  keine verlorenen Schreibvorgänge mehr bei nebenläufigen Daemons
- **Standby-Sicherheit**: Wenn `mount -o remount,ro /` fehlschlägt, meldet
  `enter_standby` nun `ok=False` und warnt „Strom abziehen NICHT sicher"
  (vorher wurde trotz beschreibbarem Filesystem „sicher" gemeldet → SD-Karten-Risiko)
- **RFID-Daemon sauberes Herunterfahren**: SIGTERM/SIGINT-Handler ergänzt →
  `GPIO.cleanup()` und Resume-Position werden auch bei `systemctl stop` ausgeführt
- **LCD-Thread stirbt nicht mehr still**: `sys.exit(1)` bei fehlendem Display
  durch `return` ersetzt (SystemExit im Daemon-Thread wurde nicht geloggt)
- **Kinder-Lautstärkegrenze**: `_get_max_volume` fällt bei Config-Lesefehler auf
  den zuletzt bekannten Wert (statt 100 %) zurück, Initial-Fallback konservativ 60 %

## [2.10.0] – 2026-06-10

### Added
- **Karten vormerken aus dem Verlauf**: Auf der Verlauf-Seite gibt es pro Eintrag
  einen "Vormerken"-Button (&#128190;), der den Titel als Mapping **ohne Karte**
  speichert (neuer Config-Key `pending_mappings`)
- Vorgemerkte Einträge erscheinen auf der RFID-Seite im neuen Abschnitt
  "Vorgemerkt (noch ohne Karte)" mit Play / Bearbeiten / Karte-zuweisen / Löschen
- **Nachträgliches Verknüpfen**: Karte auflegen → im Zuweisen-Formular das Dropdown
  "Vorgemerkten Eintrag verwenden" wählen (füllt Label/Typ/Wert) → "Zuweisen" macht
  daraus eine echte Karte und entfernt die Vormerkung
- Vorgemerkte Titel spielen exakt wie zugewiesene Karten (gemeinsame Play-Logik
  `_play_mapping` für Bluetooth, lokale Datei, Sleep, Multiroom und normale Items)
- Endpunkte: `POST /rfid/pending/add`, `/rfid/pending/edit/<id>`,
  `/rfid/pending/delete/<id>`, `/rfid/pending/play/<id>`

### Changed
- Verlauf-Seite (und alle Cards): Schrift jetzt durchgängig hell (`.card` mit
  explizitem `color`) – vorher schwarze Schrift auf dunklem Hintergrund

## [2.9.1] – 2026-05-16

### Added
- **Boot timing measurement**: oneshot systemd service `kid2tune-boot-timing` records
  seconds-since-power-on for each milestone: multi-user.target, LMS port 9000,
  LMS RPC ready, Spotty plugin available, Squeezelite registered, kid2tune web UI
- New card on Settings page shows the last cold-boot measurement
- Endpoint: `GET /api/boot-timing` returns the JSON from `/var/lib/lms-controller/boot_timing.json`
- First measurement on lilabox: 54s total cold-boot (27s system + 26s LMS startup + 1s register)

## [2.9.0] – 2026-05-16

### Added
- **Play history**: stores the last 10 unique playback items (deduplicated by value)
  - New page `/history` with full list and "Replay" button per entry
  - Top-3 preview block on the index page directly below Quick-Play
  - New nav item "Verlauf / History"
  - Captures plays from RFID cards, Quick-Play URLs and alarms
  - Spotify/URL plays without label get title/artist fetched from LMS after 3s
  - Stored in `app/play_history.json` (not synced, local-only)
  - Endpoints: `GET /api/history`, `POST /api/history/play`, `POST /api/history/clear`
- **One-click LMS plugin updates** on the index page
  - Card auto-checks `http://lms:9000/settings/server/plugins.html` for pending plugin updates every 5 min
  - When updates available: shows "X Updates verfügbar: Plugin A, Plugin B" + green "Updates installieren" button
  - One click: scrapes form, preserves currently-installed plugins, includes LMS CSRF `rand` token, submits, restarts LMS service — no manual LMS UI navigation
  - When all up to date: shows "Alle Plugins sind aktuell" + a fallback "LMS neu starten" button
  - Endpoints: `GET /api/lms/plugins/check`, `POST /api/lms/plugins/update`, `POST /api/lms/restart`
  - Service restart tries `lyrionmusicserver`, falls back to `logitechmediaserver`
  - Designed for users overwhelmed by the LMS plugin manager — single button, full automation

## [2.8.2] – 2026-04-14

### Changed
- Complete README rewrite covering all features: LCD layout editor, button detect mode, auto update check, multiroom sync, reserved GPIO pins, LCD variables reference, updated config example, troubleshooting

## [2.8.1] – 2026-04-14

### Added
- LCD idle screen shows "Update available" instead of "Online" when a new version is on GitHub
- Update check runs automatically in background every 30 minutes (non-blocking)
- Shows "Local" when offline (no update check possible)

## [2.8.0] – 2026-04-14

### Added
- **LCD Play Layout Editor**: Customize the 4 LCD lines during playback via web UI
  - Drag & drop variables: `{title}`, `{artist}`, `{album}`, `{elapsed}`, `{duration}`, `{volume}`, `{mode}`, `{date}`, `{time}`, `{hostname}`, `{ip}`, `{status}`
  - Live preview with example data
  - Lines with `{title}` or `{artist}` scroll automatically
  - New nav item "LCD" in menu bar
  - Config stored in `lcd.play_layout` in config.json

## [2.7.1] – 2026-04-14

### Changed
- All remaining German text translated to English: log messages, return messages, install.sh output, HTML/JS comments, CSS comments
- Complete English codebase — no German strings left outside of `de.json`

## [2.7.0] – 2026-04-14

### Added
- 3D printed case: STL files for 6-panel enclosure in `3d/` directory

## [2.6.5] – 2026-04-14

### Fixed
- Multiroom sync: `sync_to()` had parameters swapped — master became slave, playback stopped. Now master correctly adds slaves to its group.

## [2.6.4] – 2026-04-12

### Fixed
- Update buttons always clickable (were disabled when version check said "no update")
- Version check now sorts tags by version number, not alphabetically
- Boxes with old versions can now update even after repo rename

## [2.6.3] – 2026-04-12

### Fixed
- Play/pause toggle not working: LMS `pause toggle` command doesn't resume from pause state. Now checks current mode and sends explicit `play` or `pause` command.
- Affects both physical buttons and web UI play/pause

## [2.6.2] – 2026-04-12

### Fixed
- JavaScript crash on all pages: `const _t` was declared in both base.html and page templates, causing a duplicate declaration error that broke all JS functionality
- Button detect, multiroom, sync, wifi, bluetooth, RFID pages all affected

## [2.6.1] – 2026-04-12

### Fixed
- Button detect mode: ignore GPIOs that are already LOW at start (e.g. permanently connected buttons)
- Detection now waits for a HIGH→LOW transition instead of just checking for LOW

## [2.6.0] – 2026-04-12

### Added
- **Button detect mode**: Automatically detects which GPIO pin is pressed
  - Start detection on the Buttons page, press a physical button, GPIO is shown
  - Assign detected pin to a function (vol+, vol-, next, prev, pause, backlight)
  - Reserved pins excluded: GPIO 0-3 (I2C/LCD), 8-11 (SPI/RFID), 25 (RFID RST)

### Changed
- GPIO dropdown in Buttons page now excludes SPI and RFID pins

## [2.5.3] – 2026-04-12

### Fixed
- Squeezelite install moved after LMS (prevents OOM on Pi Zero 2W with 512MB RAM)

## [2.5.2] – 2026-04-12

### Fixed
- Installer now copies `lang/` directory and `config.json.template`
- Removed non-functional curl one-liner from README (requires full git clone)

## [2.5.1] – 2026-04-12

### Fixed
- Race condition in multiroom sync (proper threading.Lock instead of bool flag)
- Future results now checked in multiroom sync (failed boxes no longer added)
- Missing i18n strings in multiroom API responses
- Redundant ternary in RFID edit (identical branches)
- `tar.extractall()` now uses `filter="data"` (Python 3.12+ security)
- Update package no longer includes `sync_pending.json` or `config.json.lock`
- Imports cleaned up in web_app.py (threading/datetime moved to top)

### Removed
- Dead code: unused hostapd/dnsmasq config generators in wifi_manager.py
- Unused imports (`json`, `tempfile`, `shutil`) and variables (`CONFIG_PATH`) across modules

### Changed
- `config.json.template` now includes `language`, `known_boxes`, `github_token`
- Removed empty `rfid_sync_v2.json` from repository

## [2.5.0] – 2026-04-12

### Added
- **Internationalization (i18n):** Full web interface localization
- JSON-based language files (`app/lang/de.json`, `app/lang/en.json`)
- Language selector dropdown in Settings
- New languages can be added by copying a JSON file
- `i18n.py` module with `t()` function for Python and Jinja2 templates
- LMS link in navbar (opens Lyrion Music Server in new tab)
- LICENSE file (GPL-2.0)
- `requirements.txt` with Python dependencies
- `CHANGELOG.md` with version history

### Changed
- All templates use `t()` calls instead of hardcoded strings
- All API responses use translated strings
- Version consistently set to 2.5.0 across all files
- README, changelog, and code comments translated to English

### Fixed
- Update manager now copies `lang/` directory
- i18n module starts gracefully without language files (keys as fallback)

## [2.4.1] – 2026-04-06

### Fixed
- Manual backlight-off persists during playback

## [2.4.0] – 2026-04-04

### Changed
- AP mode fully migrated to `nmcli`
- Various bugfixes and code audit

## [2.3.10] – 2026-04-04

### Fixed
- Sync no longer interrupts active playback

## [2.3.9] – 2026-04-04

### Improved
- Multiroom sync with verify loop

## [2.3.8] – 2026-04-04

### Improved
- Known boxes displayed immediately
- Subnet scan only on explicit click

## [2.3.7] – 2026-04-04

### Improved
- All-boxes update runs asynchronously
- Check-then-update logic

## [2.3.6] – 2026-04-04

### Fixed
- All-boxes update: own box updated last
- GitHub token forwarded to other boxes

## [2.3.5] – 2026-04-04

### Fixed
- Multiroom sync: timeout handling and parallel join

## [2.3.4] – 2026-04-04

### Improved
- LCD: German umlauts corrected (custom chars)
- LCD: Play/pause custom characters added

## [2.3.3] – 2026-04-04

### Added
- Dashboard integrated into main page
- Quick-play function
- Box cache for faster display

### Fixed
- Various sync fixes

## [2.3.2] – 2026-04-04

### Added
- GitHub token support for private repos in git update

## [2.3.0] – 2026-04-04

### Added
- Git-based update system
- Always-online mode
- Extended LCD status display

### Improved
- RAM optimization (hardware daemon consolidated)

## [2.2.0] – 2026-03-30

### Added
- Initial release
- RFID card control (MIFARE Classic, Ultralight, NTAG)
- Flask web interface with player, RFID management, sync, WiFi, Bluetooth
- I2C LCD display (20x4) with scroll and custom characters
- GPIO buttons (volume, track, pause, backlight)
- NAS sync via SMB/CIFS
- Multi-room support
- WiFi manager with access point fallback
- Bluetooth audio support
- Alarm function
- Standby manager (deep standby)
- Installer for Raspberry Pi Zero 2W
