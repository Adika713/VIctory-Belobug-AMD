"""UMBRA Foxhound launcher — integrated Miami dashboard; native console profiles."""
from __future__ import annotations

import base64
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

# Dependencies are loaded independently so diagnostics work in incomplete installs.
import importlib

def load_dependency(name):
    try:
        return importlib.import_module(name)
    except ImportError:
        return None

controls = load_dependency("controls")
shader_cache = load_dependency("shader_cache")



ROOT = Path(__file__).resolve().parent.parent
# Legacy storage location retained for compatibility; it is not a GPU model.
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

BG = "#100b1b"
PANEL = "#211631"
BORDER = "#422b58"
FG = "#f8f0fa"
MUTED = "#b5a5c9"
ACCENT = "#ff6e9d"
ACCENT_INK = "#231021"
ACCENT_HOVER = "#ffc18b"
FIELD = "#291c3e"
TRACK = "#352345"
HERO = "#1b112b"
UI_FONT = "Segoe UI" if os.name == "nt" else "DejaVu Sans"
MONO_FONT = "Consolas" if os.name == "nt" else "DejaVu Sans Mono"
CONSOLE_PROFILES = {"series-s": "Xbox Series S", "series-x": "Xbox Series X"}


# Pinned official AMD release. The previous LOCAL folder is retained for settings.
FSR_SDK_URL = "https://github.com/GPUOpen-LibrariesAndSDKs/FidelityFX-SDK/archive/refs/tags/v2.4.0.zip"
FSR_DLLS = ("amd_fidelityfx_loader_dx12.dll", "amd_fidelityfx_framegeneration_dx12.dll")
FSR_UPSCALER_DLL = "amd_fidelityfx_upscaler_dx12.dll"


def fsr_files(series_x=False):
    return FSR_DLLS + ((FSR_UPSCALER_DLL,) if series_x else ())


def fsr_supported(console, vendor):
    return vendor == "AMD" and console in CONSOLE_PROFILES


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


def remembered_ray_tracing():
    # Read legacy preference, but never restore custom resolution or scale.
    try:
        return json.loads((LOCAL / "resolution.json").read_text(encoding="utf-8")).get("ray_tracing") is True
    except (OSError, ValueError, TypeError, AttributeError):
        return False


def native_display_environment(console):
    if console not in CONSOLE_PROFILES:
        raise ValueError("Unknown console profile.")
    return {"VICTORY_OUTPUT": "off", "VICTORY_RENDER_SCALE": "off", "VICTORY_NATIVE_1440P": "0"}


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
    # Wave13 backport. Explicit overrides support independent A/B tests.
    # Existing resolution, RT, FSR, input and shader correctness settings stay intact.
    safe = os.environ.get("UMBRA_FOXHOUND_SAFE") == "1"
    wave = not safe and os.environ.get("VICTORY_UMBRA_WAVE13", "1") == "1"
    for key in ("VICTORY_UMBRA_WAVE13_POOL", "VICTORY_UMBRA_WAVE13_SIMD", "VICTORY_UMBRA_WAVE13_SHAPES"):
        base[key] = "1" if wave and os.environ.get(key, "1") == "1" else "0"
    if wave:
        base["VICTORY_DESCRIPTOR_NORMALIZE"] = os.environ.get("VICTORY_DESCRIPTOR_NORMALIZE", "1")
        if base["VICTORY_DESCRIPTOR_NORMALIZE"] != "1":
            base["VICTORY_UMBRA_WAVE13_SHAPES"] = "0"
        base["VICTORY_THIN_THREADS"] = os.environ.get("VICTORY_THIN_THREADS", "6")
    if safe:
        base["VICTORY_DESCRIPTOR_NORMALIZE"] = "0"
    base["VICTORY_GAME_DIR"] = str(exe.parent)
    base["VICTORY_PIPELINE_BOOK"] = "used"
    return base


def shader_configuration(environment: dict[str, str]) -> tuple[Path, str | None]:
    command = [str(RUNTIME), "config"]
    options = dict(cwd=ROOT, env=environment, capture_output=True, text=True,
                   encoding="utf-8", errors="replace", creationflags=NO_WINDOW, timeout=20)
    if environment.get("UMBRA_GRAPHICS_BACKEND") == "vulkan":
        options["env"] = {**environment, "UMBRA_VULKAN_PROBE": "1"}
        options["timeout"] = 120
    result = subprocess.run([*command, "--shader-key"], **options)
    if environment.get("UMBRA_GRAPHICS_BACKEND") == "vulkan":
        # config --shader-key actually creates the host and queries translation
        # capabilities. Never treat an empty key or native fallback as success.
        probe = result.stdout + "\n" + result.stderr
        probe_log = LOCAL / "logs" / "vulkan-preflight.log"
        probe_log.parent.mkdir(parents=True, exist_ok=True)
        probe_log.write_text(probe, encoding="utf-8")
        if (result.returncode or "UMBRA Vulkan backend verified" not in probe
                or "UMBRA Vulkan GPU copy verified" not in probe
                or not re.search(r"shader_key\s*:\s*[0-9a-f]{64}", result.stdout)):
            raise RuntimeError(f"Vulkan device preflight failed. See {probe_log}. DirectX remains unchanged.")
    if result.returncode:
        # Previously built runtimes only support the plain config command.
        result = subprocess.run(command, **options, check=True)
    cache = None
    shader_key = None
    for line in result.stdout.splitlines():
        name, _, value = line.partition(":")
        name, value = name.strip(), value.strip()
        if name == "cache_dir" and value:
            cache = (ROOT / value).resolve() / "shaders"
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



LOGO = str(Path(__file__).resolve().with_name("logo.png"))

