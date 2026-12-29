import math
import os
import sys
from dotenv import load_dotenv

# --- DYNAMIC PATH RESOLUTION FOR PYINSTALLER ---
if getattr(sys, "frozen", False):
    BASE_DIR = os.path.dirname(sys.executable)
    RESOURCE_DIR = getattr(sys, "_MEIPASS", BASE_DIR)
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))
    RESOURCE_DIR = BASE_DIR

ENV_PATH = os.path.join(BASE_DIR, ".env")
DEFAULT_EVIDENCE_DIR = os.path.join(BASE_DIR, "evidence")
HISTORY_FILE = os.path.join(BASE_DIR, "sentinel_events.jsonl")
UI_STATE_FILE = os.path.join(BASE_DIR, "sentinel_ui.json")
ALERT_QUEUE_FILE = os.path.join(BASE_DIR, "sentinel_alert_queue.json")
SIREN_SOUND_PATH = os.path.join(RESOURCE_DIR, "assets", "siren.wav")

load_dotenv(dotenv_path=ENV_PATH)


def _get_str(key: str, default: str | None = None) -> str | None:
    val = os.getenv(key)
    if val is None:
        return default
    stripped = val.strip()
    return stripped if stripped else default


def _get_bool(key: str, default: bool) -> bool:
    val = os.getenv(key)
    if val is None:
        return default
    return val.strip().lower() in ("true", "1", "t", "yes", "y")


def _get_int(
    key: str,
    default: int,
    min_val: int | None = None,
    max_val: int | None = None,
) -> int:
    val = os.getenv(key)
    if val is None:
        return default
    try:
        parsed = int(val.strip())
        if min_val is not None and parsed < min_val:
            return default
        if max_val is not None and parsed > max_val:
            return default
        return parsed
    except ValueError:
        return default


def _get_float(
    key: str,
    default: float,
    min_val: float | None = None,
    max_val: float | None = None,
) -> float:
    val = os.getenv(key)
    if val is None:
        return default
    try:
        parsed = float(val.strip())
        if not math.isfinite(parsed):
            return default
        if min_val is not None and parsed < min_val:
            return default
        if max_val is not None and parsed > max_val:
            return default
        return parsed
    except ValueError:
        return default


def resolve_app_path(path_val: str | None) -> str | None:
    """Resolve relative paths against BASE_DIR so CWD and PyInstaller runs behave consistently."""
    if not path_val:
        return None
    cleaned = path_val.strip().strip('"').strip("'")
    if not cleaned:
        return None
    if os.path.isabs(cleaned):
        return cleaned
    return os.path.abspath(os.path.join(BASE_DIR, cleaned))


def is_evidence_file(path: str) -> bool:
    """Return True strictly for Guard Sentinel capture filenames matching evidence_*.jpg."""
    if not path:
        return False
    name = os.path.basename(path)
    return name.startswith("evidence_") and name.lower().endswith(".jpg")


def list_evidence_files(directory: str) -> list[str]:
    """List existing evidence_*.jpg files in directory without touching user photos."""
    if not directory or not os.path.isdir(directory):
        return []
    try:
        entries = os.listdir(directory)
    except OSError:
        return []
    results = []
    for name in entries:
        if name.startswith("evidence_") and name.lower().endswith(".jpg"):
            full = os.path.join(directory, name)
            if os.path.isfile(full):
                results.append(full)
    return results


_raw_local_evidence_dir = _get_str("LOCAL_EVIDENCE_DIR", None)
EVIDENCE_DIR = resolve_app_path(_raw_local_evidence_dir) or DEFAULT_EVIDENCE_DIR

DISARM_PIN = _get_str("DISARM_PIN", "1234")
ARM_GRACE_SEC = _get_int("ARM_GRACE_SEC", 5, min_val=0, max_val=300)
BURST_FRAMES = _get_int("BURST_FRAMES", 3, min_val=1, max_val=20)
POLLING_RATE = _get_float("POLLING_RATE", 1.0, min_val=0.1, max_val=60.0)
ALARM_COOLDOWN = _get_int("ALARM_COOLDOWN", 30, min_val=0, max_val=3600)
SIREN_DURATION_SEC = _get_int("SIREN_DURATION_SEC", 10, min_val=0, max_val=600)
RESTORE_VOLUME_AFTER_SIREN = _get_bool("RESTORE_VOLUME_AFTER_SIREN", True)
MAX_EVIDENCE_FILES = _get_int("MAX_EVIDENCE_FILES", 50, min_val=1, max_val=10000)

ENABLE_POWER_MONITOR = _get_bool("ENABLE_POWER_MONITOR", True)
ENABLE_NETWORK_MONITOR = _get_bool("ENABLE_NETWORK_MONITOR", True)
ENABLE_INPUT_MONITOR = _get_bool("ENABLE_INPUT_MONITOR", True)
ENABLE_USB_MONITOR = _get_bool("ENABLE_USB_MONITOR", True)
ENABLE_SAFEZONE_MONITOR = _get_bool("ENABLE_SAFEZONE_MONITOR", True)
ENABLE_WAKE_MONITOR = _get_bool("ENABLE_WAKE_MONITOR", True)
ENABLE_SIREN = _get_bool("ENABLE_SIREN", False)
ENABLE_SCREENSHOTS = _get_bool("ENABLE_SCREENSHOTS", True)

PUSHOVER_API_TOKEN = _get_str("PUSHOVER_API_TOKEN", "")
PUSHOVER_USER_KEY = _get_str("PUSHOVER_USER_KEY", "")
