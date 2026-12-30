import hashlib
import logging
import secrets
import time

import customtkinter as ctk

import config
from gui.common import (
    BG_APP,
    BG_CARD,
    BG_RAISED,
    BORDER_COLOR,
    COLOR_DANGER,
    COLOR_SAFE,
    FONT_HEADER,
    FONT_HINT,
    FONT_MAIN_B,
    TEXT_DIM,
    TEXT_MAIN,
    TEXT_MUTED,
)

PIN_LOCKOUT_SECONDS = 30


def hash_pin(pin: str, salt: str | None = None) -> str:
    if not salt:
        salt = secrets.token_hex(16)
    hashed = hashlib.pbkdf2_hmac(
        "sha256",
        pin.encode("utf-8"),
        salt.encode("utf-8"),
        100000,
    ).hex()
    return f"{salt}:{hashed}"


def verify_pin(input_pin: str) -> bool:
    input_str = str(input_pin).strip()
    target = str(getattr(config, "DISARM_PIN", "1234")).strip()
    if not target:
        return False

    if ":" not in target:
        sha_hex = hashlib.sha256(input_str.encode("utf-8")).hexdigest()
        return secrets.compare_digest(sha_hex, target) or secrets.compare_digest(
            input_str, target
        )

    parts = target.split(":", 1)
    if len(parts) != 2 or not parts[0] or not parts[1]:
        return False
    salt, original_hash = parts
    try:
        new_hash = hashlib.pbkdf2_hmac(
            "sha256",
            input_str.encode("utf-8"),
            salt.encode("utf-8"),
            100000,
        ).hex()
        return secrets.compare_digest(original_hash, new_hash)
    except Exception:
        return False