class Launcher:
    def __init__(self, window):
        self.window = window
        self.game = remembered_game()
        self.console = remembered_console()
        self.input_mode = tk.StringVar(master=window, value='Emulated')
        rt = remembered_ray_tracing()
        self.ray_tracing = tk.BooleanVar(master=window, value=rt)
        self.fsr_framegen = tk.BooleanVar(master=window, value=False)
        self.dlss = tk.BooleanVar(master=window, value=False)
        self.nvidia_fg = tk.BooleanVar(master=window, value=False)
        self.gpus = []
        self.gpu = ('Detecting GPU…', 'Unknown')
        self.gpu_pending = True
        self.gpu_var = tk.StringVar(master=window, value=self.gpu[0])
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
        self._images = {}
        for name in ('choose','controls','input_select','gpu_select','fsr_check','fsr_download','dlss_check','nvidia_fg_check',
                     'gpu_status','game_name','game_path','gpu_header_vendor','gpu_header_name'):
            setattr(self, name, ViewState(self, state='normal'))
        self.console_buttons = {k: ViewState(self,state='normal') for k in CONSOLE_PROFILES}
        self.go = ViewState(self,state='normal',text='Launch Game')
        self.phase = ViewState(self,text='Ready to Launch')
        self.detail = ViewState(self,text='The shader cache is built on first launch.')
        self.progress = ViewState(self,value=0)
        self.fsr_status = ViewState(self,text='DLLs installed' if fsr_ready() else 'Required DLLs missing')
        self.page = 'Home'
        self.maintenance = False
        self.hardware = {}
        self.cache_info = None
        self.log_path = None
        self._log_entries = []
        self._close_pending = False
        self._cache_request = None
        self._system_pending = False
        self._logo_cache = {}
        self._hovered = None
        self.s = self.sx = self.sy = 1.0
        window.title('UMBRA | Foxhound')
        window.configure(bg=BG)
        window.protocol('WM_DELETE_WINDOW', self.close)
        # Integrated custom titlebar; no second native caption.
        window.overrideredirect(True)
        window.bind('<Map>', self.on_window_map, add='+')
        window.bind('<Alt-F4>', lambda e: self.close())
        window.after(100, self.taskbar_setup)
        self.icon = tk.PhotoImage(master=window, file=LOGO, format='png')
        window.iconphoto(True,self.icon)
        self.canvas = tk.Canvas(window,bg=BG,highlightthickness=0,bd=0,takefocus=True)
        self.canvas.bind('<Button-1>',self.click)
        self.canvas.bind('<B1-Motion>',self.drag_window)
        self.canvas.bind('<ButtonRelease-1>',lambda e:setattr(self,'_drag',None))
        self.canvas.bind('<Double-Button-1>',self.double_title)
        self.canvas.bind('<Motion>',self.motion)
        self.canvas.bind('<Leave>',self.leave)
        self.canvas.bind('<Tab>',lambda e:self.focus_next(1))
        self.canvas.bind('<Shift-Tab>',lambda e:self.focus_next(-1))
        self.canvas.bind('<Return>',self.activate_focus)
        self.canvas.bind('<space>',self.activate_focus)
        window.bind('<Configure>',self.resize,add='+')
        self.configure_styles()
        factor=min(1, (window.winfo_screenwidth()-80)/1440, (window.winfo_screenheight()-80)/914)
        w,h=int(1440*factor),int(914*factor)
        window.geometry(f'{w}x{h}+{max(0,(window.winfo_screenwidth()-w)//2)}+{max(0,(window.winfo_screenheight()-h)//2)}')
        window.minsize(min(w,900),min(h,530))
        self._restore_geometry = None
        self.show_game()
        self.refresh_resolution()
        for var in (self.input_mode,self.gpu_var,
                    self.ray_tracing,self.fsr_framegen,self.dlss,self.nvidia_fg):
            var.trace_add('write',lambda *_:self.invalidate())
        self.invalidate()
        self.window.after(70,self.poll)
        threading.Thread(target=lambda:self.events.put(('gpu_detected',detect_gpus())),daemon=True).start()
        self.scan_system()


    def on_window_map(self, event):
        if event.widget is self.window and self._minimized:
            self._minimized = False
            self.window.after_idle(self.restore_chrome)

    def restore_chrome(self):
        self.window.overrideredirect(True)
        self.taskbar_setup()
        self.invalidate()

    def taskbar_setup(self):
        if os.name != 'nt': return
        try:
            import ctypes
            from ctypes import wintypes
            user32=ctypes.windll.user32
            user32.GetAncestor.argtypes=(wintypes.HWND,wintypes.UINT)
            user32.GetAncestor.restype=wintypes.HWND
            hwnd=user32.GetAncestor(self.window.winfo_id(),2)
            if not hwnd: return
            user32.GetWindowLongW.argtypes=(wintypes.HWND,ctypes.c_int)
            user32.SetWindowLongW.argtypes=(wintypes.HWND,ctypes.c_int,ctypes.c_long)
            style=user32.GetWindowLongW(hwnd,-20)
            user32.SetWindowLongW(hwnd,-20,(style & ~0x80)|0x40000)
        except (OSError,AttributeError,ValueError): pass

    def minimize(self):
        self._minimized=True
        self.window.overrideredirect(False)
        self.window.iconify()

    def workarea(self):
        if os.name=='nt':
            try:
                import ctypes
                from ctypes import wintypes
                r=wintypes.RECT()
                if ctypes.windll.user32.SystemParametersInfoW(0x30,0,ctypes.byref(r),0):
                    return r.left,r.top,r.right-r.left,r.bottom-r.top
            except (OSError,AttributeError): pass
        return 0,0,self.window.winfo_screenwidth(),self.window.winfo_screenheight()

    def maximize(self):
        if self._maximized:
            self._maximized=False
            if self._restore_geometry: self.window.geometry(self._restore_geometry)
        else:
            self._restore_geometry=self.window.geometry()
            self._maximized=True
            x,y,w,h=self.workarea()
            self.window.geometry(f'{w}x{h}{x:+d}{y:+d}')
        self.invalidate()

    def double_title(self,event):
        if event.y/self.sy<64 and event.x/self.sx<1280:
            self._drag=None; self.maximize()

    def drag_window(self,event):
        if self._drag and not self._maximized:
            x,y=self._drag
            self.window.geometry(f'{event.x_root-x:+d}{event.y_root-y:+d}')



    def resize(self, event):
        if event.widget is not self.window: return
        self.sx = max(.1,event.width/1440)
        self.sy = max(.1,event.height/914)
        self.s = min(self.sx,self.sy)
        self.canvas.place(x=0,y=0,width=event.width,height=event.height)
        self.invalidate()

    def roundbox(self,x,y,w,h,fill=PANEL,outline=BORDER,r=14):
        import math
        r=min(r,w/2,h/2)
        points=[]
        for cx,cy,start in ((x+w-r,y+r,-90),(x+w-r,y+h-r,0),(x+r,y+h-r,90),(x+r,y+r,180)):
            for k in range(9):
                angle=math.radians(start+k*90/8)
                points.extend((self.pt(cx+r*math.cos(angle)),self.pt(cy+r*math.sin(angle))))
        return self.canvas.create_polygon(*points,fill=fill,outline=outline,width=max(1,self.pt(1)))

    def area(self,name,box,command,enabled=True):
        self._regions.append((name,box,command,enabled))
        if enabled and self._focused==name:
            self.rect(*box,outline='#ff6e9d',width=max(1,self.pt(2)),dash=(3,3),fill='')

    def gradient(self,x,y,w,h,r=12,a=(255,54,139),b=(255,190,101)):
        import math
        steps=max(1,self.pt(w))
        for i in range(steps):
            t=i/max(1,steps-1); u=w*t
            edge=min(u,w-u)
            inset=r-math.sqrt(max(0,r*r-(r-edge)**2)) if edge<r else 0
            col='#%02x%02x%02x'%tuple(round(a[j]+(b[j]-a[j])*t) for j in range(3))
            self.canvas.create_line(self.pt(x)+i,self.pt(y+inset),self.pt(x)+i,self.pt(y+h-inset),fill=col)

    def button(self,name,x,y,w,h,label,command,enabled=True,primary=False):
        hover=enabled and self._hovered==name
        if primary and enabled:
            self.roundbox(x-2,y-2,w+4,h+4,'#49283e','',15)
            self.gradient(x,y,w,h,12,(255,80,157) if hover else (255,52,138),(255,206,128) if hover else (255,184,92))
        else:
            self.roundbox(x,y,w,h,'#49305a' if hover else '#291c3e' if enabled else '#231a30',BORDER,10)
        self.txt(x+w/2,y+h/2,label,17 if h<50 else 21,ACCENT_INK if primary and enabled else (FG if enabled else '#80728d'),True,anchor='center',limit=w-18)
        self.area(name,(x,y,x+w,y+h),command,enabled)

    def field(self,name,x,y,w,label,var,values,control,callback=None):
        self.txt(x,y,label,14,MUTED,True)
        enabled=self.enabled(control) and not (self.busy or self.fsr_downloading)
        self.roundbox(x,y+16,w,48,'#1a112b' if enabled else '#1a1426',BORDER,10)
        self.txt(x+15,y+40,var.get(),17,FG if enabled else '#8c859d',limit=w-48)
        self.txt(x+w-20,y+40,'▾',15,MUTED,anchor='center')
        box=(x,y+16,x+w,y+64)
        self.area(name,box,lambda:self.menu(box,var,values,callback),enabled and bool(values))

    def toggle(self,name,x,y,w,label,description,var,enabled=True):
        self.txt(x,y,label,19,FG if enabled else MUTED,True,limit=w-70)
        self.txt(x,y+25,description,14,MUTED,limit=w-64)
        on=var.get(); self.roundbox(x+w-52,y-10,50,27,('#ff6e9d' if on else '#49355f') if enabled else '#30233e','',13)
        cx=x+w-16 if on else x+w-38
        self.canvas.create_oval(self.pt(cx-9),self.pt(y-6),self.pt(cx+9),self.pt(y+12),fill='#fff0ed' if enabled else '#746c84',outline='')
        self.area(name,(x-4,y-16,x+w,y+43),lambda:var.set(not var.get()),enabled)

    def icon_draw(self,name,x,y,color):
        # Small vector icons, independent of platform icon fonts.
        if name=='Home':
            self.line((x-9,y,x,y-8,x+9,y,x+7,y,x+7,y+9,x-7,y+9,x-7,y,x-9,y),fill=color,width=self.pt(2))
        elif name=='Graphics':
            self.rect(x-10,y-7,x+10,y+6,outline=color,width=self.pt(2)); self.line((x,y+6,x,y+11,x-6,y+11,x+6,y+11),fill=color,width=self.pt(2))
        elif name=='Controls':
            self.roundbox(x-11,y-7,22,15,'',color,5); self.line((x-7,y,x-1,y),fill=color,width=self.pt(2)); self.line((x-4,y-3,x-4,y+3),fill=color,width=self.pt(2)); self.txt(x+5,y,'·',20,color,True,anchor='center')
        elif name=='Shader cache':
            for i in range(3): self.line((x-10,y-5+i*6,x,y-10+i*6,x+10,y-5+i*6,x,y+i*6,x-10,y-5+i*6),fill=color,width=self.pt(1.5))
        elif name=='System':
            self.rect(x-7,y-7,x+7,y+7,outline=color,width=self.pt(2)); self.rect(x-3,y-3,x+3,y+3,outline=color); 
            for d in (-5,0,5):
                self.line((x+d,y-11,x+d,y-7),fill=color,width=self.pt(1)); self.line((x+d,y+7,x+d,y+11),fill=color,width=self.pt(1)); self.line((x-11,y+d,x-7,y+d),fill=color,width=self.pt(1)); self.line((x+7,y+d,x+11,y+d),fill=color,width=self.pt(1))
        else:
            self.rect(x-8,y-10,x+8,y+10,outline=color,width=self.pt(2))
            for d in (-4,1,6): self.line((x-4,y+d,x+4,y+d),fill=color,width=self.pt(1))

    def navigate(self,page):
        self.page=page; self._focused=None; self._hovered=None
        if page=='Logs': self.refresh_logs()
        self.invalidate()

    def header(self,title,sub):
        self.txt(280,36,'LIBRARY  /  '+self.page.upper(),12,'#b194c5',True)
        self.txt(280,77,title,34,FG,True)
        self.txt(281,115,sub,16,MUTED,limit=1100)

    def card(self,x,y,w,h,title=None,caption=None):
        self.roundbox(x,y,w,h,PANEL,BORDER,15)
        if title: self.txt(x+22,y+30,title,21,FG,True,limit=w-44)
        if caption: self.txt(x+22,y+57,caption,14,MUTED,limit=w-44)



    def paint(self):
        self._paint_job=None
        if not self.window.winfo_exists(): return
        c=self.canvas; c.delete('all'); self._regions=[]
        self.rect(0,0,1440,850,fill=BG,outline='')
        self.rect(0,0,246,850,fill='#180f29',outline='')
        self.line((246,0,246,850),fill='#352344',width=1)
        self.txt(27,43,'WORKSPACE',12,'#9580ae',True)
        nav=[('Home','Play'),('Graphics','Graphics'),('Controls','Controls'),('Shader cache','Shader cache'),('System','System'),('Logs','Logs & support')]
        for i,(name,label) in enumerate(nav):
            yy=62+i*63+(28 if i>=3 else 0)
            if i==3: self.txt(27,yy-14,'MAINTENANCE',12,'#9580ae',True)
            active=self.page==name; hover=self._hovered=='nav_'+name
            if active or hover: self.roundbox(15,yy,216,49,'#342046' if active else '#251936','',12)
            if active: self.gradient(15,yy+9,4,31,2)
            self.icon_draw(name,39,yy+24,'#ff8ba7' if active else '#ad9bbf')
            self.txt(62,yy+24,label,17,FG if active else MUTED,active)
            self.area('nav_'+name,(15,yy,231,yy+49),lambda p=name:self.navigate(p))
        self.roundbox(15,672,216,120,'#20152f','#3b2850',13)
        self.txt(30,698,'LOCAL WORKSPACE',12,'#81d8bb',True)
        self.txt(30,727,'Settings stay on this PC.',14,MUTED,limit=190)
        self.txt(30,751,'Diagnostics are local.',14,MUTED,limit=190)
        self.txt(30,775,'FOXHOUND  /  2026',11,'#9c83b5',True)
        free=not(self.busy or self.fsr_downloading)
        if self.page=='Home': self.home(free)
        elif self.page=='Graphics': self.graphics(free)
        elif self.page=='Controls': self.input_page(free)
        elif self.page=='Shader cache': self.cache_page(free)
        elif self.page=='System': self.system_page(free)
        else: self.logs_page(free)
        if self.page!='Home': self.footer(free)
        else:
            self.line((280,782,1404,782),fill=BORDER)
            self.txt(280,808,self.detail.get('text',''),14,MUTED,limit=850)
            self.txt(1404,808,'UMBRA  /  LOCAL BUILD',12,'#a28db9',True,anchor='e')
        c.move('all',0,self.pt(64))
        self._regions=[(n,(b[0],b[1]+64,b[2],b[3]+64),cmd,en) for n,b,cmd,en in self._regions]
        self.titlebar()
        c.scale('all',0,0,self.sx/self.s,self.sy/self.s)

    def titlebar(self):
        self.gradient(0,0,1440,64,0,(32,17,49),(51,20,48))
        self.line((0,63,1440,63),fill='#573052')
        # Original supplied logo, embedded in the single Python file.
        if 'title' not in self._logo_cache: self._logo_cache['title']=self.icon.subsample(2,2)
        self.canvas.create_image(self.pt(41),self.pt(32),image=self._logo_cache['title'])
        self.txt(78,25,'U M B R A',23,FG,True)
        self.txt(79,46,'FOXHOUND  /  LAUNCHER',10,'#c29abf',True)
        self.line((273,14,273,50),fill='#65416b')
        self.roundbox(293,19,117,26,'#382239','#9c6952',13)
        self.txt(351,32,'TEST BUILD',12,'#ffc47d',True,anchor='center')
        self.txt(427,32,'Development runtime',14,MUTED)
        for name,x,fn in [('min',1284,self.minimize),('max',1336,self.maximize),('close',1388,self.close)]:
            if self._hovered==name: self.rect(x,0,x+52,63,fill='#a83254' if name=='close' else '#483052',outline='')
            cx=x+26; cy=32
            if name=='min': self.line((cx-7,cy+3,cx+7,cy+3),fill=FG,width=max(1,self.pt(1.4)))
            elif name=='max':
                if self._maximized: self.rect(cx-3,cy-8,cx+8,cy+3,outline=FG); self.rect(cx-7,cy-4,cx+4,cy+7,outline=FG,fill='#331430')
                else: self.rect(cx-6,cy-6,cx+6,cy+6,outline=FG,width=max(1,self.pt(1.3)))
            else:
                self.line((cx-6,cy-6,cx+6,cy+6),fill=FG,width=max(1,self.pt(1.4))); self.line((cx+6,cy-6,cx-6,cy+6),fill=FG,width=max(1,self.pt(1.4)))
            self.area(name,(x,0,x+52,63),fn)

    def home(self,free):
        self.header('Grand Theft Auto VI','Choose your console profile and launch your local installation.')
        self.card(280,146,704,217,'Game installation','Local executable and runtime readiness')
        self.roundbox(302,226,660,57,'#180f2a',BORDER,10)
        self.txt(316,244,self.game.name if self.game else 'No game selected',19,FG,True,limit=632)
        self.txt(316,267,str(self.game.parent) if self.game else 'Choose the game executable (.exe)',13,MUTED,limit=632)
        self.button('browse',302,299,160,43,'Browse files',self.select_game,free)
        self.button('gamefolder',473,299,160,43,'Open folder',lambda:self.open_path(self.game.parent),bool(self.game and self.game.parent.is_dir()))
        ready=RUNTIME.is_file() and PLAY_SCRIPT.is_file()
        self.txt(962,320,'Runtime ready' if ready else 'Runtime missing',14,'#75dfb5' if ready else '#ffad94',True,anchor='e')
        self.card(280,380,704,340,'Game settings','Native console rendering. No custom display overrides.')
        self.toggle('ray',302,472,660,'Ray traced indirect light','Existing runtime BVH builder setting',self.ray_tracing,free)
        self.line((302,516,962,516),fill=BORDER)
        self.txt(302,543,'CONSOLE PROFILE',13,MUTED,True)
        for i,(key,label) in enumerate(CONSOLE_PROFILES.items()):
            x=302+i*335
            self.button(key,x,565,325,49,label,lambda k=key:self.select_console(k),free,primary=key==self.console)
        self.field('input',302,644,660,'INPUT BACKEND',self.input_mode,('Emulated','Native keyboard (TEST)'),self.input_select)
        self.card(1001,146,403,574)
        phase=self.phase.get('text','Ready to Launch')
        if free and phase=='Ready to Launch':
            if self.gpu_pending: phase='Detecting hardware'
            elif not self.game: phase='Select game files'
            elif not ready: phase='Runtime missing'
        ok=free and ready and bool(self.game and self.game.is_file()) and not self.gpu_pending
        self.canvas.create_oval(self.pt(1023),self.pt(171),self.pt(1035),self.pt(183),fill='#68dfb1' if ok else '#ffb879',outline='')
        self.txt(1046,177,phase,19,FG,True,limit=332)
        self.button('launch',1023,207,359,72,'▶  '+self.go.get('text','Launch Game'),self.start,free and self.enabled(self.go) and not self.gpu_pending,True)
        self.roundbox(1023,295,359,110,'#180f29',BORDER,12)
        self.txt(1040,318,'GRAPHICS ADAPTER',12,MUTED,True)
        self.txt(1040,350,self.gpu[0],21,FG,True,limit=325)
        self.txt(1040,380,self.gpu[1]+'  /  detected hardware',13,MUTED)
        for i,(label,value) in enumerate((('PHYSICAL RAM',self.hardware.get('ram','—')),('FREE VIRTUAL',self.hardware.get('virtual','—')))):
            x=1023+i*185
            self.roundbox(x,419,174,96,'#180f29',BORDER,12)
            self.txt(x+14,442,label,12,MUTED,True)
            self.txt(x+14,477,value,23,FG,True,limit=146)
        self.roundbox(1023,530,359,82,'#180f29',BORDER,12)
        self.txt(1040,553,'SHADER CACHE',12,MUTED,True)
        self.txt(1040,584,'Automatic preparation',19,FG,True)
        self.button('cachequick',1023,629,359,43,'Manage shader cache',lambda:self.navigate('Shader cache'))
        if not free:
            val=min(3,max(0,self.progress.get('value',0)))
            self.roundbox(1023,689,359,5,'#422b58','',2)
            if val: self.gradient(1023,689,359*val/3,5,2)

    def graphics(self,free):
        self.header('Graphics','Hardware-aware features and native console rendering.')
        self.card(280,154,548,272,'Console rendering','Display overrides are disabled to preserve the intended UI.')
        self.txt(302,248,CONSOLE_PROFILES[self.console],26,FG,True)
        self.txt(302,283,'Original profile output and render scale',16,MUTED)
        for i,(key,label) in enumerate(CONSOLE_PROFILES.items()):
            self.button('gfx_'+key,302+i*255,329,242,49,label,lambda k=key:self.select_console(k),free,primary=key==self.console)
        self.card(844,154,560,272,'Graphics adapter','Detected from your computer; no hardcoded GPU model.')
        self.field('gpu',866,238,516,'Selected GPU',self.gpu_var,[g[0] for g in self.gpus],self.gpu_select,self.select_gpu)
        self.txt(866,337,self.gpu_status.get('text',''),14,MUTED,limit=516)
        self.txt(866,370,'Adapter selection controls launcher options, not runtime GPU routing.',13,MUTED,limit=516)
        self.card(280,443,1124,255,'Rendering features','Experimental options use existing runtime flags; results may vary.')
        self.toggle('ray',302,533,510,'Ray traced indirect light','Existing BVH builder option',self.ray_tracing,free)
        self.line((302,581,1382,581),fill=BORDER)
        if self.gpu[1]=='AMD':
            self.toggle('fsr',302,621,650,'FSR 4 + Frame Generation' if self.console=='series-x' else 'FSR 3 Frame Generation',self.fsr_status.get('text',''),self.fsr_framegen,self.enabled(self.fsr_check))
            self.button('download',1084,603,298,43,'Install official AMD DLLs',self.download_fsr,self.enabled(self.fsr_download))
        elif self.gpu[1]=='NVIDIA':
            self.toggle('dlss',302,621,510,'NVIDIA DLSS','Requires supported RTX and local Streamline files',self.dlss,self.enabled(self.dlss_check))
            self.toggle('fg',866,621,516,'Frame Generation','Requires supported GPU and local dependencies',self.nvidia_fg,self.enabled(self.nvidia_fg_check))
        else: self.txt(302,624,'No verified vendor-specific features available.',17,MUTED)

    def input_page(self,free):
        self.header('Controls','Choose your input backend and manage existing key bindings.')
        self.card(280,154,1124,250,'Input mode','The native keyboard backend is experimental.')
        self.field('input',302,245,480,'Input backend',self.input_mode,('Emulated','Native keyboard (TEST)'),self.input_select)
        self.txt(302,340,'Emulated input uses the current mapping. Native keyboard mode may have incomplete bindings.',16,MUTED,limit=1040)
        self.card(280,422,1124,254,'Key bindings','Open the existing UMBRA controls editor; no mapping logic has been replaced.')
        self.txt(302,529,'Keyboard and controller configuration',25,FG,True)
        self.button('map',302,580,230,52,'Open controls editor',self.show_controls,free)

    def cache_page(self,free):
        self.header('Shader cache','Inspect, prepare or reset the runtime shader cache without guessing its location.')
        self.card(280,154,1124,175,'Cache location','The active path is obtained from the runtime configuration.')
        p,exists=self.cache_info if self.cache_info else (None,False)
        self.txt(302,243,str(p) if p else 'Not inspected yet',19,FG,True,limit=840)
        self.txt(302,278,('Directory exists' if exists else 'Directory does not exist') if p else 'Inspect to resolve the current game cache.',15,MUTED)
        self.button('inspect',1195,230,187,48,'Inspect cache',lambda:self.inspect_cache('inspect'),free and not self.gpu_pending)
        self.card(280,348,548,314,'Prepare shaders','Build the cache and warm used pipelines without launching the game.')
        self.txt(302,448,'01  Validate existing cache',17,FG)
        self.txt(302,481,'02  Generate missing shaders',17,FG)
        self.txt(302,514,'03  Warm used pipelines',17,FG)
        self.button('warm',302,586,260,48,'Prepare shaders',lambda:self.start(True),free and not self.gpu_pending,True)
        self.card(844,348,560,314,'Clear shader cache','Move the active shader folder aside instead of deleting it forever.')
        self.txt(866,448,'A dated backup is kept beside the cache.',17,FG)
        self.txt(866,481,'The next launch may need to recompile shaders.',16,MUTED)
        self.txt(866,514,'Game files and saves are not modified.',16,MUTED)
        self.button('clear',866,586,242,48,'Clear shader cache',lambda:self.inspect_cache('clear'),free and not self.gpu_pending)
        self.button('cachefolder',1120,586,262,48,'Open cache parent',lambda:self.open_path(p.parent),bool(p and p.parent.is_dir()))
        self.txt(282,690,'Cache operations are blocked while a runtime process is detected.',14,MUTED)

    def system_page(self,free):
        self.header('System','Live hardware inventory and local installation checks. No estimated FPS.')
        self.card(280,154,548,257,'Hardware','Detected using Windows system information.')
        hw=self.hardware
        for i,(label,val) in enumerate((('CPU',hw.get('cpu','Detecting…' if self._system_pending else 'Unavailable')),('GPU',self.gpu[0]),('Physical RAM',hw.get('ram','Unavailable')),('Free virtual memory',hw.get('virtual','Unavailable')))):
            yy=242+i*43; self.txt(302,yy,label,14,MUTED); self.txt(460,yy,val,17,FG,True,limit=345)
        self.card(844,154,560,257,'Pre-flight checks','File availability and free space; not a compatibility guarantee.')
        checks=[('Runtime binary',RUNTIME.is_file()),('Launch script',PLAY_SCRIPT.is_file()),('Selected executable',bool(self.game and self.game.is_file())),('Shader source',bool(self.game and self.game.with_name('shaders.rpf').is_file()))]
        for i,(label,ok) in enumerate(checks):
            yy=242+i*43; self.txt(866,yy,label,17,FG); self.txt(1380,yy,'FOUND' if ok else 'MISSING',13,'#a8e3c9' if ok else '#ffadac',True,anchor='e')
        self.card(280,430,1124,244,'Storage & dependencies','Free space on the project volume and GPU-specific local files.')
        try: free_disk=f'{shutil.disk_usage(ROOT).free/1024**3:.1f} GiB free'
        except OSError: free_disk='Unavailable'
        self.txt(302,518,'Project volume',15,MUTED); self.txt(302,552,free_disk,29,FG,True)
        self.txt(775,518,'GPU dependencies',15,MUTED)
        dep=self.fsr_status.get('text','') if self.gpu[1]=='AMD' else ('Streamline files present' if nvidia_dependencies()[0] else 'Streamline files missing') if self.gpu[1]=='NVIDIA' else 'Not available'
        self.txt(775,552,dep,22,FG,True,limit=590)
        self.button('rescan',302,603,200,43,'Rescan hardware',self.rescan,free and not self._system_pending and not self.gpu_pending)
        self.button('rootfolder',515,603,214,43,'Open project folder',lambda:self.open_path(ROOT))

    def logs_page(self,free):
        self.header('Logs & support','Find runtime logs and export diagnostics locally. Nothing is uploaded.')
        self.card(280,154,1124,478,'Recent sessions','Latest local logs, sorted by modification time.')
        if not self._log_entries: self.txt(302,285,'No logs found in the current launcher log folder.',19,MUTED)
        for i,p in enumerate(self._log_entries[:6]):
            yy=240+i*57
            if i%2==0: self.roundbox(302,yy-18,1080,47,'#221e35','',7)
            self.txt(316,yy+4,p.name,17,FG,True,limit=700)
            try: size=f'{p.stat().st_size/1024:.0f} KiB'
            except OSError: size='—'
            self.txt(1112,yy+4,size,14,MUTED,anchor='e')
            self.button('log_'+str(i),1248,yy-14,116,36,'Open',lambda q=p:self.open_path(q))
        self.button('refreshlogs',302,650,150,44,'Refresh',self.refresh_logs)
        self.button('logfolder',464,650,190,44,'Open log folder',self.open_logs)
        self.button('export',1114,650,290,44,'Export latest diagnostics',self.export_diagnostics,bool(self._log_entries))

    def footer(self,free):
        self.roundbox(270,738,1134,91,'#211b32',BORDER,15)
        phase=self.phase.get('text','Ready to Launch')
        if free and phase=='Ready to Launch':
            if self.gpu_pending: phase='Detecting GPU…'
            elif not self.game: phase='Select your game installation'
            elif not RUNTIME.is_file(): phase='Runtime not built'
        self.txt(295,766,phase,22,FG,True,limit=700)
        self.txt(295,794,self.detail.get('text',''),14,MUTED,limit=700)
        if not free:
            val=min(3,max(0,self.progress.get('value',0)))
            self.rect(295,812,1000,815,fill='#393149',outline='')
            if val: self.rect(295,812,295+705*val/3,815,fill=ACCENT,outline='')
        self.button('launch',1113,753,274,61,'▶  '+self.go.get('text','Launch Game'),self.start,free and self.enabled(self.go),True)

    def click(self,event):
        self.canvas.focus_set()
        name,cmd,enabled=self.hit(event)
        if name:
            self._focused=None
            if enabled: cmd()
            self.invalidate()
        elif event.y/self.sy<64 and event.x/self.sx<1284 and not self._maximized:
            self._drag=(event.x_root-self.window.winfo_x(),event.y_root-self.window.winfo_y())

    def open_path(self,path):
        try:
            if not path.exists(): raise OSError('Path does not exist: '+str(path))
            if os.name=='nt': os.startfile(str(path))
            else: subprocess.Popen(['xdg-open',str(path)])
        except OSError as exc: messagebox.showerror('UMBRA',str(exc),parent=self.window)

    def scan_system(self):
        if self._system_pending: return
        self._system_pending=True
        def worker():
            data={}
            if os.name=='nt':
                try:
                    script="[Console]::OutputEncoding=[System.Text.Encoding]::UTF8; $c=Get-CimInstance Win32_Processor; $o=Get-CimInstance Win32_OperatingSystem; $s=Get-CimInstance Win32_ComputerSystem; [pscustomobject]@{cpu=($c.Name -join ', '); ram=$s.TotalPhysicalMemory; virtual=$o.FreeVirtualMemory}|ConvertTo-Json -Compress"
                    r=subprocess.run([POWER_SHELL,'-NoProfile','-NonInteractive','-Command',script],capture_output=True,encoding='utf-8',errors='replace',timeout=15,creationflags=NO_WINDOW,check=True)
                    d=json.loads(r.stdout.lstrip('\ufeff')); data={'cpu':str(d['cpu']).strip(),'ram':f"{int(d['ram'])/1024**3:.1f} GiB",'virtual':f"{int(d['virtual'])/1024**2:.1f} GiB"}
                except (OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError): pass
            self.events.put(('system',data))
        threading.Thread(target=worker,daemon=True).start()

    def rescan(self):
        if self.busy or self.fsr_downloading: return
        self.gpu_pending=True; self.refresh_gpu_features(); self.scan_system(); self.invalidate()
        threading.Thread(target=lambda:self.events.put(('gpu_detected',detect_gpus())),daemon=True).start()

    def unlock(self):
        self.go.configure(state='normal',text='Launch Game')
        self.choose.configure(state='normal'); self.controls.configure(state='normal'); self.input_select.configure(state='readonly')
        self.refresh_resolution()

    def ensure_runtime_idle(self):
        if os.name!='nt': raise RuntimeError('Cache maintenance requires Windows.')
        script="$ErrorActionPreference='Stop'; try { if (Get-Process | Where-Object { $_.ProcessName -eq 'victory' }) { exit 10 }; exit 0 } catch { exit 20 }"
        result=subprocess.run([POWER_SHELL,'-NoProfile','-NonInteractive','-Command',script],capture_output=True,timeout=15,creationflags=NO_WINDOW)
        if result.returncode==10: raise RuntimeError('Close the running runtime before changing the shader cache.')
        if result.returncode!=0: raise RuntimeError('Could not verify whether the runtime is running.')

    def inspect_cache(self,action):
        if self.busy or self.fsr_downloading: return
        if self.gpu_pending or not self.game or not self.game.is_file() or not RUNTIME.is_file() or not PLAY_SCRIPT.is_file():
            messagebox.showerror('UMBRA','Select a valid game executable and build the runtime first.',parent=self.window); return
        fsr_requested=fsr_supported(self.console,self.gpu[1]) and self.fsr_framegen.get()
        try: resolution=self.launch_options(fsr_requested)
        except (OSError,ValueError) as exc: self.show_error(str(exc)); return
        exe=self.game.resolve(); self.busy=True; self.cancelled.clear(); self.go.configure(state='disabled'); self.refresh_resolution()
        self.phase.configure(text='Inspecting shader cache'); self.detail.configure(text='Resolving active cache location…')
        def worker():
            try:
                if action=='clear': self.ensure_runtime_idle()
                p,_=shader_configuration(self.effective_environment(exe,resolution))
                if p.name.lower()!='shaders' or p.parent==p: raise RuntimeError('Unexpected shader cache path; operation refused.')
                self.events.put(('cache_found',(p,p.is_dir()),action))
            except Exception as exc: self.events.put(('error',str(exc)))
        threading.Thread(target=worker,daemon=True).start()

    def confirm_clear(self,p):
        self.phase.configure(text='Ready to Launch'); self.detail.configure(text='Shader cache location resolved.')
        if not p.is_dir():
            messagebox.showinfo('Shader cache','No active shader cache directory exists.',parent=self.window); return
        if not messagebox.askyesno('Clear shader cache',f'Move this directory to a dated backup?\n\n{p}\n\nThe next launch may take longer. The backup is not deleted.',parent=self.window): return
        try:
            self.ensure_runtime_idle()
            if p.is_symlink() or (hasattr(p, 'is_junction') and p.is_junction()) or p.resolve()!=p or p.name.lower()!='shaders': raise ValueError('Unexpected cache directory.')
            if self.game and (p==self.game.parent.resolve() or p in self.game.parent.resolve().parents or self.game.parent.resolve() in p.parents): raise ValueError('Cache overlaps the game installation.')
            backup=p.with_name('shaders.backup-'+datetime.now().strftime('%Y%m%d-%H%M%S-%f'))
            p.rename(backup)
            self.cache_info=(p,False); self.detail.configure(text='Shader cache cleared. Backup retained.')
            messagebox.showinfo('Shader cache',f'Cache moved to:\n{backup}',parent=self.window)
        except (OSError,ValueError,RuntimeError,subprocess.SubprocessError) as exc: self.show_error(str(exc))

    def refresh_logs(self):
        folder=LOCAL/'logs'
        try: self._log_entries=sorted((p for p in folder.glob('*.log') if p.is_file()),key=lambda p:p.stat().st_mtime,reverse=True)
        except OSError: self._log_entries=[]
        self.invalidate()

    def open_logs(self):
        try: (LOCAL/'logs').mkdir(parents=True,exist_ok=True); self.open_path(LOCAL/'logs')
        except OSError as exc: messagebox.showerror('UMBRA',str(exc),parent=self.window)

    def export_diagnostics(self):
        dest=filedialog.asksaveasfilename(parent=self.window,title='Export diagnostics',defaultextension='.zip',filetypes=[('ZIP archive','*.zip')],initialfile='umbra-diagnostics.zip')
        if not dest: return
        if not messagebox.askyesno('Export diagnostics','Logs can contain local paths and system information. Review the ZIP before sharing it. Continue?',parent=self.window): return
        try:
            with zipfile.ZipFile(dest,'w',zipfile.ZIP_DEFLATED) as z:
                for p in self._log_entries[:3]: z.write(p,p.name)
                z.writestr('system.json',json.dumps({'hardware':self.hardware,'gpu':self.gpu,'console':self.console,'ray_tracing':self.ray_tracing.get()},indent=2))
            messagebox.showinfo('UMBRA','Diagnostics saved locally.',parent=self.window)
        except OSError as exc: messagebox.showerror('UMBRA',str(exc),parent=self.window)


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


    def invalidate(self):
        if self._paint_job is None:
            self._paint_job=self.window.after_idle(self.paint)


    def pt(self,x): return round(x*self.s)


    def font(self,size,bold=False):
        key=(self.pt(size),bold)
        if key not in self._fonts:
            self._fonts[key]=tkfont.Font(root=self.window,family=UI_FONT,size=-max(8,key[0]),weight='bold' if bold else 'normal')
        return self._fonts[key]


    def txt(self,x,y,text,size=18,color='#f8f0fa',bold=False,anchor='w',limit=None):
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


    def enabled(self,control): return control.get('state')!='disabled'


    def menu(self,box,var,values,callback=None):
        menu=tk.Menu(self.window,tearoff=0,bg='#291c3e',fg=FG,activebackground=ACCENT,
                     activeforeground=ACCENT_INK,bd=1,font=self.font(18))
        for value in values:
            def select(v=value):
                var.set(v)
                if callback: callback()
                self.invalidate()
            menu.add_command(label=value,command=select)
        try: menu.tk_popup(self.canvas.winfo_rootx()+round(box[0]*self.sx),self.canvas.winfo_rooty()+round((box[3]+64)*self.sy))
        finally: menu.grab_release()


    def hit(self,event):
        x,y=event.x/self.sx,event.y/self.sy
        for name,b,cmd,enabled in reversed(self._regions):
            if b[0]<=x<=b[2] and b[1]<=y<=b[3]: return name,cmd,enabled
        return None,None,False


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
            self.cache_info=None
            self.fsr_framegen.set(False); self.dlss.set(False); self.nvidia_fg.set(False)
            self.refresh_resolution(); self.refresh_header()


    def refresh_header(self): self.invalidate()


    def refresh_console_buttons(self):
        for b in self.console_buttons.values(): b.configure(state='disabled' if self.busy or self.fsr_downloading else 'normal')


    def refresh_gpu_features(self):
        vendor=self.gpu[1]; free=not(self.busy or self.fsr_downloading or self.gpu_pending)
        self.gpu_select.configure(state='readonly' if free and self.gpus else 'disabled')
        fsr_ok=fsr_supported(self.console,vendor)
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
        self.gpu_status.configure(text=((('Series X: FSR 4 + FG (experimental).' if fsr_ok else 'Series X FSR unavailable.') if self.console=='series-x' else 'Series S: FSR 3 Frame Generation.') if vendor=='AMD' else
            ('Streamline DLLs found; runtime support is unverified.' if folder else 'Streamline/NGX DLLs missing.') if vendor=='NVIDIA' else 'No verified GPU-specific dependencies.'))


    def refresh_resolution(self):
        # Historical method name retained for existing backend callbacks.
        self.refresh_gpu_features()
        self.refresh_console_buttons()
        self.invalidate()



    def select_console(self, profile):
        if self.busy or self.fsr_downloading or profile not in CONSOLE_PROFILES:
            return
        self.console = profile
        self.cache_info = None
        self.refresh_console_buttons()
        self.refresh_resolution()
        try:
            LOCAL.mkdir(parents=True, exist_ok=True)
            (LOCAL / "last-console.txt").write_text(profile, encoding="utf-8")
        except OSError as error:
            messagebox.showwarning(
                "UMBRA", f"Console profile selected, but could not be saved.\n{error}",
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
        if self.busy or self.fsr_downloading: return
        selected = filedialog.askopenfilename(
            parent=self.window, title="Select game executable", filetypes=[("Windows executable", "*.exe")],
            initialdir=str(self.game.parent) if self.game else None,
        )
        if selected:
            self.game = Path(selected)
            self.cache_info = None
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


    def launch_options(self, fsr_requested):
        resolution = native_display_environment(self.console)
        resolution["UMBRA_INPUT_MODE"] = "real" if self.input_mode.get() == "Native keyboard (TEST)" else "emulated"
        resolution["VICTORY_BVH_BUILDER"] = "1" if self.ray_tracing.get() else "0"
        vendor = self.gpu[1]
        resolution["VICTORY_FSR_FRAMEGEN"] = "1" if fsr_requested else "0"
        resolution["UMBRA_FSR_SERIES_X"] = "1" if fsr_requested and self.console == "series-x" else "0"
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
        return resolution

    def start(self, maintenance=False):
        if self.busy or self.fsr_downloading:
            return
        if self.gpu_pending:
            messagebox.showinfo("UMBRA", "GPU detection is still in progress.", parent=self.window)
            return
        fsr_requested = fsr_supported(self.console, self.gpu[1]) and self.fsr_framegen.get()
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
        if not self.game or not self.game.is_file():
            return
        try:
            exe = self.game.resolve(strict=True)
            sources = shader_sources(exe)
            LOCAL.mkdir(parents=True, exist_ok=True)
            (LOCAL / "last-title.txt").write_text(str(exe), encoding="utf-8")
            resolution = self.launch_options(fsr_requested)
            (LOCAL / "resolution.json").write_text(json.dumps({"ray_tracing": self.ray_tracing.get()}), encoding="utf-8")
        except (OSError, ValueError) as error:
            self.show_error(str(error))
            return
        self.cancelled.clear()
        self.maintenance = maintenance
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
        threading.Thread(target=self.prepare, args=(exe, sources, self.console, resolution, maintenance), daemon=True).start()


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


    def effective_environment(self, exe, resolution):
        environment = game_environment(exe)
        environment.pop("VICTORY_WINDOW_MAX", None)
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
        return environment

    def prepare(self, exe, sources, console, resolution, maintenance=False):
        try:
            logs = LOCAL / "logs"
            logs.mkdir(parents=True, exist_ok=True)
            session = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
            warm_log = logs / f"prepare-{session}.log"
            environment = self.effective_environment(exe, resolution)
            if maintenance:
                self.ensure_runtime_idle()
            cache, shader_key = shader_configuration(environment)
            cache = cache.resolve()
            inputs = shader_cache.identity(RUNTIME, sources, cache, shader_key)
            total = shader_cache.ready(LOCAL, cache, inputs) if cache.is_dir() else None
            if self.cancelled.is_set():
                return
            if total is not None and maintenance:
                self.warm_pipelines(environment, logs / f"pipelines-{session}.log", strict=True)
            elif total is not None:
                self.events.put(("phase", "Launching game", "The shader cache is ready.", 2))
            else:
                self.generate_shaders(sources, environment, cache, shader_key, inputs, warm_log)
                if self.cancelled.is_set():
                    return
                pipeline_log = logs / f"pipelines-{session}.log"
                self.warm_pipelines(environment, pipeline_log, strict=maintenance)
                if self.cancelled.is_set():
                    return
                self.events.put(("phase", "Launching game", "The HUD will appear in the game window.", 2))
            if maintenance:
                if not self.cancelled.is_set():
                    self.events.put(("maintenance_done", "Shader and pipeline preparation finished."))
                return
            game_log = logs / f"game-{session}.log"
            with game_log.open("wb") as output:
                if environment.get("UMBRA_LAUNCH_PROFILE_ACTIVE") == "blackshift":
                    from launch_profile import snapshot
                    record = "UMBRA launch profile blackshift: " + json.dumps(snapshot(environment), sort_keys=True)
                    output.write((record + "\n").encode("utf-8"))
                    output.flush()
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
        except (OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError) as error:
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


    def warm_pipelines(self, environment, log, strict=False):
        self.events.put(("phase", "Preparing pipelines", "Looking for previously used pipelines…", 1))

        def pipeline_line(line):
            if match := PIPELINES.search(line):
                count = int(match[1])
                self.events.put(("detail", f"{count:,} pipelines waiting to be prepared.".replace(",", " ")))

        result = self.run_stage(
            [str(RUNTIME), "warm", "--used", "--jobs", "2"], environment, log, pipeline_line,
        )

        if strict and result != 0 and not self.cancelled.is_set():
            raise RuntimeError(f"Pipeline preparation failed. See {log}")

    def show_error(self, detail):
        self.busy = False
        self.maintenance = False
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
            if action == "system":
                self.hardware = payload[0]
                self._system_pending = False
                self.invalidate()
            elif action == "cache_found":
                self.busy = False
                self.unlock()
                self.cache_info = payload[0]
                self.phase.configure(text="Ready to Launch")
                self.detail.configure(text="Shader cache location resolved.")
                self.invalidate()
                if payload[1] == "clear": self.confirm_clear(payload[0][0])
            elif action == "maintenance_done":
                self.busy = False
                self.maintenance = False
                self.unlock()
                self.phase.configure(text="Ready to Launch")
                self.detail.configure(text=payload[0])
                self.progress.configure(value=0)
                self.cache_info = None
                self.refresh_logs()
            elif action == "gpu_detected":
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
            "UMBRA", "Cancel the current operation?", parent=self.window,
        ):
            return
        self.cancelled.set()
        with self.proc_lock:
            if self.process is not None:
                cancel_tree(self.process)
        self.window.destroy()


def main():
    window = tk.Tk()
    Launcher(window)
    window.mainloop()


if __name__ == "__main__":
    main()
