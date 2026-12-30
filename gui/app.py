import json
import logging
import os
import queue
import tempfile
import threading
import time
import traceback
from collections import OrderedDict, deque
from datetime import datetime

import customtkinter as ctk
from PIL import Image, ImageDraw, ImageTk

import config
from gui.common import (
    BG_APP,
    BG_CARD,
    BG_RAISED,
    BG_SIDEBAR,
    BORDER_COLOR,
    BORDER_GREEN,
    COLOR_AMBER,
    COLOR_DANGER,
    COLOR_SAFE,
    COLOR_WARN,
    DIVIDER_COLOR,
    FONT_APP_SUB,
    FONT_APP_TITLE,
    FONT_HINT,
    FONT_MAIN,
    FONT_MAIN_B,
    LOG_MAX_ENTRIES,
    PULSE_DIM,
    SENSOR_LABELS,
    STATE_STYLE,
    TEXT_DIM,
    TEXT_MUTED,
    VAULT_RANGES,
    QueueHandler,
    battery_text,
    classify,
    clip,
    fmt_duration,
    get_icon_path,
    get_ui_state_file,
    load_history,
    make_led,
    parse_alarm,
    prettify,
    valid_geometry,
)
from gui.dashboard import DashboardMixin
from gui.pin import PinAuthMixin
from gui.settings import SettingsMixin
from gui.vault import VaultMixin


