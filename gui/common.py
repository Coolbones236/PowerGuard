import json
import logging
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta

import customtkinter as ctk
from dotenv import set_key

import config

try:
    import psutil
except ImportError:
    psutil = None

# --- SENTINEL TACTICAL TERMINAL DESIGN SYSTEM ---
BG_APP = "#000000"
BG_SIDEBAR = "#030303"
BG_CARD = "#080808"
BG_CARD_HOVER = "#0c120c"
BG_RAISED = "#0a1f0a"
BG_INPUT = "#040404"
COLOR_SAFE = "#00ff00"
COLOR_SAFE_DIM = "#00cc00"
COLOR_AMBER = "#ffb000"
COLOR_WARN = "#ff2a2a"
COLOR_DANGER = "#ff2a2a"
TEXT_MAIN = "#ebebeb"
TEXT_MUTED = "#888888"
TEXT_DIM = "#525252"
BORDER_COLOR = "#262626"
BORDER_HOVER = "#3d3d3d"
BORDER_GREEN = "#006600"
DIVIDER_COLOR = "#1a1a1a"
SCROLLBAR_THUMB = "#222222"
SCROLLBAR_HOVER = "#009900"

FONT_APP_TITLE = ("Consolas", 20, "bold")
FONT_APP_SUB = ("Consolas", 10)
FONT_HEADER = ("Consolas", 17, "bold")
FONT_BIG = ("Consolas", 16, "bold")
FONT_MAIN = ("Consolas", 12)
FONT_MAIN_B = ("Consolas", 12, "bold")
FONT_HINT = ("Consolas", 11)
FONT_LOG = ("Consolas", 11)

_PACKAGE_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASE_DIR = getattr(config, "BASE_DIR", _PACKAGE_ROOT)
DEFAULT_EVIDENCE_DIR = getattr(
    config, "DEFAULT_EVIDENCE_DIR", os.path.join(BASE_DIR, "evidence")
)

EVIDENCE_RE = re.compile(r"evidence_(\d{8})_(\d{6})")
ALARM_RE = re.compile(r"ALARM TRIGGERED \[Priority (\d)\]:\s*(.*)")
PRIORITY_LABELS = {"2": "CRITICAL", "1": "HIGH", "0": "NORMAL"}

VAULT_COLS = 4
THUMB_W, THUMB_H = 168, 105
THUMB_CACHE_MAX = 250
LOG_MAX_ENTRIES = 2000
CHART_HOURS = 24
CHART_W, CHART_H = 120, 36
VAULT_RANGES = ("ALL TIME", "TODAY", "LAST 7 DAYS")

PULSE_DIM = {
    "breach": "#4d0a0a",
    "fault": "#4d0a0a",
    "arming": "#4d3500",
}

SENSOR_LABELS = {
    "ENABLE_POWER_MONITOR": "POWER",
    "ENABLE_NETWORK_MONITOR": "NETWORK",
    "ENABLE_SAFEZONE_MONITOR": "SSID",
    "ENABLE_WAKE_MONITOR": "WAKE",
    "ENABLE_INPUT_MONITOR": "INPUT",
    "ENABLE_USB_MONITOR": "USB",
    "ENABLE_SIREN": "SIREN",
    "ENABLE_SCREENSHOTS": "SCREEN",
}

STATE_STYLE = {
    "fault": ("MONITOR FAULT", COLOR_DANGER, COLOR_DANGER, "FAULT"),
    "breach": ("BREACH DETECTED", COLOR_DANGER, COLOR_DANGER, "TRIGGERED"),
    "armed": ("ARMED", COLOR_SAFE, COLOR_SAFE, "ARMED"),
    "arming": ("ARMING...", COLOR_AMBER, COLOR_AMBER, "ARMING"),
    "standby": ("DISARMED", COLOR_SAFE, COLOR_SAFE, "DISARMED"),
}

TRIGGER_TOGGLES = [
    (
        "sw_power",
        "ENABLE_POWER_MONITOR",
        "AC power unplugged",
        "Alarm if the charger is disconnected.",
    ),
    (
        "sw_net",
        "ENABLE_NETWORK_MONITOR",
        "Network loss (air-gapping)",
        "Alarm if the machine goes offline, e.g. Wi-Fi switched off or cable pulled.",
    ),
    (
        "sw_safezone",
        "ENABLE_SAFEZONE_MONITOR",
        "Safe-zone change (SSID)",
        "Alarm when the connected Wi-Fi network changes.",
    ),
    (
        "sw_wake",
        "ENABLE_WAKE_MONITOR",
        "Wake from sleep / lid opened",
        "Alarm when the system wakes up or the lid is opened.",
    ),
    (
        "sw_input",
        "ENABLE_INPUT_MONITOR",
        "Input on locked workstation",
        "Alarm on keyboard or mouse activity while the session is locked.",
    ),
    (
        "sw_usb",
        "ENABLE_USB_MONITOR",
        "Rogue USB storage",
        "Alarm when a USB storage device is plugged in.",
    ),
]

