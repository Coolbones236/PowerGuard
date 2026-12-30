import logging
import os
from collections import OrderedDict
from datetime import datetime, timedelta

import customtkinter as ctk
from PIL import Image

import config
from gui.common import (
    BG_APP,
    BG_CARD,
    BG_RAISED,
    BORDER_COLOR,
    BORDER_HOVER,
    COLOR_DANGER,
    COLOR_SAFE,
    DIVIDER_COLOR,
    FONT_HEADER,
    FONT_HINT,
    FONT_MAIN,
    FONT_MAIN_B,
    SCROLLBAR_HOVER,
    SCROLLBAR_THUMB,
    TEXT_DIM,
    TEXT_MAIN,
    TEXT_MUTED,
    THUMB_CACHE_MAX,
    THUMB_H,
    THUMB_W,
    VAULT_COLS,
    VAULT_RANGES,
    fmt_size,
    get_evidence_dir,
    is_evidence_file,
    list_evidence_files,
    open_system_file,
    parse_evidence_time,
)


class EvidenceViewer(ctk.CTkToplevel):
    def __init__(self, master, paths, index, describe, on_delete=None):
        super().__init__(master)
        self.paths = [p for p in paths if is_evidence_file(p)]
        if not self.paths:
            self.destroy()
            return
        self.index = min(max(0, index), len(self.paths) - 1)
        self.describe = describe
        self.on_delete = on_delete
        self.title("Evidence Viewer")
        self.geometry("980x720")
        self.configure(fg_color=BG_APP)
        self.transient(master)

        self._blank = ctk.CTkImage(Image.new("RGB", (1, 1), BG_CARD), size=(1, 1))
        self._img = None

        ctk.CTkFrame(self, fg_color=COLOR_SAFE, corner_radius=0, height=3).pack(fill="x")

        self.lbl_name = ctk.CTkLabel(
            self, text="", font=FONT_MAIN_B, text_color=COLOR_SAFE
        )
        self.lbl_name.pack(pady=(14, 0))
        self.lbl_meta = ctk.CTkLabel(
            self, text="", font=FONT_HINT, text_color=TEXT_MUTED
        )
        self.lbl_meta.pack(pady=(2, 8))

        img_wrap = ctk.CTkFrame(
            self,
            fg_color=BG_CARD,
            corner_radius=0,
            border_width=1,
            border_color=BORDER_COLOR,
        )
        img_wrap.pack(fill="both", expand=True, padx=20, pady=6)
        self.lbl_img = ctk.CTkLabel(
            img_wrap,
            text="",
            fg_color="transparent",
            corner_radius=0,
            text_color=TEXT_MUTED,
            font=FONT_MAIN,
        )
        self.lbl_img.pack(fill="both", expand=True, padx=8, pady=8)

        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.pack(pady=(6, 16))
        for text, cmd in (
            ("< PREV", self.prev),
            ("NEXT >", self.next),
            ("OPEN EXTERNALLY", self.open_external),
            ("CLOSE", self.destroy),
        ):
            ctk.CTkButton(
                bar,
                text=text,
                font=FONT_MAIN,
                width=130,
                corner_radius=0,
                fg_color=BG_CARD,
                border_width=1,
                border_color=BORDER_COLOR,
                text_color=TEXT_MAIN,
                hover_color="#141414",
                command=cmd,
            ).pack(side="left", padx=5)
        if on_delete:
            ctk.CTkButton(
                bar,
                text="DELETE",
                font=FONT_MAIN,
                width=100,
                corner_radius=0,
                fg_color="transparent",
                border_width=1,
                border_color=COLOR_DANGER,
                text_color=COLOR_DANGER,
                hover_color="#2a0a0a",
                command=self.delete_current,
            ).pack(side="left", padx=5)
            self.bind("<Delete>", lambda e: self.delete_current())

        self.bind("<Left>", lambda e: self.prev())
        self.bind("<Right>", lambda e: self.next())
        self.bind("<Escape>", lambda e: self.destroy())
        self._show()
        self.after(50, self.focus_force)

    def prev(self):
        if not self.paths:
            return
        self.index = (self.index - 1) % len(self.paths)
        self._show()

    def next(self):
        if not self.paths:
            return
        self.index = (self.index + 1) % len(self.paths)
        self._show()

    def open_external(self):
        if self.paths:
            open_system_file(self.paths[self.index])

    def delete_current(self):
        if not self.on_delete or not self.paths:
            return
        if self.on_delete([self.paths[self.index]]):
            del self.paths[self.index]
            if not self.paths:
                self.destroy()
                return
            self.index = min(self.index, len(self.paths) - 1)
            self._show()

    def _show(self):
        if not self.paths:
            return
        path = self.paths[self.index]
        self.title(f"Evidence Viewer  ({self.index + 1} / {len(self.paths)})")
        self.lbl_name.configure(text=os.path.basename(path))
        self.lbl_meta.configure(text=self.describe(path))
        try:
            with Image.open(path) as img:
                img = img.convert("RGB")
            img.thumbnail((920, 540))
            self._img = ctk.CTkImage(light_image=img, dark_image=img, size=img.size)
            self.lbl_img.configure(image=self._img, text="")
        except Exception as e:
            self.lbl_img.configure(image=self._blank, text=f"Cannot load image\n{e}")


