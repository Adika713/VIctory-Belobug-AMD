"""Local control profiles for the native GameInput source."""
from __future__ import annotations

import json
import contexts
import math
import os
import tempfile
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

LABELS = (
    "Menü", "Nézet", "A", "B", "X", "Y", "D-pad fel", "D-pad le", "D-pad balra",
    "D-pad jobbra", "LB", "RB", "Bal kar lenyomása", "Jobb kar lenyomása",
    "LT", "RT", "Mozgás balra", "Mozgás jobbra", "Mozgás hátra", "Mozgás előre",
    "Kamera balra", "Kamera jobbra", "Kamera le", "Kamera fel",
)
DEFAULT_KEYS = (27, 9, 13, 8, 88, 89, 38, 40, 37, 39, 81, 69, 70, 72, 90, 67,
                65, 68, 83, 87, 74, 76, 75, 73)
MOUSE_SETTINGS = {
    "sensitivity": ("Érzékenység", 1.0, 0.05, 10.0, 0.05),
    "smoothing": ("Simítás (ms)", 24.0, 0.0, 120.0, 1.0),
    "deadzone": ("Holt zóna (0–0,5)", 0.025, 0.0, 0.5, 0.005),
    "curve": ("Válaszgörbe", 1.0, 0.25, 3.0, 0.05),
}
DEFAULT = {
    "keys": DEFAULT_KEYS, "capture": 119, "mouse_triggers": True, "invert_y": False,
    **{key: spec[1] for key, spec in MOUSE_SETTINGS.items()},
}
FILE = "input-profiles.json"
SPECIAL = {
    0: "Nincs", 8: "Backspace", 9: "Tab", 13: "Enter", 19: "Pause", 20: "Caps Lock",
    27: "Esc", 32: "Space", 33: "Page Up", 34: "Page Down", 35: "End", 36: "Home",
    37: "←", 38: "↑", 39: "→", 40: "↓", 45: "Insert", 46: "Delete",
    160: "Bal Shift", 161: "Jobb Shift", 162: "Bal Ctrl", 163: "Jobb Ctrl",
    164: "Bal Alt", 165: "Jobb Alt",
}
MODIFIERS = {"Shift_L": 160, "Shift_R": 161, "Control_L": 162, "Control_R": 163,
             "Alt_L": 164, "Alt_R": 165}


def key_label(key: int) -> str:
    if 112 <= key <= 135:
        return f"F{key - 111}"
    if 48 <= key <= 57 or 65 <= key <= 90:
        return chr(key)
    return SPECIAL.get(key, f"VK {key}")


def clean(profile: dict) -> dict:
    result = dict(DEFAULT)
    keys = profile.get("keys")
    if isinstance(keys, (tuple, list)) and len(keys) == len(DEFAULT_KEYS) and all(
        type(key) is int and (key == 0 or 8 <= key < 255) for key in keys
    ):
        result["keys"] = tuple(keys)
    capture = profile.get("capture")
    if type(capture) is int and 8 <= capture < 255:
        result["capture"] = capture
    for key in ("mouse_triggers", "invert_y"):
        if type(profile.get(key)) is bool:
            result[key] = profile[key]
    for key, (_, _, low, high, _) in MOUSE_SETTINGS.items():
        value = profile.get(key)
        if type(value) in (int, float) and math.isfinite(value):
            result[key] = min(high, max(low, value))
    return result


def load(local: Path) -> tuple[str, dict[str, dict]]:
    try:
        document = json.loads((local / FILE).read_text(encoding="utf-8"))
        profiles = {name: clean(profile) for name, profile in document["profiles"].items()
                    if name.strip() and isinstance(profile, dict)}
        active = document["active"]
        if active in profiles:
            return active, profiles
    except (AttributeError, KeyError, OSError, TypeError, ValueError, OverflowError):
        pass
    return "Alap", {"Alap": dict(DEFAULT)}


def save(local: Path, active: str, profiles: dict[str, dict]) -> None:
    local.mkdir(parents=True, exist_ok=True)
    pending = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n",
                                         dir=local, delete=False) as output:
            pending = Path(output.name)
            json.dump({"active": active, "profiles": profiles}, output, ensure_ascii=False, indent=2)
        os.replace(pending, local / FILE)
    finally:
        if pending is not None:
            pending.unlink(missing_ok=True)


def environment(local: Path) -> dict[str, str]:
    active, profiles = load(local)
    profile = profiles[active]
    return {
        **contexts.environment(local, active, profile),
        "UMBRA_INPUT_KEYS": ",".join(map(str, profile["keys"])),
        "UMBRA_INPUT_CAPTURE": str(profile["capture"]),
        "UMBRA_INPUT_MOUSE_TRIGGERS": str(int(profile["mouse_triggers"])),
        "UMBRA_INPUT_INVERT_Y": str(int(profile["invert_y"])),
        **{f"UMBRA_INPUT_{key.upper()}": str(profile[key]) for key in MOUSE_SETTINGS},
    }


