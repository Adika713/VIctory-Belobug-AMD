"""UMBRA Foxhound launcher."""
from __future__ import annotations

import json
import os
import queue
import re
import subprocess
import sys
import threading
import tempfile
import urllib.request
import zipfile
import shutil
import tkinter as tk
import tomllib
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, ttk, font as tkfont

import controls
import shader_cache


ROOT = Path(__file__).resolve().parent.parent
LOCAL = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Umbra" / "7900XTX"
RUNTIME = ROOT / "target" / "diag" / "victory.exe"
PLAY_SCRIPT = ROOT / "scripts" / "play.ps1"
TITLE_EXE = "game_scarlett_master.exe"
POWER_SHELL = "powershell.exe"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
KEEP_SETTINGS = {
    "VICTORY_CONFIG", "VICTORY_GAME_DIR", "VICTORY_CACHE_DIR", "VICTORY_DATA_DIR",
    "VICTORY_CARD_STEP_BATCH", "VICTORY_CARD_BUFFERS_MIN_MB", "VICTORY_CARD_BUFFERS_MIN_KB",
    "VICTORY_PORT_GUARD_PLAN", "VICTORY_DYNAMIC_TEXTURE_UPLOADS", "VICTORY_IDLE_UPLOAD_TRIM",
    "VICTORY_FIDELITYFX_DIR", "VICTORY_STREAMLINE_DIR",
}
SHADERS = re.compile(r"^\s*(\d+) shaders in the cache(?:, (\d+) do not translate)?")
PIPELINES = re.compile(r"(\d+) to make")
ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")

BG = "#101113"
PANEL = "#1b1c1e"
BORDER = "#454546"
FG = "#edf1f6"
MUTED = "#aaa8a5"
ACCENT = "#e4c39a"
ACCENT_INK = "#1a1510"
ACCENT_HOVER = "#f6d8b4"
FIELD = "#242527"
TRACK = "#28323e"
HERO = "#0b0e13"
UI_FONT = "Segoe UI" if os.name == "nt" else "DejaVu Sans"
MONO_FONT = "Consolas" if os.name == "nt" else "DejaVu Sans Mono"
CONSOLE_PROFILES = {"series-s": "Xbox Series S", "series-x": "Xbox Series X"}


OUTPUT_MODES = {"1080p": (1920, 1080), "1080p (native)": (1920, 1080), "4K": (3840, 2160), "4K (custom)": (3840, 2160), "1440p (native)": (2560, 1440)}
SCALE_PRESETS = {"Quality": 100.0, "Performance": 100.0 * 5 / 6,
                 "More Performance": 100.0 * 2 / 3, "Ultra Performance": 50.0}


# Pinned official AMD release. The previous LOCAL folder is retained for settings.
FSR_SDK_URL = "https://github.com/GPUOpen-LibrariesAndSDKs/FidelityFX-SDK/archive/refs/tags/v2.4.0.zip"
FSR_DLLS = ("amd_fidelityfx_loader_dx12.dll", "amd_fidelityfx_framegeneration_dx12.dll")
FSR_UPSCALER_DLL = "amd_fidelityfx_upscaler_dx12.dll"


def fsr_files(series_x=False):
    return FSR_DLLS + ((FSR_UPSCALER_DLL,) if series_x else ())


def fsr_supported(console, output, vendor):
    return vendor == "AMD" and (console == "series-s" or (console == "series-x" and output in ("1080p", "4K")))


def gpu_vendor(name, pnp_id=""):
    identity = str(pnp_id).upper()
    if "VEN_10DE" in identity: return "NVIDIA"
    if "VEN_1002" in identity: return "AMD"
    if "VEN_8086" in identity: return "Intel"
    name = name.lower()
    if any(x in name for x in ("nvidia", "geforce", "quadro")): return "NVIDIA"
    if any(x in name for x in ("amd", "radeon")): return "AMD"
    if "intel" in name: return "Intel"
    return "Unknown"


