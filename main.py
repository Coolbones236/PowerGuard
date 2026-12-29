import argparse
import json
import logging
import math
import os
import queue
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import wave
from datetime import datetime

import cv2
import numpy as np
import psutil
import requests
from PIL import ImageGrab

import config

ALERT_QUEUE_MAX = 100


class SingleInstance:
    """Keep only one Guard Sentinel process/resourceset running."""

    MUTEX_NAME = "Local\\GuardSentinel_SingleInstance"

    def __init__(self):
        self._mutex_handle = None
        self._lock_file = None

    def acquire(self) -> bool:
        if os.name == "nt":
            import ctypes

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            create_mutex = kernel32.CreateMutexW
            create_mutex.argtypes = (
                ctypes.c_void_p,
                ctypes.c_int,
                ctypes.c_wchar_p,
            )
            create_mutex.restype = ctypes.c_void_p

            handle = create_mutex(None, True, self.MUTEX_NAME)
            if not handle:
                return False

            last_error = ctypes.get_last_error()
            if last_error == 183:  # ERROR_ALREADY_EXISTS
                kernel32.CloseHandle(handle)
                self._activate_existing_window()
                return False

            self._mutex_handle = handle
            return True

        try:
            import fcntl

            lock_path = os.path.join(config.BASE_DIR, ".guard-sentinel.lock")
            self._lock_file = open(lock_path, "a+", encoding="utf-8")
            fcntl.flock(
                self._lock_file.fileno(),
                fcntl.LOCK_EX | fcntl.LOCK_NB,
            )
            return True
        except (ImportError, OSError):
            if self._lock_file is not None:
                self._lock_file.close()
                self._lock_file = None
            return False

    def release(self):
        if os.name == "nt":
            if self._mutex_handle:
                import ctypes

                ctypes.WinDLL("kernel32", use_last_error=True).CloseHandle(
                    self._mutex_handle
                )
                self._mutex_handle = None
            return

        if self._lock_file is not None:
            try:
                import fcntl

                fcntl.flock(
                    self._lock_file.fileno(),
                    fcntl.LOCK_UN,
                )
            except OSError:
                pass
            finally:
                self._lock_file.close()
                self._lock_file = None

    @staticmethod
    def _activate_existing_window():
        if os.name != "nt":
            return

        import ctypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        result = []

        def enum_callback(hwnd, _lparam):
            length = user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return True
            buffer = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buffer, length + 1)
            if "Guard Sentinel" in buffer.value:
                result.append(hwnd)
                return False
            return True

        enum_callback_type = ctypes.WINFUNCTYPE(
            ctypes.c_int,
            ctypes.c_void_p,
            ctypes.c_void_p,
        )
        callback = enum_callback_type(enum_callback)
        enum_windows = user32.EnumWindows
        enum_windows.argtypes = (enum_callback_type, ctypes.c_void_p)
        enum_windows.restype = ctypes.c_int
        enum_windows(callback, None)

        if result:
            hwnd = result[0]
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
            user32.SetForegroundWindow(hwnd)