class GuardGUI(PinAuthMixin, DashboardMixin, VaultMixin, SettingsMixin, ctk.CTk):
    def __init__(self, sentinel):
        super().__init__(fg_color=BG_APP)
        ctk.set_appearance_mode("dark")
        self.sentinel = sentinel
        self.icon = None
        self._active_pin_pad = None
        self._current_settings_state = "normal"
        self._tray_state = None
        self._armed_since = None
        self._arm_job = None
        self._arm_countdown = 0
        self._search_job = None
        self._search_job_generation = 0
        self._btn_sig = None
        self._tick_n = 0
        self._pulse = False
        self._sensor_sig = None
        self._evidence_dir_seen = None
        self._evidence_mtime = None
        self._ui_ready = False
        self._page = "dashboard"

        self._title = "Guard Sentinel"
        self.title(self._title)
        self._window_icon = None
        self._apply_window_icon()
        self._ui_state = self._load_ui_state()
        self.geometry(
            valid_geometry(
                self._ui_state.get("geometry"),
                self.winfo_screenwidth(),
                self.winfo_screenheight(),
            )
            or "1140x740"
        )
        self.minsize(1000, 640)
        self.protocol("WM_DELETE_WINDOW", self.hide_to_tray)

        self.grid_rowconfigure(0, weight=1)
        self.grid_columnconfigure(1, weight=1)

        # Top 4px tactical green accent bar
        ctk.CTkFrame(self, fg_color=COLOR_SAFE, corner_radius=0, height=4).place(
            relx=0, y=0, relwidth=1
        )

        self.log_queue = queue.Queue()
        self._queue_handler = QueueHandler(self.log_queue)
        root_logger = logging.getLogger()
        root_logger.setLevel(logging.INFO)
        if not any(isinstance(h, QueueHandler) for h in root_logger.handlers):
            root_logger.addHandler(self._queue_handler)

        self.log_entries = deque(maxlen=LOG_MAX_ENTRIES)
        self.alarm_events = []
        self.alarm_count = 0
        self.log_paused = False
        self.log_filter = "ALL"
        self.log_query = ""
        self._log_shown = 0

        for created, level, raw in load_history():
            self.log_entries.append((created, classify(level, raw), prettify(raw)))
            alarm = parse_alarm(raw, created)
            if alarm:
                self.alarm_events.append(alarm)
        del self.alarm_events[:-500]
        if self.log_entries:
            self.log_entries.append(
                (
                    time.time(),
                    "divider",
                    "── earlier sessions above · this session below ──",
                )
            )
        self._issue_count = 0
        self._issue_last = ""

        self._thumbs = OrderedDict()
        self._vault_gen = 0
        self._vault_files = []
        self._select_vars = {}
        saved_range = self._ui_state.get("vault_range")
        self._vault_range = (
            saved_range if saved_range in VAULT_RANGES else VAULT_RANGES[0]
        )

        self._setting_widgets = []
        self._dirty = False

        self._build_sidebar()
        self.main_container = ctk.CTkFrame(self, fg_color=BG_APP, corner_radius=0)
        self.main_container.grid(row=0, column=1, sticky="nsew", pady=(4, 0))
        self.main_container.grid_rowconfigure(0, weight=1)
        self.main_container.grid_columnconfigure(0, weight=1)

        self._build_dashboard()
        self._build_evidence_vault()
        self._build_settings()
        self._frames = {
            "dashboard": self.dashboard_frame,
            "vault": self.vault_frame,
            "settings": self.settings_frame,
        }

        self.bind("<Control-Key-1>", lambda e: self.select_frame("dashboard"))
        self.bind("<Control-Key-2>", lambda e: self.select_frame("vault"))
        self.bind("<Control-Key-3>", lambda e: self.select_frame("settings"))
        self.bind("<Control-f>", self._focus_search)
        self.bind("<Control-F>", self._focus_search)

        self._rerender_log()
        self._start_tray_icon()
        page = self._ui_state.get("page")
        self.select_frame(page if page in self._frames else "dashboard")

    # ------------------------------------------------------------ navigation
    def select_frame(self, name):
        for key, (bar, btn, label, row) in self.nav.items():
            active = key == name
            bar.configure(fg_color=COLOR_SAFE if active else "transparent")
            row.configure(fg_color=BG_RAISED if active else "transparent")
            btn.configure(
                text=f"> {label}" if active else f"  {label}",
                fg_color="transparent",
                text_color=COLOR_SAFE if active else TEXT_MUTED,
            )
        for frame in self._frames.values():
            frame.grid_forget()
        self._frames[name].grid(row=0, column=0, sticky="nsew")
        self._page = name
        self._save_ui_state()
        if name == "vault":
            self._refresh_evidence()

    def _nav_item(self, parent, key, label, shortcut):
        row = ctk.CTkFrame(parent, fg_color="transparent", corner_radius=0, height=36)
        row.pack(fill="x", pady=2, padx=10)
        row.pack_propagate(False)
        bar = ctk.CTkFrame(row, width=3, height=36, fg_color="transparent", corner_radius=0)
        bar.pack(side="left", fill="y")
        btn = ctk.CTkButton(
            row,
            text=f"  {label}",
            font=FONT_MAIN,
            fg_color="transparent",
            text_color=TEXT_MUTED,
            hover_color=BG_RAISED,
            anchor="w",
            corner_radius=0,
            height=36,
            command=lambda: self.select_frame(key),
        )
        btn.pack(side="left", fill="x", expand=True)
        lbl_sc = ctk.CTkLabel(row, text=shortcut, font=FONT_HINT, text_color=TEXT_DIM)
        lbl_sc.pack(side="right", padx=(4, 10))
        lbl_sc.bind("<Button-1>", lambda _e: self.select_frame(key))
        self.nav[key] = (bar, btn, label, row)

    # ------------------------------------------------------------ sidebar
    def _build_sidebar(self):
        sidebar_wrap = ctk.CTkFrame(
            self, fg_color=BG_SIDEBAR, corner_radius=0, width=224
        )
        sidebar_wrap.grid(row=0, column=0, sticky="nsew", pady=(4, 0))
        sidebar_wrap.grid_propagate(False)

        ctk.CTkFrame(
            sidebar_wrap, width=1, fg_color=BORDER_COLOR, corner_radius=0
        ).pack(side="right", fill="y")

        sidebar = ctk.CTkFrame(sidebar_wrap, fg_color=BG_SIDEBAR, corner_radius=0)
        sidebar.pack(side="left", fill="both", expand=True)

        title_frame = ctk.CTkFrame(sidebar, fg_color="transparent")
        title_frame.pack(fill="x", pady=(18, 14), padx=16)
        ctk.CTkLabel(
            title_frame, text="GUARD", font=FONT_APP_TITLE, text_color=COLOR_SAFE
        ).pack(anchor="w")
        ctk.CTkLabel(
            title_frame, text="SENTINEL // TACTICAL", font=FONT_APP_SUB, text_color=TEXT_MUTED
        ).pack(anchor="w", pady=(1, 0))

        self.side_pill = ctk.CTkFrame(
            sidebar,
            fg_color=BG_CARD,
            corner_radius=0,
            border_width=1,
            border_color=BORDER_GREEN,
        )
        self.side_pill.pack(fill="x", padx=14, pady=(0, 14))
        pill_top = ctk.CTkFrame(self.side_pill, fg_color="transparent")
        pill_top.pack(fill="x", padx=10, pady=(10, 2))
        self.side_led = make_led(pill_top, BG_CARD)
        self.side_led[0].pack(side="left")
        self.side_state = ctk.CTkLabel(
            pill_top, text=" DISARMED", font=FONT_MAIN_B, text_color=COLOR_SAFE
        )
        self.side_state.pack(side="left")
        self.side_sub = ctk.CTkLabel(
            self.side_pill,
            text="NOT MONITORING · ARM TO PROTECT",
            font=("Consolas", 9),
            text_color=TEXT_MUTED,
            anchor="w",
            justify="left",
            wraplength=172,
        )
        self.side_sub.pack(anchor="w", padx=10, pady=(2, 10))

        nav = ctk.CTkFrame(sidebar, fg_color="transparent")
        nav.pack(fill="x")
        self.nav = {}
        self._nav_item(nav, "dashboard", "DASHBOARD", "^1")
        self._nav_item(nav, "vault", "EVIDENCE VAULT", "^2")
        self._nav_item(nav, "settings", "SETTINGS", "^3")

        ctk.CTkFrame(sidebar, height=1, fg_color=DIVIDER_COLOR, corner_radius=0).pack(
            fill="x", padx=14, pady=(14, 14)
        )

        self.btn_toggle = ctk.CTkButton(
            sidebar,
            text="[ ARM SYSTEM ]",
            font=FONT_MAIN_B,
            fg_color="#041404",
            border_color=COLOR_SAFE,
            border_width=1,
            corner_radius=0,
            text_color=COLOR_SAFE,
            hover_color=BG_RAISED,
            height=40,
            command=self._cmd_toggle,
        )
        self.btn_toggle.pack(fill="x", padx=14)
        self.lbl_toggle_hint = ctk.CTkLabel(
            sidebar, text="", font=("Consolas", 10), text_color=TEXT_MUTED
        )
        self.lbl_toggle_hint.pack(pady=(5, 0))

        ctk.CTkFrame(sidebar, height=1, fg_color=DIVIDER_COLOR, corner_radius=0).pack(
            fill="x", padx=14, pady=(12, 12)
        )

        sensors = ctk.CTkFrame(sidebar, fg_color="transparent")
        sensors.pack(fill="x", padx=14)
        self.lbl_sensors = ctk.CTkLabel(
            sensors,
            text="ACTIVE SENSORS 8/8",
            font=("Consolas", 10, "bold"),
            text_color=TEXT_MUTED,
            anchor="w",
            cursor="hand2",
        )
        self.lbl_sensors.pack(anchor="w", pady=(0, 8))
        self.lbl_sensors.bind("<Button-1>", lambda e: self.select_frame("settings"))
        sensor_grid = ctk.CTkFrame(sensors, fg_color="transparent")
        sensor_grid.pack(fill="x")
        sensor_grid.grid_columnconfigure((0, 1), weight=1, uniform="sensors")
        self.sensor_dots = {}
        for i, (key, label) in enumerate(SENSOR_LABELS.items()):
            cell = ctk.CTkFrame(sensor_grid, fg_color="transparent")
            cell.grid(row=i // 2, column=i % 2, sticky="w", pady=3)
            dot = make_led(cell, BG_SIDEBAR, size=6)
            dot[0].pack(side="left")
            lbl = ctk.CTkLabel(
                cell, text=" " + label, font=("Consolas", 10), text_color=TEXT_MUTED, cursor="hand2"
            )
            lbl.pack(side="left")
            lbl.bind("<Button-1>", lambda _e: self.select_frame("settings"))
            self.sensor_dots[key] = dot

        btn_hide = ctk.CTkButton(
            sidebar,
            text="[v] HIDE TO TRAY",
            font=FONT_HINT,
            fg_color="transparent",
            border_width=1,
            border_color=DIVIDER_COLOR,
            text_color=TEXT_MUTED,
            hover_color="#111111",
            corner_radius=0,
            height=32,
            anchor="w",
            command=self.hide_to_tray,
        )
        btn_hide.pack(side="bottom", fill="x", padx=14, pady=14)

    # ---- window branding & remembered window state
    def _apply_window_icon(self):
        icon_path = get_icon_path()
        if not os.path.isfile(icon_path):
            return
        try:
            with Image.open(icon_path) as img:
                icon_img = img.convert("RGBA")
                icon_img.thumbnail((64, 64))
            self._window_icon = ImageTk.PhotoImage(icon_img)
            self.wm_iconphoto(True, self._window_icon)
        except Exception as exc:
            logging.debug("Could not apply window icon: %s", exc)

    def _load_ui_state(self):
        try:
            with open(get_ui_state_file(), "r", encoding="utf-8") as fh:
                data = json.load(fh)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save_ui_state(self):
        if not self._ui_ready:
            return
        ui_path = get_ui_state_file()
        ui_dir = os.path.dirname(os.path.abspath(ui_path)) or "."
        temp_path = None
        try:
            state = {
                "geometry": self.geometry(),
                "page": self._page,
                "vault_range": self._vault_range,
            }
            os.makedirs(ui_dir, exist_ok=True)
            fd, temp_path = tempfile.mkstemp(prefix=".ui-state-", suffix=".tmp", dir=ui_dir)
            os.close(fd)
            with open(temp_path, "w", encoding="utf-8") as fh:
                json.dump(state, fh)
            os.replace(temp_path, ui_path)
        except Exception:
            pass
        finally:
            if temp_path and os.path.exists(temp_path):
                try:
                    os.remove(temp_path)
                except OSError:
                    pass

    # ------------------------------------------------------------ tray
    def _create_icon_image(self, state):
        """Generates shield tray icons: grey outline (standby), amber (arming), green (armed), red + ! (breach/fault)."""
        image = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        draw = ImageDraw.Draw(image)
        outer = [
            (32, 6),
            (54, 15),
            (54, 34),
            (45, 49),
            (32, 58),
            (19, 49),
            (10, 34),
            (10, 15),
        ]
        if state == "standby":
            draw.polygon(outer, fill="#888888")
            inner = [
                (32, 12),
                (48, 19),
                (48, 33),
                (41, 45),
                (32, 52),
                (23, 45),
                (16, 33),
                (16, 19),
            ]
            draw.polygon(inner, fill="#000000")
        elif state == "arming":
            draw.polygon(outer, fill=COLOR_AMBER)
        elif state == "armed":
            draw.polygon(outer, fill="#00ff00")
        else:
            draw.polygon(outer, fill="#ff0000")
            draw.rectangle((29, 18, 35, 39), fill="#000000")
            draw.rectangle((29, 43, 35, 49), fill="#000000")
        return image

    def _start_tray_icon(self):
        try:
            import pystray
        except Exception as exc:
            logging.debug("System tray unavailable: %s", exc)
            return

        menu = pystray.Menu(
            pystray.MenuItem("Show Sentinel", self.show_window, default=True),
            pystray.MenuItem(
                "Arm",
                lambda icon, item: self.after(0, self._cmd_arm),
                visible=lambda item: not self.sentinel.armed and self._arm_job is None,
            ),
            pystray.MenuItem(
                "Cancel Arming",
                lambda icon, item: self.after(0, self._cancel_arming),
                visible=lambda item: self._arm_job is not None and not self.sentinel.armed,
            ),
            pystray.MenuItem(
                "Disarm",
                lambda icon, item: self.after(0, self._cmd_disarm),
                visible=lambda item: bool(self.sentinel.armed),
            ),
            pystray.MenuItem("Quit", lambda icon, item: self.after(0, self.quit_app)),
        )
        self.icon = pystray.Icon(
            "Guard", self._create_icon_image("standby"), "Guard Sentinel", menu
        )
        threading.Thread(target=self.icon.run, daemon=True).start()

    def _sync_tray(self, state):
        if state == self._tray_state or not self.icon:
            return
        self._tray_state = state
        try:
            self.icon.icon = self._create_icon_image(state)
            self.icon.title = f"Guard Sentinel · {STATE_STYLE[state][3]}"
            if hasattr(self.icon, "update_menu"):
                self.icon.update_menu()
        except Exception:
            pass

    # ------------------------------------------------------------ commands & arming countdown
    def _cmd_toggle(self):
        if self._arm_job is not None and not self.sentinel.armed:
            self._cancel_arming()
        elif self.sentinel.armed:
            self._cmd_disarm()
        else:
            self._cmd_arm()

    def _cmd_arm(self, icon=None, item=None):
        if self.sentinel.armed or self._arm_job is not None:
            return
        if self._is_sentinel_faulted():
            restart_fn = getattr(self.sentinel, "restart_monitor", None)
            if callable(restart_fn):
                restart_fn()
        grace = max(0, int(getattr(config, "ARM_GRACE_SEC", 5)))
        if grace <= 0:
            self.sentinel.arm()
            self._tick()
            return
        self._arm_countdown = grace
        logging.info(
            "Arming in %ds - step away from the machine. Press CANCEL to abort.",
            grace,
        )
        self._arm_job = self.after(1000, self._arm_tick)
        self._tick()

    def _arm_tick(self):
        self._arm_countdown -= 1
        if self._arm_countdown <= 0:
            self._arm_job = None
            self._arm_countdown = 0
            self.sentinel.arm()
        else:
            self._arm_job = self.after(1000, self._arm_tick)
        self._tick()

    def _cancel_arming(self, icon=None, item=None):
        if self._arm_job is not None:
            try:
                self.after_cancel(self._arm_job)
            except Exception:
                pass
            self._arm_job = None
            self._arm_countdown = 0
            logging.info("Arming cancelled.")
            self._tick()

    def _cmd_disarm(self, icon=None, item=None):
        if self._authorize("DISARM SYSTEM"):
            self.sentinel.disarm()
            self._tick()

    def quit_app(self, icon=None, item=None):
        if self._authorize("TERMINATE SENTINEL"):
            logging.info("Authorized termination initiated.")
            self._cancel_arming()
            if getattr(self, "_search_job", None) is not None:
                try:
                    self.after_cancel(self._search_job)
                except Exception:
                    pass
                self._search_job = None
            if getattr(self, "_update_job", None) is not None:
                try:
                    self.after_cancel(self._update_job)
                except Exception:
                    pass
                self._update_job = None
            self._save_ui_state()
            self.sentinel.shutdown()
            root_logger = logging.getLogger()
            if self._queue_handler in root_logger.handlers:
                root_logger.removeHandler(self._queue_handler)
            self._stop_tray_icon()
            self.quit()

    def _stop_tray_icon(self):
        icon = self.icon
        self.icon = None
        if icon is None:
            return

        def stop_icon():
            try:
                icon.stop()
            except Exception as exc:
                logging.debug("pystray icon stop failed safely: %s", exc)

        threading.Thread(target=stop_icon, daemon=True).start()

    def hide_to_tray(self):
        self._save_ui_state()
        self.withdraw()
        logging.info("Sentinel minimized to system tray. Stealth active.")

    def show_window(self, icon=None, item=None):
        def _restore():
            self.deiconify()
            self.lift()
            self.focus_force()

        self.after(0, _restore)

    # ------------------------------------------------------------ refresh loop
    def _update_sensors(self):
        flags = tuple(bool(getattr(config, key, True)) for key in SENSOR_LABELS)
        if flags == self._sensor_sig:
            return
        self._sensor_sig = flags
        for dot, on in zip(self.sensor_dots.values(), flags, strict=True):
            self._set_led(dot, COLOR_SAFE if on else BORDER_COLOR)
        self.lbl_sensors.configure(text=f"ACTIVE SENSORS {sum(flags)}/{len(flags)}")

    def _sync_toggle_button(self, armed: bool, arming: bool = False):
        grace = max(0, int(getattr(config, "ARM_GRACE_SEC", 5)))
        if arming:
            sig = ("arming", self._arm_countdown)
        elif armed:
            sig = ("armed",)
        else:
            sig = ("standby", grace)

        if sig == self._btn_sig:
            return
        self._btn_sig = sig

        if sig[0] == "arming":
            self.btn_toggle.configure(
                text=f"[ CANCEL · {sig[1]}S ]",
                fg_color="#1c1400",
                border_color=COLOR_AMBER,
                text_color=COLOR_AMBER,
                hover_color="#2a1f00",
            )
            self.lbl_toggle_hint.configure(text="STEP AWAY · CLICK TO ABORT")
        elif sig[0] == "armed":
            self.btn_toggle.configure(
                text="[ DISARM SYSTEM ]",
                fg_color="#1c0505",
                border_color=COLOR_DANGER,
                text_color=COLOR_DANGER,
                hover_color="#2a0a0a",
            )
            self.lbl_toggle_hint.configure(text="PIN REQUIRED")
        else:
            self.btn_toggle.configure(
                text="[ ARM SYSTEM ]",
                fg_color="#041404",
                border_color=COLOR_SAFE,
                text_color=COLOR_SAFE,
                hover_color=BG_RAISED,
            )
            self.lbl_toggle_hint.configure(
                text=f"{grace}S EXIT DELAY" if grace > 0 else ""
            )

    def _is_sentinel_faulted(self) -> bool:
        if bool(getattr(self.sentinel, "is_monitor_faulted", False)):
            return True
        if getattr(self.sentinel, "monitor_fault", None):
            return True
        mon_thread = getattr(self.sentinel, "_monitor_thread", None)
        if (
            mon_thread is not None
            and not mon_thread.is_alive()
            and bool(getattr(self.sentinel, "running", False))
        ):
            return True
        return False

    def _tick(self):
        armed = bool(self.sentinel.armed)
        arming = self._arm_job is not None and not armed
        breach = armed and bool(getattr(self.sentinel, "triggered", False))
        faulted = self._is_sentinel_faulted()

        if armed and self._armed_since is None:
            self._armed_since = datetime.now()
        if not armed:
            self._armed_since = None

        if faulted:
            state = "fault"
        elif breach:
            state = "breach"
        elif armed:
            state = "armed"
        elif arming:
            state = "arming"
        else:
            state = "standby"

        card_text, card_color, led_color, side_label = STATE_STYLE[state]

        target = "disabled" if (armed or arming) else "normal"
        if self._current_settings_state != target:
            self._current_settings_state = target
            self._set_settings_state(target)

        since = (
            fmt_duration(datetime.now() - self._armed_since).upper()
            if self._armed_since
            else ""
        )
        fault_reason = str(
            getattr(self.sentinel, "monitor_fault", "")
            or "MONITOR THREAD STOPPED · CHECK LOG"
        )
        if hasattr(self, "_update_fault_banner"):
            self._update_fault_banner(faulted, fault_reason)

        if state == "fault":
            sub = clip(fault_reason.upper(), 38)
        elif state == "breach":
            sub = (
                clip(f"{self.alarm_events[-1][2].upper()}", 38)
                if self.alarm_events
                else "ALARM TRIGGERED · SEE LOG"
            )
        elif state == "arming":
            sub = f"ARMING IN {self._arm_countdown}S · PRESS CANCEL TO ABORT"
        elif state == "armed":
            sub = f"SINCE {self._armed_since:%H:%M} · {since}"
        else:
            sub = "NOT MONITORING · ARM TO PROTECT"

        self.card_state.configure(text=card_text, text_color=card_color)
        self.sub_state.configure(text=sub)
        if state in ("breach", "fault"):
            pill_border = COLOR_DANGER
        elif state == "arming":
            pill_border = COLOR_AMBER
        else:
            pill_border = BORDER_GREEN
        self.side_pill.configure(border_color=pill_border)

        self._pulse = not self._pulse
        shown = (
            led_color
            if (state not in PULSE_DIM or self._pulse)
            else PULSE_DIM[state]
        )
        self._set_led(self.led_state, shown)
        self._set_led(self.side_led, shown)

        if state == "fault":
            title = "⚠ FAULT · Guard Sentinel"
        elif state == "breach":
            title = "⚠ BREACH · Guard Sentinel"
        else:
            title = "Guard Sentinel"
        if title != self._title:
            self._title = title
            self.title(title)

        self._update_sensors()
        self.side_state.configure(text=f" {side_label}", text_color=card_color)
        if state == "fault":
            side_sub = "MONITOR THREAD STOPPED"
        elif state == "breach":
            side_sub = "ALARM TRIGGERED"
        else:
            side_sub = sub
        self.side_sub.configure(text=side_sub)

        self._sync_toggle_button(armed, arming=arming)
        self._sync_tray(state)

        power_ok = getattr(self.sentinel, "power_status", None)
        if power_ok is None:
            power_ok = self.sentinel._get_power_status()
        batt = battery_text()
        self.card_power.configure(
            text="[ AC CONNECTED ]" if power_ok else "[ ON BATTERY ]",
            text_color=COLOR_SAFE if power_ok else COLOR_WARN,
        )
        self.sub_power.configure(
            text=(
                f"BATTERY {batt}"
                if batt
                else ("MAINS POWER" if power_ok else "RUNNING ON BATTERY")
            )
        )
        self._set_led(self.led_power, COLOR_SAFE if power_ok else COLOR_WARN)

        net_ok = getattr(self.sentinel, "network_status", None)
        if net_ok is None:
            net_ok = True
        self.card_net.configure(
            text="[ UPLINK ONLINE ]" if net_ok else "[ AIR GAPPED ]",
            text_color=COLOR_SAFE if net_ok else COLOR_DANGER,
        )
        self.sub_net.configure(
            text="REMOTE ALERTS CAN BE DELIVERED"
            if net_ok
            else "REMOTE ALERTS CANNOT BE DELIVERED"
        )
        self._set_led(self.led_net, COLOR_SAFE if net_ok else COLOR_DANGER)

        self._drain_log_queue()
        self._refresh_alarm_stats()
        if self._tick_n % 10 == 0:
            self._refresh_stats()
        self._tick_n += 1

    def update_loop(self):
        self._ui_ready = True
        try:
            self._tick()
        except Exception:
            traceback.print_exc()
        if self.sentinel.running:
            self._update_job = self.after(500, self.update_loop)

    def run(self):
        logging.info("Guard Tactical Interface successfully initialized.")
        if self.sentinel.running:
            self._update_job = self.after(500, self.update_loop)
        self.mainloop()
