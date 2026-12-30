import logging
import os
import re
import threading
from datetime import datetime
from tkinter import filedialog

import customtkinter as ctk

import config
from gui.common import (
    BG_APP,
    BG_CARD,
    BG_INPUT,
    BORDER_COLOR,
    COLOR_DANGER,
    COLOR_SAFE,
    DEFAULT_EVIDENCE_DIR,
    DIVIDER_COLOR,
    FONT_HEADER,
    FONT_HINT,
    FONT_LOG,
    FONT_MAIN,
    FONT_MAIN_B,
    RESPONSE_TOGGLES,
    SCROLLBAR_HOVER,
    SCROLLBAR_THUMB,
    TEXT_MAIN,
    TEXT_MUTED,
    TRIGGER_TOGGLES,
    TacticalToggle,
    bind_focus_border,
    get_base_dir,
    get_evidence_dir,
    write_env_keys_atomically,
)
from gui.pin import hash_pin, verify_pin


class SettingsMixin:
    def _build_settings(self):
        self.settings_frame = ctk.CTkFrame(self.main_container, fg_color="transparent")
        self.settings_frame.grid_columnconfigure(0, weight=1)
        self.settings_frame.grid_rowconfigure(2, weight=1)

        header = ctk.CTkFrame(self.settings_frame, fg_color="transparent")
        header.grid(row=0, column=0, sticky="w", padx=25, pady=(18, 10))
        ctk.CTkLabel(
            header, text="SYSTEM SETTINGS", font=FONT_HEADER, text_color=TEXT_MAIN
        ).pack(side="left")
        ctk.CTkLabel(
            header, text="// CONFIGURATION", font=FONT_HINT, text_color=TEXT_MUTED
        ).pack(side="left", padx=(10, 0), pady=(3, 0))

        self.lock_banner = ctk.CTkFrame(
            self.settings_frame,
            fg_color="#1f0505",
            border_color=COLOR_DANGER,
            border_width=1,
            corner_radius=0,
        )
        self.lock_banner.grid(row=1, column=0, sticky="ew", padx=25, pady=(0, 10))
        ctk.CTkLabel(
            self.lock_banner,
            text="! CONFIGURATION LOCKED WHILE ARMED OR ARMING · DISARM TO MAKE CHANGES",
            font=FONT_MAIN,
            text_color=COLOR_DANGER,
        ).pack(padx=15, pady=8, anchor="w")
        self.lock_banner.grid_remove()

        scroll = ctk.CTkScrollableFrame(
            self.settings_frame,
            fg_color="transparent",
            scrollbar_fg_color=BG_APP,
            scrollbar_button_color=SCROLLBAR_THUMB,
            scrollbar_button_hover_color=SCROLLBAR_HOVER,
        )
        scroll.grid(row=2, column=0, sticky="nsew", padx=(15, 8))
        scroll.grid_columnconfigure(0, weight=1)

        # -- access
        body = self._section(scroll, "[ ACCESS ]")
        self.ent_pin = self._add_field(
            body,
            "New master PIN",
            "4–8 digits. Leave blank to keep the current PIN.",
            "",
            width=180,
            show="•",
        )
        self.ent_pin_confirm = self._add_field(
            body, "Confirm PIN", "Re-enter the new PIN.", "", width=180, show="•"
        )
        ctk.CTkFrame(body, height=1, fg_color=DIVIDER_COLOR, corner_radius=0).pack(
            fill="x", padx=20
        )
        ctrl = ctk.CTkFrame(body, fg_color="transparent")
        ctrl.pack(fill="x", padx=20, pady=10)
        self.chk_show_pin = ctk.CTkCheckBox(
            ctrl,
            text="show PIN",
            font=FONT_HINT,
            text_color=TEXT_MUTED,
            checkbox_width=14,
            checkbox_height=14,
            corner_radius=0,
            fg_color=COLOR_SAFE,
            border_color=TEXT_MUTED,
            command=self._toggle_pin_visibility,
        )
        self.chk_show_pin.pack(side="right")
        self._setting_widgets.append(self.chk_show_pin)
        self.lbl_pin_warning = ctk.CTkLabel(
            ctrl, text="", font=FONT_HINT, text_color=COLOR_DANGER
        )
        self.lbl_pin_warning.pack(side="left")

        # -- remote alerts (Pushover) & diagnostics
        body = self._section(scroll, "[ REMOTE ALERTS · PUSHOVER ]", "// credentials & diagnostics")
        self.ent_pushover_token = self._add_field(
            body,
            "Pushover API Token",
            "Application token from pushover.net. Stored locally in .env.",
            "",
            width=260,
            show="•",
        )
        self.ent_pushover_user = self._add_field(
            body,
            "Pushover User Key",
            "Your Pushover user/group key from pushover.net.",
            "",
            width=260,
            show="•",
        )
        ctk.CTkFrame(body, height=1, fg_color=DIVIDER_COLOR, corner_radius=0).pack(
            fill="x", padx=20
        )
        diag_row = ctk.CTkFrame(body, fg_color="transparent")
        diag_row.pack(fill="x", padx=20, pady=10)
        self.btn_test_alert = ctk.CTkButton(
            diag_row,
            text="[ TEST ALERT ]",
            font=FONT_HINT,
            width=124,
            height=28,
            corner_radius=0,
            fg_color="transparent",
            border_width=1,
            border_color=COLOR_SAFE,
            text_color=COLOR_SAFE,
            hover_color="#0a1a0a",
            command=self._cmd_test_alert,
        )
        self.btn_test_alert.pack(side="left", padx=(0, 8))
        self.btn_test_siren = ctk.CTkButton(
            diag_row,
            text="[ TEST SIREN ]",
            font=FONT_HINT,
            width=124,
            height=28,
            corner_radius=0,
            fg_color="transparent",
            border_width=1,
            border_color=BORDER_COLOR,
            text_color=TEXT_MAIN,
            hover_color="#141414",
            command=self._cmd_test_siren,
        )
        self.btn_test_siren.pack(side="left", padx=(0, 12))
        self.lbl_test_status = ctk.CTkLabel(
            diag_row, text="", font=FONT_HINT, text_color=TEXT_MUTED, anchor="w"
        )
        self.lbl_test_status.pack(side="left", fill="x", expand=True)
        self.chk_show_pushover = ctk.CTkCheckBox(
            diag_row,
            text="show keys",
            font=FONT_HINT,
            text_color=TEXT_MUTED,
            checkbox_width=14,
            checkbox_height=14,
            corner_radius=0,
            fg_color=COLOR_SAFE,
            border_color=TEXT_MUTED,
            command=self._toggle_pushover_visibility,
        )
        self.chk_show_pushover.pack(side="right")
        self._setting_widgets += [
            self.btn_test_alert,
            self.btn_test_siren,
            self.chk_show_pushover,
        ]

        # -- timing
        body = self._section(scroll, "[ CAPTURE & TIMING ]")
        self.ent_arm_grace = self._add_field(
            body,
            "Arming countdown delay",
            "Grace period before sensors arm so you can step away (0–300). Set 0 to arm immediately.",
            "",
            unit="sec",
        )
        self.ent_burst = self._add_field(
            body,
            "Camera burst frames",
            "Photos taken per alarm (1–20).",
            "",
            unit="frames",
        )
        self.ent_poll = self._add_field(
            body,
            "Hardware polling rate",
            "How often sensors are checked (0.1–60). Lower is faster but uses more CPU.",
            "",
            unit="sec",
        )
        self.ent_cooldown = self._add_field(
            body,
            "Alarm cooldown",
            "Minimum gap between repeated alarms (0–3600).",
            "",
            unit="sec",
        )
        self.ent_siren_duration = self._add_field(
            body,
            "Siren duration",
            "How long the acoustic siren plays (1–600). Set 0 to loop continuously until disarmed.",
            "",
            unit="sec",
        )

        # -- triggers
        body = self._section(scroll, "[ TRIGGERS ]", "// what sets off an alarm")
        for attr, _key, title, hint in TRIGGER_TOGGLES:
            setattr(self, attr, self._add_toggle(body, title, hint))

        # -- response
        body = self._section(scroll, "[ RESPONSE ]", "// what happens during one")
        for attr, _key, title, hint in RESPONSE_TOGGLES:
            setattr(self, attr, self._add_toggle(body, title, hint))

        # -- local storage
        body = self._section(scroll, "[ LOCAL STORAGE ]", "// evidence folder")
        self.ent_local_evidence_dir = self._add_field(
            body,
            "Local Evidence Folder",
            "Folder path for saved evidence_*.jpg captures (relative or absolute). Leave blank for default.",
            "",
            width=220,
            browse_cmd=self._browse_local_evidence_dir,
            browse_text="BROWSE",
        )
        self.ent_max_evidence = self._add_field(
            body,
            "Maximum Evidence Files",
            "Oldest evidence_*.jpg captures are deleted when this limit is exceeded.",
            str(getattr(config, "MAX_EVIDENCE_FILES", 50)),
            width=130,
        )

        # -- sticky save bar
        save_wrap = ctk.CTkFrame(self.settings_frame, fg_color=BG_APP, corner_radius=0)
        save_wrap.grid(row=3, column=0, sticky="ew")
        ctk.CTkFrame(save_wrap, height=1, fg_color=BORDER_COLOR, corner_radius=0).pack(
            fill="x"
        )
        save_bar = ctk.CTkFrame(save_wrap, fg_color=BG_APP, corner_radius=0)
        save_bar.pack(fill="x")
        self.lbl_save_status = ctk.CTkLabel(
            save_bar, text="", font=FONT_MAIN, text_color=TEXT_MUTED
        )
        self.lbl_save_status.pack(side="left", padx=25, pady=12)
        self.btn_save_config = ctk.CTkButton(
            save_bar,
            text="[ SAVE CHANGES ]",
            font=FONT_MAIN_B,
            fg_color=COLOR_SAFE,
            border_color=COLOR_SAFE,
            border_width=1,
            corner_radius=0,
            text_color="#000000",
            hover_color="#00cc00",
            height=34,
            command=self._save_settings,
        )
        self.btn_save_config.pack(side="right", padx=(8, 25), pady=10)
        self.btn_revert = ctk.CTkButton(
            save_bar,
            text="[ REVERT ]",
            font=FONT_MAIN,
            fg_color="transparent",
            border_color=BORDER_COLOR,
            border_width=1,
            corner_radius=0,
            text_color=TEXT_MAIN,
            hover_color="#141414",
            height=34,
            width=100,
            command=self._revert_settings,
        )
        self.btn_revert.pack(side="right", pady=10)
        self._setting_widgets += [self.btn_save_config, self.btn_revert]

        self._load_settings_into_form()

    def _section(self, parent, title, subtitle=""):
        wrap = ctk.CTkFrame(parent, fg_color="transparent")
        wrap.pack(fill="x", padx=10, pady=(0, 16))
        hdr = ctk.CTkFrame(wrap, fg_color="transparent")
        hdr.pack(fill="x", pady=(0, 6))
        ctk.CTkLabel(hdr, text=title, font=FONT_MAIN_B, text_color=COLOR_SAFE).pack(
            side="left"
        )
        if subtitle:
            ctk.CTkLabel(hdr, text=subtitle, font=FONT_HINT, text_color=TEXT_MUTED).pack(
                side="left", padx=(8, 0)
            )
        body = ctk.CTkFrame(
            wrap,
            fg_color=BG_CARD,
            corner_radius=0,
            border_width=1,
            border_color=BORDER_COLOR,
        )
        body.pack(fill="x")
        return body

    def _setting_row(self, parent, title, hint):
        if parent.winfo_children():
            ctk.CTkFrame(parent, height=1, fg_color=DIVIDER_COLOR, corner_radius=0).pack(
                fill="x", padx=20
            )
        row = ctk.CTkFrame(parent, fg_color="transparent")
        row.pack(fill="x", padx=20, pady=11)
        row.grid_columnconfigure(0, weight=1)
        text = ctk.CTkFrame(row, fg_color="transparent")
        text.grid(row=0, column=0, sticky="w")
        ctk.CTkLabel(
            text, text=title, font=FONT_MAIN_B, text_color=TEXT_MAIN, anchor="w"
        ).pack(anchor="w")
        ctk.CTkLabel(
            text,
            text=hint,
            font=FONT_HINT,
            text_color=TEXT_MUTED,
            anchor="w",
            justify="left",
            wraplength=440,
        ).pack(anchor="w", pady=(1, 0))
        control = ctk.CTkFrame(row, fg_color="transparent")
        control.grid(row=0, column=1, sticky="e", padx=(15, 0))
        return control

    def _add_field(
        self,
        parent,
        title,
        hint,
        value,
        unit="",
        width=90,
        show=None,
        browse_cmd=None,
        browse_text="BROWSE",
    ):
        ctrl = self._setting_row(parent, title, hint)
        ent = ctk.CTkEntry(
            ctrl,
            width=width,
            height=30,
            corner_radius=0,
            font=FONT_LOG,
            fg_color=BG_INPUT,
            text_color=COLOR_SAFE,
            border_color=BORDER_COLOR,
            show=show,
        )
        ent.pack(side="left")
        bind_focus_border(ent)
        if value:
            ent.insert(0, str(value))
        if browse_cmd is not None:
            btn = ctk.CTkButton(
                ctrl,
                text=browse_text,
                font=FONT_HINT,
                width=72,
                height=28,
                corner_radius=0,
                fg_color="transparent",
                border_width=1,
                border_color=BORDER_COLOR,
                text_color=TEXT_MUTED,
                hover_color="#141414",
                command=browse_cmd,
            )
            btn.pack(side="left", padx=(6, 0))
            self._setting_widgets.append(btn)
        if unit:
            ctk.CTkLabel(
                ctrl,
                text=unit,
                font=FONT_HINT,
                text_color=TEXT_MUTED,
                width=48,
                anchor="w",
            ).pack(side="left", padx=(6, 0))
        ent.bind("<KeyRelease>", lambda e: self._mark_dirty())
        self._setting_widgets.append(ent)
        return ent

    def _browse_local_evidence_dir(self):
        base_dir = get_base_dir()
        current = self.ent_local_evidence_dir.get().strip()
        resolve_fn = getattr(config, "resolve_app_path", None)
        initial = (
            resolve_fn(current)
            if callable(resolve_fn) and current
            else (current or get_evidence_dir())
        )
        if initial and not os.path.isdir(initial):
            parent = os.path.dirname(initial)
            initial = parent if os.path.isdir(parent) else base_dir
        selected = filedialog.askdirectory(
            parent=self,
            title="Select Local Evidence Folder",
            initialdir=initial or base_dir,
        )
        if selected:
            self.ent_local_evidence_dir.delete(0, "end")
            self.ent_local_evidence_dir.insert(0, os.path.normpath(selected))
            self._mark_dirty()

    def _add_toggle(self, parent, title, hint):
        ctrl = self._setting_row(parent, title, hint)
        sw = TacticalToggle(ctrl, command=self._mark_dirty)
        sw.pack()
        self._setting_widgets.append(sw)
        return sw

    def _toggle_pin_visibility(self):
        show = "" if self.chk_show_pin.get() else "•"
        self.ent_pin.configure(show=show)
        self.ent_pin_confirm.configure(show=show)

    def _toggle_pushover_visibility(self):
        show = "" if self.chk_show_pushover.get() else "•"
        self.ent_pushover_token.configure(show=show)
        self.ent_pushover_user.configure(show=show)

    def _cmd_test_alert(self):
        token = self.ent_pushover_token.get().strip() or getattr(
            config, "PUSHOVER_API_TOKEN", ""
        )
        user = self.ent_pushover_user.get().strip() or getattr(
            config, "PUSHOVER_USER_KEY", ""
        )
        if not token or not user:
            self.lbl_test_status.configure(
                text="✕ Enter Pushover token & user key first.",
                text_color=COLOR_DANGER,
            )
            return

        self.btn_test_alert.configure(state="disabled")
        self.lbl_test_status.configure(
            text="Sending test alert...", text_color=TEXT_MUTED
        )

        def worker():
            ok, msg = self.sentinel.send_test_alert(token=token, user=user)

            def finish():
                if not self.winfo_exists():
                    return
                if self._current_settings_state != "disabled":
                    self.btn_test_alert.configure(state="normal")
                self.lbl_test_status.configure(
                    text=f"✓ {msg}" if ok else f"✕ {msg}",
                    text_color=COLOR_SAFE if ok else COLOR_DANGER,
                )

            self.after(0, finish)

        threading.Thread(target=worker, daemon=True).start()

    def _cmd_test_siren(self):
        self.btn_test_siren.configure(state="disabled")
        self.lbl_test_status.configure(
            text="Playing 2s siren preview...", text_color=TEXT_MUTED
        )

        def worker():
            self.sentinel.test_siren(duration_sec=2)

            def finish():
                if not self.winfo_exists():
                    return
                if self._current_settings_state != "disabled":
                    self.btn_test_siren.configure(state="normal")
                self.lbl_test_status.configure(
                    text="✓ Siren test complete.", text_color=COLOR_SAFE
                )

            self.after(0, finish)

        threading.Thread(target=worker, daemon=True).start()

    def _all_setting_entries(self):
        return (
            self.ent_pin,
            self.ent_pin_confirm,
            self.ent_pushover_token,
            self.ent_pushover_user,
            self.ent_arm_grace,
            self.ent_burst,
            self.ent_poll,
            self.ent_cooldown,
            self.ent_siren_duration,
            self.ent_local_evidence_dir,
            self.ent_max_evidence,
        )

    def _load_settings_into_form(self):
        def put(ent, value):
            ent.delete(0, "end")
            ent.insert(0, str(value) if value is not None else "")

        put(self.ent_pushover_token, getattr(config, "PUSHOVER_API_TOKEN", "") or "")
        put(self.ent_pushover_user, getattr(config, "PUSHOVER_USER_KEY", "") or "")
        put(self.ent_arm_grace, getattr(config, "ARM_GRACE_SEC", 5))
        put(self.ent_burst, getattr(config, "BURST_FRAMES", 3))
        put(self.ent_poll, getattr(config, "POLLING_RATE", 1.0))
        put(self.ent_cooldown, getattr(config, "ALARM_COOLDOWN", 30))
        put(self.ent_siren_duration, getattr(config, "SIREN_DURATION_SEC", 10))
        put(self.ent_local_evidence_dir, get_evidence_dir())
        put(self.ent_max_evidence, getattr(config, "MAX_EVIDENCE_FILES", 50))
        default_pin_active = (
            str(getattr(config, "DISARM_PIN", "")).strip() == "1234" or verify_pin("1234")
        )
        self.lbl_pin_warning.configure(
            text="! DEFAULT PIN 1234 IS ACTIVE" if default_pin_active else ""
        )

        for ent in (self.ent_pin, self.ent_pin_confirm):
            ent.delete(0, "end")
        for attr, key, _t, _h in TRIGGER_TOGGLES + RESPONSE_TOGGLES:
            sw = getattr(self, attr)
            if getattr(config, key, True):
                sw.select()
            else:
                sw.deselect()
        for ent in self._all_setting_entries():
            ent.configure(border_color=BORDER_COLOR)
        self._dirty = False
        self.lbl_save_status.configure(text="", text_color=TEXT_MUTED)
        self.lbl_test_status.configure(text="", text_color=TEXT_MUTED)

    def _revert_settings(self):
        self._load_settings_into_form()
        self.lbl_save_status.configure(
            text="Reverted to saved values", text_color=TEXT_MUTED
        )

    def _mark_dirty(self):
        if self._current_settings_state == "disabled":
            return
        self._dirty = True
        self.lbl_save_status.configure(text="■ UNSAVED CHANGES", text_color=COLOR_SAFE)

    def _set_settings_state(self, state: str):
        for w in self._setting_widgets:
            w.configure(state=state)
        if state == "disabled":
            self.lock_banner.grid()
        else:
            self.lock_banner.grid_remove()

    def _validate_settings(self):
        for ent in self._all_setting_entries():
            ent.configure(border_color=BORDER_COLOR)

        def fail(ents, msg):
            for e in ents:
                e.configure(border_color=COLOR_DANGER)
            return None, msg

        pin = self.ent_pin.get().strip()
        confirm = self.ent_pin_confirm.get().strip()
        if pin or confirm:
            if not re.fullmatch(r"\d{4,8}", pin):
                return fail([self.ent_pin], "PIN must be 4–8 digits.")
            if pin != confirm:
                return fail([self.ent_pin, self.ent_pin_confirm], "PINs do not match.")

        pushover_token = self.ent_pushover_token.get().strip()
        pushover_user = self.ent_pushover_user.get().strip()

        try:
            arm_grace = int(self.ent_arm_grace.get().strip())
            if not 0 <= arm_grace <= 300:
                raise ValueError
        except ValueError:
            return fail(
                [self.ent_arm_grace],
                "Arming delay must be a whole number from 0 to 300.",
            )
        try:
            burst = int(self.ent_burst.get().strip())
            if not 1 <= burst <= 20:
                raise ValueError
        except ValueError:
            return fail(
                [self.ent_burst], "Burst frames must be a whole number from 1 to 20."
            )
        try:
            poll = float(self.ent_poll.get().strip())
            if not 0.1 <= poll <= 60:
                raise ValueError
        except ValueError:
            return fail(
                [self.ent_poll], "Polling rate must be a number from 0.1 to 60."
            )
        try:
            cooldown = int(self.ent_cooldown.get().strip())
            if not 0 <= cooldown <= 3600:
                raise ValueError
        except ValueError:
            return fail(
                [self.ent_cooldown],
                "Cooldown must be a whole number from 0 to 3600.",
            )
        try:
            siren_duration = int(self.ent_siren_duration.get().strip())
            if not 0 <= siren_duration <= 600:
                raise ValueError
        except ValueError:
            return fail(
                [self.ent_siren_duration],
                "Siren duration must be a whole number from 0 to 600.",
            )
        try:
            max_evidence = int(self.ent_max_evidence.get().strip())
            if not 1 <= max_evidence <= 10000:
                raise ValueError
        except ValueError:
            return fail(
                [self.ent_max_evidence],
                "Maximum evidence files must be a whole number from 1 to 10000.",
            )

        raw_local_dir = self.ent_local_evidence_dir.get().strip()
        resolve_fn = getattr(config, "resolve_app_path", None)
        resolved_local_dir = (
            resolve_fn(raw_local_dir)
            if callable(resolve_fn) and raw_local_dir
            else (raw_local_dir or DEFAULT_EVIDENCE_DIR)
        )
        if os.path.exists(resolved_local_dir) and not os.path.isdir(resolved_local_dir):
            return fail(
                [self.ent_local_evidence_dir],
                "Local evidence path points to a file, not a directory.",
            )
        parent_dir = os.path.dirname(os.path.abspath(resolved_local_dir))
        if parent_dir and not os.path.isdir(parent_dir):
            return fail(
                [self.ent_local_evidence_dir],
                "Parent folder for local evidence directory does not exist.",
            )

        return {
            "pin": pin,
            "pushover_token": pushover_token,
            "pushover_user": pushover_user,
            "arm_grace": arm_grace,
            "burst": burst,
            "poll": poll,
            "cooldown": cooldown,
            "siren_duration": siren_duration,
            "max_evidence": max_evidence,
            "raw_local_dir": raw_local_dir,
            "local_evidence_dir": resolved_local_dir,
        }, None

    def _save_settings(self):
        values, error = self._validate_settings()
        if error:
            self.lbl_save_status.configure(text=f"✕ {error}", text_color=COLOR_DANGER)
            return

        if values["pin"] and not self._authorize("CONFIRM CURRENT PIN"):
            self.lbl_save_status.configure(
                text="✕ PIN change cancelled (authorization required).",
                text_color=COLOR_DANGER,
            )
            return

        env_path = str(
            getattr(config, "ENV_PATH", os.path.join(get_base_dir(), ".env"))
        )
        try:
            env_updates = {}
            if values["pin"]:
                env_updates["DISARM_PIN"] = hash_pin(values["pin"])

            env_updates["PUSHOVER_API_TOKEN"] = values["pushover_token"]
            env_updates["PUSHOVER_USER_KEY"] = values["pushover_user"]
            env_updates["ARM_GRACE_SEC"] = str(values["arm_grace"])
            env_updates["BURST_FRAMES"] = str(values["burst"])
            env_updates["POLLING_RATE"] = str(values["poll"])
            env_updates["ALARM_COOLDOWN"] = str(values["cooldown"])
            env_updates["SIREN_DURATION_SEC"] = str(values["siren_duration"])
            env_updates["MAX_EVIDENCE_FILES"] = str(values["max_evidence"])

            for attr, key, _t, _h in TRIGGER_TOGGLES + RESPONSE_TOGGLES:
                sw = getattr(self, attr)
                env_updates[key] = str(bool(sw.get()))

            local_dir = values["local_evidence_dir"]
            os.makedirs(local_dir, exist_ok=True)
            env_updates["LOCAL_EVIDENCE_DIR"] = values["raw_local_dir"]
            write_env_keys_atomically(env_path, env_updates)

            if values["pin"]:
                config.DISARM_PIN = env_updates["DISARM_PIN"]
                for ent in (self.ent_pin, self.ent_pin_confirm):
                    ent.delete(0, "end")
            config.PUSHOVER_API_TOKEN = values["pushover_token"]
            config.PUSHOVER_USER_KEY = values["pushover_user"]
            config.ARM_GRACE_SEC = values["arm_grace"]
            config.BURST_FRAMES = values["burst"]
            config.POLLING_RATE = values["poll"]
            config.ALARM_COOLDOWN = values["cooldown"]
            config.SIREN_DURATION_SEC = values["siren_duration"]
            config.MAX_EVIDENCE_FILES = values["max_evidence"]
            for attr, key, _t, _h in TRIGGER_TOGGLES + RESPONSE_TOGGLES:
                sw = getattr(self, attr)
                setattr(config, key, bool(sw.get()))
            config.EVIDENCE_DIR = local_dir

        except OSError as e:
            logging.error("Failed to write .env configuration: %s", e)
            self.lbl_save_status.configure(
                text=f"✕ Could not write .env: {e}", text_color=COLOR_DANGER
            )
            return

        self._dirty = False
        self._btn_sig = None  # Refresh toggle hint if exit delay changed
        self._refresh_stats(force=True)
        if self._page == "vault":
            self._refresh_evidence()
        logging.info("Configuration synchronized with runtime and saved to .env.")
        default_pin_active = (
            str(getattr(config, "DISARM_PIN", "")).strip() == "1234" or verify_pin("1234")
        )
        self.lbl_pin_warning.configure(
            text="! DEFAULT PIN 1234 IS ACTIVE" if default_pin_active else ""
        )
        self.lbl_save_status.configure(
            text=f"✓ SAVED {datetime.now():%H:%M:%S}", text_color=COLOR_SAFE
        )