class VaultMixin:
    def _build_evidence_vault(self):
        self.vault_frame = ctk.CTkFrame(self.main_container, fg_color="transparent")
        self.vault_frame.grid_columnconfigure(0, weight=1)
        self.vault_frame.grid_rowconfigure(3, weight=1)

        vault_header = ctk.CTkFrame(self.vault_frame, fg_color="transparent")
        vault_header.grid(row=0, column=0, sticky="w", padx=25, pady=(18, 8))
        ctk.CTkLabel(
            vault_header, text="EVIDENCE VAULT", font=FONT_HEADER, text_color=TEXT_MAIN
        ).pack(side="left")
        ctk.CTkLabel(
            vault_header,
            text="// CAMERA BURST CAPTURES",
            font=FONT_HINT,
            text_color=TEXT_MUTED,
        ).pack(side="left", padx=(10, 0), pady=(3, 0))

        info_row = ctk.CTkFrame(self.vault_frame, fg_color="transparent")
        info_row.grid(row=1, column=0, sticky="ew", padx=25, pady=(0, 8))
        self.lbl_vault_info = ctk.CTkLabel(
            info_row, text="", font=FONT_HINT, text_color=TEXT_MUTED
        )
        self.lbl_vault_info.pack(side="left")
        range_wrap = ctk.CTkFrame(
            info_row,
            fg_color=BG_CARD,
            corner_radius=0,
            border_width=1,
            border_color=BORDER_COLOR,
        )
        range_wrap.pack(side="right")
        self.opt_range = ctk.CTkOptionMenu(
            range_wrap,
            values=list(VAULT_RANGES),
            width=136,
            height=26,
            corner_radius=0,
            font=FONT_HINT,
            dropdown_font=FONT_HINT,
            fg_color=BG_CARD,
            button_color=BG_CARD,
            button_hover_color="#141414",
            text_color=COLOR_SAFE,
            dropdown_fg_color=BG_CARD,
            dropdown_text_color=TEXT_MAIN,
            dropdown_hover_color=BG_RAISED,
            command=self._on_vault_range,
        )
        self.opt_range.set(self._vault_range)
        self.opt_range.pack(padx=1, pady=1)

        bar = ctk.CTkFrame(self.vault_frame, fg_color="transparent")
        bar.grid(row=2, column=0, sticky="ew", padx=25, pady=(0, 12))

        def tool(text, cmd, color=TEXT_MAIN, border=BORDER_COLOR):
            b = ctk.CTkButton(
                bar,
                text=text,
                font=FONT_HINT,
                width=102,
                height=30,
                corner_radius=0,
                fg_color="transparent",
                border_width=1,
                border_color=border,
                text_color=color,
                hover_color="#141414",
                command=cmd,
            )
            b.pack(side="left", padx=(0, 8))
            return b

        tool("REFRESH", self._refresh_evidence)
        tool(
            "OPEN FOLDER",
            lambda: (
                os.makedirs(get_evidence_dir(), exist_ok=True),
                open_system_file(os.path.abspath(get_evidence_dir())),
            ),
        )
        self.btn_select_all = tool("SELECT ALL", self._toggle_select_all)
        self.btn_delete = tool(
            "DELETE (0)", self._delete_selected, COLOR_DANGER, COLOR_DANGER
        )

        self.gallery = ctk.CTkScrollableFrame(
            self.vault_frame,
            fg_color=BG_APP,
            corner_radius=0,
            border_width=1,
            border_color=BORDER_COLOR,
            scrollbar_fg_color=BG_APP,
            scrollbar_button_color=SCROLLBAR_THUMB,
            scrollbar_button_hover_color=SCROLLBAR_HOVER,
        )
        self.gallery.grid(row=3, column=0, sticky="nsew", padx=25, pady=(0, 22))
        self.gallery.grid_columnconfigure(0, weight=1)

    def _trigger_for(self, dt):
        for adt, pr, text in reversed(self.alarm_events):
            if abs((dt - adt).total_seconds()) <= 30:
                return f"{pr} · {text}"
        return ""

    def _describe_evidence(self, path):
        dt = parse_evidence_time(path)
        try:
            size = fmt_size(os.path.getsize(path))
        except OSError:
            size = "?"
        trigger = self._trigger_for(dt) or "no linked alarm"
        return f"{dt:%a %b %d %Y  %H:%M:%S}   ·   {trigger}   ·   {size}"

    def _get_thumb(self, path):
        try:
            mtime = os.path.getmtime(path)
        except OSError:
            mtime = 0.0
        cache_key = (path, mtime)
        if cache_key in self._thumbs:
            self._thumbs.move_to_end(cache_key)
            return self._thumbs[cache_key]
        try:
            with Image.open(path) as img:
                img.draft("RGB", (THUMB_W * 2, THUMB_H * 2))
                img = img.convert("RGB")
            img.thumbnail((THUMB_W, THUMB_H))
            thumb = ctk.CTkImage(light_image=img, dark_image=img, size=img.size)
        except Exception:
            thumb = None
        self._thumbs[cache_key] = thumb
        while len(self._thumbs) > THUMB_CACHE_MAX:
            self._thumbs.popitem(last=False)
        return thumb

    def _refresh_evidence(self):
        self._vault_gen += 1
        gen = self._vault_gen
        for widget in self.gallery.winfo_children():
            widget.destroy()
        self._select_vars = {}
        evidence_dir = get_evidence_dir()
        os.makedirs(evidence_dir, exist_ok=True)

        # Strictly list only evidence_*.jpg files so personal photos in the folder are never touched.
        all_files = sorted(
            list_evidence_files(evidence_dir),
            key=parse_evidence_time,
            reverse=True,
        )
        files = self._apply_vault_range(all_files)
        self._vault_files = files

        total = 0
        for f in files:
            try:
                total += os.path.getsize(f)
            except OSError:
                pass
        of_all = f" OF {len(all_files)}" if len(files) != len(all_files) else ""
        active_path = os.path.abspath(evidence_dir)
        max_files = getattr(config, "MAX_EVIDENCE_FILES", 50)
        cap_word = "CAPTURE" if len(files) == 1 else "CAPTURES"
        self.lbl_vault_info.configure(
            text=(
                f"{len(files)}{of_all} {cap_word} · {fmt_size(total).upper()}"
                f" · RETAIN {max_files} · {active_path}"
            )
        )
        self._update_selection_label()
        self._refresh_stats(force=True)

        if not files:
            empty = ctk.CTkFrame(self.gallery, fg_color="transparent")
            empty.grid(row=0, column=0, pady=(130, 40))
            ctk.CTkLabel(
                empty,
                text="> NO EVIDENCE CAPTURED YET"
                if not all_files
                else "> NOTHING IN THIS DATE RANGE",
                font=FONT_MAIN_B,
                text_color=TEXT_MAIN,
                anchor="w",
            ).pack(anchor="w")
            ctk.CTkLabel(
                empty,
                text="Photos from the camera burst appear here after an alarm."
                if not all_files
                else "Pick a wider range above.",
                font=FONT_HINT,
                text_color=TEXT_MUTED,
                anchor="w",
            ).pack(anchor="w", pady=(6, 8))
            ctk.CTkLabel(
                empty,
                text="> AWAITING CAPTURE",
                font=FONT_HINT,
                text_color=COLOR_SAFE,
                anchor="w",
            ).pack(anchor="w")
            return

        incidents = OrderedDict()
        for path in files:
            dt = parse_evidence_time(path)
            match = None
            for alarm_dt, priority, text in reversed(self.alarm_events):
                if abs((dt - alarm_dt).total_seconds()) <= 120:
                    match = (alarm_dt, priority, text)
                    break
            if match:
                alarm_dt, priority, text = match
                key = (alarm_dt, priority, text)
            else:
                key = (dt, "NORMAL", "Evidence capture")
            incidents.setdefault(key, []).append(path)

        ordered = sorted(
            ((dt, pr, text, paths) for (dt, pr, text), paths in incidents.items()),
            key=lambda item: item[0],
            reverse=True,
        )
        inc_word = "INCIDENT" if len(ordered) == 1 else "INCIDENTS"
        cap_word = "CAPTURE" if len(files) == 1 else "CAPTURES"
        self.lbl_vault_info.configure(
            text=(
                f"{len(ordered)} {inc_word} · {len(files)} {cap_word} · "
                f"{fmt_size(total).upper()} · RETAIN {max_files}"
            )
        )
        self._render_incidents(gen, ordered, 0)

    def _render_incidents(self, gen, incidents, row):
        if gen != self._vault_gen or row >= len(incidents) or not self.winfo_exists():
            return
        dt, _priority, text, paths = incidents[row]
        card = ctk.CTkFrame(
            self.gallery,
            fg_color=BG_CARD,
            corner_radius=0,
            border_width=1,
            border_color=BORDER_COLOR,
        )
        card.grid(
            row=row,
            column=0,
            sticky="ew",
            padx=12,
            pady=(12, 4),
        )
        card.grid_columnconfigure(0, weight=1)

        header = ctk.CTkFrame(card, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", padx=14, pady=(12, 8))
        var = ctk.BooleanVar(value=False)
        for path in paths:
            self._select_vars[path] = var
        ctk.CTkCheckBox(
            header,
            text=f"> {dt:%m/%d %H:%M:%S} · {text.upper()}",
            variable=var,
            font=FONT_MAIN_B,
            text_color=COLOR_DANGER,
            checkbox_width=14,
            checkbox_height=14,
            corner_radius=0,
            fg_color=COLOR_DANGER,
            border_color=TEXT_DIM,
            command=self._update_selection_label,
        ).pack(side="left")

        ctk.CTkButton(
            header,
            text="DELETE",
            width=80,
            height=26,
            corner_radius=0,
            font=FONT_HINT,
            fg_color="transparent",
            border_width=1,
            border_color=COLOR_DANGER,
            text_color=COLOR_DANGER,
            hover_color="#2a0a0a",
            command=lambda ps=paths: self._delete_paths(ps),
        ).pack(side="right")
        ctk.CTkButton(
            header,
            text="OPEN",
            width=74,
            height=26,
            corner_radius=0,
            font=FONT_HINT,
            fg_color="transparent",
            border_width=1,
            border_color=BORDER_COLOR,
            text_color=TEXT_MAIN,
            hover_color="#141414",
            command=lambda ps=paths: EvidenceViewer(
                self, ps, 0, self._describe_evidence, on_delete=self._delete_paths
            ),
        ).pack(side="right", padx=(0, 8))

        ctk.CTkFrame(card, height=1, fg_color=DIVIDER_COLOR, corner_radius=0).grid(
            row=1, column=0, sticky="ew", padx=14, pady=(0, 8)
        )

        strip = ctk.CTkFrame(card, fg_color="transparent")
        strip.grid(row=2, column=0, sticky="w", padx=14, pady=(2, 8))

        slot_paths = paths[:VAULT_COLS]
        for col, path in enumerate(slot_paths):
            frame = ctk.CTkFrame(
                strip,
                fg_color=BG_APP,
                corner_radius=0,
                border_width=1,
                border_color=BORDER_COLOR,
            )
            frame.pack(side="left", padx=(0, 12), pady=2)
            thumb = self._get_thumb(path)
            is_screen = "_screen" in os.path.basename(path)
            label = ctk.CTkLabel(
                frame,
                text=""
                if thumb
                else ("UNREADABLE" if not os.path.exists(path) else "SCREENSHOT"),
                image=thumb,
                font=FONT_HINT,
                text_color=TEXT_MUTED,
                width=THUMB_W,
                height=THUMB_H,
                cursor="hand2",
            )
            label.pack(padx=6, pady=(6, 4))
            label.bind("<Button-1>", lambda e, p=path: self._open_viewer(p))
            label.bind(
                "<Enter>",
                lambda _e, f=frame: f.configure(border_color=BORDER_HOVER),
                add="+",
            )
            label.bind(
                "<Leave>",
                lambda _e, f=frame: f.configure(border_color=BORDER_COLOR),
                add="+",
            )
            kind = "SCREENSHOT" if is_screen else f"FRAME {col + 1}"
            ctk.CTkLabel(
                frame, text=kind, font=("Consolas", 10), text_color=TEXT_MUTED
            ).pack(pady=(0, 6))

        footer = ctk.CTkFrame(card, fg_color="transparent")
        footer.grid(row=3, column=0, sticky="w", padx=14, pady=(2, 12))
        extra = f" (+{len(paths) - VAULT_COLS} MORE)" if len(paths) > VAULT_COLS else ""
        ctk.CTkLabel(
            footer,
            text=f"{len(paths)} FILE{'S' if len(paths) != 1 else ''}{extra} · CAPTURE PRESERVED · ",
            font=("Consolas", 10),
            text_color=TEXT_MUTED,
        ).pack(side="left")
        ctk.CTkLabel(
            footer, text="OK", font=("Consolas", 10, "bold"), text_color=COLOR_SAFE
        ).pack(side="left")

        self.after(1, lambda: self._render_incidents(gen, incidents, row + 1))

    def _apply_vault_range(self, files):
        if self._vault_range == "TODAY":
            cutoff = datetime.combine(datetime.now().date(), datetime.min.time())
        elif self._vault_range == "LAST 7 DAYS":
            cutoff = datetime.now() - timedelta(days=7)
        else:
            return files
        return [p for p in files if parse_evidence_time(p) >= cutoff]

    def _on_vault_range(self, value):
        self._vault_range = value
        self._save_ui_state()
        self._refresh_evidence()

    def _open_viewer(self, path):
        if path not in self._vault_files:
            return
        EvidenceViewer(
            self,
            self._vault_files,
            self._vault_files.index(path),
            self._describe_evidence,
            on_delete=self._delete_paths,
        )

    def _selected_paths(self):
        return [p for p, v in self._select_vars.items() if v.get() and is_evidence_file(p)]

    def _update_selection_label(self):
        n = len(self._selected_paths())
        self.btn_delete.configure(text=f"DELETE ({n})", state="normal" if n else "disabled")
        all_sel = bool(self._select_vars) and n == len(self._select_vars)
        self.btn_select_all.configure(text="SELECT NONE" if all_sel else "SELECT ALL")

    def _toggle_select_all(self):
        target = len(self._selected_paths()) != len(self._select_vars)
        for v in self._select_vars.values():
            v.set(target)
        self._update_selection_label()

    def _delete_selected(self):
        self._delete_paths(self._selected_paths())

    def _delete_paths(self, paths):
        if not paths:
            return False
        safe_paths = []
        for p in dict.fromkeys(paths):
            if is_evidence_file(p):
                safe_paths.append(p)
            else:
                logging.warning("Refusing to delete non-evidence file: %s", os.path.basename(p))
        if not safe_paths or not self._authorize(f"DELETE {len(safe_paths)} FILE(S)"):
            return False

        removed = 0
        for p in safe_paths:
            try:
                os.remove(p)
                for key in [k for k in self._thumbs if k[0] == p]:
                    self._thumbs.pop(key, None)
                removed += 1
            except OSError as e:
                logging.error("Could not delete %s: %s", os.path.basename(p), e)
        logging.info("Evidence vault: %d file(s) deleted.", removed)
        self._refresh_evidence()
        return removed > 0