RESPONSE_TOGGLES = [
    (
        "sw_siren",
        "ENABLE_SIREN",
        "Local acoustic siren",
        "Play a loud alarm sound on this machine during a breach.",
    ),
    (
        "sw_restore_vol",
        "RESTORE_VOLUME_AFTER_SIREN",
        "Restore volume after siren",
        "Restore your prior master volume and mute state after the siren stops.",
    ),
    (
        "sw_screen",
        "ENABLE_SCREENSHOTS",
        "Capture desktop screenshot",
        "Save a screenshot alongside the camera burst.",
    ),
]


def get_base_dir() -> str:
    return getattr(config, "BASE_DIR", BASE_DIR)


def get_icon_path() -> str:
    resource_dir = getattr(config, "RESOURCE_DIR", get_base_dir())
    candidate = os.path.join(resource_dir, "assets", "icon.png")
    if os.path.isfile(candidate):
        return candidate
    return os.path.join(get_base_dir(), "assets", "icon.png")


def get_evidence_dir() -> str:
    return getattr(config, "EVIDENCE_DIR", DEFAULT_EVIDENCE_DIR)


def get_history_file() -> str:
    return getattr(
        config,
        "HISTORY_FILE",
        os.path.join(get_base_dir(), "sentinel_events.jsonl"),
    )


def get_ui_state_file() -> str:
    return getattr(
        config,
        "UI_STATE_FILE",
        os.path.join(get_base_dir(), "sentinel_ui.json"),
    )


def is_evidence_file(path: str) -> bool:
    return config.is_evidence_file(path)


def list_evidence_files(directory: str | None = None) -> list[str]:
    return config.list_evidence_files(directory or get_evidence_dir())


def write_env_keys_atomically(env_path: str, updates: dict) -> None:
    env_dir = os.path.dirname(os.path.abspath(env_path)) or "."
    os.makedirs(env_dir, exist_ok=True)
    fd, temp_path = tempfile.mkstemp(prefix=".env-", suffix=".tmp", dir=env_dir)
    os.close(fd)

    try:
        if os.path.isfile(env_path):
            shutil.copy2(env_path, temp_path)
        else:
            open(temp_path, "w", encoding="utf-8").close()

        for key, value in updates.items():
            set_key(temp_path, str(key), str(value))

        with open(temp_path, "rb+") as fh:
            fh.flush()
            os.fsync(fh.fileno())

        os.replace(temp_path, env_path)
    finally:
        if os.path.exists(temp_path):
            try:
                os.remove(temp_path)
            except OSError:
                pass


def open_system_file(filepath: str):
    try:
        if os.name == "nt":
            os.startfile(filepath)
        elif sys.platform == "darwin":
            subprocess.run(["open", filepath], check=False)
        else:
            subprocess.run(["xdg-open", filepath], check=False)
    except Exception as e:
        logging.error("Could not open path %s: %s", filepath, e)


def classify(level: str, msg: str) -> str:
    low = msg.lower()
    if "alarm triggered" in low:
        return "alarm"
    if level in ("ERROR", "CRITICAL") or "failed" in low or "crashed" in low:
        return "fail"
    if level == "WARNING":
        return "warn"
    if "cooling down" in low:
        return "noise"
    if "dispatched" in low or "armed" in low or "disarmed" in low:
        return "ok"
    return "info"


def prettify(msg: str) -> str:
    return re.sub(
        r"Priority (\d)",
        lambda m: PRIORITY_LABELS.get(m.group(1), m.group(0)),
        msg,
    )


def clip(text: str, n: int) -> str:
    return text if len(text) <= n else text[: n - 1] + "…"


