# Guard Sentinel (PowerGuard)

A desktop **physical-access deterrent** and intrusion alerting utility by **Obinyx Labs**. When armed, Guard Sentinel monitors power, network, Wi-Fi SSID, USB storage, workstation wake, and locked-screen input events, triggers an immediate local acoustic siren, captures webcam burst + desktop screenshot evidence locally, and dispatches Pushover alerts (with disk-backed offline retry queuing).

> **Important — Deterrent Only (Security Limitations)**
>
> Guard Sentinel is a **deterrent and alerting tool**, not a tamper-proof security boundary:
> - **Physical access beats local software:** Anyone sitting at the machine can kill the process (Task Manager / `kill`), edit `.env`, or delete local files if they have OS access.
> - **Nothing runs while the laptop is asleep:** While the computer is suspended, hibernated, or powered off, no Python code executes. Wake detection only runs after the OS resumes.
> - **Use layered OS security:** Always combine Guard Sentinel with full-disk encryption (BitLocker, FileVault, or LUKS), a strong OS lock-screen password, and firmware/BIOS protection.

---

## Features

- **Multi-Sensor Monitoring:**
  - AC power disconnect (High priority)
  - Network loss / air-gapping (High priority, queued offline for reconnect)
  - Rogue Wi-Fi SSID change (Safe-zone monitoring, Critical priority)
  - Rogue USB / removable storage insertion (Critical priority)
  - Wake from sleep / lid opened (High priority)
  - Keyboard or mouse activity on a locked workstation (Critical priority)
- **Immediate Deterrent & Evidence Capture:**
  - Launches the local acoustic siren immediately before webcam warmup completes (Windows volume override + tone, macOS `afplay`, Linux `paplay`/`pw-play`/`aplay`/`ffplay`/`mpv`/`cvlc`/`play` playing `assets/siren.wav`), with configurable duration (`SIREN_DURATION_SEC`, `0` = loop until disarmed) and automatic volume/mute restoration (`RESTORE_VOLUME_AFTER_SIREN`).
  - Captures webcam burst frames and optional desktop screenshots as `evidence_*.jpg`.
  - Strict `evidence_*.jpg` scoping in retention pruning and the Evidence Vault so personal photos in a chosen folder are never listed or deleted.
- **Resilient Alert Delivery & Monitoring:**
  - Persists queued offline Pushover alerts to disk (`sentinel_alert_queue.json`, without storing raw API credentials in the queue file) and flushes automatically on reconnect.
  - Built-in Pushover credential fields plus **`[ TEST ALERT ]`** and **`[ TEST SIREN ]`** diagnostics in Settings.
  - Wraps every monitor tick in exception handling, switches the UI and tray icon to **`MONITOR FAULT`** instead of **`ARMED`** if the monitor thread dies, and offers one-click **`[ RESTART MONITOR ]`** recovery.
- **PIN-Protected Controls & Arming Delay:**
  - Configurable exit countdown (`ARM_GRACE_SEC`, default `5s`) with one-click cancel before sensors arm.
  - PBKDF2-SHA256 salted PIN hashing with brute-force lockout protection for disarming, deleting evidence, clearing logs while armed, and quitting.

---

## Interface Previews

| Dashboard | Evidence Vault |
| --- | --- |
| ![Dashboard](docs/v1%20Dashboard@2x.png) | ![Evidence Vault](docs/v1%20Evidence%20Vault@2x.png) |

| Vault by Incident | System Settings |
| --- | --- |
| ![Vault by Incident](docs/Vault%20by%20incident@2x.png) | ![System Settings](docs/v1%20System%20Settings@2x.png) |

![Tray Icon States](docs/Tray%20icon%20states@2x.png)

---

## Setup

### Requirements

- Python **3.11+** (tested on Python 3.13)
- A webcam (optional; desktop screenshots still work without one)
- A [Pushover](https://pushover.net) account for remote mobile alerts (optional for local-only use)

### 1. Clone and create a virtual environment

```bash
git clone https://github.com/Coolbones236/PowerGuard.git
cd PowerGuard
python -m venv .venv
```

Activate the virtual environment:

- **Windows (PowerShell):**
  ```powershell
  .\.venv\Scripts\Activate.ps1
  ```
- **macOS / Linux:**
  ```bash
  source .venv/bin/activate
  ```

### 2. Install dependencies

```bash
pip install -r requirements.txt
```

> **Linux note:** If `opencv-python` reports missing shared libraries, install `libgl1` and `libglib2.0-0` via your package manager. For local siren playback on Linux, ensure one of `paplay`, `pw-play`, `aplay`, `ffplay`, `mpv`, `cvlc`, or `play` is installed.

### 3. Configure `.env`

Copy the example environment file and add your Pushover credentials:

- **Windows (PowerShell):**
  ```powershell
  Copy-Item .env.example .env
  ```
- **macOS / Linux:**
  ```bash
  cp .env.example .env
  ```

Edit `.env` and fill in `PUSHOVER_API_TOKEN` and `PUSHOVER_USER_KEY`.

> **Change the default PIN (`1234`) immediately** in the **Settings** tab after launching so Guard Sentinel stores a salted PBKDF2-SHA256 hash in `.env`. Never commit `.env` to git.

### 4. Run Guard Sentinel

```bash
python main.py
```

To launch minimized directly to the system tray:

```bash
python main.py --background
```

---

## Running Tests & Linting

```bash
pip install pytest ruff
ruff check .
python -m pytest -v test.py
```

Linting and tests run automatically on `push` and `pull_request` via [GitHub Actions](.github/workflows/tests.yml) on both Ubuntu and Windows.

---

## Building a Standalone Windows Executable

```powershell
pip install pyinstaller
.\build.ps1
```

This bundles `assets/siren.wav`, `assets/icon.png`, and `customtkinter` resources into `dist\GuardSentinel.exe` (or use `.\build.ps1 -OneDir` for a faster-launching folder build). Place your `.env` file next to the built executable before launching.

---

## Project Structure

```text
PowerGuard/
├── main.py                     # GuardSentinel monitor loop, capture, siren, and offline alert queue
├── config.py                   # .env loader, path resolution, and evidence_*.jpg helpers
├── gui/
│   ├── __init__.py             # Public GUI exports
│   ├── app.py                  # GuardGUI window, sidebar, tray, arming countdown, fault state
│   ├── common.py               # Theme tokens, history persistence, formatting, shared widgets
│   ├── dashboard.py            # Live status cards, 24h alarm chart, searchable/clearable log
│   ├── pin.py                  # PBKDF2 PIN hashing/verification and TacticalPINPad dialog
│   ├── settings.py             # Settings form, validation, and atomic .env persistence
│   └── vault.py                # Evidence Vault gallery and EvidenceViewer
├── assets/
│   ├── icon.png                # Application icon
│   └── siren.wav               # Cross-platform acoustic siren audio file
├── docs/                       # UI mockups and state diagrams
├── test.py                     # Automated unit and regression tests
├── .env.example                # Safe configuration template
├── requirements.txt            # Pinned runtime dependencies
└── License.md                  # Obinyx Labs End User License Agreement (EULA)
```

---

## License

Guard Sentinel (PowerGuard) is licensed under the **Obinyx Labs End User License Agreement (EULA)**. See [License.md](License.md) for full terms.