def detect_gpus():
    """Enumerate Windows video controllers; never infer a GPU from saved settings."""
    if os.name != "nt": return []
    script = ("[Console]::OutputEncoding=[System.Text.Encoding]::UTF8; "
              "Get-CimInstance Win32_VideoController -ErrorAction Stop | "
              "Select-Object Name,PNPDeviceID,Status | ConvertTo-Json -Compress")
    try:
        result = subprocess.run([POWER_SHELL, "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True, encoding="utf-8", errors="replace", timeout=12,
            creationflags=NO_WINDOW, check=True)
        rows = json.loads(result.stdout.lstrip("\ufeff"))
        if isinstance(rows, dict): rows = [rows]
        if not isinstance(rows, list): return []
        devices = []
        for row in rows:
            name = str(row.get("Name") or "").strip()
            vendor = gpu_vendor(name, row.get("PNPDeviceID"))
            if not name or vendor == "Unknown" or row.get("Status") in ("Error", "Degraded"): continue
            item = (name, vendor)
            if item not in devices: devices.append(item)
        def score(item):
            name, vendor = item
            if vendor == "NVIDIA" or re.search(r"Radeon\s+(?:RX|PRO)\s", name, re.I): return 2
            return 1
        return sorted(devices, key=score, reverse=True)
    except (OSError, ValueError, subprocess.SubprocessError, TypeError, AttributeError):
        return []


def nvidia_capabilities(name):
    match = re.search(r"\bRTX\s*(?:PRO\s*)?([2-9])\d{3}\b", name, re.I)
    generation = int(match.group(1)) if match else 0
    return generation >= 2, generation >= 4


def nvidia_dependencies():
    # Recognize local Streamline/NGX files only; this does not prove backend support.
    custom = os.environ.get("VICTORY_STREAMLINE_DIR")
    directories = [Path(custom)] if custom else [ROOT / "streamline", RUNTIME.parent, ROOT]
    for folder in directories:
        folder = folder if folder.is_absolute() else ROOT / folder
        if all((folder / n).is_file() for n in ("sl.interposer.dll", "sl.common.dll", "sl.dlss.dll", "nvngx_dlss.dll")):
            fg = all((folder / n).is_file() for n in ("sl.dlss_g.dll", "nvngx_dlssg.dll"))
            return folder, fg
    return None, False


def fsr_directory():
    path = Path(os.environ.get("VICTORY_FIDELITYFX_DIR") or ROOT / "fidelityfx")
    return (path if path.is_absolute() else ROOT / path).resolve()


def fsr_ready(series_x=False):
    return all((fsr_directory() / name).is_file() for name in fsr_files(series_x))


def verify_amd_dll(path):
    env = dict(os.environ, UMBRA_VERIFY_DLL=str(path))
    result = subprocess.run([POWER_SHELL, "-NoProfile", "-NonInteractive", "-Command",
        "$s=Get-AuthenticodeSignature -LiteralPath $env:UMBRA_VERIFY_DLL; "
        "if ($s.Status -ne 'Valid' -or $s.SignerCertificate.Subject -notmatch 'Advanced Micro Devices') { exit 1 }; exit 0"],
        env=env, capture_output=True, creationflags=NO_WINDOW, timeout=60)
    if result.returncode:
        raise ValueError(f"Invalid or non-AMD signature: {path.name}")


def install_fsr_sdk(notify, cancelled, series_x=False):
    files = fsr_files(series_x)
    dest = fsr_directory()
    dest.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".umbra-fsr-", dir=dest) as tmp:
        stage = Path(tmp)
        archive = stage / "sdk.zip"
        request = urllib.request.Request(FSR_SDK_URL, headers={"User-Agent": "UMBRA-Foxhound/10.1"})
        limit = 512 * 1024 * 1024
        with urllib.request.urlopen(request, timeout=60) as response, archive.open("wb") as output:
            total = int(response.headers.get("Content-Length") or 0)
            if total > limit:
                raise ValueError("The SDK package is too large.")
            received = 0
            last = -1
            while True:
                if cancelled.is_set():
                    raise RuntimeError("Download cancelled.")
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                received += len(chunk)
                if received > limit:
                    raise ValueError("The SDK package is too large.")
                output.write(chunk)
                current = received // (4 * 1024 * 1024)
                if current != last:
                    last = current
                    notify(f"AMD SDK: {received // (1024*1024)} MB" + (f" / {total // (1024*1024)} MB" if total else ""))
        if total and total != received:
            raise ValueError("Incomplete SDK download.")
        notify("Verifying AMD DLLs…")
        with zipfile.ZipFile(archive) as z:
            for name in files:
                # The signedbin directory is preferred; older SDK layouts use bin.
                candidates = [i for i in z.infolist() if not i.is_dir() and Path(i.filename).name.lower() == name]
                signed = [i for i in candidates if "signedbin" in i.filename.lower().split("/")]
                candidates = signed or candidates
                if len(candidates) != 1 or not 0 < candidates[0].file_size <= 128*1024*1024:
                    raise ValueError(f"Could not uniquely locate the DLL in the SDK: {name}")
                with z.open(candidates[0]) as src, (stage/name).open("wb") as dst:
                    shutil.copyfileobj(src, dst)
                verify_amd_dll(stage/name)
        if cancelled.is_set():
            raise RuntimeError("Download cancelled.")
        # Verify both before replacing either, and roll back a partial install.
        installed = []
        try:
            for name in files:
                target = dest/name
                if target.exists():
                    shutil.copy2(target, stage/(name+".old"))
                os.replace(stage/name, target)
                installed.append(name)
        except BaseException:
            for name in reversed(installed):
                old = stage/(name+".old")
                if old.exists():
                    os.replace(old, dest/name)
                else:
                    (dest/name).unlink(missing_ok=True)
            raise


def remembered_resolution():
    try:
        saved = json.loads((LOCAL / "resolution.json").read_text(encoding="utf-8"))
        output, scale = saved["output"], float(saved["scale"])
        output = {"1080p (nat\u00edv)": "1080p (native)",
                  "1440p (nat\u00edv)": "1440p (native)",
                  "4K (egy\u00e9ni)": "4K (custom)"}.get(output, output)
        if output in OUTPUT_MODES and 50 <= scale <= 100:
            return output, scale, saved.get("ray_tracing") is True
    except (OSError, ValueError, TypeError, KeyError):
        pass
    return "1080p", SCALE_PRESETS["Performance"], False


def resolution_environment(console, output, scale):
    if output not in OUTPUT_MODES or not 50 <= scale <= 100:
        raise ValueError("Invalid resolution or render scale.")
    if console == "series-s":
        return {"VICTORY_OUTPUT": "off", "VICTORY_RENDER_SCALE": "off"}
    if console != "series-x":
        raise ValueError("Unknown console profile.")
    if output == "1440p (native)":
        return {"VICTORY_OUTPUT": "off", "VICTORY_RENDER_SCALE": "off", "VICTORY_NATIVE_1440P": "1"}
    if output == "4K":
        return {"VICTORY_OUTPUT": "off", "VICTORY_RENDER_SCALE": "off"}
    if output == "1080p":
        # Compose the Series X interface at its intended size before fitting
        # the completed frame to the window. The world renders at half of 4K.
        return {"VICTORY_OUTPUT": "off", "VICTORY_RENDER_SCALE": "0.5",
                "VICTORY_WINDOW_MAX": "1920x1080"}
    w, h = OUTPUT_MODES[output]
    return {"VICTORY_OUTPUT": f"{w}x{h}", "VICTORY_RENDER_SCALE": f"{scale / 100:.9f}"}


def remembered_console() -> str:
    try:
        profile = (LOCAL / "last-console.txt").read_text(encoding="utf-8").strip()
        if profile in CONSOLE_PROFILES:
            return profile
    except (OSError, UnicodeError):
        pass
    # Preserve the profile used by the previous launcher.
    return "series-s"


def remembered_game() -> Path | None:
    root = os.environ.get("VICTORY_GAME_DIR")
    guesses = []
    try:
        guesses.append(Path((LOCAL / "last-title.txt").read_text(encoding="utf-8").strip()))
    except OSError:
        pass
    if root:
        guesses.append(Path(root) / TITLE_EXE)
    config = Path(os.environ.get("VICTORY_CONFIG", ROOT / "victory.toml"))
    if not config.is_absolute():
        config = ROOT / config
    try:
        with config.open("rb") as stream:
            root = tomllib.load(stream).get("paths", {}).get("game_dir")
        if isinstance(root, str):
            game_dir = Path(root)
            guesses.append((game_dir if game_dir.is_absolute() else ROOT / game_dir) / TITLE_EXE)
    except (OSError, ValueError):
        pass
    return next((path for path in guesses if path.is_file()), None)


def shader_sources(exe: Path) -> list[Path]:
    pack = exe.with_name("shaders.rpf")
    if not pack.is_file():
        raise ValueError("The shaders.rpf file must be next to the game executable.")
    libraries = sorted(exe.parent.glob("*.dll"))
    return [pack, exe, *libraries]