class GuardSentinel:
    def __init__(self):
        self._lock = threading.RLock()
        self._stop_event = threading.Event()
        self._camera_lock = threading.RLock()
        self._siren_lock = threading.Lock()
        self._queue_lock = threading.RLock()
        self._network_status_cache = (0.0, False)
        self._network_status_lock = threading.Lock()

        self.armed = False
        self.triggered = False
        self._arm_session_id = 0
        self.running = True
        self.working_cam_index: int | None = None
        self._last_input_check = 0.0

        self._monitor_thread: threading.Thread | None = None
        self._monitor_started = False
        self.monitor_fault: str | None = None

        self.baseline_devices = set()
        self.baseline_ssid = "Unknown/LAN"
        self.last_tick = time.time()

        # Cached telemetry for non-blocking GUI reads
        self.power_status = self._get_power_status()
        self.network_status = False

        self.alert_queue = queue.Queue(maxsize=ALERT_QUEUE_MAX)
        self._in_flight_alert: dict | None = None
        self._load_alert_queue_from_disk()
        self.http_session = requests.Session()
        self._retry_thread = threading.Thread(
            target=self._alert_retry_worker,
            name="GuardSentinelAlertRetry",
            daemon=True,
        )
        self._retry_thread.start()

    @property
    def is_monitor_faulted(self) -> bool:
        if self.monitor_fault:
            return True
        if (
            self._monitor_started
            and self.running
            and not self._stop_event.is_set()
            and (self._monitor_thread is None or not self._monitor_thread.is_alive())
        ):
            return True
        return False

    def start_monitor(self) -> threading.Thread:
        with self._lock:
            if self._monitor_thread is not None and self._monitor_thread.is_alive():
                return self._monitor_thread
            self.monitor_fault = None
            self._monitor_started = True
            thread = threading.Thread(
                target=self.hardware_monitor_loop,
                name="GuardSentinelMonitor",
                daemon=True,
            )
            self._monitor_thread = thread
            thread.start()
            return thread

    def restart_monitor(self) -> bool:
        """Restart the hardware monitor thread after a fault without restarting the app."""
        with self._lock:
            if not self.running or self._stop_event.is_set():
                return False
            if self._monitor_thread is not None and self._monitor_thread.is_alive():
                self.monitor_fault = None
                return True
            logging.info("Restarting hardware monitor thread...")
            self.start_monitor()
            return True

    def _get_power_status(self) -> bool:
        try:
            battery = psutil.sensors_battery()
            return bool(battery.power_plugged) if battery is not None else True
        except Exception:
            return True

    def _get_network_status(self) -> bool:
        now = time.monotonic()
        with self._network_status_lock:
            checked_at, cached_status = self._network_status_cache
            if now - checked_at < 2.0:
                return cached_status

        try:
            with socket.create_connection(("1.1.1.1", 53), timeout=0.5):
                status = True
        except OSError:
            status = False

        with self._network_status_lock:
            self._network_status_cache = (now, status)
        return status

    def _get_current_ssid(self) -> str:
        ssid = "Unknown/LAN"
        try:
            if os.name == "nt":
                flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                output = subprocess.check_output(
                    ["netsh", "wlan", "show", "interfaces"],
                    text=True,
                    creationflags=flags,
                    timeout=2.0,
                    stderr=subprocess.DEVNULL,
                )
                for line in output.splitlines():
                    m = re.match(r"^\s*SSID\s*:\s*(.+)$", line)
                    if m:
                        val = m.group(1).strip()
                        if val:
                            ssid = val
                            break
            elif sys.platform == "darwin":
                airport_path = "/System/Library/PrivateFrameworks/Apple80211.framework/Versions/Current/Resources/airport"
                if os.path.exists(airport_path):
                    output = subprocess.check_output(
                        [airport_path, "-I"],
                        text=True,
                        timeout=2.0,
                        stderr=subprocess.DEVNULL,
                    )
                    for line in output.splitlines():
                        m = re.match(r"^\s*SSID:\s*(.+)$", line)
                        if m:
                            val = m.group(1).strip()
                            if val and val != "<redacted>":
                                return val
                output = subprocess.check_output(
                    ["networksetup", "-getairportnetwork", "en0"],
                    text=True,
                    timeout=2.0,
                    stderr=subprocess.DEVNULL,
                )
                m = re.search(r"Current Wi-Fi Network:\s*(.+)$", output, re.MULTILINE)
                if m:
                    val = m.group(1).strip()
                    if val and val != "<redacted>":
                        ssid = val
            elif sys.platform.startswith("linux"):
                output = subprocess.check_output(
                    ["iwgetid", "-r"],
                    text=True,
                    timeout=2.0,
                    stderr=subprocess.DEVNULL,
                ).strip()
                if output:
                    ssid = output
        except Exception as e:
            logging.debug("SSID extraction failed: %s", e)
        return ssid

    def _check_workstation_locked(self) -> bool:
        """Native, instantaneous OS-level check to see if the session is locked."""
        if os.name == "nt":
            import ctypes

            user32 = ctypes.windll.user32
            h_desktop = user32.OpenInputDesktop(0, False, 0x0100)
            if h_desktop:
                user32.CloseDesktop(h_desktop)
                return False
            return True
        elif sys.platform == "darwin":
            try:
                import Quartz

                session = Quartz.CGSessionCopyCurrentDictionary()
                return bool(session and session.get("CGSSessionScreenIsLocked", 0) == 1)
            except ImportError:
                pass
        elif sys.platform.startswith("linux"):
            try:
                output = subprocess.check_output(
                    ["loginctl", "show-session", "auto", "-p", "LockedHint", "--value"],
                    text=True,
                    timeout=1.5,
                    stderr=subprocess.DEVNULL,
                ).strip()
                return output.lower() == "yes"
            except Exception:
                pass
        return False

    def find_real_camera(self) -> int:
        with self._camera_lock:
            if self.working_cam_index is not None:
                return self.working_cam_index
            for i in range(4):
                cap = (
                    cv2.VideoCapture(i, cv2.CAP_DSHOW)
                    if os.name == "nt"
                    else cv2.VideoCapture(i)
                )
                try:
                    if cap.isOpened():
                        for _ in range(3):
                            cap.read()
                            if self._stop_event.wait(0.05):
                                return 0
                        ret1, frame1 = cap.read()
                        if self._stop_event.wait(0.1):
                            return 0
                        ret2, frame2 = cap.read()
                        if ret1 and ret2 and frame1 is not None and frame2 is not None:
                            diff = cv2.absdiff(frame1, frame2)
                            if diff.sum() > 0:
                                self.working_cam_index = i
                                return i
                finally:
                    cap.release()
            # Do not cache index 0 on detection failure so future captures re-probe.
            return 0

    def _enforce_evidence_retention(self, max_files: int = 50):
        try:
            limit = max(1, getattr(config, "MAX_EVIDENCE_FILES", max_files))
            files = sorted(
                config.list_evidence_files(config.EVIDENCE_DIR),
                key=os.path.getmtime,
                reverse=True,
            )
            for f in files[limit:]:
                if config.is_evidence_file(f):
                    try:
                        os.remove(f)
                    except OSError:
                        pass
        except Exception as e:
            logging.error("Failed to enforce evidence retention: %s", e)

    def capture_evidence(self):
        frames = []
        with self._camera_lock:
            cam_index = self.find_real_camera()
            cap = (
                cv2.VideoCapture(cam_index, cv2.CAP_DSHOW)
                if os.name == "nt"
                else cv2.VideoCapture(cam_index)
            )
            try:
                if cap.isOpened():
                    for _ in range(5):
                        cap.read()
                        if self._stop_event.wait(0.05):
                            return None
                    for _ in range(max(1, getattr(config, "BURST_FRAMES", 3))):
                        ret, frame = cap.read()
                        if ret and frame is not None:
                            frames.append(cv2.resize(frame, (320, 240)))
                        if self._stop_event.wait(0.15):
                            return None
            finally:
                cap.release()

            if not frames:
                # Reset cached index so subsequent alarms re-probe available cameras.
                self.working_cam_index = None

        burst_img = cv2.hconcat(frames) if frames else None
        screen_img = None

        if getattr(config, "ENABLE_SCREENSHOTS", True):
            try:
                screen = ImageGrab.grab()
                screen_img = cv2.cvtColor(np.array(screen), cv2.COLOR_RGB2BGR)
            except Exception as e:
                logging.error("Desktop screenshot failed: %s", e)

        final_img = None
        valid_screen = (
            screen_img is not None
            and screen_img.size > 0
            and screen_img.shape[0] > 0
            and screen_img.shape[1] > 0
        )
        if burst_img is not None and valid_screen:
            scale = burst_img.shape[1] / screen_img.shape[1]
            target_height = max(1, int(screen_img.shape[0] * scale))
            screen_resized = cv2.resize(screen_img, (burst_img.shape[1], target_height))
            final_img = cv2.vconcat([screen_resized, burst_img])
        elif burst_img is not None:
            final_img = burst_img
        elif valid_screen:
            final_img = screen_img

        if final_img is not None:
            os.makedirs(config.EVIDENCE_DIR, exist_ok=True)
            now = datetime.now()
            base_stem = f"evidence_{now:%Y%m%d_%H%M%S}"
            stem = base_stem
            suffix = 1
            while (
                os.path.exists(os.path.join(config.EVIDENCE_DIR, f"{stem}.jpg"))
                or os.path.exists(os.path.join(config.EVIDENCE_DIR, f"{stem}_screen.jpg"))
            ):
                stem = f"{base_stem}_{suffix}"
                suffix += 1

            file_path = os.path.join(config.EVIDENCE_DIR, f"{stem}.jpg")
            if not cv2.imwrite(file_path, final_img):
                logging.error("Failed to write evidence image: %s", file_path)
                return None
            if screen_img is not None:
                full_screen_path = os.path.join(config.EVIDENCE_DIR, f"{stem}_screen.jpg")
                cv2.imwrite(full_screen_path, screen_img)
            self._enforce_evidence_retention()
            return file_path
        return None

    def trigger_alarm(self, reason: str, priority: int = 1):
        """Routes the alarm sequence and maps the threat level to the dispatcher."""
        with self._lock:
            if not self.armed or self.triggered:
                return
            self.triggered = True
            session_id = self._arm_session_id

        logging.warning("ALARM TRIGGERED [Priority %d]: %s", priority, reason)
        threading.Thread(
            target=self._process_alarm_payload,
            args=(reason, priority, session_id),
            daemon=True,
        ).start()

    def _process_alarm_payload(self, reason: str, priority: int, session_id: int):
        try:
            # Start the acoustic deterrent immediately without waiting on camera warmup.
            if getattr(config, "ENABLE_SIREN", False):
                threading.Thread(target=self.play_local_siren, daemon=True).start()

            image_path = None
            try:
                image_path = self.capture_evidence()
            except Exception as cam_e:
                logging.error("Evidence capture execution failed: %s", cam_e)

            self.send_pushover_alert(reason, image_path, priority)
        except Exception as e:
            logging.error("Fatal error in alarm pipeline: %s", e)
        finally:
            cooldown = max(0, getattr(config, "ALARM_COOLDOWN", 30))
            logging.info("Cooling down sensor triggers for %ds...", cooldown)
            end_time = time.monotonic() + cooldown
            aborted = False
            while time.monotonic() < end_time:
                with self._lock:
                    if not self.armed or self._arm_session_id != session_id:
                        aborted = True
                        break
                if self._stop_event.wait(0.25):
                    aborted = True
                    break

            if not aborted:
                with self._lock:
                    if self.armed and self._arm_session_id == session_id:
                        self.triggered = False

    @staticmethod
    def _ensure_siren_wav() -> str:
        configured = getattr(
            config,
            "SIREN_SOUND_PATH",
            os.path.join(config.BASE_DIR, "assets", "siren.wav"),
        )
        if configured and os.path.isfile(configured):
            return configured

        fallback = os.path.join(tempfile.gettempdir(), "guard_sentinel_siren.wav")
        if os.path.isfile(fallback):
            return fallback

        sample_rate = 22050
        samples = []
        for freq in (2500, 2000):
            for i in range(sample_rate // 2):
                samples.append(int(26000 * math.sin(2 * math.pi * freq * (i / sample_rate))))
        with wave.open(fallback, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sample_rate)
            wf.writeframes(struct.pack("<" + "h" * len(samples), *samples))
        return fallback

    @staticmethod
    def _resolve_unix_audio_command(sound_path: str) -> list[str] | None:
        if sys.platform == "darwin":
            if shutil.which("afplay") or os.path.exists("/usr/bin/afplay"):
                return ["afplay", sound_path]
            return None

        candidates = (
            ("paplay", ["paplay", sound_path]),
            ("pw-play", ["pw-play", sound_path]),
            ("aplay", ["aplay", "-q", sound_path]),
            ("ffplay", ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet", sound_path]),
            ("mpv", ["mpv", "--no-video", "--really-quiet", sound_path]),
            ("cvlc", ["cvlc", "--play-and-exit", "--quiet", sound_path]),
            ("play", ["play", "-q", sound_path]),
        )
        for binary, cmd in candidates:
            if shutil.which(binary):
                return cmd
        return None

    @staticmethod
    def _override_volume_and_snapshot():
        """Unmute and maximize system volume; return opaque snapshot for later restore."""
        if os.name == "nt":
            try:
                from ctypes import POINTER, cast

                import comtypes
                from comtypes import CLSCTX_ALL
                from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume

                comtypes.CoInitialize()
                try:
                    devices = AudioUtilities.GetSpeakers()
                    if hasattr(devices, "EndpointVolume"):
                        volume = devices.EndpointVolume
                    else:
                        interface = devices.Activate(
                            IAudioEndpointVolume._iid_, CLSCTX_ALL, None
                        )
                        volume = cast(interface, POINTER(IAudioEndpointVolume))
                    prev_mute = int(volume.GetMute())
                    prev_level = float(volume.GetMasterVolumeLevelScalar())
                    volume.SetMute(0, None)
                    volume.SetMasterVolumeLevelScalar(1.0, None)
                    return ("nt", prev_mute, prev_level)
                finally:
                    comtypes.CoUninitialize()
            except Exception as e:
                logging.error("Failed to override Windows volume mixer: %s", e)
                return None

        if sys.platform == "darwin":
            snapshot = None
            try:
                out = subprocess.check_output(
                    ["osascript", "-e", "get volume settings"],
                    text=True,
                    timeout=2.0,
                    stderr=subprocess.DEVNULL,
                )
                vol_m = re.search(r"output volume:(\d+)", out)
                mute_m = re.search(r"output muted:(true|false)", out, re.IGNORECASE)
                if vol_m:
                    snapshot = (
                        "darwin",
                        int(vol_m.group(1)),
                        bool(mute_m and mute_m.group(1).lower() == "true"),
                    )
            except Exception:
                pass
            subprocess.run(
                [
                    "osascript",
                    "-e",
                    "set volume without output muted",
                    "-e",
                    "set volume output volume 100",
                ],
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return snapshot

        if shutil.which("pactl"):
            snapshot = None
            try:
                vol_out = subprocess.check_output(
                    ["pactl", "get-sink-volume", "@DEFAULT_SINK@"],
                    text=True,
                    timeout=2.0,
                    stderr=subprocess.DEVNULL,
                )
                mute_out = subprocess.check_output(
                    ["pactl", "get-sink-mute", "@DEFAULT_SINK@"],
                    text=True,
                    timeout=2.0,
                    stderr=subprocess.DEVNULL,
                )
                vol_m = re.search(r"(\d+)%", vol_out)
                mute_flag = "yes" in mute_out.lower()
                if vol_m:
                    snapshot = ("pactl", f"{vol_m.group(1)}%", "1" if mute_flag else "0")
            except Exception:
                pass
            subprocess.run(
                ["pactl", "set-sink-mute", "@DEFAULT_SINK@", "0"],
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            subprocess.run(
                ["pactl", "set-sink-volume", "@DEFAULT_SINK@", "100%"],
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return snapshot

        if shutil.which("amixer"):
            subprocess.run(
                ["amixer", "-q", "sset", "Master", "100%", "unmute"],
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        return None

    @staticmethod
    def _restore_volume_snapshot(snapshot):
        if not snapshot or not getattr(config, "RESTORE_VOLUME_AFTER_SIREN", True):
            return
        kind = snapshot[0]
        try:
            if kind == "nt":
                _, prev_mute, prev_level = snapshot
                from ctypes import POINTER, cast

                import comtypes
                from comtypes import CLSCTX_ALL
                from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume

                comtypes.CoInitialize()
                try:
                    devices = AudioUtilities.GetSpeakers()
                    if hasattr(devices, "EndpointVolume"):
                        volume = devices.EndpointVolume
                    else:
                        interface = devices.Activate(
                            IAudioEndpointVolume._iid_, CLSCTX_ALL, None
                        )
                        volume = cast(interface, POINTER(IAudioEndpointVolume))
                    volume.SetMasterVolumeLevelScalar(prev_level, None)
                    volume.SetMute(prev_mute, None)
                finally:
                    comtypes.CoUninitialize()
            elif kind == "darwin":
                _, prev_vol, prev_muted = snapshot
                mute_cmd = (
                    "set volume with output muted"
                    if prev_muted
                    else "set volume without output muted"
                )
                subprocess.run(
                    [
                        "osascript",
                        "-e",
                        f"set volume output volume {int(prev_vol)}",
                        "-e",
                        mute_cmd,
                    ],
                    check=False,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            elif kind == "pactl" and shutil.which("pactl"):
                _, prev_vol_pct, prev_mute = snapshot
                subprocess.run(
                    ["pactl", "set-sink-volume", "@DEFAULT_SINK@", prev_vol_pct],
                    check=False,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                subprocess.run(
                    ["pactl", "set-sink-mute", "@DEFAULT_SINK@", prev_mute],
                    check=False,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
        except Exception as exc:
            logging.debug("Volume restore skipped: %s", exc)

    def _siren_should_continue(self, deadline: float | None, ignore_armed: bool) -> bool:
        if not self.running or self._stop_event.is_set():
            return False
        if not ignore_armed and not self.armed:
            return False
        if deadline is not None and time.monotonic() >= deadline:
            return False
        return True

    def _play_sound_loop(
        self,
        cmd: list[str],
        deadline: float | None,
        ignore_armed: bool,
    ) -> bool:
        played_any = False
        while self._siren_should_continue(deadline, ignore_armed):
            try:
                proc = subprocess.Popen(
                    cmd,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            except OSError as exc:
                logging.error("Failed to launch audio player %s: %s", cmd[0], exc)
                return played_any

            played_any = True
            while proc.poll() is None:
                if not self._siren_should_continue(deadline, ignore_armed) or self._stop_event.wait(
                    0.1
                ):
                    try:
                        proc.terminate()
                        proc.wait(timeout=0.5)
                    except Exception:
                        try:
                            proc.kill()
                        except Exception:
                            pass
                    return played_any
        return played_any

    def play_local_siren(self, *, duration_sec: int | None = None, ignore_armed: bool = False):
        if not self._siren_lock.acquire(blocking=False):
            return
        snapshot = None
        try:
            configured_dur = (
                int(duration_sec)
                if duration_sec is not None
                else int(getattr(config, "SIREN_DURATION_SEC", 10))
            )
            deadline = (
                None
                if configured_dur <= 0 and not ignore_armed
                else time.monotonic() + max(1, configured_dur)
            )
            snapshot = self._override_volume_and_snapshot()

            if os.name == "nt":
                import winsound

                while self._siren_should_continue(deadline, ignore_armed):
                    winsound.Beep(2500, 500)
                    if not self._siren_should_continue(deadline, ignore_armed):
                        break
                    winsound.Beep(2000, 500)
                return

            try:
                sound_path = self._ensure_siren_wav()
                cmd = self._resolve_unix_audio_command(sound_path)
                if cmd and self._play_sound_loop(cmd, deadline, ignore_armed):
                    return
            except Exception as exc:
                logging.error("Acoustic siren playback failed: %s", exc)

            logging.warning(
                "No system audio player available for siren; falling back to terminal bell."
            )
            while self._siren_should_continue(deadline, ignore_armed):
                print("\a", end="", flush=True)
                if self._stop_event.wait(0.5):
                    break
        finally:
            self._restore_volume_snapshot(snapshot)
            self._siren_lock.release()

    def test_siren(self, duration_sec: int = 2):
        """Play a short siren preview regardless of armed state and restore system volume."""
        self.play_local_siren(duration_sec=max(1, int(duration_sec)), ignore_armed=True)

    def send_test_alert(
        self,
        *,
        token: str | None = None,
        user: str | None = None,
    ) -> tuple[bool, str]:
        """Synchronously send a low-priority Pushover test notification."""
        use_token = (token if token is not None else config.PUSHOVER_API_TOKEN) or ""
        use_user = (user if user is not None else config.PUSHOVER_USER_KEY) or ""
        use_token = use_token.strip()
        use_user = use_user.strip()
        if not use_token or not use_user:
            return False, "Missing Pushover API token or user key."

        payload = {
            "data": {
                "token": use_token,
                "user": use_user,
                "message": "Guard Sentinel test notification: Pushover alert pipeline is working.",
                "priority": 0,
                "sound": "pushover",
            },
            "image_path": None,
        }
        try:
            self._dispatch_network_request(payload)
            return True, "Test alert delivered via Pushover."
        except Exception as exc:
            logging.error("Test Pushover alert failed: %s", exc)
            return False, str(exc)

    def _get_network_intel(self) -> str:
        intel_str = "Network Intel Unavailable"
        try:
            res = self.http_session.get("https://ipinfo.io/json", timeout=2)
            try:
                res.raise_for_status()
                data = res.json()
            finally:
                res.close()
            ip = data.get("ip", "Unknown")
            city = data.get("city", "Unknown City")
            region = data.get("region", "Unknown Region")
            org = data.get("org", "Unknown ISP")
            ssid = self._get_current_ssid()
            intel_str = f"IP: {ip} ({city}, {region})\nISP: {org}\nWi-Fi: {ssid}"
        except Exception as e:
            logging.debug("Network intel gathering failed: %s", e)
        return intel_str

    def _get_alert_queue_file(self) -> str | None:
        return getattr(config, "ALERT_QUEUE_FILE", None)

    def _load_alert_queue_from_disk(self):
        queue_path = self._get_alert_queue_file()
        if not queue_path or not os.path.isfile(queue_path):
            return
        with self._queue_lock:
            try:
                with open(queue_path, "r", encoding="utf-8") as fh:
                    items = json.load(fh)
            except (OSError, ValueError) as exc:
                logging.warning("Could not read persisted alert queue %s: %s", queue_path, exc)
                return

            if not isinstance(items, list):
                return

            loaded = 0
            for item in items[-ALERT_QUEUE_MAX:]:
                if isinstance(item, dict) and isinstance(item.get("data"), dict):
                    try:
                        self.alert_queue.put_nowait(item)
                        loaded += 1
                    except queue.Full:
                        break
            if loaded:
                logging.info("Loaded %d queued offline alert(s) from disk.", loaded)

    def _save_alert_queue_to_disk(self):
        queue_path = self._get_alert_queue_file()
        if not queue_path:
            return
        with self._queue_lock:
            with self.alert_queue.mutex:
                items = list(self.alert_queue.queue)
            if self._in_flight_alert is not None:
                items = [self._in_flight_alert] + items

            if not items:
                if os.path.exists(queue_path):
                    try:
                        os.remove(queue_path)
                    except OSError:
                        pass
                return

            queue_dir = os.path.dirname(os.path.abspath(queue_path)) or "."
            os.makedirs(queue_dir, exist_ok=True)
            fd, temp_path = tempfile.mkstemp(prefix=".alert-queue-", suffix=".tmp", dir=queue_dir)
            os.close(fd)
            try:
                with open(temp_path, "w", encoding="utf-8") as fh:
                    json.dump(items, fh)
                    fh.flush()
                    os.fsync(fh.fileno())
                os.replace(temp_path, queue_path)
            except OSError as exc:
                logging.error("Failed to persist offline alert queue: %s", exc)
            finally:
                if os.path.exists(temp_path):
                    try:
                        os.remove(temp_path)
                    except OSError:
                        pass

    def _enqueue_alert(self, payload: dict):
        with self._queue_lock:
            if self.alert_queue.full():
                try:
                    self.alert_queue.get_nowait()
                    self.alert_queue.task_done()
                    logging.warning("Alert queue full; dropped oldest queued alert.")
                except queue.Empty:
                    pass
            try:
                self.alert_queue.put_nowait(payload)
            except queue.Full:
                logging.warning("Alert queue full; alert not queued.")
                return
            self._save_alert_queue_to_disk()

    def _alert_retry_worker(self):
        """Background thread that continually attempts to flush queued alerts."""
        while self.running and not self._stop_event.is_set():
            if not self.alert_queue.empty() and self.network_status:
                with self._queue_lock:
                    try:
                        payload = self.alert_queue.get_nowait()
                    except queue.Empty:
                        continue
                    self._in_flight_alert = payload

                requeue = False
                try:
                    self._dispatch_network_request(payload)
                except requests.exceptions.HTTPError as http_e:
                    status = http_e.response.status_code if http_e.response is not None else 0
                    if status == 429 or status >= 500:
                        requeue = True
                    else:
                        logging.error(
                            "Dropping alert due to permanent HTTP %d error: %s",
                            status,
                            http_e,
                        )
                except Exception:
                    requeue = True
                finally:
                    self.alert_queue.task_done()

                with self._queue_lock:
                    self._in_flight_alert = None
                    if requeue:
                        self._enqueue_alert(payload)
                    else:
                        self._save_alert_queue_to_disk()

                if requeue:
                    self._stop_event.wait(10)
                    continue

            self._stop_event.wait(5)

    def send_pushover_alert(self, reason: str, image_path: str | None, priority: int):
        if not config.PUSHOVER_API_TOKEN or not config.PUSHOVER_USER_KEY:
            logging.error("Pushover credentials absent. System cannot locate keys in .env file.")
            return

        intel = self._get_network_intel() if self.network_status else "Air-Gapped / Offline"
        message_body = f"🚨 GUARD SENTINEL INTERCEPT: {reason} 🚨\n\n[ TELEMETRY ]\n{intel}"

        data = {
            "message": message_body,
            "priority": priority,
            "sound": "siren" if priority >= 1 else "pushover",
        }

        if priority == 2:
            data["retry"] = 30
            data["expire"] = 3600

        payload = {
            "data": data,
            "image_path": image_path,
            "queued_at": round(time.time(), 3),
        }

        if not self.network_status:
            logging.info("Air-gapped mode active: queuing Pushover alert for reconnect.")
            self._enqueue_alert(payload)
            return

        try:
            self._dispatch_network_request(payload)
        except requests.exceptions.HTTPError as http_e:
            status = http_e.response.status_code if http_e.response is not None else 0
            if status == 429 or status >= 500:
                logging.warning(
                    "Alert dispatch rate-limited/server error (%d). Queuing: %s",
                    status,
                    http_e,
                )
                self._enqueue_alert(payload)
            else:
                logging.error("Pushover rejected alert (HTTP %d): %s", status, http_e)
        except requests.exceptions.RequestException as req_e:
            logging.warning("Alert dispatch failed; queuing payload for retry: %s", req_e)
            self._enqueue_alert(payload)

    def _dispatch_network_request(self, payload: dict):
        token = payload["data"].get("token") or config.PUSHOVER_API_TOKEN
        user = payload["data"].get("user") or config.PUSHOVER_USER_KEY
        if not token or not user:
            raise ValueError("Pushover credentials missing during alert dispatch.")

        post_data = {
            **payload["data"],
            "token": token,
            "user": user,
        }

        files = {}
        img_path = payload.get("image_path")
        if img_path and os.path.exists(img_path):
            try:
                files = {"attachment": open(img_path, "rb")}
            except OSError as exc:
                logging.warning(
                    "Attachment %s unavailable; sending alert without image: %s",
                    img_path,
                    exc,
                )

        try:
            response = self.http_session.post(
                "https://api.pushover.net/1/messages.json",
                data=post_data,
                files=files,
                timeout=10,
            )
            try:
                response.raise_for_status()
                logging.info("Remote alert dispatched successfully.")
            finally:
                response.close()
        finally:
            if "attachment" in files:
                files["attachment"].close()

    def hardware_monitor_loop(self):
        self._monitor_thread = threading.current_thread()
        self._monitor_started = True
        self.monitor_fault = None

        try:
            last_power = self._get_power_status()
            last_network = self._get_network_status()
            self.power_status = last_power
            self.network_status = last_network
            self.last_tick = time.time()

            while self.running and not self._stop_event.is_set():
                poll_rate = getattr(config, "POLLING_RATE", 1.0)
                if not isinstance(poll_rate, (int, float)) or poll_rate <= 0:
                    poll_rate = 1.0

                try:
                    wake_check_time = time.time()
                    events = []  # List of (priority, reason) tuples detected in this tick

                    if self.armed and not self.triggered and config.ENABLE_WAKE_MONITOR:
                        if wake_check_time - self.last_tick > poll_rate + 3.0:
                            events.append((1, "System Woke from Sleep / Lid Opened"))

                    current_power = self._get_power_status()
                    current_network = self._get_network_status()
                    self.power_status = current_power
                    self.network_status = current_network

                    if self.armed and not self.triggered:
                        if config.ENABLE_POWER_MONITOR and last_power and not current_power:
                            events.append((1, "AC Power Disconnected"))

                        if config.ENABLE_NETWORK_MONITOR and last_network and not current_network:
                            events.append((1, "Network Disconnected (Air-gapped)"))

                        if config.ENABLE_SAFEZONE_MONITOR:
                            curr_ssid = self._get_current_ssid()
                            if (
                                curr_ssid != "Unknown/LAN"
                                and self.baseline_ssid != "Unknown/LAN"
                                and curr_ssid != self.baseline_ssid
                            ):
                                events.append((2, f"Rogue Wi-Fi Connected: {curr_ssid}"))
                                self.baseline_ssid = curr_ssid

                        if config.ENABLE_USB_MONITOR:
                            current_devices = {p.device for p in psutil.disk_partitions()}
                            new_devices = current_devices - self.baseline_devices
                            if new_devices:
                                events.append(
                                    (
                                        2,
                                        f"Rogue USB/Storage Inserted: {', '.join(sorted(new_devices))}",
                                    )
                                )
                            self.baseline_devices = current_devices

                        if events:
                            max_priority = max(p for p, _ in events)
                            combined_reason = " | ".join(r for _, r in events)
                            self.trigger_alarm(combined_reason, priority=max_priority)

                        last_power = current_power
                        last_network = current_network
                    elif not self.armed:
                        last_power = current_power
                        last_network = current_network
                except Exception as tick_err:
                    logging.error("Hardware monitor tick failed: %s", tick_err, exc_info=True)

                self.last_tick = time.time()
                self._stop_event.wait(poll_rate)
        except BaseException as fatal_err:
            if self.running and not self._stop_event.is_set():
                self.monitor_fault = f"Monitor crashed: {fatal_err}"
                logging.critical(
                    "Hardware monitor thread terminated unexpectedly: %s",
                    fatal_err,
                    exc_info=True,
                )
            raise
        finally:
            if self.running and not self._stop_event.is_set() and not self.monitor_fault:
                self.monitor_fault = "Monitor thread exited unexpectedly"
                logging.critical("Hardware monitor thread exited while sentinel is still running.")

    def on_input_event(self, *args):
        with self._lock:
            if (
                not self.armed
                or self.triggered
                or not getattr(config, "ENABLE_INPUT_MONITOR", False)
            ):
                return
            current_time = time.time()
            if current_time - self._last_input_check < 1.0:
                return
            self._last_input_check = current_time

        if self._check_workstation_locked():
            self.trigger_alarm("Physical Input Detected on Locked Workstation", priority=2)

    def arm(self):
        with self._lock:
            self._arm_session_id += 1
            self.triggered = False
            self.armed = True
            self.baseline_devices = {p.device for p in psutil.disk_partitions()}
            self.baseline_ssid = self._get_current_ssid()
            self.last_tick = time.time()
        logging.info("Sentinel Armed. Hardware baselines established.")

    def disarm(self):
        with self._lock:
            self._arm_session_id += 1
            self.armed = False
            self.triggered = False
        logging.info("Sentinel Disarmed.")

    def shutdown(self):
        self.running = False
        self._stop_event.set()
        self.disarm()
        self._save_alert_queue_to_disk()
        try:
            self.http_session.close()
        except Exception:
            pass


def main():
    from pynput import keyboard, mouse

    from gui import GuardGUI

    parser = argparse.ArgumentParser()
    parser.add_argument("--background", action="store_true")
    args = parser.parse_args()

    instance = SingleInstance()
    if not instance.acquire():
        logging.info("Another Guard Sentinel instance is already running.")
        return

    sentinel = None
    mouse_listener = None
    keyboard_listener = None
    try:
        sentinel = GuardSentinel()
        sentinel.start_monitor()

        mouse_listener = mouse.Listener(
            on_move=sentinel.on_input_event,
            on_click=sentinel.on_input_event,
        )
        keyboard_listener = keyboard.Listener(on_press=sentinel.on_input_event)
        mouse_listener.start()
        keyboard_listener.start()

        gui = GuardGUI(sentinel)
        if args.background:
            gui.hide_to_tray()
        gui.run()
    finally:
        if sentinel is not None:
            sentinel.shutdown()
        if mouse_listener is not None:
            mouse_listener.stop()
        if keyboard_listener is not None:
            keyboard_listener.stop()
        instance.release()


if __name__ == "__main__":
    main()