class Controls:
    def __init__(self, parent, local, background):
        self.local = local
        self.dialog = tk.Toplevel(parent)
        self.dialog.title("UMBRA / Vezérlés")
        self.dialog.configure(bg=background)
        self.dialog.transient(parent)
        self.dialog.resizable(False, False)
        self.dialog.grab_set()
        active, self.profiles = load(local)

        body = ttk.Frame(self.dialog, padding=(22, 18))
        body.grid()
        ttk.Label(body, text="Vezérlés", font=("Segoe UI", 20, "bold")).grid(row=0, columnspan=4, sticky="w")
        ttk.Label(body, text="Profil").grid(row=1, column=0, sticky="w", pady=(8, 4))
        self.profile = ttk.Combobox(body, values=tuple(self.profiles), width=24)
        self.profile.set(active)
        self.profile.grid(row=1, column=1, columnspan=2, sticky="ew", padx=7)
        self.profile.bind("<<ComboboxSelected>>", lambda _: self.show(self.profiles[self.profile.get()]))
        ttk.Button(body, text="Alapértékek", command=lambda: self.show(DEFAULT)).grid(row=1, column=3, sticky="ew")

        self.bindings = [tk.IntVar(self.dialog) for _ in range(len(LABELS) + 1)]
        self.key_buttons = []
        for index, label in enumerate(LABELS):
            row, column = 2 + index % 12, (index // 12) * 2
            ttk.Label(body, text=label, width=20).grid(row=row, column=column, sticky="w", pady=2)
            self.binding(body, index, row, column + 1)
        ttk.Separator(body).grid(row=14, columnspan=4, sticky="ew", pady=8)
        ttk.Label(body, text="Egér befogása / feloldása").grid(row=15, column=0, sticky="w")
        self.binding(body, len(LABELS), 15, 1)
        self.numbers = {}
        for i, (key, (label, _, low, high, step)) in enumerate(MOUSE_SETTINGS.items()):
            row, column = 16 + i % 2, (i // 2) * 2
            self.numbers[key] = tk.StringVar(self.dialog)
            ttk.Label(body, text=label).grid(row=row, column=column, sticky="w")
            ttk.Spinbox(body, from_=low, to=high, increment=step, width=9,
                        textvariable=self.numbers[key]).grid(row=row, column=column + 1, sticky="ew", padx=(5, 9))
        self.invert = tk.BooleanVar(self.dialog)
        self.triggers = tk.BooleanVar(self.dialog)
        ttk.Checkbutton(body, text="Függőleges irány megfordítása", variable=self.invert).grid(row=18, columnspan=2, sticky="w", pady=4)
        ttk.Checkbutton(body, text="Jobb egérgomb LT, bal RT", variable=self.triggers).grid(row=18, column=2, columnspan=2, sticky="w")
        ttk.Label(body, text="Új profilhoz írj be új nevet, majd mentsd el.").grid(row=19, columnspan=4, sticky="w", pady=(4, 10))
        ttk.Button(body, text="Mentés", command=self.commit).grid(row=20, column=3, sticky="ew")
        ttk.Button(body, text="Mégse", command=self.dialog.destroy).grid(row=20, column=2, sticky="ew", padx=5)
        ttk.Button(body, text="Kontextusok és egérgombok", command=self.contexts).grid(row=20, column=0, columnspan=2)
        self.show(self.profiles[active])

    def contexts(self):
        name = self.profile.get().strip()
        if name not in self.profiles:
            messagebox.showinfo("UMBRA", "Először mentsd el az új alap profilt.", parent=self.dialog)
            return
        contexts.editor(self.dialog, self.local, name, self.profiles[name], LABELS, key_label, MODIFIERS)

    def binding(self, body, index, row, column):
        button = ttk.Button(body, width=14, command=lambda: self.rebind(index))
        button.grid(row=row, column=column, sticky="ew", padx=(5, 9))
        self.key_buttons.append(button)

    def show(self, profile):
        for index, key in enumerate((*profile["keys"], profile["capture"])):
            self.bindings[index].set(key)
            self.key_buttons[index].configure(text=key_label(key))
        self.invert.set(profile["invert_y"])
        self.triggers.set(profile["mouse_triggers"])
        for key, variable in self.numbers.items():
            variable.set(str(profile[key]))

    def rebind(self, index):
        modal = tk.Toplevel(self.dialog)
        modal.title("Billentyű hozzárendelése")
        modal.transient(self.dialog)
        modal.resizable(False, False)

        def close():
            modal.destroy()
            self.dialog.grab_set()

        def choose(key):
            self.bindings[index].set(key)
            self.key_buttons[index].configure(text=key_label(key))
            close()

        def pressed(event):
            key = MODIFIERS.get(event.keysym, event.keycode)
            if 8 <= key < 255 and key not in (91, 92):
                choose(key)
            return "break"

        ttk.Label(modal, text="Nyomd meg a hozzárendelendő billentyűt.", padding=16).pack()
        if index < len(LABELS):
            ttk.Button(modal, text="Hozzárendelés törlése", command=lambda: choose(0)).pack(pady=4)
        ttk.Button(modal, text="Mégse", command=close).pack(pady=(4, 12))
        modal.protocol("WM_DELETE_WINDOW", close)
        modal.bind("<KeyPress>", pressed)
        modal.grab_set()
        modal.focus_force()

    def commit(self):
        name = self.profile.get().strip()
        keys, capture = tuple(value.get() for value in self.bindings[:-1]), self.bindings[-1].get()
        try:
            if not name:
                raise ValueError("Adj nevet a profilnak.")
            if capture in keys:
                raise ValueError("Az egérbefogás billentyűjét különítsd el a játék műveleteitől.")
            values = {key: float(variable.get().replace(",", ".")) for key, variable in self.numbers.items()}
            if any(not MOUSE_SETTINGS[key][2] <= value <= MOUSE_SETTINGS[key][3] for key, value in values.items()):
                raise ValueError("Az egérbeállítások egyik értéke kívül esik a megadott tartományon.")
            profile = {**values, "keys": keys, "capture": capture, "mouse_triggers": self.triggers.get(),
                       "invert_y": self.invert.get()}
            save(self.local, name, {**self.profiles, name: profile})
        except (OSError, ValueError) as error:
            messagebox.showerror("UMBRA / Vezérlés", str(error), parent=self.dialog)
            return
        self.dialog.destroy()