def game_environment(exe: Path) -> dict[str, str]:
    result = subprocess.run(
        [POWER_SHELL, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
         "-File", str(PLAY_SCRIPT), "-Exe", str(exe), "-PrintSettings",
         *(["-Safe"] if os.environ.get("UMBRA_FOXHOUND_SAFE") == "1" else [])],
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace",
        creationflags=NO_WINDOW, timeout=30,
    )
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or "Failed to load the runtime profile.")
    settings = json.loads(result.stdout)
    base = {key: value for key, value in os.environ.items()
            if not key.upper().startswith("VICTORY_") or key.upper() in KEEP_SETTINGS}
    base.update(settings)
    base.update(controls.environment(LOCAL))
    # Preserve the tested geometry path after all launcher profile settings.
    base["VICTORY_PORT_CONSTANTS"] = "1"
    base["VICTORY_PORT_CONSTANTS_ORDER"] = "1"
    # Explicit A/B override is read after profile settings, not filtered out.
    # Experimental options are independent; keep the default A/B focused.
    for key, default in (("VICTORY_DESCRIPTOR_NORMALIZE", "0"),
                         ("VICTORY_OWNERLESS_VIEWS", "0"),
                         ("VICTORY_ARENA_RETRY_LIMIT", "0"),
                         ("VICTORY_DSP_CONVOLVE", "0"),
                         ("VICTORY_DSP_GAIN", "2")):
        base[key] = os.environ.get(key, default)
    base["VICTORY_GAME_DIR"] = str(exe.parent)
    base["VICTORY_PIPELINE_BOOK"] = "used"
    return base


def shader_configuration(environment: dict[str, str]) -> tuple[Path, str | None]:
    command = [str(RUNTIME), "config"]
    options = dict(cwd=ROOT, env=environment, capture_output=True, text=True,
                   encoding="utf-8", errors="replace", creationflags=NO_WINDOW, timeout=20)
    result = subprocess.run([*command, "--shader-key"], **options)
    if result.returncode:
        # Previously built runtimes only support the plain config command.
        result = subprocess.run(command, **options, check=True)
    cache = None
    shader_key = None
    for line in result.stdout.splitlines():
        name, _, value = line.partition(":")
        name, value = name.strip(), value.strip()
        if name == "cache_dir" and value:
            cache = (ROOT / value / "shaders").resolve()
        if name == "shader_key" and re.fullmatch(r"[0-9a-f]{64}", value):
            shader_key = value
    if cache is None:
        raise RuntimeError("The runtime did not report the shader cache location.")
    return cache, shader_key


