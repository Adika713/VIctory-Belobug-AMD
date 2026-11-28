"""Controller-facing context layouts shared by the launcher and external HUD."""
import json
import os
import tempfile
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

NAMES = ("Gyalog", "Vezetés", "Harc", "Repülés", "Interakció", "Menü")
MOUSE = {1: "Mouse 1", 2: "Mouse 2", 4: "Mouse 3", 5: "Mouse 4", 6: "Mouse 5",
         7: "Wheel ↑", 10: "Wheel ↓", 11: "Wheel →", 14: "Wheel ←"}
AXES = ("Kikapcsolva", "Jobb kar", "Bal kar")
FILE = "context-bindings-v1.json"


def read(local):
    try:
        value = json.loads((local / FILE).read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def valid(key):
    return type(key) is int and (key in (0, *MOUSE) or 8 <= key <= 254)


def layout(local, name, base):
    default = list(base["keys"]) + [0] * 24
    if base["mouse_triggers"]:
        default[38:40] = [2, 1]
    data = read(local).get(name, {})
    if not isinstance(data, dict):
        data = {}
    rows = data.get("rows")
    rows = rows if isinstance(rows, list) and len(rows) == 6 else [None] * 6
    def row(value):
        if (isinstance(value, list) and len(value) == 49 and value[0] in range(3)
                and all(valid(k) for k in value[1:])):
            return list(value)
        return [1, *default]
    switch = data.get("switch", 120)
    start = data.get("start", 0)
    return dict(rows=[row(v) for v in rows], switch=switch if valid(switch) else 120,
                start=start if type(start) is int and 0 <= start < 6 else 0)


def environment(local, name, base):
    data = layout(local, name, base)
    codes = {base["capture"], *(k for row in data["rows"] for k in row[1:])}
    switch = data["switch"]
    if switch in codes:
        switch = next((k for k in range(120, 136) if k not in codes), 0)
    return {"UMBRA_CONTEXT_START": str(data["start"]), "UMBRA_CONTEXT_SWITCH": str(switch),
            **{f"UMBRA_CONTEXT_{i}": ",".join(map(str, row)) for i, row in enumerate(data["rows"])}}


def save(local, name, data):
    values = read(local)
    values[name] = data
    local.mkdir(parents=True, exist_ok=True)
    tmp = None
    try:
        with tempfile.NamedTemporaryFile("w", dir=local, delete=False, encoding="utf-8") as f:
            tmp = Path(f.name)
            json.dump(values, f, ensure_ascii=False)
        os.replace(tmp, local / FILE)
    finally:
        if tmp:
            tmp.unlink(missing_ok=True)


def editor(parent, local, name, base, labels, key_label, modifiers):
    data = layout(local, name, base)
    window = tk.Toplevel(parent)
    window.title("UMBRA / Kontextusprofilok")
    window.transient(parent)
    window.grab_set()
    box = ttk.Frame(window, padding=12)
    box.pack()
    select = ttk.Combobox(box, values=NAMES, state="readonly")
    select.grid(row=0, column=0, columnspan=2, sticky="ew")
    select.current(data["start"])
    axis = ttk.Combobox(box, values=AXES, state="readonly")
    ttk.Label(box, text="Egérmozgás").grid(row=0, column=2)
    axis.grid(row=0, column=3)
    buttons = []
    def label(k):
        return MOUSE.get(k) or key_label(k)
    def refresh(_=None):
        row = data["rows"][select.current()]
        axis.current(row[0])
        for i, button in enumerate(buttons):
            button.configure(text=label(row[1+i]))
        toggle.configure(text=label(data["switch"]))
    def bind(index):
        dialog = tk.Toplevel(window)
        dialog.transient(window)
        dialog.grab_set()
        ttk.Label(dialog, text="Nyomj billentyűt vagy válassz egérgombot.", padding=12).pack()
        def close():
            dialog.destroy()
            window.grab_set()
        def choose(k):
            if index is None:
                data["switch"] = k
            else:
                data["rows"][select.current()][1+index] = k
            refresh()
            close()
        def press(e):
            k = modifiers.get(e.keysym, e.keycode)
            if valid(k) and k >= 8:
                choose(k)
            return "break"
        if index is not None:
            for k, text in MOUSE.items():
                ttk.Button(dialog, text=text, command=lambda k=k: choose(k)).pack(fill="x")
        ttk.Button(dialog, text="Törlés", command=lambda: choose(0)).pack(fill="x")
        dialog.bind("<KeyPress>", press)
        dialog.protocol("WM_DELETE_WINDOW", close)
        dialog.focus_force()
    for n in range(48):
        a, alt = n % 24, n // 24
        r, c = 2 + a % 12, (a // 12) * 3
        if not alt:
            ttk.Label(box, text=labels[a]).grid(row=r, column=c, sticky="w", padx=4)
        b = ttk.Button(box, width=11, command=lambda n=n: bind(n))
        b.grid(row=r, column=c+1+alt)
        buttons.append(b)
    select.bind("<<ComboboxSelected>>", refresh)
    axis.bind("<<ComboboxSelected>>", lambda e: data["rows"][select.current()].__setitem__(0, axis.current()))
    ttk.Label(box, text="Következő profil").grid(row=14, column=0)
    toggle = ttk.Button(box, command=lambda: bind(None))
    toggle.grid(row=14, column=1)
    def commit():
        switch = data["switch"]
        if any(base["capture"] in row[1:] or (switch and switch in row[1:]) for row in data["rows"]) or switch == base["capture"]:
            messagebox.showerror("UMBRA", "A befogás és a profilváltás külön billentyűt igényel.", parent=window)
            return
        data["start"] = select.current()
        try:
            save(local, name, data)
        except OSError as error:
            messagebox.showerror("UMBRA", str(error), parent=window)
            return
        window.destroy()
        parent.grab_set()
    ttk.Button(box, text="Mentés és kezdőprofil kijelölése", command=commit).grid(row=14, column=3, columnspan=3)
    refresh()
