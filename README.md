<div align="center">

<img src="./assets/banner.svg" alt="OBINYX Labs — Guard Sentinel (PowerGuard)" width="100%" />

<br />

[![Studio](https://img.shields.io/badge/OBINYX%20LABS-STUDIO-00cc44?style=flat-square&labelColor=080c08)](https://obinyxlabs.com)
[![CI](https://img.shields.io/github/actions/workflow/status/Coolbones236/PowerGuard/tests.yml?branch=main&style=flat-square&label=CI%20%2F%20Tests&labelColor=080c08&color=00ff00)](https://github.com/Coolbones236/PowerGuard/actions/workflows/tests.yml)
![Python](https://img.shields.io/badge/Python-3.11%2B-00aa33?style=flat-square&labelColor=080c08&logo=python&logoColor=00ff00)
![Platform](https://img.shields.io/badge/Platform-Windows%20%7C%20macOS%20%7C%20Linux-1a261a?style=flat-square&labelColor=080c08)
![Alerts](https://img.shields.io/badge/Alerts-Pushover%20API-00cc44?style=flat-square&labelColor=080c08)
[![License](https://img.shields.io/badge/License-Obinyx%20Labs%20EULA-263326?style=flat-square&labelColor=080c08)](./License.md)

**A tactical desktop physical-access deterrent and intrusion alerting console by [Obinyx Labs](https://obinyxlabs.com).**
<br />
*Monitors hardware tampering, sounds an immediate local siren, captures webcam & screen evidence safely, and queues remote Pushover alerts through offline blackouts.*

[Security Model](#-01--security-model--known-limitations) •
[Capabilities](#-02--core-capabilities) •
[Interface](#-03--tactical-interface-previews) •
[Architecture](#-04--alarm-pipeline-architecture) •
[Quick Start](#-05--quick-start--setup) •
[Build & Test](#-06--testing-linting--packaging) •
[License](#-07--license) •
[Obinyx Labs](#-about-obinyx-labs)

</div>

---

## ⚠️ `01 //` Security Model & Known Limitations

> [!WARNING]
> **Guard Sentinel is a physical-access deterrent and alerting layer — not a tamper-proof security boundary.**
>
> - **Physical access beats local software:** Someone sitting at an unlocked or admin-accessible machine can terminate the process (Task Manager / `kill`), edit `.env`, or remove local files.
> - **Nothing executes while the laptop is asleep:** While the system is suspended, hibernated, or powered off, no Python monitor code runs. Wake detection triggers only after the OS resumes execution.
> - **Always use layered OS security:** Pair Guard Sentinel with full-disk encryption (BitLocker, FileVault, or LUKS), a strong OS lock-screen password, and firmware/BIOS protection.

---

## 🛡️ `02 //` Core Capabilities

### Multi-Sensor Hardware Triggers

| Trigger | Priority | Default | Behavior |
| --- | :---: | :---: | --- |
| **AC Power Unplugged** | `HIGH (1)` | `ON` | Fires immediately when mains power is pulled; Pushover plays the `siren` sound and bypasses quiet hours. |
| **Network Loss (Air-Gapping)** | `HIGH (1)` | `ON` | Fires when internet uplink drops; alert is persisted to disk and flushed automatically on reconnect. |
| **Safe-Zone Wi-Fi Change (SSID)** | `CRITICAL (2)` | `ON` | Fires Emergency Pushover alerts if the machine connects to a different Wi-Fi network. |
| **Rogue USB / Storage Inserted** | `CRITICAL (2)` | `ON` | Detects newly mounted removable partitions against the armed baseline. |
| **Wake from Sleep / Lid Opened** | `HIGH (1)` | `ON` | Detects wall-clock jump after system resume while armed. |
| **Locked-Workstation Input** | `CRITICAL (2)` | `ON` | Detects mouse or keyboard activity while the OS session is locked. |

### Deterrent, Evidence & Resilience

- **Immediate Acoustic Siren** — Launches in parallel *before* webcam warmup completes. Supports Windows volume override (`pycaw`/`comtypes`), macOS `afplay`, and Linux `paplay` / `pw-play` / `aplay` / `ffplay` / `mpv` / `cvlc` / `play` playing bundled [assets/siren.wav](assets/siren.wav), with configurable duration (`SIREN_DURATION_SEC`, `0` = loop until disarmed) and automatic volume/mute restoration (`RESTORE_VOLUME_AFTER_SIREN`).
- **Photo-Safe Local Evidence Vault** — Combines webcam burst frames and optional desktop screenshots into timestamped `evidence_*.jpg` captures. Retention pruning, dashboard stats, vault listings, and vault deletion **strictly touch `evidence_*.jpg` only**, so personal photos in a chosen folder are never listed or removed.
- **Disk-Persisted Offline Alert Queue** — Alerts triggered while air-gapped or during transient Pushover errors are persisted atomically to `sentinel_alert_queue.json` (without storing raw API keys in the queue file) and automatically retried on reconnect or restart.
- **Fault-Aware Monitor Loop** — Every sensor tick runs inside isolated exception handling. If the monitor thread ever dies unexpectedly, the dashboard, window title, and tray icon switch to **`MONITOR FAULT`** instead of falsely showing **`ARMED`**, with one-click **`[ RESTART MONITOR ]`** recovery.
- **PIN-Protected Controls & Exit Countdown** — Configurable arming delay (`ARM_GRACE_SEC`, default `5s`) with one-click cancel, plus PBKDF2-SHA256 salted PIN hashing with brute-force lockout for disarming, deleting evidence, clearing armed logs, and quitting.
- **Built-In Settings Diagnostics** — Masked Pushover credential management plus non-blocking **`[ TEST ALERT ]`** and **`[ TEST SIREN ]`** controls right inside Settings.

---

## 🖥️ `03 //` Tactical Interface Previews

<table>
  <tr>
    <td align="center" width="50%">
      <img src="./docs/v1%20Dashboard@2x.png" alt="Guard Sentinel Dashboard" width="100%" />
      <br /><sub><b>Dashboard</b> — Live telemetry, 24h alarm sparkline & searchable log</sub>
    </td>
    <td align="center" width="50%">
      <img src="./docs/v1%20Evidence%20Vault@2x.png" alt="Evidence Vault" width="100%" />
      <br /><sub><b>Evidence Vault</b> — Date-filtered local evidence gallery</sub>
    </td>
  </tr>
  <tr>
    <td align="center" width="50%">
      <img src="./docs/Vault%20by%20incident@2x.png" alt="Vault Grouped by Incident" width="100%" />
      <br /><sub><b>Incident Grouping</b> — Correlated camera frames & screenshots</sub>
    </td>
    <td align="center" width="50%">
      <img src="./docs/v1%20System%20Settings@2x.png" alt="System Settings" width="100%" />
      <br /><sub><b>System Settings</b> — PIN access, Pushover diagnostics, timing & toggles</sub>
    </td>
  </tr>
</table>

<div align="center">
  <img src="./docs/Tray%20icon%20states@2x.png" alt="System Tray Icon States" width="70%" />
  <br /><sub><b>System Tray States</b> — Disarmed, Arming Countdown, Armed & Breach / Fault</sub>
</div>

---

## ⚙️ `04 //` Alarm Pipeline Architecture

```mermaid
flowchart LR
    M["Hardware Monitor Loop<br/>(try/except per tick)"] -->|"Breach Detected"| T["Trigger Alarm<br/>(Max Priority Escalation)"]
    M -.->|"Thread Crash"| F["MONITOR FAULT State<br/>+ One-Click Restart"]
    T -->|"Immediate Thread"| S["Acoustic Siren<br/>(Windows / macOS / Linux)<br/>+ Volume Restore"]
    T --> C["Camera Burst +<br/>Desktop Screenshot"]
    C --> V["Local Evidence Vault<br/>(evidence_*.jpg only)"]
    C --> P{"Uplink Online?"}
    P -->|"Yes"| PO["Pushover API<br/>(Priority 1 / 2 + Photo)"]
    P -->|"No / Retryable"| Q["sentinel_alert_queue.json<br/>(Disk-Persisted Retry Worker)"]
    Q -->|"Reconnect"| PO
```

---

## 🚀 `05 //` Quick Start & Setup

### Prerequisites

- **Python 3.11+** (tested on Python 3.13)
- A webcam *(optional — desktop screenshots still capture without one)*
- A [Pushover](https://pushover.net) account *(optional — required only for mobile push alerts)*

### 1. Clone & create a virtual environment

```bash
git clone https://github.com/Coolbones236/PowerGuard.git
cd PowerGuard
python -m venv .venv
```

Activate it:

```powershell
# Windows (PowerShell)
.\.venv\Scripts\Activate.ps1
```

```bash
# macOS / Linux
source .venv/bin/activate
```

### 2. Install pinned dependencies

```bash
pip install -r requirements.txt
```

> [!NOTE]
> **Linux dependencies:** If `opencv-python` reports missing shared libraries, install `libgl1` and `libglib2.0-0`. For local siren playback on Linux, ensure one of `paplay`, `pw-play`, `aplay`, `ffplay`, `mpv`, `cvlc`, or `play` is installed.

### 3. Configure `.env`

```powershell
# Windows (PowerShell)
Copy-Item .env.example .env
```

```bash
# macOS / Linux
cp .env.example .env
```

Launch Guard Sentinel and open **Settings (`Ctrl+3`)**:
1. Enter your **Pushover API Token** and **Pushover User Key** and click **`[ TEST ALERT ]`**.
2. Change the default PIN (`1234`) under **`[ ACCESS ]`** so a salted PBKDF2-SHA256 hash is saved to `.env`.
3. Click **`[ SAVE CHANGES ]`**.

### 4. Run Guard Sentinel

```bash
# Standard desktop console
python main.py

# Start minimized directly to the system tray
python main.py --background
```

<details>
<summary><b>Keyboard Shortcuts & Environment Variables</b></summary>

#### Shortcuts
| Shortcut | Action |
| --- | --- |
| `Ctrl+1` / `Ctrl+2` / `Ctrl+3` | Switch between Dashboard, Evidence Vault, and System Settings |
| `Ctrl+F` | Focus Event Log search bar (`Esc` clears) |
| `←` / `→` / `Delete` / `Esc` | Navigate, delete (PIN-gated), or close in Evidence Viewer |
| `0–9` / `Backspace` / `Esc` / `Enter` | Type, edit, clear, and submit on the Tactical PIN Pad |

#### Key `.env` Settings (see [`.env.example`](./.env.example))
| Variable | Default | Description |
| --- | --- | --- |
| `PUSHOVER_API_TOKEN` / `PUSHOVER_USER_KEY` | `""` | Pushover credentials (never committed to git) |
| `DISARM_PIN` | `1234` | PBKDF2-SHA256 `salt:hash` written by Settings |
| `ARM_GRACE_SEC` | `5` | Exit countdown in seconds (`0` arms immediately) |
| `POLLING_RATE` | `1.0` | Hardware sensor polling interval in seconds |
| `ALARM_COOLDOWN` | `30` | Cooldown window between repeated alarms |
| `SIREN_DURATION_SEC` | `10` | Siren duration in seconds (`0` = loop until disarmed) |
| `RESTORE_VOLUME_AFTER_SIREN` | `True` | Restore prior volume & mute state after siren finishes |
| `MAX_EVIDENCE_FILES` | `50` | Maximum `evidence_*.jpg` files retained on disk |

</details>

---

## 🧪 `06 //` Testing, Linting & Packaging

### Run lint & automated test suite

```bash
pip install pytest ruff
ruff check .
python -m pytest -v test.py
```

Both `ruff check .` and `python -m pytest -v test.py` run automatically on every push and pull request via [GitHub Actions](./.github/workflows/tests.yml) on **Ubuntu** and **Windows**.

### Build a standalone Windows executable

```powershell
pip install pyinstaller
.\build.ps1
```

Bundles `assets/siren.wav`, `assets/icon.png` (as a multi-size `.ico`), and `customtkinter` resources into `dist\GuardSentinel.exe` (or pass `-OneDir` for a faster-launching folder build). Place your `.env` file alongside the executable before launching.

<details>
<summary><b>Project Structure</b></summary>

```text
PowerGuard/
├── main.py                       # GuardSentinel monitor loop, capture, siren & disk alert queue
├── config.py                     # .env loader, path resolution & evidence_*.jpg helpers
├── gui/
│   ├── __init__.py               # Public GUI exports
│   ├── app.py                    # GuardGUI window, sidebar, tray, countdown & fault state
│   ├── common.py                 # Tactical theme tokens, history persistence & shared widgets
│   ├── dashboard.py              # Telemetry cards, fault banner, 24h chart & event log
│   ├── pin.py                    # PBKDF2 PIN verification & TacticalPINPad dialog
│   ├── settings.py               # Settings form, Pushover diagnostics & atomic .env saves
│   └── vault.py                  # Evidence Vault gallery & EvidenceViewer
├── assets/
│   ├── banner.svg                # Obinyx Labs hero banner
│   ├── watermark-footer.svg      # Obinyx Labs footer watermark
│   ├── icon.png                  # Optimized 216x256 application icon
│   └── siren.wav                 # Cross-platform acoustic siren audio
├── docs/                         # UI mockups & tray state references
├── .github/workflows/tests.yml   # Cross-platform ruff + pytest CI workflow
├── build.ps1                     # PyInstaller Windows build script
├── pyproject.toml                # Ruff linter configuration
├── test.py                       # Automated unit & regression test suite
├── .env.example                  # Safe configuration template
├── requirements.txt              # Pinned runtime dependencies
└── License.md                    # Obinyx Labs End User License Agreement (EULA)
```

</details>

---

## 📜 `07 //` License

Guard Sentinel (PowerGuard) is licensed under the **Obinyx Labs End User License Agreement (EULA)** — see [License.md](./License.md) for full terms.

---

## 🐼 About Obinyx Labs

Developed and maintained by **[Obinyx Labs](https://obinyxlabs.com)** — an independent studio building purposeful software, intelligent automation tools, and interactive worlds.

*Made with a purpose.*

<br />

<div align="center">
  <img src="./assets/watermark-footer.svg" alt="OBINYX Labs — Made with a purpose" width="100%" />
</div>