def cancel_tree(process: subprocess.Popen) -> None:
    if process.poll() is None:
        subprocess.run(
            ["taskkill.exe", "/PID", str(process.pid), "/T", "/F"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW,
            check=False,
        )


class ViewState:
    """Small adapter for existing launcher state updates; paints on the live canvas."""
    def __init__(self, owner, **kw):
        self.owner = owner
        self.options = kw

    def configure(self, **kw):
        self.options.update(kw)
        self.owner.invalidate()

    config = configure

    def get(self, key, default=None):
        return self.options.get(key, default)

    def current(self):
        try:
            return self.options.get('values', []).index(self.owner.gpu_var.get())
        except ValueError:
            return -1


class Launcher:
    def __init__(self, window):
        self.window = window
        self.game = remembered_game()
        self.console = remembered_console()
        self.input_mode = tk.StringVar(master=window, value='Emulated')
        output, scale, rt = remembered_resolution()
        self.ray_tracing = tk.BooleanVar(master=window, value=rt)
        self.fsr_framegen = tk.BooleanVar(master=window, value=False)
        self.dlss = tk.BooleanVar(master=window, value=False)
        self.nvidia_fg = tk.BooleanVar(master=window, value=False)
        self.gpus = []
        self.gpu = ('Detecting GPU…', 'Unknown')
        self.gpu_pending = True
        self.gpu_var = tk.StringVar(master=window, value=self.gpu[0])
        self.output_var = tk.StringVar(master=window, value=output)
        self.scale_var = tk.DoubleVar(master=window, value=scale)
        self.preset_var = tk.StringVar(master=window, value='Custom')
        self.events = queue.SimpleQueue()
        self.cancelled = threading.Event()
        self.proc_lock = threading.Lock()
        self.process = None
        self.busy = False
        self.fsr_downloading = False
        self.fsr_cancelled = threading.Event()
        self._paint_job = None
        self._regions = []
        self._focused = None
        self._hovered = None
        self._drag = None
        self._maximized = False
        self._minimized = False
        self._advanced = None
        self._fonts = {}
        for name in ('choose','controls','input_select','gpu_select','output_select','preset_select',
                     'scale_slider','scale_detail','fsr_check','fsr_download','dlss_check','nvidia_fg_check',
                     'gpu_status','game_name','game_path','gpu_header_vendor','gpu_header_name'):
            setattr(self, name, ViewState(self, state='normal'))
        self.console_buttons = {k: ViewState(self,state='normal') for k in CONSOLE_PROFILES}
        self.go = ViewState(self,state='normal',text='Launch Game')
        self.phase = ViewState(self,text='Ready to Launch')
        self.detail = ViewState(self,text='The shader cache is built on first launch.')
        self.progress = ViewState(self,value=0)
        self.fsr_status = ViewState(self,text='DLLs installed' if fsr_ready() else 'Required DLLs missing')
        window.title('UMBRA Project | Foxhound Launcher')
        window.configure(bg=BG)
        window.protocol('WM_DELETE_WINDOW',self.close)
        window.overrideredirect(True)
        self.canvas = tk.Canvas(window,bg=BG,highlightthickness=0,bd=0,takefocus=True)
        self.canvas.pack(fill='both',expand=True)
        self.canvas.bind('<Button-1>',self.click)
        self.canvas.bind('<B1-Motion>',self.drag)
        self.canvas.bind('<ButtonRelease-1>',lambda e:setattr(self,'_drag',None))
        self.canvas.bind('<Motion>',self.motion)
        self.canvas.bind('<Leave>',self.leave)
        self.canvas.bind('<Tab>',lambda e:self.focus_next(1))
        self.canvas.bind('<Shift-Tab>',lambda e:self.focus_next(-1))
        self.canvas.bind('<ISO_Left_Tab>',lambda e:self.focus_next(-1))
        self.canvas.bind('<Return>',self.activate_focus)
        self.canvas.bind('<space>',self.activate_focus)
        window.bind('<Escape>',lambda e:self.close() if self._advanced is None else None)
        window.bind('<Map>',self.on_map,add='+')
        self.configure_styles()
        self._normal_width = self.fit_width(1440)
        self.set_size(self._normal_width,center=True)
        self.show_game()
        self.refresh_resolution()
        self.refresh_header()
        for var in (self.input_mode,self.gpu_var,self.output_var,self.scale_var,self.preset_var,
                    self.ray_tracing,self.fsr_framegen,self.dlss,self.nvidia_fg):
            var.trace_add('write',lambda *_:self.invalidate())
        self.invalidate()
        self.window.after(70,self.poll)
        self.window.after(150,self.taskbar_setup)
        threading.Thread(target=lambda:self.events.put(('gpu_detected',detect_gpus())),daemon=True).start()

    def configure_styles(self):
        style=ttk.Style(self.window)
        style.theme_use('clam')
        style.configure('Umbra.TCombobox',fieldbackground=FIELD,background=FIELD,foreground=FG,
                        arrowcolor=ACCENT,bordercolor=BORDER,padding=6)
        style.map('Umbra.TCombobox',fieldbackground=[('readonly',FIELD)],foreground=[('readonly',FG)])
        style.configure('Umbra.TCheckbutton',background=PANEL,foreground=FG)
        style.map('Umbra.TCheckbutton',background=[('active',PANEL)],foreground=[('disabled','#747474')])
        self.window.option_add('*TCombobox*Listbox.background',FIELD)
        self.window.option_add('*TCombobox*Listbox.foreground',FG)

    def taskbar_setup(self):
        if os.name!='nt': return
        try:
            import ctypes
            user32=ctypes.windll.user32
            hwnd=user32.GetParent(self.window.winfo_id()) or self.window.winfo_id()
            style=user32.GetWindowLongW(hwnd,-20)
            user32.SetWindowLongW(hwnd,-20,(style & ~0x80)|0x40000)
            user32.SetWindowPos(hwnd,0,0,0,0,0,0x27)
        except Exception:
            pass

    def fit_width(self,limit):
        sw,sh=self.window.winfo_screenwidth(),self.window.winfo_screenheight()
        if os.name=='nt':
            try:
                import ctypes
                from ctypes import wintypes
                rect=wintypes.RECT()
                if ctypes.windll.user32.SystemParametersInfoW(0x30,0,ctypes.byref(rect),0):
                    sw,sh=rect.right-rect.left,rect.bottom-rect.top
            except Exception: pass
        return max((w for w in (1024, 1280, 1440, 1600, 1648) if w<=min(limit,sw-16) and round(w*928/1648)<=sh-16),default=1024)

    def set_size(self,w,center=False):
        self.w=w; self.h=round(w*928/1648); self.s=w/1648
        if center:
            x=max(0,(self.window.winfo_screenwidth()-self.w)//2)
            y=max(0,(self.window.winfo_screenheight()-self.h)//2)
            self.window.geometry(f'{self.w}x{self.h}+{x}+{y}')
        else: self.window.geometry(f'{self.w}x{self.h}')
        self.invalidate()

    def toggle_maximize(self):
        self._maximized=not self._maximized
        self.set_size(self.fit_width(1648) if self._maximized else self._normal_width,center=True)

    def minimize(self):
        self._minimized=True
        self.window.overrideredirect(False)
        self.window.iconify()

    def on_map(self,event):
        if event.widget==self.window and self._minimized:
            self._minimized=False
            self.window.after(50,lambda:(self.window.overrideredirect(True),self.taskbar_setup()))

    def invalidate(self):
        if self._paint_job is None:
            self._paint_job=self.window.after_idle(self.paint)

    def pt(self,x): return round(x*self.s)

    def font(self,size,bold=False):
        key=(self.pt(size),bold)
        if key not in self._fonts:
            self._fonts[key]=tkfont.Font(root=self.window,family=UI_FONT,size=-max(8,key[0]),weight='bold' if bold else 'normal')
        return self._fonts[key]

    def txt(self,x,y,text,size=18,color='#efeeec',bold=False,anchor='w',limit=None):
        f=self.font(size,bold)
        text=str(text)
        if limit is not None:
            n=self.pt(limit)
            if f.measure(text)>n:
                while text and f.measure(text+'…')>n: text=text[:-1]
                text+='…'
        return self.canvas.create_text(self.pt(x),self.pt(y),text=text,fill=color,font=f,anchor=anchor)

    def rect(self,x0,y0,x1,y1,**kw):
        return self.canvas.create_rectangle(self.pt(x0),self.pt(y0),self.pt(x1),self.pt(y1),**kw)

    def line(self,coords,**kw):
        return self.canvas.create_line(*(self.pt(x) for x in coords),**kw)

    def area(self,name,box,command,enabled=True):
        self._regions.append((name,box,command,enabled))
        if enabled and (self._focused==name or self._hovered==name):
            self.rect(*box,outline='#f1cc9b' if self._focused==name else '#9b8266',width=max(1,self.pt(1)),fill='')

    def enabled(self,control): return control.get('state')!='disabled'

    def dropdown(self,name,box,var,values,control,callback=None):
        x0,y0,x1,y1=box
        enabled=self.enabled(control)
        self.txt(x0+17,(y0+y1)/2,var.get(),18,'#eeece8' if enabled else '#858481',limit=x1-x0-50)
        self.area(name,box,lambda:self.menu(box,var,values,callback),enabled)

    def menu(self,box,var,values,callback=None):
        menu=tk.Menu(self.window,tearoff=0,bg='#202124',fg=FG,activebackground=ACCENT,
                     activeforeground=ACCENT_INK,bd=1,font=self.font(18))
        for value in values:
            def select(v=value):
                var.set(v)
                if callback: callback()
                self.invalidate()
            menu.add_command(label=value,command=select)
        try: menu.tk_popup(self.canvas.winfo_rootx()+self.pt(box[0]),self.canvas.winfo_rooty()+self.pt(box[3]))
        finally: menu.grab_release()

    def checkbox(self,name,x,y,label,var,enabled=True,width=400):
        color='#e9e8e5' if enabled else '#858481'
        self.rect(x,y-11,x+23,y+11,fill='#f1c994' if var.get() and enabled else '#171819',outline='#dec8ae' if enabled else '#646461',width=max(1,self.pt(1)))
        if var.get(): self.line((x+5,y,x+10,y+5,x+18,y-5),fill='#49311e' if enabled else '#858481',width=max(2,self.pt(3)),capstyle='round',joinstyle='round')
        self.txt(x+35,y,label,17,color,limit=width-36)
        self.area(name,(x-5,y-16,x+width,y+16),lambda:var.set(not var.get()),enabled)

    def paint(self):
        self._paint_job=None
        if not self.window.winfo_exists(): return
        c=self.canvas; c.delete('all'); self._regions=[]
        self.rect(0,0,1648,928,fill='#171819',outline='')
        self.txt(55,64,'UMBRA',36,'#efcda4',True)
        for x,y,label in [(680,80,'Overview'),(935,80,'Graphics'),(1140,80,'Controls'),
                          (147,175,'Game'),(700,265,'Console'),(1230,265,'Input'),
                          (720,397,'Graphics adapter'),(682,524,'Output'),(1173,524,'Render scale'),
                          (690,713,'Shader cache'),(1468,21,'  -     +     x')]:
            self.txt(x,y,label,19)
        self.rect(1438,152,1597,201,fill='#362c24',outline='')
        self.txt(1517,176,'Browse',18,anchor='center')
        self.rect(1210,803,1618,870,fill='#e7bc89' if self.enabled(self.go) else '#33302c',outline='')
        self.area('minimize',(1473,2,1527,39),self.minimize)
        self.area('maximize',(1528,2,1584,39),self.toggle_maximize)
        self.area('close',(1585,2,1645,39),self.close)
        self.area('overview',(612,54,835,105),lambda:None)
        self.area('graphics',(871,54,1040,105),self.show_graphics,not(self.busy or self.fsr_downloading))
        self.area('controls',(1084,54,1240,105),self.show_controls,self.enabled(self.controls))
        self.txt(751,175,self.game_name.get('text','No game selected'),23,bold=True,limit=680)
        self.txt(751,204,self.game_path.get('text',''),15,'#b8b5b1',limit=680)
        self.area('browse',(1438,152,1597,201),self.select_game,self.enabled(self.choose))
        for key,x,label in [('series-s',652,'Series S'),('series-x',907,'Series X')]:
            active=key==self.console
            self.rect(x,292,x+246,337,fill='#e7bc89' if active else '#332d27',outline='')
            self.txt(x+123,315,label,20,'#21150d' if active else '#f0eeeb',active,anchor='center')
            self.area(key,(x,292,x+246,337),lambda k=key:self.select_console(k),self.enabled(self.console_buttons[key]))
        self.dropdown('input',(1228,292,1601,337),self.input_mode,('Emulated','Native keyboard (TEST)'),self.input_select)
        self.txt(721,428,self.gpu_var.get(),23,bold=True,limit=605)
        if len(self.gpus)>1:
            self.txt(1300,428,'Select GPU ▾',16,'#e4c39a',anchor='e')
            self.area('gpu',(713,407,1311,451),lambda:self.menu((713,407,1311,451),self.gpu_var,[g[0] for g in self.gpus],self.select_gpu),self.enabled(self.gpu_select))
        self.dropdown('output',(682,554,1114,598),self.output_var,tuple(OUTPUT_MODES),self.output_select,self.refresh_resolution)
        self.dropdown('preset',(1173,554,1587,598),self.preset_var,(*SCALE_PRESETS,'Custom'),self.preset_select,self.select_scale_preset)
        free=not(self.busy or self.fsr_downloading)
        self.checkbox('ray',683,639,'Ray Traced Indirect Light',self.ray_tracing,free,410)
        if self.gpu[1]=='AMD':
            self.checkbox('fsr',1117,639,'AMD FSR 4 + Frame Generation' if self.console=='series-x' else 'AMD FSR 3 Frame Generation',self.fsr_framegen,self.enabled(self.fsr_check),475)
        elif self.gpu[1]=='NVIDIA':
            self.checkbox('dlss',1117,639,'NVIDIA DLSS',self.dlss,self.enabled(self.dlss_check),225)
            self.checkbox('fg',1361,639,'Frame Generation',self.nvidia_fg,self.enabled(self.nvidia_fg_check),235)
        else:
            self.txt(1117,639,'GPU-specific features unavailable',17,'#858481',limit=470)
        # The current runtime always checks the shader cache: do not present a fake switch.
        self.rect(1515,698,1588,728,fill='#2c2520',outline='#a47c51',width=1)
        self.txt(1551,713,'AUTO',13,'#efcda4',True,anchor='center')
        phase=self.phase.get('text','Ready to Launch')
        if phase.lower()=='ready to launch' and not self.game: phase='Select Game File'
        if phase.lower()=='ready to launch' and self.gpu_pending: phase='Detecting GPU…'
        self.txt(691,835,phase,23,bold=True,limit=445)
        if self.busy or self.fsr_downloading or self.progress.get('value',0):
            self.txt(691,861,self.detail.get('text',''),12,'#bfb9b1',limit=445)
            self.rect(691,874,1125,879,fill='#383330',outline='')
            self.rect(691,874,691+434*min(3,max(0,self.progress.get('value',0)))/3,879,fill='#e7bc89',outline='')
        self.txt(1454,836,self.go.get('text','Launch Game').replace('Launch game','Launch Game'),30,'#25180f' if self.enabled(self.go) else '#746050',True,anchor='center',limit=245)
        self.area('launch',(1210,803,1618,870),self.start,self.enabled(self.go))
        # Canvas is the visual surface; all hit targets are keyboard navigable.

    def hit(self,event):
        x,y=event.x/self.s,event.y/self.s
        for name,b,cmd,enabled in reversed(self._regions):
            if b[0]<=x<=b[2] and b[1]<=y<=b[3]: return name,cmd,enabled
        return None,None,False

    def click(self,event):
        self.canvas.focus_set()
        name,cmd,enabled=self.hit(event)
        if name:
            self._focused=None
            if enabled: cmd()
            self.invalidate()
        elif event.y<=self.pt(48):
            self._drag=(event.x_root-self.window.winfo_x(),event.y_root-self.window.winfo_y())

    def drag(self,event):
        if self._drag:
            self.window.geometry(f'{event.x_root-self._drag[0]:+d}{event.y_root-self._drag[1]:+d}')

    def motion(self,event):
        name,_,enabled=self.hit(event)
        new=name if enabled else None
        self.canvas.configure(cursor='hand2' if enabled else '')
        if new!=self._hovered: self._hovered=new; self.invalidate()

    def leave(self,event):
        self._hovered=None; self.invalidate()

    def focus_next(self,direction):
        names=[r[0] for r in self._regions if r[3]]
        if names:
            i=names.index(self._focused) if self._focused in names else (-1 if direction>0 else 0)
            self._focused=names[(i+direction)%len(names)]; self.invalidate()
        return 'break'

    def activate_focus(self,event):
        for name,box,cmd,enabled in self._regions:
            if name==self._focused and enabled: cmd(); break
        return 'break'

    def select_gpu(self,_event=None):
        if self.busy or self.fsr_downloading: return
        idx=self.gpu_select.current()
        if 0<=idx<len(self.gpus):
            self.gpu=self.gpus[idx]
            self.fsr_framegen.set(False); self.dlss.set(False); self.nvidia_fg.set(False)
            self.refresh_resolution(); self.refresh_header()

    def refresh_header(self): self.invalidate()

    def refresh_console_buttons(self):
        for b in self.console_buttons.values(): b.configure(state='disabled' if self.busy or self.fsr_downloading else 'normal')

    def refresh_gpu_features(self):
        vendor=self.gpu[1]; free=not(self.busy or self.fsr_downloading or self.gpu_pending)
        self.gpu_select.configure(state='readonly' if free and self.gpus else 'disabled')
        fsr_ok=fsr_supported(self.console,self.output_var.get(),vendor)
        self.fsr_check.configure(state='normal' if free and fsr_ok else 'disabled')
        self.fsr_download.configure(state='normal' if free and vendor=='AMD' else 'disabled')
        folder,has_fg=nvidia_dependencies() if vendor=='NVIDIA' else (None,False)
        dlss_ok,fg_ok=nvidia_capabilities(self.gpu[0]) if vendor=='NVIDIA' else (False,False)
        self.dlss_check.configure(state='normal' if free and folder and dlss_ok else 'disabled')
        self.nvidia_fg_check.configure(state='normal' if free and folder and has_fg and fg_ok else 'disabled')
        if not fsr_ok: self.fsr_framegen.set(False)
        if not(folder and dlss_ok): self.dlss.set(False)
        if not(folder and has_fg and fg_ok): self.nvidia_fg.set(False)
        if vendor=='AMD' and not self.fsr_downloading:
            self.fsr_status.configure(text='DLLs installed' if fsr_ready(self.console=='series-x') else 'Required DLLs missing')
        self.gpu_status.configure(text=((('Series X: FSR 4 + FG (experimental).' if fsr_ok else 'Series X FSR requires 1080p or original 4K output.') if self.console=='series-x' else 'Series S: FSR 3 Frame Generation.') if vendor=='AMD' else
            ('Streamline DLLs found; runtime support is unverified.' if folder else 'Streamline/NGX DLLs missing.') if vendor=='NVIDIA' else 'No verified GPU-specific dependencies.'))

    def refresh_resolution(self):
        sx=self.console=='series-x'; free=not(self.busy or self.fsr_downloading)
        if not sx: self.output_var.set('1080p'); self.preset_var.set('Quality')
        self.output_select.configure(state='readonly' if sx and free else 'disabled')
        self.refresh_gpu_features(); self.refresh_console_buttons()
        custom=sx and self.output_var.get() not in ('1080p','4K','1440p (native)')
        self.preset_select.configure(state='readonly' if custom and free else 'disabled')
        self.scale_slider.configure(state='normal' if custom and free else 'disabled')
        if not sx: detail='Series S · Native 1080p output and UI'
        elif self.output_var.get()=='1440p (native)':
            self.preset_var.set('Quality'); detail='Series X · Native 2560 × 1440'
        elif self.output_var.get()=='4K':
            self.preset_var.set('Original'); detail='Series X · Original 4K render scale'
        elif self.output_var.get()=='1080p':
            self.preset_var.set('Quality'); detail='Series X · 1080p world · 4K UI scaled to 1080p'
        else:
            scale=self.scale_var.get(); self.preset_var.set(next((n for n,v in SCALE_PRESETS.items() if abs(v-scale)<0.0001),'Custom'))
            w,h=OUTPUT_MODES[self.output_var.get()]; detail=f'Render scale: {scale:.1f}% · {round(w*scale/100)} × {round(h*scale/100)}'
        self.scale_detail.configure(text=detail)
        self.invalidate()

    def show_graphics(self):
        if self._advanced is not None: self._advanced.lift(); return
        if self.busy or self.fsr_downloading: return
        win=tk.Toplevel(self.window); self._advanced=win
        win.title('UMBRA | Graphics'); win.configure(bg=PANEL); win.resizable(False,False)
        win.transient(self.window)
        def close(): self._advanced=None; win.destroy(); self.invalidate()
        win.protocol('WM_DELETE_WINDOW',close); win.bind('<Escape>',lambda e:close())
        frame=tk.Frame(win,bg=PANEL,padx=24,pady=20); frame.pack(fill='both',expand=True)
        def label(text,size=12,color=FG,bold=False):
            l=tk.Label(frame,text=text,bg=PANEL,fg=color,font=(UI_FONT,size,'bold' if bold else 'normal'),anchor='w',justify='left',wraplength=510); l.pack(fill='x',pady=(4,3)); return l
        label('Graphics',23,FG,True); label('Advanced rendering and GPU dependencies',11,MUTED)
        label(self.gpu[0],13,ACCENT,True); label(self.scale_detail.get('text',''))
        label('Render scale (custom output modes only)')
        scale=tk.Scale(frame,from_=50,to=100,orient='horizontal',variable=self.scale_var,resolution=0.1,showvalue=True,
                       command=lambda v:self.refresh_resolution(),bg=PANEL,fg=FG,troughcolor=FIELD,activebackground=ACCENT,highlightthickness=0,length=480,
                       state=self.scale_slider.get('state','disabled')); scale.pack(fill='x')
        label(self.gpu_status.get('text',''),11,MUTED)
        status=label(self.fsr_status.get('text','') if self.gpu[1]=='AMD' else '',11,MUTED)
        if self.gpu[1]=='AMD':
            tk.Button(frame,text='Download official AMD FSR DLLs',command=lambda:(close(),self.download_fsr()),bg=FIELD,fg=FG,activebackground=BORDER,activeforeground=FG,bd=0,padx=14,pady=9).pack(anchor='w',pady=8)
        elif self.gpu[1]=='NVIDIA':
            label('Local Streamline / NGX dependencies are required. GPU selection does not force runtime adapter selection.',11,MUTED)
        label('Descriptor normalization · Enabled by default',12,ACCENT,True)
        label('Experimental DSP and arena retry controls are opt-in via environment variables.',11,MUTED)
        label('Shader cache · Automatic',12,ACCENT,True)
        label('The existing runtime checks the cache before launch. It is not a manual toggle.',11,MUTED)
        tk.Button(frame,text='Done',command=close,bg=ACCENT,fg=ACCENT_INK,bd=0,pady=9,font=(UI_FONT,11,'bold')).pack(fill='x',pady=(14,0))
        win.update_idletasks(); win.geometry(f'+{max(0,self.window.winfo_x()+(self.w-win.winfo_reqwidth())//2)}+{max(0,self.window.winfo_y()+(self.h-win.winfo_reqheight())//2)}'); win.grab_set(); win.focus_set()

    def select_scale_preset(self, _event=None):
        preset = self.preset_var.get()
        if preset in SCALE_PRESETS:
            self.scale_var.set(SCALE_PRESETS[preset])
        self.refresh_resolution()

    def select_console(self, profile):
        if self.busy or profile not in CONSOLE_PROFILES:
            return
        self.console = profile
        self.refresh_console_buttons()
        self.refresh_resolution()
        try:
            LOCAL.mkdir(parents=True, exist_ok=True)
            (LOCAL / "last-console.txt").write_text(profile, encoding="utf-8")
        except OSError as error:
            messagebox.showwarning(
                "UMBRA", f"Console profile selected, but could not be saved.\\n{error}",
                parent=self.window,
            )

    def show_controls(self):
        controls.Controls(self.window, LOCAL, BG)

    def show_game(self):
        self.game_name.configure(text=self.game.name if self.game else "No game executable selected")
        if hasattr(self, "game_path"):
            path = str(self.game.parent) if self.game else "Select the game executable (.exe)."
            # Avoid a long path expanding the entire configuration panel.
            self.game_path.configure(text=path if len(path) <= 56 else "…" + path[-55:])

    def select_game(self):
        selected = filedialog.askopenfilename(
            parent=self.window, title="Select game executable", filetypes=[("Windows executable", "*.exe")],
            initialdir=str(self.game.parent) if self.game else None,
        )
        if selected:
            self.game = Path(selected)
            self.show_game()

    def download_fsr(self):
        if self.busy or self.fsr_downloading or self.gpu[1] != "AMD":
            return
        series_x = self.console == "series-x"
        if not messagebox.askyesno("UMBRA", "Download the official AMD FSR SDK 2.4.0 package (~200 MB)?\nOnly the required, verified AMD DLLs will be installed.", parent=self.window):
            return
        self.fsr_downloading = True
        self.fsr_cancelled.clear()
        self.refresh_resolution()
        self.go.configure(state="disabled")
        self.fsr_status.configure(text="Starting download…")
        self.phase.configure(text="Downloading AMD SDK")
        def worker():
            try:
                install_fsr_sdk(lambda msg: self.events.put(("fsr_progress", msg)), self.fsr_cancelled, series_x)
            except Exception as error:
                self.events.put(("fsr_done", str(error)))
            else:
                self.events.put(("fsr_done", None))
        threading.Thread(target=worker, daemon=True).start()

    def start(self):
        if self.busy or self.fsr_downloading:
            return
        if self.gpu_pending:
            messagebox.showinfo("UMBRA", "GPU detection is still in progress.", parent=self.window)
            return
        fsr_requested = fsr_supported(self.console, self.output_var.get(), self.gpu[1]) and self.fsr_framegen.get()
        if fsr_requested and not fsr_ready(self.console == "series-x"):
            self.download_fsr()
            return
        if not RUNTIME.is_file():
            messagebox.showerror(
                "UMBRA", "The runtime has not been built yet.\n\n"
                "cargo build --locked --profile diag -p victory --features diagnostics",
                parent=self.window,
            )
            return
        if not self.game or not self.game.is_file():
            self.select_game()
        if not self.game:
            return
        try:
            exe = self.game.resolve(strict=True)
            sources = shader_sources(exe)
            LOCAL.mkdir(parents=True, exist_ok=True)
            (LOCAL / "last-title.txt").write_text(str(exe), encoding="utf-8")
            resolution = resolution_environment(self.console, self.output_var.get(), self.scale_var.get())
            resolution["UMBRA_INPUT_MODE"] = "real" if self.input_mode.get() == "Native keyboard (TEST)" else "emulated"
            resolution["VICTORY_BVH_BUILDER"] = "1" if self.ray_tracing.get() else "0"
            vendor = self.gpu[1]
            # Use the same named hardware adapter for warm-up, rendering and Streamline.
            # With one GPU, keep the known-good Windows default. An explicit empty
            # override requests that default on a multi-GPU machine as well.
            resolution["VICTORY_ADAPTER"] = os.environ.get("VICTORY_ADAPTER", self.gpu[0] if len(self.gpus) > 1 and vendor != "Unknown" else "")
            resolution["VICTORY_FSR_FRAMEGEN"] = "1" if fsr_requested else "0"
            resolution["UMBRA_FSR_SERIES_X"] = "1" if fsr_requested and self.console == "series-x" else "0"
            if resolution["UMBRA_FSR_SERIES_X"] == "1":
                resolution["VICTORY_NATIVE_1440P"] = "0"
                if self.output_var.get() == "4K":
                    resolution["VICTORY_WINDOW_MAX"] = "3840x2160"
            folder, fg_files = nvidia_dependencies() if vendor == "NVIDIA" else (None, False)
            dlss_ok, fg_ok = nvidia_capabilities(self.gpu[0]) if vendor == "NVIDIA" else (False, False)
            use_dlss = bool(folder and dlss_ok and self.dlss.get())
            use_fg = bool(folder and fg_files and fg_ok and self.nvidia_fg.get())
            resolution.update({"VICTORY_DLSS": "1" if use_dlss else "0",
                               "VICTORY_FRAMEGEN": "1" if use_fg else "0"})
            if use_dlss or use_fg:
                resolution["VICTORY_STREAMLINE_DIR"] = str(folder)
            if use_fg:
                resolution["VICTORY_FRAMEGEN_X"] = "2"
            if resolution["VICTORY_FSR_FRAMEGEN"] == "1":
                resolution.update({"VICTORY_FRAMEGEN_X": "2", "VICTORY_MENU_FRAMEGEN": "2", "VICTORY_DLSS": "0", "VICTORY_FRAMEGEN": "0"})
                resolution["VICTORY_FIDELITYFX_DIR"] = str(fsr_directory())
            (LOCAL / "resolution.json").write_text(json.dumps({"output": self.output_var.get(),
                "scale": self.scale_var.get(), "ray_tracing": self.ray_tracing.get()}), encoding="utf-8")
        except (OSError, ValueError) as error:
            self.show_error(str(error))
            return
        self.busy = True
        self.go.configure(state="disabled", text="Preparing…")
        self.choose.configure(state="disabled")
        self.controls.configure(state="disabled")
        self.input_select.configure(state="disabled")
        self.refresh_console_buttons()
        self.refresh_resolution()
        self.phase.configure(text="Checking shader cache")
        self.detail.configure(text="Looking for an existing cache…")
        self.progress.configure(value=0)
        threading.Thread(target=self.prepare, args=(exe, sources, self.console, resolution), daemon=True).start()

    def run_stage(self, command, environment, log, on_line):
        if self.cancelled.is_set():
            return None
        with log.open("w", encoding="utf-8", newline="\n") as output:
            with self.proc_lock:
                if self.cancelled.is_set():
                    return None
                child = subprocess.Popen(
                    command, cwd=ROOT, env=environment, stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
                    bufsize=1, creationflags=NO_WINDOW,
                )
                self.process = child
            try:
                with child.stdout:
                    for line in child.stdout:
                        output.write(line)
                        output.flush()
                        on_line(ANSI.sub("", line))
                return child.wait()
            finally:
                with self.proc_lock:
                    self.process = None

    def prepare(self, exe, sources, console, resolution):
        try:
            logs = LOCAL / "logs"
            logs.mkdir(parents=True, exist_ok=True)
            session = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
            warm_log = logs / f"prepare-{session}.log"
            environment = game_environment(exe)
            environment.update(resolution)
            # UMBRA_V051_STARTUP_FIX
            if os.environ.get("UMBRA_V051_STARTUP_FIX") == "1":
                environment.update({
                    "UMBRA_INPUT_MODE": "emulated",
                    "UMBRA_INPUT_UNIFIED": "1",
                    "UMBRA_NATIVE_INPUT": "1",
                    "UMBRA_AXIS_TEST": "0",
                    "UMBRA_AXIS_REFRESH": "0",
                    "UMBRA_AXIS_AD_ONLY": "0",
                    "UMBRA_NATIVE_BINDINGS_FILE": os.environ["UMBRA_NATIVE_BINDINGS_FILE"],
                })
            cache, shader_key = shader_configuration(environment)
            inputs = shader_cache.identity(RUNTIME, sources, cache, shader_key)
            total = shader_cache.ready(LOCAL, cache, inputs)
            if self.cancelled.is_set():
                return
            if total is not None:
                self.events.put(("phase", "Launching game", "The shader cache is ready.", 2))
            else:
                self.generate_shaders(sources, environment, cache, shader_key, inputs, warm_log)
                if self.cancelled.is_set():
                    return
                pipeline_log = logs / f"pipelines-{session}.log"
                self.warm_pipelines(environment, pipeline_log)
                if self.cancelled.is_set():
                    return
                self.events.put(("phase", "Launching game", "The HUD will appear in the game window.", 2))
            game_log = logs / f"game-{session}.log"
            with game_log.open("wb") as output:
                with self.proc_lock:
                    if self.cancelled.is_set():
                        return
                    game = subprocess.Popen(
                        [str(RUNTIME), "run", str(exe), "--execute", "--console", console], cwd=ROOT, env=environment,
                        stdout=output, stderr=subprocess.STDOUT, creationflags=NO_WINDOW,
                    )
            try:
                subprocess.Popen(
                    [sys.executable, str(ROOT / "umbra_launcher" / "hud.py"),
                     "--pid", str(game.pid), "--log", str(game_log), "--exit-with-parent"],
                    cwd=ROOT, env=environment, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW,
                )
            except OSError:
                self.events.put(("hud_error", "The game launched, but the HUD failed to start."))
            self.events.put(("started",))
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
            if not self.cancelled.is_set():
                self.events.put(("error", str(error)))

    def generate_shaders(self, sources, environment, cache, shader_key, inputs, log):
        before = RUNTIME.stat()
        total = None
        self.events.put(("phase", "Preparing shader cache", "Reading game shader files…", 0))

        def shader_line(line):
            nonlocal total
            if match := SHADERS.match(line):
                done = int(match[1])
                if match[2] is not None:
                    total = done
                self.events.put(("detail", f"{done:,} shaders processed".replace(",", " ")))

        result = self.run_stage(
            [str(RUNTIME), "shaders", *(str(path) for path in sources)], environment, log, shader_line,
        )
        if self.cancelled.is_set():
            return
        if result != 0 or not total:
            raise RuntimeError(f"Shader cache preparation failed.\n\n{log}")

        # A build may have been replaced while the scanner was working.
        after = RUNTIME.stat()
        same_build = (before.st_mtime_ns, before.st_size) == (after.st_mtime_ns, after.st_size)
        if same_build and shader_cache.identity(RUNTIME, sources, cache, shader_key) == inputs:
            try:
                shader_cache.record(LOCAL, cache, inputs, total)
            except OSError as error:
                with log.open("a", encoding="utf-8") as output:
                    print(f"Failed to mark the shader cache as ready: {error}", file=output)

    def warm_pipelines(self, environment, log):
        self.events.put(("phase", "Preparing pipelines", "Looking for previously used pipelines…", 1))

        def pipeline_line(line):
            if match := PIPELINES.search(line):
                count = int(match[1])
                self.events.put(("detail", f"{count:,} pipelines waiting to be prepared.".replace(",", " ")))

        self.run_stage(
            [str(RUNTIME), "warm", "--used", "--jobs", "2"], environment, log, pipeline_line,
        )

    def show_error(self, detail):
        self.busy = False
        self.progress.configure(value=0)
        self.phase.configure(text="Launch interrupted")
        self.detail.configure(text="You can try launching again.")
        self.go.configure(state="normal", text="Launch Game")
        self.choose.configure(state="normal")
        self.controls.configure(state="normal")
        self.input_select.configure(state="readonly")
        self.refresh_console_buttons()
        self.refresh_resolution()
        messagebox.showerror("UMBRA", detail, parent=self.window)

    def poll(self):
        while not self.events.empty():
            action, *payload = self.events.get()
            if action == "gpu_detected":
                self.gpu_pending = False
                self.gpus = payload[0]
                self.gpu = self.gpus[0] if self.gpus else ("GPU could not be identified", "Unknown")
                self.gpu_select.configure(values=[g[0] for g in self.gpus])
                self.gpu_var.set(self.gpu[0])
                self.refresh_resolution()
                self.refresh_header()
            elif action == "fsr_progress":
                self.fsr_status.configure(text=payload[0])
                self.detail.configure(text=payload[0])
            elif action == "fsr_done":
                self.fsr_downloading = False
                self.phase.configure(text="Ready to Launch")
                self.go.configure(state="normal")
                self.refresh_resolution()
                if payload[0]:
                    self.fsr_status.configure(text="Download failed")
                    self.detail.configure(text="AMD SDK download failed.")
                    messagebox.showerror("AMD FSR SDK", payload[0], parent=self.window)
                else:
                    self.fsr_status.configure(text="AMD DLLs installed and verified")
                    self.detail.configure(text="AMD DLLs installed and verified.")
            elif action == "detail":
                self.detail.configure(text=payload[0])
            elif action == "phase":
                self.phase.configure(text=payload[0])
                self.detail.configure(text=payload[1])
                self.progress.configure(value=payload[2])
            elif action == "error":
                self.show_error(payload[0])
            elif action == "hud_error":
                messagebox.showwarning("UMBRA", payload[0], parent=self.window)
            elif action == "started":
                self.busy = False
                self.progress.configure(value=3)
                self.window.after(400, self.window.destroy)
                return
        self.window.after(70, self.poll)

    def close(self):
        if self.fsr_downloading:
            if messagebox.askyesno("UMBRA", "Cancel the AMD SDK download?", parent=self.window):
                self.fsr_cancelled.set()
            return
        if self.busy and not messagebox.askyesno(
            "UMBRA", "Cancel preparation?", parent=self.window,
        ):
            return
        self.cancelled.set()
        with self.proc_lock:
            if self.process is not None:
                cancel_tree(self.process)
        self.window.destroy()



# Embedded PNG skin and matching active profile artwork.
def main():
    window = tk.Tk()
    Launcher(window)
    window.mainloop()


if __name__ == "__main__":
    main()