class TacticalPINPad(ctk.CTkToplevel):
    MAX_ATTEMPTS = 5
    _lockout_until = 0.0

    def __init__(self, master, title="AUTHORIZATION REQUIRED", verifier=None):
        super().__init__(master)
        self.title(title)
        self.geometry("300x480")
        self.configure(fg_color=BG_APP)
        self.resizable(False, False)
        self.attributes("-topmost", True)
        self.grab_set()

        self.verifier = verifier
        self.authorized = False
        self.pin_result = None
        self.current_input = ""
        self._error = ""
        self._attempts = 0
        self._lockout_job = None

        ctk.CTkFrame(self, fg_color=COLOR_SAFE, corner_radius=0, height=3).pack(fill="x")
        ctk.CTkLabel(
            self,
            text=f"> {title}",
            font=FONT_MAIN_B,
            text_color=COLOR_SAFE,
        ).pack(pady=(18, 0))

        display_box = ctk.CTkFrame(
            self,
            fg_color=BG_CARD,
            corner_radius=0,
            border_width=1,
            border_color=BORDER_COLOR,
            width=222,
            height=46,
        )
        display_box.pack(pady=(12, 16))
        display_box.pack_propagate(False)
        self.lbl_display = ctk.CTkLabel(
            display_box,
            text="",
            font=FONT_HEADER,
            text_color=TEXT_MUTED,
        )
        self.lbl_display.pack(expand=True, fill="both", padx=2, pady=2)

        grid_frame = ctk.CTkFrame(self, fg_color="transparent")
        grid_frame.pack()

        buttons = ["1", "2", "3", "4", "5", "6", "7", "8", "9", "CLR", "0", "ENT"]
        row = col = 0
        for btn in buttons:
            def action(x=btn):
                self._btn_click(x)

            is_ent = btn == "ENT"
            is_clr = btn == "CLR"
            ctk.CTkButton(
                grid_frame,
                text=btn,
                font=FONT_HEADER,
                width=66,
                height=62,
                corner_radius=0,
                fg_color=COLOR_SAFE if is_ent else BG_CARD,
                border_color=COLOR_SAFE if is_ent else BORDER_COLOR,
                border_width=1,
                hover_color="#00cc00" if is_ent else ("#2a0a0a" if is_clr else BG_RAISED),
                text_color="#000000" if is_ent else (COLOR_DANGER if is_clr else TEXT_MAIN),
                command=action,
            ).grid(row=row, column=col, padx=5, pady=5)
            col += 1
            if col > 2:
                col = 0
                row += 1

        ctk.CTkLabel(
            self,
            text="Keyboard works too · Esc clears",
            font=FONT_HINT,
            text_color=TEXT_DIM,
        ).pack(pady=(12, 0))

        self.bind("<Key>", self._handle_keypress)
        self.bind("<Return>", lambda e: self._btn_click("ENT"))
        self.bind("<KP_Enter>", lambda e: self._btn_click("ENT"))
        self.bind("<BackSpace>", lambda e: self._btn_click("BACK"))
        self.bind("<Escape>", lambda e: self._btn_click("CLR"))
        self.focus_force()
        self._check_lockout_tick()
        self.after(10, self._center_window)

    def _is_locked_out(self) -> int:
        return max(0, int(TacticalPINPad._lockout_until - time.monotonic()))

    def _check_lockout_tick(self):
        rem = self._is_locked_out()
        if rem > 0:
            self._error = f"[ LOCKED · WAIT {rem}s ]"
            self._render()
            self._lockout_job = self.after(500, self._check_lockout_tick)
        else:
            if self._error.startswith("[ LOCKED"):
                self._error = ""
            self._render()

    def _center_window(self):
        self.update_idletasks()
        try:
            x = (
                self.master.winfo_x()
                + (self.master.winfo_width() // 2)
                - (self.winfo_width() // 2)
            )
            y = (
                self.master.winfo_y()
                + (self.master.winfo_height() // 2)
                - (self.winfo_height() // 2)
            )
            self.geometry(f"+{max(0, x)}+{max(0, y)}")
        except Exception:
            pass

    def _handle_keypress(self, event):
        if event.char and event.char.isdigit():
            self._btn_click(event.char)

    def _render(self):
        if self._error:
            self.lbl_display.configure(text=self._error, text_color=COLOR_DANGER)
        elif self.current_input:
            self.lbl_display.configure(
                text="•" * len(self.current_input),
                text_color=COLOR_SAFE,
            )
        else:
            self.lbl_display.configure(text="[ ENTER PIN ]", text_color=TEXT_MUTED)

    def _submit(self):
        if self._is_locked_out() > 0 or not self.current_input:
            return
        if self.verifier is None:
            self.pin_result = self.current_input
            self.authorized = True
            self.destroy()
            return
        if self.verifier(self.current_input):
            TacticalPINPad._lockout_until = 0.0
            self.authorized = True
            self.destroy()
            return
        self._attempts += 1
        left = self.MAX_ATTEMPTS - self._attempts
        logging.warning(
            "INCORRECT PIN SUBMITTED (attempt %d/%d).",
            self._attempts,
            self.MAX_ATTEMPTS,
        )
        self.current_input = ""
        if left <= 0:
            TacticalPINPad._lockout_until = time.monotonic() + PIN_LOCKOUT_SECONDS
            logging.warning(
                "PIN ENTRY LOCKED FOR %ds: TOO MANY FAILED ATTEMPTS.",
                PIN_LOCKOUT_SECONDS,
            )
            self._attempts = 0
            self._check_lockout_tick()
            return
        self._error = f"[ INCORRECT · {left} LEFT ]"
        self._render()

    def _btn_click(self, char):
        if self._is_locked_out() > 0:
            return
        self._error = ""
        if char == "CLR":
            self.current_input = ""
        elif char == "BACK":
            self.current_input = self.current_input[:-1]
        elif char == "ENT":
            self._submit()
            return
        elif len(self.current_input) < 8:
            self.current_input += char
        self._render()

    def destroy(self):
        if self._lockout_job is not None:
            try:
                self.after_cancel(self._lockout_job)
            except Exception:
                pass
        super().destroy()


class PinAuthMixin:
    def _authorize(self, title: str) -> bool:
        self.deiconify()
        if self._active_pin_pad is not None and self._active_pin_pad.winfo_exists():
            self._active_pin_pad.focus_force()
            return False
        pad = TacticalPINPad(self, title=title, verifier=verify_pin)
        self._active_pin_pad = pad
        try:
            self.wait_window(pad)
            return pad.authorized
        finally:
            self._active_pin_pad = None
