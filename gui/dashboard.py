import logging
import os
import queue
from datetime import datetime
from tkinter import filedialog

import customtkinter as ctk

from gui.common import (
    BG_APP,
    BG_CARD,
    BG_INPUT,
    BORDER_COLOR,
    BORDER_HOVER,
    CHART_H,
    CHART_W,
    COLOR_DANGER,
    COLOR_SAFE,
    COLOR_WARN,
    FONT_BIG,
    FONT_HEADER,
    FONT_HINT,
    FONT_LOG,
    FONT_MAIN,
    FONT_MAIN_B,
    LOG_MAX_ENTRIES,
    SCROLLBAR_HOVER,
    SCROLLBAR_THUMB,
    TEXT_DIM,
    TEXT_MAIN,
    TEXT_MUTED,
    append_history,
    bind_focus_border,
    classify,
    clear_history,
    clip,
    fmt_ago,
    fmt_size,
    get_evidence_dir,
    hour_buckets,
    list_evidence_files,
    make_led,
    parse_alarm,
    prettify,
)


class DashboardMixin:
    def _build_dashboard(self):
        self.dashboard_frame = ctk.CTkFrame(self.main_container, fg_color="transparent")
        self.dashboard_frame.grid_columnconfigure(0, weight=1)
        self.dashboard_frame.grid_rowconfigure(5, weight=1)

        header = ctk.CTkFrame(self.dashboard_frame, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", padx=25, pady=(18, 12))
        ctk.CTkLabel(
            header, text="OVERVIEW", font=FONT_HEADER, text_color=TEXT_MAIN
        ).pack(side="left")
        ctk.CTkLabel(
            header, text="// LIVE SECURITY STATUS", font=FONT_HINT, text_color=TEXT_MUTED
        ).pack(side="left", padx=(10, 0), pady=(3, 0))

        # Monitor fault recovery banner
        self.fault_banner = ctk.CTkFrame(
            self.dashboard_frame,
            fg_color="#290505",
            border_color=COLOR_DANGER,
            border_width=1,
            corner_radius=0,
        )
        self.fault_banner.grid(row=1, column=0, sticky="ew", padx=25, pady=(0, 12))
        self.fault_banner_lbl = ctk.CTkLabel(
            self.fault_banner,
            text="",
            font=FONT_MAIN_B,
            text_color=COLOR_DANGER,
            anchor="w",
            justify="left",
            wraplength=520,
        )
        self.fault_banner_lbl.pack(side="left", fill="x", expand=True, padx=15, pady=10)
        ctk.CTkButton(
            self.fault_banner,
            text="[ RESTART MONITOR ]",
            font=FONT_HINT,
            width=150,
            corner_radius=0,
            fg_color=COLOR_DANGER,
            border_width=1,
            border_color=COLOR_DANGER,
            text_color="#000000",
            hover_color="#ff5555",
            command=self._restart_monitor,
        ).pack(side="right", padx=12)
        self.fault_banner.grid_remove()

        # Attention banner
        self.banner = ctk.CTkFrame(
            self.dashboard_frame,
            fg_color="#1f0505",
            border_color=COLOR_DANGER,
            border_width=1,
            corner_radius=0,
        )
        self.banner.grid(row=2, column=0, sticky="ew", padx=25, pady=(0, 12))
        self.banner_lbl = ctk.CTkLabel(
            self.banner,
            text="",
            font=FONT_MAIN,
            text_color="#ff6666",
            anchor="w",
            justify="left",
            wraplength=560,
        )
        self.banner_lbl.pack(side="left", fill="x", expand=True, padx=15, pady=10)
        ctk.CTkButton(
            self.banner,
            text="DISMISS",
            font=FONT_HINT,
            width=80,
            corner_radius=0,
            fg_color="transparent",
            border_width=1,
            border_color=COLOR_DANGER,
            text_color=COLOR_DANGER,
            hover_color="#330808",
            command=self._dismiss_issues,
        ).pack(side="right", padx=12)
        self.banner.grid_remove()

        status_row = ctk.CTkFrame(self.dashboard_frame, fg_color="transparent")
        status_row.grid(row=3, column=0, sticky="ew", padx=25)
        status_row.grid_columnconfigure((0, 1, 2), weight=1, uniform="status")
        self.card_state, self.sub_state, self.led_state = self._create_led_card(
            status_row, "SYSTEM_STATE", 0
        )
        self.card_power, self.sub_power, self.led_power = self._create_led_card(
            status_row, "POWER_STATUS", 1
        )
        self.card_net, self.sub_net, self.led_net = self._create_led_card(
            status_row, "NETWORK_UPLINK", 2
        )

        stats_row = ctk.CTkFrame(self.dashboard_frame, fg_color="transparent")
        stats_row.grid(row=4, column=0, sticky="ew", padx=25, pady=(12, 0))
        stats_row.grid_columnconfigure((0, 1, 2), weight=1, uniform="stats")
        self.stat_last, self.stat_last_sub = self._create_stat_card(stats_row, "LAST_ALARM", 0)
        self.stat_count, self.stat_count_sub = self._create_stat_card(stats_row, "ALARMS_24H", 1)
        self.stat_evidence, self.stat_evidence_sub = self._create_stat_card(
            stats_row, "EVIDENCE_FILES", 2
        )

        self.chart_canvas = ctk.CTkCanvas(
            self.stat_count.master,
            width=CHART_W,
            height=CHART_H,
            bg=BG_CARD,
            highlightthickness=0,
        )
        self.chart_canvas.place(relx=1.0, x=-14, y=34, anchor="ne")
        self._chart_sig = None

        for label, action in (
            (self.stat_last, self._show_alarms),
            (self.stat_count, self._show_alarms),
            (self.stat_evidence, lambda: self.select_frame("vault")),
            (self.card_power, lambda: self.select_frame("settings")),
            (self.card_net, lambda: self.select_frame("settings")),
        ):
            self._make_clickable(label.master, action)

        log_frame = ctk.CTkFrame(
            self.dashboard_frame,
            fg_color=BG_CARD,
            corner_radius=0,
            border_width=1,
            border_color=BORDER_COLOR,
        )
        log_frame.grid(row=5, column=0, sticky="nsew", padx=25, pady=14)
        log_frame.grid_columnconfigure(0, weight=1)
        log_frame.grid_rowconfigure(2, weight=1)

        head = ctk.CTkFrame(log_frame, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew", padx=15, pady=(12, 0))
        ctk.CTkLabel(head, text="EVENT_LOG", font=FONT_MAIN_B, text_color=TEXT_MAIN).pack(
            side="left"
        )
        self.lbl_log_state = ctk.CTkLabel(head, text="", font=FONT_HINT, text_color=COLOR_WARN)
        self.lbl_log_state.pack(side="left", padx=10)
        self.ent_search = ctk.CTkEntry(
            head,
            width=250,
            height=28,
            corner_radius=0,
            font=FONT_HINT,
            fg_color=BG_INPUT,
            border_color=BORDER_COLOR,
            text_color=TEXT_MAIN,
            placeholder_text="> search log... (Ctrl+F)",
        )
        self.ent_search.pack(side="right")
        bind_focus_border(self.ent_search)
        self.ent_search.bind("<KeyRelease>", lambda e: self._on_search())
        self.ent_search.bind("<Escape>", lambda e: self._clear_search())

        tools = ctk.CTkFrame(log_frame, fg_color="transparent")
        tools.grid(row=1, column=0, sticky="ew", padx=15, pady=(8, 0))

        self._filter_btns = {}
        for label in ("ALL", "ALARMS", "PROBLEMS"):
            btn = ctk.CTkButton(
                tools,
                text=label,
                font=FONT_HINT,
                width=74 if label != "ALL" else 52,
                height=26,
                corner_radius=0,
                border_width=1,
                command=lambda v=label: self._on_filter(v),
            )
            btn.pack(side="left", padx=(0, 6))
            self._filter_btns[label] = btn
        self._sync_filter_buttons()

        self.sw_noise = ctk.CTkCheckBox(
            tools,
            text="cooldown lines",
            font=FONT_HINT,
            text_color=TEXT_MUTED,
            checkbox_width=14,
            checkbox_height=14,
            corner_radius=0,
            fg_color=COLOR_SAFE,
            border_color=TEXT_MUTED,
            command=self._rerender_log,
        )
        self.sw_noise.pack(side="left", padx=14)

        for text, cmd, attr in (
            ("EXPORT", self._export_log, None),
            ("CLEAR", self._clear_log, None),
            ("PAUSE", self._toggle_pause, "btn_pause"),
        ):
            b = ctk.CTkButton(
                tools,
                text=text,
                font=FONT_HINT,
                width=64,
                height=26,
                corner_radius=0,
                fg_color="transparent",
                border_width=1,
                border_color=BORDER_COLOR,
                text_color=TEXT_MUTED,
                hover_color="#141414",
                command=cmd,
            )
            b.pack(side="right", padx=(6, 0))
            if attr:
                setattr(self, attr, b)

        self.textbox = ctk.CTkTextbox(
            log_frame,
            font=FONT_LOG,
            fg_color=BG_INPUT,
            corner_radius=0,
            border_width=1,
            border_color="#1c1c1c",
            border_spacing=10,
            scrollbar_button_color=SCROLLBAR_THUMB,
            scrollbar_button_hover_color=SCROLLBAR_HOVER,
            height=220,
        )
        self.textbox.grid(row=2, column=0, sticky="nsew", padx=15, pady=(10, 15))
        self.textbox.tag_config("ts", foreground=TEXT_MUTED)
        self.textbox.tag_config("info", foreground=TEXT_MAIN)
        self.textbox.tag_config("alarm", foreground=COLOR_DANGER)
        self.textbox.tag_config("warn", foreground=COLOR_DANGER)
        self.textbox.tag_config("fail", foreground=COLOR_DANGER)
        self.textbox.tag_config("ok", foreground=COLOR_SAFE)
        self.textbox.tag_config("noise", foreground=TEXT_DIM)
        self.textbox.tag_config("divider", foreground=TEXT_DIM)
        self.textbox.configure(state="disabled")

    def _sync_filter_buttons(self):
        for label, btn in self._filter_btns.items():
            active = label == self.log_filter
            btn.configure(
                fg_color=COLOR_SAFE if active else BG_APP,
                text_color="#000000" if active else TEXT_MUTED,
                border_color=COLOR_SAFE if active else BORDER_COLOR,
                hover_color="#00cc00" if active else "#141414",
            )

    def _create_led_card(self, parent, title, col):
        card = ctk.CTkFrame(
            parent,
            fg_color=BG_CARD,
            corner_radius=0,
            border_width=1,
            border_color=BORDER_COLOR,
        )
        card.grid(row=0, column=col, sticky="nsew", padx=(0, 12) if col < 2 else (0, 0))

        top = ctk.CTkFrame(card, fg_color="transparent")
        top.pack(fill="x", padx=15, pady=(14, 0))
        canvas, led_id = make_led(top, BG_CARD)
        canvas.pack(side="left", pady=(0, 2))
        ctk.CTkLabel(top, text=" " + title, font=FONT_LOG, text_color=TEXT_MUTED).pack(
            side="left"
        )

        val = ctk.CTkLabel(card, text="--", font=FONT_BIG, text_color=COLOR_SAFE)
        val.pack(anchor="w", padx=15, pady=(6, 0))
        sub = ctk.CTkLabel(
            card, text=" ", font=("Consolas", 10), text_color=TEXT_MUTED, anchor="w"
        )
        sub.pack(anchor="w", padx=15, pady=(2, 12))
        return val, sub, (canvas, led_id)

    def _create_stat_card(self, parent, title, col):
        card = ctk.CTkFrame(
            parent,
            fg_color=BG_CARD,
            corner_radius=0,
            border_width=1,
            border_color=BORDER_COLOR,
        )
        card.grid(row=0, column=col, sticky="nsew", padx=(0, 12) if col < 2 else (0, 0))
        ctk.CTkLabel(card, text=title, font=FONT_LOG, text_color=TEXT_MUTED).pack(
            anchor="w", padx=15, pady=(12, 0)
        )
        val = ctk.CTkLabel(card, text="--", font=FONT_HEADER, text_color=COLOR_SAFE)
        val.pack(anchor="w", padx=15, pady=(4, 0))
        sub = ctk.CTkLabel(
            card, text=" ", font=("Consolas", 10), text_color=TEXT_MUTED, anchor="w"
        )
        sub.pack(anchor="w", padx=15, pady=(2, 12))
        return val, sub

    def _set_led(self, led_tuple, color):
        canvas, led_id = led_tuple
        canvas.itemconfig(led_id, fill=color)

    def _make_clickable(self, widget, callback, card_root=None):
        root = card_root or widget
        try:
            widget.configure(cursor="hand2")
        except Exception:
            pass
        widget.bind("<Button-1>", lambda e: callback(), add="+")
        if card_root is None:
            widget.bind(
                "<Enter>",
                lambda _e, r=root: r.configure(border_color=BORDER_HOVER),
                add="+",
            )
            widget.bind(
                "<Leave>",
                lambda _e, r=root: r.configure(border_color=BORDER_COLOR),
                add="+",
            )
        if type(widget).__name__ == "CTkFrame":
            for child in widget.winfo_children():
                name = type(child).__name__
                if name.startswith("CTk") and name != "CTkCanvas":
                    self._make_clickable(child, callback, card_root=root)

    def _show_alarms(self):
        self.select_frame("dashboard")
        self._on_filter("ALARMS")

    def _focus_search(self, event=None):
        self.select_frame("dashboard")
        self.ent_search.focus_set()
        return "break"

    def _on_search(self):
        if self._search_job is not None:
            try:
                self.after_cancel(self._search_job)
            except Exception:
                pass
        self._search_job_generation += 1
        generation = self._search_job_generation
        self._search_job = self.after(120, lambda: self._apply_search(generation))

    def _apply_search(self, generation):
        if generation != self._search_job_generation:
            return
        self._search_job = None
        self.log_query = self.ent_search.get().strip().lower()
        self._rerender_log()

    def _clear_search(self):
        self._search_job_generation += 1
        if self._search_job is not None:
            try:
                self.after_cancel(self._search_job)
            except Exception:
                pass
            self._search_job = None
        self.ent_search.delete(0, "end")
        self.log_query = ""
        self._rerender_log()

    def _update_log_state(self):
        parts = []
        if self.log_paused:
            parts.append("SCROLL PAUSED")
        if self.log_query:
            parts.append(f"{self._log_shown} MATCH{'ES' if self._log_shown != 1 else ''}")
        self.lbl_log_state.configure(text=" · ".join(parts))

    def _update_fault_banner(self, faulted: bool, reason: str = ""):
        if not hasattr(self, "fault_banner"):
            return
        if not faulted:
            self.fault_banner.grid_remove()
            return
        detail = reason or "Hardware monitor thread stopped unexpectedly."
        self.fault_banner_lbl.configure(text=f"! MONITOR FAULT  {detail}")
        self.fault_banner.grid()

    def _restart_monitor(self):
        restart_fn = getattr(self.sentinel, "restart_monitor", None)
        if callable(restart_fn) and restart_fn():
            logging.info("Hardware monitor thread restarted by operator.")
            self._update_fault_banner(False)
            self._tick()
        else:
            logging.error("Could not restart hardware monitor thread.")

    def _update_banner(self):
        if self._issue_count <= 0:
            self.banner.grid_remove()
            return
        text = f"! ATTENTION  {self._issue_last}"
        if self._issue_count > 1:
            text += f"  (x{self._issue_count} since last dismissed)"
        if "screenshot" in self._issue_last.lower():
            text += "\nDesktop evidence may be missing from the vault."
        self.banner_lbl.configure(text=text)
        self.banner.grid()

    def _dismiss_issues(self):
        self._issue_count = 0
        self._issue_last = ""
        self._update_banner()

    def _on_filter(self, value):
        self.log_filter = value
        self._sync_filter_buttons()
        self._rerender_log()

    def _entry_visible(self, kind, text=""):
        if kind == "divider":
            return True
        if kind == "noise" and not self.sw_noise.get():
            return False
        if self.log_query and self.log_query not in text.lower():
            return False
        if self.log_filter == "ALARMS":
            return kind in ("alarm", "ok")
        if self.log_filter == "PROBLEMS":
            return kind in ("fail", "warn")
        return True

    def _append_line(self, created, kind, text):
        if kind == "divider":
            self.textbox.insert("end", f"> {text}\n", "divider")
            return
        ts = datetime.fromtimestamp(created).strftime("%m/%d %H:%M:%S")
        tag = kind if kind in ("alarm", "warn", "fail", "ok") else "ts"
        self.textbox.insert("end", f"> {ts} ", tag)
        self.textbox.insert("end", text + "\n", kind)

    def _rerender_log(self):
        self.textbox.configure(state="normal")
        self.textbox.delete("1.0", "end")
        shown = 0
        for created, kind, text in self.log_entries:
            if self._entry_visible(kind, text):
                self._append_line(created, kind, text)
                if kind != "divider":
                    shown += 1
        self._log_shown = shown
        self.textbox.configure(state="disabled")
        self._update_log_state()
        if not self.log_paused:
            self.textbox.see("end")

    def _toggle_pause(self):
        self.log_paused = not self.log_paused
        self.btn_pause.configure(
            text="RESUME" if self.log_paused else "PAUSE",
            text_color=COLOR_SAFE if self.log_paused else TEXT_MUTED,
            border_color=COLOR_SAFE if self.log_paused else BORDER_COLOR,
        )
        self._update_log_state()
        if not self.log_paused:
            self.textbox.see("end")

    def _clear_log(self):
        if self.sentinel.armed and not self._authorize("CLEAR LOG"):
            return
        while True:
            try:
                self.log_queue.get_nowait()
            except queue.Empty:
                break
        self.log_entries.clear()
        self.alarm_events.clear()
        self.alarm_count = 0
        clear_history()
        self._dismiss_issues()
        self._refresh_alarm_stats()
        self._rerender_log()

    def _export_log(self):
        path = filedialog.asksaveasfilename(
            defaultextension=".log",
            initialfile=f"sentinel_{datetime.now():%Y%m%d_%H%M%S}.log",
            filetypes=[("Log file", "*.log"), ("Text file", "*.txt")],
        )
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as fh:
                for created, _kind, text in self.log_entries:
                    if _kind == "divider":
                        continue
                    fh.write(f"{datetime.fromtimestamp(created):%Y-%m-%d %H:%M:%S}  {text}\n")
        except OSError as e:
            logging.error("Log export failed: %s", e)

    def _track_event(self, kind, raw, created):
        alarm = parse_alarm(raw, created)
        if alarm:
            self.alarm_count += 1
            self.alarm_events.append(alarm)
            del self.alarm_events[:-500]
        if kind == "fail":
            self._issue_count += 1
            self._issue_last = prettify(raw)
            self._update_banner()

    def _drain_log_queue(self):
        new = False
        batch = []
        self.textbox.configure(state="normal")
        try:
            while True:
                try:
                    level, raw, created = self.log_queue.get_nowait()
                except queue.Empty:
                    break
                kind = classify(level, raw)
                text = prettify(raw)
                self.log_entries.append((created, kind, text))
                batch.append((created, level, raw))
                self._track_event(kind, raw, created)
                if self._entry_visible(kind, text):
                    self._append_line(created, kind, text)
                    self._log_shown += 1
                new = True
            if new and int(self.textbox.index("end-1c").split(".")[0]) > LOG_MAX_ENTRIES + 500:
                self.textbox.delete("1.0", "501.0")
        finally:
            self.textbox.configure(state="disabled")
        append_history(batch)
        if new:
            self._update_log_state()
        if new and not self.log_paused:
            self.textbox.see("end")

    def _refresh_stats(self, force: bool = False):
        evidence_dir = get_evidence_dir()
        try:
            dir_mtime = os.stat(evidence_dir).st_mtime
        except OSError:
            dir_mtime = None

        if (
            not force
            and evidence_dir == self._evidence_dir_seen
            and dir_mtime is not None
            and dir_mtime == self._evidence_mtime
        ):
            return
        self._evidence_dir_seen = evidence_dir
        self._evidence_mtime = dir_mtime

        files = list_evidence_files(evidence_dir)
        total = 0
        for f in files:
            try:
                total += os.path.getsize(f)
            except OSError:
                pass
        self.stat_evidence.configure(text=str(len(files)), text_color=COLOR_SAFE)
        self.stat_evidence_sub.configure(text=f"{fmt_size(total).upper()} ON DISK")

    def _refresh_alarm_stats(self):
        if self.alarm_events:
            dt, pr, text = self.alarm_events[-1]
            self.stat_last.configure(text=fmt_ago(dt), text_color=COLOR_DANGER)
            self.stat_last_sub.configure(text=clip(f"{pr} · {text.upper()}", 38))
        else:
            self.stat_last.configure(text="NONE", text_color=COLOR_SAFE)
            self.stat_last_sub.configure(text="NO ALARMS RECORDED")
        counts = hour_buckets(self.alarm_events)
        if tuple(counts) != self._chart_sig:
            self._chart_sig = tuple(counts)
            self._draw_activity(counts)

    def _draw_activity(self, counts):
        c = self.chart_canvas
        c.delete("all")
        peak = max(counts) or 1
        step = CHART_W / len(counts)
        for i, n in enumerate(counts):
            x0 = i * step + 0.5
            h = 2 if n == 0 else 5 + (CHART_H - 7) * n / peak
            c.create_rectangle(
                x0,
                CHART_H - h,
                x0 + step - 1.5,
                CHART_H,
                fill=COLOR_DANGER if n else BORDER_COLOR,
                outline="",
            )
        total = sum(counts)
        self.stat_count.configure(
            text=str(total), text_color=COLOR_DANGER if total else COLOR_SAFE
        )
        self.stat_count_sub.configure(text="ALARMS · LAST 24H")