def fmt_size(num: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if num < 1024 or unit == "GB":
            return f"{num:.0f} {unit}" if unit == "B" else f"{num:.1f} {unit}"
        num /= 1024
    return f"{num:.1f} GB"


def fmt_duration(delta: timedelta) -> str:
    secs = max(0, int(delta.total_seconds()))
    h, rem = divmod(secs, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}h {m:02d}m"
    if m:
        return f"{m}m {s:02d}s"
    return f"{s}s"


def fmt_ago(dt: datetime) -> str:
    secs = int((datetime.now() - dt).total_seconds())
    if secs < 5:
        return "JUST NOW"
    if secs < 86400:
        return f"{fmt_duration(timedelta(seconds=secs)).upper()} AGO"
    return f"{secs // 86400}D AGO"


def parse_evidence_time(path: str) -> datetime:
    m = EVIDENCE_RE.search(os.path.basename(path))
    if m:
        try:
            return datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S")
        except ValueError:
            pass
    try:
        return datetime.fromtimestamp(os.path.getmtime(path))
    except OSError:
        return datetime.now()


def battery_text() -> str:
    if not psutil:
        return ""
    try:
        b = psutil.sensors_battery()
    except Exception:
        return ""
    if not b:
        return ""
    txt = f"{int(b.percent)}%"
    if not b.power_plugged and b.secsleft and 0 < b.secsleft < 86400 * 7:
        txt += f" · ~{b.secsleft // 3600}H {(b.secsleft % 3600) // 60:02d}M LEFT"
    return txt


def bind_focus_border(entry, normal_color: str = BORDER_COLOR, focus_color: str = COLOR_SAFE):
    """Highlight an entry widget border while focused."""
    def _on_focus_in(_event=None):
        if str(entry.cget("border_color")) != COLOR_DANGER:
            entry.configure(border_color=focus_color)

    def _on_focus_out(_event=None):
        if str(entry.cget("border_color")) != COLOR_DANGER:
            entry.configure(border_color=normal_color)

    entry.bind("<FocusIn>", _on_focus_in, add="+")
    entry.bind("<FocusOut>", _on_focus_out, add="+")


def make_led(parent, bg, size=8):
    canvas = ctk.CTkCanvas(parent, width=size + 4, height=size + 4, bg=bg, highlightthickness=0)
    led_id = canvas.create_rectangle(2, 2, size + 2, size + 2, fill=TEXT_MUTED, outline="")
    return canvas, led_id


def parse_alarm(raw: str, created: float):
    m = ALARM_RE.search(raw)
    if not m:
        return None
    return (
        datetime.fromtimestamp(created),
        PRIORITY_LABELS.get(m.group(1), f"P{m.group(1)}"),
        m.group(2).strip(),
    )


def load_history(limit: int = LOG_MAX_ENTRIES):
    history_file = get_history_file()
    try:
        with open(history_file, "r", encoding="utf-8") as fh:
            lines = fh.readlines()
    except OSError:
        return []
    if len(lines) > limit * 2:
        lines = lines[-limit:]
        try:
            with open(history_file, "w", encoding="utf-8") as fh:
                fh.writelines(lines)
        except OSError:
            pass
    rows = []
    for line in lines[-limit:]:
        try:
            d = json.loads(line)
            rows.append((float(d["t"]), str(d["l"]), str(d["m"])))
        except (ValueError, KeyError, TypeError):
            continue
    return rows


def append_history(rows):
    if not rows:
        return
    history_file = get_history_file()
    try:
        with open(history_file, "a", encoding="utf-8") as fh:
            for created, level, raw in rows:
                fh.write(json.dumps({"t": round(created, 3), "l": level, "m": raw}) + "\n")
    except OSError:
        pass


def clear_history() -> bool:
    """Remove or truncate persisted event log history on disk so cleared entries stay gone."""
    history_file = get_history_file()
    if not os.path.exists(history_file):
        return True
    try:
        with open(history_file, "w", encoding="utf-8"):
            pass
        return True
    except OSError as exc:
        logging.error("Failed to clear persisted event history: %s", exc)
        return False


def hour_buckets(events, hours: int = CHART_HOURS):
    now = datetime.now()
    counts = [0] * hours
    for dt, _prio, _text in events:
        age = (now - dt).total_seconds()
        if 0 <= age < hours * 3600:
            counts[hours - 1 - int(age // 3600)] += 1
    return counts


GEOMETRY_RE = re.compile(r"^(\d+)x(\d+)(?:([+-]-?\d+)([+-]-?\d+))?$")


def valid_geometry(geo, screen_w: int, screen_h: int):
    if not isinstance(geo, str):
        return None
    m = GEOMETRY_RE.match(geo.strip())
    if not m:
        return None
    w = min(max(int(m.group(1)), 1000), max(1000, screen_w))
    h = min(max(int(m.group(2)), 640), max(640, screen_h))
    out = f"{w}x{h}"
    if m.group(3) and m.group(4):
        try:
            x = int(m.group(3).replace("+-", "-"))
            y = int(m.group(4).replace("+-", "-"))
            if -50 <= x <= screen_w - 200 and -10 <= y <= screen_h - 150:
                out += f"{x:+d}{y:+d}"
        except ValueError:
            pass
    return out


class QueueHandler(logging.Handler):
    def __init__(self, log_queue: queue.Queue):
        super().__init__()
        self.log_queue = log_queue

    def emit(self, record):
        self.log_queue.put((record.levelname, record.getMessage(), record.created))


class TacticalToggle(ctk.CTkButton):
    """Sharp [ ON ] / [ OFF ] toggle button matching the terminal settings UI."""

    def __init__(self, master, command=None):
        self._value = True
        self._user_cmd = command
        super().__init__(
            master,
            text="[ ON ]",
            font=FONT_HINT,
            width=66,
            height=26,
            corner_radius=0,
            border_width=1,
            command=self._toggle,
        )
        self._render()

    def _toggle(self):
        self._value = not self._value
        self._render()
        if self._user_cmd:
            self._user_cmd()

    def _render(self):
        if self._value:
            self.configure(
                text="[ ON ]",
                fg_color=COLOR_SAFE,
                text_color="#000000",
                border_color=COLOR_SAFE,
                hover_color="#00cc00",
            )
        else:
            self.configure(
                text="[ OFF ]",
                fg_color=BG_APP,
                text_color=TEXT_MUTED,
                border_color=BORDER_COLOR,
                hover_color="#141414",
            )

    def get(self) -> bool:
        return self._value

    def select(self):
        self._value = True
        self._render()

    def deselect(self):
        self._value = False
        self._render()
