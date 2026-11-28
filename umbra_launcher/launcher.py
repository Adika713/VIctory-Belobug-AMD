"""UMBRA Foxhound launcher."""
from __future__ import annotations

import base64
import hashlib
import hmac
import struct
import urllib.parse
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

BG = "#100f20"
PANEL = "#1c1a30"
BORDER = "#383149"
FG = "#faf2f8"
MUTED = "#aaa4bd"
ACCENT = "#ff9b9a"
ACCENT_INK = "#271326"
ACCENT_HOVER = "#ffb9b1"
FIELD = "#27233c"
TRACK = "#302a43"
HERO = "#17142a"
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


# Official, version-pinned packages. No system or title DLLs are modified.
AGILITY_VERSION = '1.620.2'
# Pinned by Neptune's xtask/src/agility.rs against the NuGet catalog SHA-512.
AGILITY_SHA512 = ('d683ff7f5726906c3f43d299f6cdd4b1cad22f8329ccd27b3492d0a1413d9904'
                  '102b8d543419bec3b3545c86bf49f6a500ebf42d95c999aa0969e5d693032735')
DXC_VERSION = '1.9.2609.5'
DLL_BACKUPS = ROOT / 'umbra_dll_backups'
DLL_STAGING = ROOT / 'dependencies' / 'verified'
AGILITY_DLLS = ('D3D12Core.dll', 'd3d12SDKLayers.dll')
DXC_DLLS = ('dxcompiler.dll', 'dxil.dll')
MAX_PACKAGE = 1024 * 1024 * 1024
MAX_DLL = 256 * 1024 * 1024


def file_hash(path, algorithm='sha256'):
    digest = hashlib.new(algorithm)
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def atomic_json(path, data):
    path = Path(path)
    temp = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent,
                                         prefix='.manifest-', delete=False) as stream:
            temp = Path(stream.name)
            json.dump(data, stream, indent=2, ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        if temp is not None: temp.unlink(missing_ok=True)


def atomic_verified_copy(source, target, expected):
    if file_hash(source) != expected:
        raise ValueError(f'SHA-256 mismatch: {source}')
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, prefix='.umbra-dll-', delete=False) as stream:
        temp = Path(stream.name)
    try:
        shutil.copy2(source, temp)
        if file_hash(temp) != expected:
            raise ValueError(f'Copied file failed SHA-256: {target.name}')
        with temp.open('r+b') as stream:
            os.fsync(stream.fileno())
        os.replace(temp, target)
        if file_hash(target) != expected:
            raise ValueError(f'Installed file failed SHA-256: {target.name}')
    finally:
        temp.unlink(missing_ok=True)


def pe_x64(path):
    # Minimal PE reader, also used to inspect executable SDK data exports.
    data = Path(path).read_bytes()
    def u16(o): return struct.unpack_from('<H', data, o)[0]
    def u32(o): return struct.unpack_from('<I', data, o)[0]
    def u64(o): return struct.unpack_from('<Q', data, o)[0]
    if data[:2] != b'MZ': raise ValueError(f'Not a PE image: {path.name}')
    pe = u32(0x3c)
    if data[pe:pe+4] != b'PE\0\0' or u16(pe+4) != 0x8664 or u16(pe+24) != 0x20b:
        raise ValueError(f'Not an x64 PE image: {path.name}')
    optional = pe+24
    sections = optional+u16(pe+20)
    def offset(rva):
        for i in range(u16(pe+6)):
            s = sections+40*i
            va, size, raw = u32(s+12), u32(s+16), u32(s+20)
            if va <= rva < va+size and raw+rva-va < len(data):
                return raw+rva-va
        raise ValueError('PE RVA is outside file-backed sections.')
    def cstring(o):
        end = data.find(b'\0', o, min(len(data), o+512))
        if end < 0: raise ValueError('Invalid PE string.')
        return data[o:end].decode('ascii')
    return data, u16, u32, u64, optional, offset, cstring


def runtime_agility_export(path=None):
    """Return (SDK version, exported relative path), or None if unsupported/unreadable."""
    try:
        data, u16, u32, u64, opt, offset, cstring = pe_x64(RUNTIME if path is None else Path(path))
        if u32(opt+108) < 1 or not u32(opt+112): return None
        export_rva, export_size = u32(opt+112), u32(opt+116)
        table = offset(export_rva)
        funcs, names, ordinals = (offset(u32(table+i)) for i in (28,32,36))
        count = u32(table+24)
        if count > 65536: return None
        found = {}
        for i in range(count):
            name = cstring(offset(u32(names+4*i)))
            if name in ('D3D12SDKVersion','D3D12SDKPath'):
                ordinal = u16(ordinals+2*i)
                if ordinal >= u32(table+20): return None
                rva = u32(funcs+4*ordinal)
                if export_rva <= rva < export_rva+export_size: return None
                found[name] = offset(rva)
        if len(found) != 2: return None
        pointer = u64(found['D3D12SDKPath'])
        return u32(found['D3D12SDKVersion']), cstring(offset(pointer-u64(opt+24)))
    except (OSError, ValueError, UnicodeError, struct.error, OverflowError):
        return None


def agility_destination():
    # Do not overwrite the active runtime with a different SDK ABI or path.
    info = runtime_agility_export()
    if info and info[0] == 620 and info[1].replace('/', '\\').lower() in ('.\\d3d12\\', 'd3d12\\'):
        return RUNTIME.parent / 'D3D12', True
    return DLL_STAGING / ('agility-' + AGILITY_VERSION), False


def nuget_url(package, version):
    name = package.lower()
    return f'https://api.nuget.org/v3-flatcontainer/{name}/{version}/{name}.{version}.nupkg'


class OfficialRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parsed = urllib.parse.urlparse(newurl)
        if parsed.scheme != 'https' or parsed.hostname not in {
            'github.com', 'codeload.github.com', 'api.nuget.org', 'globalcdn.nuget.org',
            'www.nuget.org', 'release-assets.githubusercontent.com', 'objects.githubusercontent.com'}:
            raise ValueError('Download redirected outside the official HTTPS hosts.')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def download_package(url, path, notify, cancelled, expected_sha512=None):
    req = urllib.request.Request(url, headers={'User-Agent': 'UMBRA-DependencyManager/1.0', 'Accept-Encoding': 'identity'})
    opener = urllib.request.build_opener(OfficialRedirect())
    sha256, sha512 = hashlib.sha256(), hashlib.sha512()
    with opener.open(req, timeout=60) as response, path.open('wb') as output:
        total = int(response.headers.get('Content-Length') or 0)
        if total < 0 or total > MAX_PACKAGE: raise ValueError('Invalid package size.')
        received, last = 0, -1
        while True:
            if cancelled.is_set(): raise RuntimeError('Download cancelled.')
            block = response.read(1024*1024)
            if not block: break
            received += len(block)
            if received > MAX_PACKAGE: raise ValueError('Package exceeds size limit.')
            output.write(block); sha256.update(block); sha512.update(block)
            if received//(4*1024*1024) != last:
                last = received//(4*1024*1024)
                notify(f'Downloading: {received//1048576} MB' + (f' / {total//1048576} MB' if total else ''))
    if not received or (total and received != total): raise ValueError('Incomplete package.')
    if expected_sha512 and not hmac.compare_digest(sha512.hexdigest(), expected_sha512):
        raise ValueError('Package SHA-512 does not match the pinned value. Nothing installed.')
    if file_hash(path) != sha256.hexdigest(): raise ValueError('Downloaded package SHA-256 mismatch.')
    return sha256.hexdigest()


def verify_publisher(path, publisher):
    pe_x64(path)
    env = dict(os.environ, UMBRA_VERIFY_DLL=str(path), UMBRA_VERIFY_PUBLISHER=publisher)
    script = ("$ErrorActionPreference='Stop'; $s=Get-AuthenticodeSignature -LiteralPath $env:UMBRA_VERIFY_DLL; "
              "if ($s.Status -ne 'Valid' -or !$s.SignerCertificate) { exit 1 }; "
              "$n=$s.SignerCertificate.GetNameInfo([System.Security.Cryptography.X509Certificates.X509NameType]::SimpleName,$false); "
              "if ($env:UMBRA_VERIFY_PUBLISHER -eq 'AMD') { if ($n -notmatch '^Advanced Micro Devices(?:,? Inc\\.?)?$') {exit 2} } "
              "elseif ($n -notmatch '^Microsoft (Corporation|Windows|Windows Hardware Compatibility Publisher|Windows Publisher)$') {exit 2}; exit 0")
    result = subprocess.run([POWER_SHELL, '-NoProfile', '-NonInteractive', '-Command', script],
                            env=env, capture_output=True, creationflags=NO_WINDOW, timeout=60)
    if result.returncode: raise ValueError(f'Invalid or unexpected {publisher} signature: {path.name}')


def extract_dlls(archive, stage, names, publisher, exact=None):
    with zipfile.ZipFile(archive) as z:
        for name in names:
            candidates = [i for i in z.infolist() if not i.is_dir() and i.filename.replace('\\','/').rsplit('/',1)[-1].lower() == name.lower()]
            if exact:
                candidates = [i for i in candidates if i.filename.lower() == exact[name].lower()]
            elif publisher == 'AMD':
                signed = [i for i in candidates if 'signedbin' in i.filename.lower().split('/')]
                candidates = signed or candidates
            else:
                candidates = [i for i in candidates if 'x64' in i.filename.lower().split('/')]
            if len(candidates) != 1 or not 0 < candidates[0].file_size <= MAX_DLL:
                raise ValueError(f'No unique supported DLL in package: {name}')
            # Read only known basenames; never extract archive paths.
            with z.open(candidates[0]) as src, (stage/name).open('wb') as dst:
                shutil.copyfileobj(src, dst, 1024*1024)
            verify_publisher(stage/name, publisher)
    return {name: file_hash(stage/name) for name in names}


def safe_destination(dest):
    dest = Path(dest).resolve()
    if os.name == 'nt':
        windows = Path(os.environ.get('SystemRoot', r'C:\Windows')).resolve()
        if dest == windows or windows in dest.parents:
            raise ValueError('Refusing to modify Windows system directories.')
    return dest


def dependency_records(component=None):
    if not DLL_BACKUPS.is_dir(): return []
    result = []
    for path in sorted(DLL_BACKUPS.glob('*/manifest.json'), reverse=True):
        data = json.loads(path.read_text(encoding='utf-8'))
        if component is None or data.get('component') == component:
            result.append((path, data))
    return result


def validate_record(path, data):
    names_by_component = {'agility': set(AGILITY_DLLS), 'dxc': set(DXC_DLLS), 'fsr': set(FSR_DLLS+(FSR_UPSCALER_DLL,))}
    names = names_by_component.get(data.get('component'))
    if not names or not isinstance(data.get('files'), dict) or not data['files'] or not set(data['files']) <= names:
        raise ValueError(f'Invalid backup manifest: {path}')
    dest = safe_destination(data['destination'])
    # Restore only known application/staging destinations (FSR custom folder is explicit).
    valid_dest = {'agility': { (RUNTIME.parent/'D3D12').resolve(), (DLL_STAGING/('agility-'+AGILITY_VERSION)).resolve() },
                  'dxc': {(DLL_STAGING/('dxc-'+DXC_VERSION)).resolve()}, 'fsr': {fsr_directory()}}
    if dest not in valid_dest[data['component']]:
        raise ValueError(f'Backup destination is not the currently configured dependency folder: {dest}')
    for name, entry in data['files'].items():
        for key in ('old', 'new'):
            val = entry.get(key)
            if key == 'old' and val is None: continue
            if not isinstance(val, str) or not re.fullmatch('[a-f0-9]{64}',val):
                raise ValueError(f'Invalid SHA-256 for {name}')
        if (dest/name).is_symlink(): raise ValueError(f'Refusing linked DLL: {name}')
    return dest


def restore_record(path, data, notify=lambda msg: None):
    dest = validate_record(path, data)
    # Validate all backups and current files before making any changes.
    for name, entry in data['files'].items():
        old = entry['old']; saved = path.parent/'original'/name
        if old is not None and (not saved.is_file() or file_hash(saved) != old):
            raise ValueError(f'Backup SHA-256 mismatch: {name}. Nothing restored.')
        target = dest/name
        current = file_hash(target) if target.is_file() else None
        if current not in (entry['new'], old):
            raise ValueError(f'{name} changed outside this transaction. Refusing to overwrite it.')
    data['state'] = 'restoring'; atomic_json(path, data)
    for name, entry in data['files'].items():
        old = entry['old']; target = dest/name
        notify(f'Restoring {name}…')
        if old is None: target.unlink(missing_ok=True)
        else: atomic_verified_copy(path.parent/'original'/name, target, old)
    data['state'] = 'restored'; atomic_json(path, data)


def install_transaction(component, version, dest, stage, hashes, package_sha256, source, notify, cancelled):
    dest = safe_destination(dest)
    if cancelled.is_set(): raise RuntimeError('Download cancelled.')
    DLL_BACKUPS.mkdir(parents=True, exist_ok=True)
    # No new install while an earlier transaction needs recovery.
    if any(d.get('state') in ('pending','restoring') for _,d in dependency_records()):
        raise RuntimeError('An interrupted DLL transaction must be restored first.')
    dest.mkdir(parents=True, exist_ok=True)
    if all((dest/n).is_file() and file_hash(dest/n)==h for n,h in hashes.items()):
        # Identical files are still recorded on first management, so Verify can cover them.
        latest = next((d for _,d in dependency_records(component)
                       if d.get('state') == 'installed' and d.get('destination') == str(dest)), None)
        if latest and {n:e['new'] for n,e in latest['files'].items()} == hashes:
            return None
    stamp = datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    folder = DLL_BACKUPS / (stamp+'-'+component)
    folder.mkdir(); (folder/'original').mkdir()
    data = {'schema':1,'component':component,'version':version,'destination':str(dest),
            'source':source,'package_sha256':package_sha256,'state':'pending','files':{}}
    for name, digest in hashes.items():
        target = dest/name
        if target.is_symlink() or (target.exists() and not target.is_file()):
            raise ValueError(f'Not a regular dependency file: {target}')
        old = file_hash(target) if target.is_file() else None
        if old is not None:
            atomic_verified_copy(target, folder/'original'/name, old)
        data['files'][name] = {'old':old,'new':digest}
    path = folder/'manifest.json'
    validate_record(path,data)
    if cancelled.is_set(): raise RuntimeError('Download cancelled; original files untouched.')
    atomic_json(path,data)
    try:
        for name, digest in hashes.items():
            notify(f'Installing and verifying {name}…')
            atomic_verified_copy(stage/name,dest/name,digest)
        data['state']='installed'; atomic_json(path,data)
    except BaseException as error:
        try: restore_record(path,data,notify)
        except Exception as rollback_error:
            raise RuntimeError(f'Install failed: {error}; rollback incomplete: {rollback_error}. Backup: {folder}') from error
        raise
    return folder


def install_dependency(component, notify, cancelled, ensure_idle, series_x=False):
    if component == 'agility':
        version, names, publisher = AGILITY_VERSION, AGILITY_DLLS, 'Microsoft'
        url = nuget_url('Microsoft.Direct3D.D3D12', version)
        dest, active = agility_destination()
        pinned = AGILITY_SHA512
        exact = {n:'build/native/bin/x64/'+n for n in names}
    elif component == 'dxc':
        version, names, publisher = DXC_VERSION, DXC_DLLS, 'Microsoft'
        url = nuget_url('Microsoft.Direct3D.DXC', version)
        dest, active = DLL_STAGING/('dxc-'+version), False
        pinned, exact = None, None
    elif component == 'fsr':
        version, names, publisher = '2.4.0', FSR_DLLS+(FSR_UPSCALER_DLL,), 'AMD'
        url, dest, active = FSR_SDK_URL, fsr_directory(), True
        pinned, exact = None, None
    else: raise ValueError('Unknown dependency.')
    ensure_idle()
    if component == 'agility' and active:
        staged = (DLL_STAGING / ('agility-' + version)).resolve()
        record = next(((p,d) for p,d in dependency_records('agility')
                       if d.get('state') == 'installed' and Path(d['destination']).resolve() == staged), None)
        if record:
            path, data = record
            hashes = verified_component('agility', staged, names)
            for name in names:
                verify_publisher(staged/name, 'Microsoft')
            ensure_idle()
            if agility_destination() != (dest,active):
                raise RuntimeError('Runtime SDK configuration changed. Retry.')
            folder = install_transaction(component,version,dest,staged,hashes,
                        data['package_sha256'],data['source'],notify,cancelled)
            return f'AGILITY {version}: activated from verified staging; backup: {folder or "already current"}'
    with tempfile.TemporaryDirectory(prefix='umbra-dll-') as tmp:
        stage = Path(tmp); package = stage/'package.zip'
        digest = download_package(url,package,notify,cancelled,pinned)
        notify('Verifying publisher signatures and SHA-256…')
        hashes = extract_dlls(package,stage,names,publisher,exact)
        if cancelled.is_set(): raise RuntimeError('Download cancelled.')
        ensure_idle()
        if component == 'agility' and agility_destination() != (dest,active):
            raise RuntimeError('Runtime SDK configuration changed during the download. Retry after rebuilding.')
        folder = install_transaction(component,version,dest,stage,hashes,digest,url,notify,cancelled)
    result = f'{component.upper()} {version}: '+('installed' if active else 'staged only')
    if component == 'agility' and not active: result += ' (runtime needs SDK 620 exports)'
    if component == 'dxc': result += ' (available to native indirect compiler when enabled)'
    if folder: result += f'\nBackup and SHA-256 manifest: {folder}'
    else: result += '\nFiles already match the verified package.'
    return result


def restore_dependency(component, notify, ensure_idle):
    ensure_idle()
    records = dependency_records(component)
    record = next(((p,d) for p,d in records if d.get('state') in ('pending','restoring','installed')),None)
    if not record: raise RuntimeError('No restorable backup for this component.')
    path,data = record
    restore_record(path,data,notify)
    return f'{component.upper()} restored. Backup retained: {path.parent}'


def verify_dependencies(notify, ensure_idle):
    ensure_idle()
    seen = set(); checked=0
    for path,data in dependency_records():
        if data.get('state') in ('pending','restoring'):
            raise RuntimeError(f'Interrupted installation: restore {data["component"]} first.')
        if data.get('state') != 'installed': continue
        dest = validate_record(path,data)
        for name,entry in data['files'].items():
            target=dest/name
            if target in seen: continue
            seen.add(target); notify(f'Verifying {name}…')
            if not target.is_file() or file_hash(target)!=entry['new']:
                raise ValueError(f'SHA-256 mismatch: {target}. Reinstall or restore.')
            verify_publisher(target,'AMD' if data['component']=='fsr' else 'Microsoft')
            checked+=1
    return f'{checked} managed DLLs verified (SHA-256 and publisher). Unmanaged files are not covered.'



def verified_component(component, dest, names):
    dest = Path(dest).resolve()
    record = next(((p,d) for p,d in dependency_records(component)
                   if d.get('state') == 'installed' and Path(d['destination']).resolve() == dest), None)
    if not record:
        raise RuntimeError(f'No verified {component} installation at {dest}. Use Manage runtime DLLs.')
    path,data = record
    validate_record(path,data)
    if set(data['files']) != set(names):
        raise RuntimeError(f'Incomplete {component} manifest.')
    hashes = {name: data['files'][name]['new'] for name in names}
    for name,digest in hashes.items():
        if not (dest/name).is_file() or file_hash(dest/name) != digest:
            raise RuntimeError(f'{component}: SHA-256 mismatch for {name}. Reinstall first.')
    return hashes


def verify_active_dependency_hashes():
    dest, sdk_active = agility_destination()
    if sdk_active:
        verified_component('agility', dest, AGILITY_DLLS)
    active = {fsr_directory(), (RUNTIME.parent/'D3D12').resolve()}
    seen=set()
    for path,data in dependency_records():
        if data.get('state') in ('pending','restoring'):
            raise RuntimeError('Recover the interrupted DLL transaction in System > Manage runtime DLLs.')
        if data.get('state') != 'installed': continue
        if Path(data['destination']).resolve() not in active: continue
        dest=validate_record(path,data)
        for name,entry in data['files'].items():
            target=dest/name
            if target in seen: continue
            seen.add(target)
            if not target.is_file() or file_hash(target)!=entry['new']:
                raise ValueError(f'Dependency SHA-256 mismatch: {target}. Reinstall or restore before launching.')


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
    # Explicit opt-in only. Use the same verified pair for the entire child.
    native = os.environ.get("VICTORY_UMBRA_NATIVE_DXC", "0")
    base.pop("VICTORY_UMBRA_DXC_DIR", None)
    base["VICTORY_UMBRA_NATIVE_DXC"] = "0"
    card_native = os.environ.get("VICTORY_UMBRA_CARD_DXC", "0") == "1"
    base["VICTORY_UMBRA_CARD_DXC"] = "0"
    base["VICTORY_UMBRA_NATIVE_SEND"] = "1" if (
        os.environ.get("VICTORY_UMBRA_NATIVE_SEND") == "1"
        and os.environ.get("UMBRA_FOXHOUND_SAFE") != "1"
    ) else "0"
    if (native in ("1", "required") or card_native) and os.environ.get("UMBRA_FOXHOUND_SAFE") != "1":
        dxc = (DLL_STAGING / ('dxc-' + DXC_VERSION)).resolve()
        verified_component('dxc', dxc, DXC_DLLS)
        base["VICTORY_UMBRA_DXC_DIR"] = str(dxc)
        base["VICTORY_UMBRA_NATIVE_DXC"] = native if native in ("1", "required") else "0"
        base["VICTORY_UMBRA_CARD_DXC"] = "1" if card_native else "0"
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
        self._images = {}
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
        self.s = 1.0
        window.title('UMBRA / Foxhound')
        window.configure(bg=BG)
        window.protocol('WM_DELETE_WINDOW', self.close)
        # Keep the native Windows frame and its real caption buttons.
        window.bind('<Map>', self.on_window_map, add='+')
        window.after(150, self.style_titlebar)
        self.icon = tk.PhotoImage(master=window, file=LOGO, format='png')
        window.iconphoto(True,self.icon)
        self.canvas = tk.Canvas(window,bg=BG,highlightthickness=0,bd=0,takefocus=True)
        self.canvas.bind('<Button-1>',self.click)
        self.canvas.bind('<Motion>',self.motion)
        self.canvas.bind('<Leave>',self.leave)
        self.canvas.bind('<Tab>',lambda e:self.focus_next(1))
        self.canvas.bind('<Shift-Tab>',lambda e:self.focus_next(-1))
        self.canvas.bind('<Return>',self.activate_focus)
        self.canvas.bind('<space>',self.activate_focus)
        window.bind('<Configure>',self.resize,add='+')
        self.configure_styles()
        factor=min(1, (window.winfo_screenwidth()-80)/1440, (window.winfo_screenheight()-110)/850)
        w,h=int(1440*factor),int(850*factor)
        window.geometry(f'{w}x{h}+{max(0,(window.winfo_screenwidth()-w)//2)}+{max(0,(window.winfo_screenheight()-h)//2)}')
        window.minsize(min(w,900),min(h,530))
        self.show_game()
        self.refresh_resolution()
        for var in (self.input_mode,self.gpu_var,self.output_var,self.scale_var,self.preset_var,
                    self.ray_tracing,self.fsr_framegen,self.dlss,self.nvidia_fg):
            var.trace_add('write',lambda *_:self.invalidate())
        self.invalidate()
        self.window.after(70,self.poll)
        threading.Thread(target=lambda:self.events.put(('gpu_detected',detect_gpus())),daemon=True).start()
        self.scan_system()


    def on_window_map(self, event):
        if event.widget is self.window:
            self.window.after_idle(self.style_titlebar)

    def style_titlebar(self):
        """Theme the native caption without replacing Windows window controls."""
        if os.name != 'nt':
            return
        try:
            import ctypes
            from ctypes import wintypes

            user32 = ctypes.WinDLL('user32', use_last_error=True)
            dwmapi = ctypes.WinDLL('dwmapi', use_last_error=True)
            get_ancestor = user32.GetAncestor
            get_ancestor.argtypes = (wintypes.HWND, wintypes.UINT)
            get_ancestor.restype = wintypes.HWND
            # Tk's winfo_id is the client HWND, not necessarily the decorated frame.
            hwnd = get_ancestor(self.window.winfo_id(), 2)  # GA_ROOT
            if not hwnd:
                return
            set_attr = dwmapi.DwmSetWindowAttribute
            set_attr.argtypes = (wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD)
            set_attr.restype = ctypes.c_long

            def attr(number, value):
                data = ctypes.c_uint32(value)
                return set_attr(hwnd, number, ctypes.byref(data), ctypes.sizeof(data)) == 0

            def colorref(hex_color):
                rgb = hex_color.lstrip('#')
                r, g, b = (int(rgb[i:i+2], 16) for i in (0, 2, 4))
                return r | (g << 8) | (b << 16)

            # Windows 10/11 use different dark-caption attribute IDs.
            if not attr(20, 1):
                attr(19, 1)
            # Windows 11+: exact UMBRA palette. Older Windows safely ignore these.
            attr(35, colorref(BG))       # DWMWA_CAPTION_COLOR
            attr(36, colorref(FG))       # DWMWA_TEXT_COLOR
            attr(34, colorref(BORDER))   # DWMWA_BORDER_COLOR
            refresh = user32.SetWindowPos
            refresh.argtypes = (wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                ctypes.c_int, ctypes.c_int, wintypes.UINT)
            refresh.restype = wintypes.BOOL
            # FRAMECHANGED | NOACTIVATE | NOZORDER | NOMOVE | NOSIZE
            refresh(hwnd, None, 0, 0, 0, 0, 0x0037)
        except (OSError, AttributeError, ValueError, tk.TclError):
            # Never prevent the launcher from opening on an unsupported Windows build.
            pass

    def resize(self, event):
        if event.widget is not self.window: return
        self.s = max(.1, min(event.width/1440, event.height/850))
        self.canvas.place(relx=.5,rely=.5,anchor='center',width=self.pt(1440),height=self.pt(850))
        self.invalidate()

    def roundbox(self,x,y,w,h,fill=PANEL,outline=BORDER,r=14):
        x1,y1=x+w,y+h
        points=(x+r,y,x+r,y,x1-r,y,x1-r,y,x1,y,x1,y+r,x1,y+r,x1,y1-r,x1,y1-r,x1,y1,x1-r,y1,x1-r,y1,x+r,y1,x+r,y1,x,y1,x,y1-r,x,y1-r,x,y+r,x,y+r,x,y)
        return self.canvas.create_polygon(*(self.pt(v) for v in points),smooth=True,splinesteps=24,fill=fill,outline=outline,width=max(1,self.pt(1)))

    def area(self,name,box,command,enabled=True):
        self._regions.append((name,box,command,enabled))
        if enabled and self._focused==name:
            self.rect(*box,outline='#ff9b9a',width=max(1,self.pt(2)),dash=(3,3),fill='')

    def button(self,name,x,y,w,h,label,command,enabled=True,primary=False):
        hover=enabled and self._hovered==name
        color=('#ffb9b1' if hover else '#ff9b9a') if primary and enabled else ('#39304d' if hover else '#27233c')
        if not enabled: color='#201e30'
        self.roundbox(x,y,w,h,color,'' if primary and enabled else BORDER,10)
        self.txt(x+w/2,y+h/2,label,16 if h<50 else 19,ACCENT_INK if primary and enabled else (FG if enabled else '#777187'),True,anchor='center',limit=w-18)
        self.area(name,(x,y,x+w,y+h),command,enabled)

    def field(self,name,x,y,w,label,var,values,control,callback=None):
        self.txt(x,y,label,14,MUTED,True)
        enabled=self.enabled(control) and not (self.busy or self.fsr_downloading)
        self.roundbox(x,y+16,w,48,'#28233c' if enabled else '#1d1b2e',BORDER,10)
        self.txt(x+15,y+40,var.get(),17,FG if enabled else '#8c859d',limit=w-48)
        self.txt(x+w-20,y+40,'▾',15,MUTED,anchor='center')
        box=(x,y+16,x+w,y+64)
        self.area(name,box,lambda:self.menu(box,var,values,callback),enabled and bool(values))

    def toggle(self,name,x,y,w,label,description,var,enabled=True):
        self.txt(x,y,label,19,FG if enabled else MUTED,True,limit=w-70)
        self.txt(x,y+25,description,14,MUTED,limit=w-64)
        on=var.get(); self.roundbox(x+w-52,y-10,50,27,('#ff9b9a' if on else '#403850') if enabled else '#302a3d','',13)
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
        self.txt(280,49,'UMBRA  /  '+self.page.upper(),13,'#b78cae',True)
        self.txt(280,92,title,37,FG,True)
        self.txt(281,128,sub,16,MUTED,limit=1000)
        status='BUSY' if self.busy or self.fsr_downloading else 'LOCAL BUILD'
        self.roundbox(1268,37,136,32,'#252139','',15)
        self.txt(1336,53,status,12,'#ffbbad' if status=='BUSY' else '#b0e5d0',True,anchor='center')

    def card(self,x,y,w,h,title=None,caption=None):
        self.roundbox(x,y,w,h,PANEL,BORDER,15)
        if title: self.txt(x+22,y+30,title,21,FG,True,limit=w-44)
        if caption: self.txt(x+22,y+57,caption,14,MUTED,limit=w-44)

    def hero(self):
        x,y,w,h=280,154,1124,278
        # Procedural sunset, original artwork; no external skins or web images.
        self.roundbox(x,y,w,h,'#251b3d','',15)
        for i in range(1,94):
            t=i/94; a=(39,27,65); b=(104,43,81)
            rgb=tuple(int(a[j]+(b[j]-a[j])*t) for j in range(3)); col='#%02x%02x%02x'%rgb
            self.rect(x+12,y+12+i*2.67,x+w-12,y+15+i*2.67,fill=col,outline='')
        # Sunset disk and skyline placed on the right; left remains readable.
        cx,cy,r=1160,275,100
        self.canvas.create_oval(self.pt(cx-r),self.pt(cy-r),self.pt(cx+r),self.pt(cy+r),fill='#ff9d92',outline='')
        for j in range(5): self.rect(cx-r-1,cy+25+j*14,cx+r+1,cy+30+j*14,fill='#723654',outline='')
        skyline=[(930,57,27),(966,36,37),(1006,82,30),(1042,48,42),(1088,103,37),(1131,72,33),(1171,120,42),(1219,56,27),(1252,90,36),(1293,43,40),(1338,73,53)]
        for bx,bh,bw in skyline:
            self.rect(bx,406-bh,bx+bw,412,fill='#211a34',outline='')
            for k in range(406-bh+10,400,13):
                self.rect(bx+7,k,bx+10,k+3,fill='#bf687e',outline='')
        for px,py,fac in ((1351,412,1.0),(935,412,.75)):
            self.line((px,py,px-6*fac,py-68*fac,px-19*fac,py-132*fac),fill='#181528',width=max(2,self.pt(8*fac)),smooth=True)
            tx,ty=px-19*fac,py-132*fac
            for dx,dy,bend in ((-62,8,-28),(-49,-24,-27),(-15,-43,-12),(30,-36,0),(56,-6,20),(51,26,25)):
                self.line((tx,ty,tx+dx*fac*.55,ty+bend*fac,tx+dx*fac,ty+dy*fac),fill='#181528',width=max(2,self.pt(7*fac)),smooth=True,capstyle='round')
        self.txt(312,188,'THE NEXT CHAPTER  /  LEONIDA',13,'#ffd1c7',True)
        self.txt(310,245,'GRAND THEFT',52,FG,True)
        self.txt(310,301,'AUTO VI',60,'#ffaba4',True)
        self.txt(313,351,'UMBRA  •  FOXHOUND RUNTIME',14,'#f0bdc9',True)
        self.txt(313,383,'Your game. Your configuration.',17,'#e2cada')

    def paint(self):
        self._paint_job=None
        if not self.window.winfo_exists(): return
        c=self.canvas; c.delete('all'); self._regions=[]
        self.rect(0,0,1440,850,fill=BG,outline='')
        self.rect(0,0,246,850,fill='#151326',outline='')
        self.line((246,0,246,850),fill='#2c263e',width=1)
        # Use the supplied PNG unchanged; scale down on small screens.
        image=self.icon
        if self.s<.76:
            if 'small' not in self._logo_cache: self._logo_cache['small']=self.icon.subsample(2,2)
            image=self._logo_cache['small']
        c.create_image(self.pt(123),self.pt(65),image=image)
        self.txt(123,133,'F O X H O U N D',12,'#b2a1bb',True,anchor='center')
        self.txt(26,187,'LIBRARY',12,'#81798f',True)
        nav=[('Home','Overview'),('Graphics','Graphics'),('Controls','Controls'),('Shader cache','Shader cache'),('System','System'),('Logs','Logs & support')]
        for i,(name,label) in enumerate(nav):
            yy=209+i*61+(25 if i>=3 else 0)
            if i==3: self.txt(26,yy-17,'TOOLS',12,'#81798f',True)
            active=self.page==name; hover=self._hovered=='nav_'+name
            if active or hover: self.roundbox(15,yy,216,49,'#34263f' if active else '#242036','',10)
            if active: self.roundbox(15,yy+8,4,33,'#ff9b9a','',2)
            self.icon_draw(name,39,yy+24,'#ffb0aa' if active else '#a49bb5')
            self.txt(62,yy+24,label,17,FG if active else MUTED,active)
            self.area('nav_'+name,(15,yy,231,yy+49),lambda p=name:self.navigate(p))
        self.line((25,728,221,728),fill=BORDER)
        self.txt(26,754,'UMBRA PROJECT',13,FG,True)
        self.txt(26,777,'Independent launcher',13,MUTED)
        self.txt(26,805,'LOCAL  /  NO TELEMETRY',11,'#8b819e',True)
        free=not(self.busy or self.fsr_downloading)
        if self.page=='Home': self.home(free)
        elif self.page=='Graphics': self.graphics(free)
        elif self.page=='Controls': self.input_page(free)
        elif self.page=='Shader cache': self.cache_page(free)
        elif self.page=='System': self.system_page(free)
        else: self.logs_page(free)
        self.footer(free)

    def home(self,free):
        self.header('Welcome to UMBRA','Launch, configure and maintain your local game installation.')
        self.hero()
        self.card(280,450,545,225,'Game installation','Select the local executable to get started.')
        self.txt(302,535,self.game.name if self.game else 'No game selected',23,FG,True,limit=495)
        self.txt(302,563,str(self.game.parent) if self.game else 'No installation path configured',14,MUTED,limit=495)
        self.button('browse',302,606,178,42,'Browse files',self.select_game,free)
        self.button('gamefolder',491,606,170,42,'Open folder',lambda:self.open_path(self.game.parent),bool(self.game and self.game.parent.is_dir()))
        self.card(841,450,563,225,'Launch configuration','Choose the console profile used by the runtime.')
        for i,(key,label) in enumerate(CONSOLE_PROFILES.items()):
            x=863+i*255
            self.button(key,x,530,242,47,label,lambda k=key:self.select_console(k),free,primary=key==self.console)
        self.txt(863,605,self.gpu[0],19,FG,True,limit=500)
        self.txt(863,633,self.output_var.get()+'  ·  '+self.input_mode.get(),14,MUTED,limit=500)
        self.txt(282,699,'Runtime: '+('Found' if RUNTIME.is_file() else 'Not built')+'   /   '+('Launch script: Found' if PLAY_SCRIPT.is_file() else 'Launch script: Missing'),14,MUTED)

    def graphics(self,free):
        self.header('Graphics','Display settings and vendor-specific rendering features.')
        self.card(280,154,548,272,'Display','Resolution is constrained by the selected console profile.')
        self.field('output',302,238,245,'Output resolution',self.output_var,tuple(OUTPUT_MODES),self.output_select,self.refresh_resolution)
        self.field('preset',562,238,244,'Render preset',self.preset_var,(*SCALE_PRESETS,'Custom'),self.preset_select,self.select_scale_preset)
        self.txt(302,330,self.scale_detail.get('text',''),15,MUTED,limit=501)
        self.button('scale',302,355,250,43,'Custom render scale',self.edit_scale,self.enabled(self.scale_slider))
        self.card(844,154,560,272,'Graphics adapter','Detected from your computer; no hardcoded GPU model.')
        self.field('gpu',866,238,516,'Selected GPU',self.gpu_var,[g[0] for g in self.gpus],self.gpu_select,self.select_gpu)
        self.txt(866,337,self.gpu_status.get('text',''),14,MUTED,limit=516)
        self.txt(866,370,'Adapter selection controls launcher options, not runtime GPU routing.',13,MUTED,limit=516)
        self.card(280,443,1124,255,'Rendering features','Experimental options use existing runtime flags; results may vary.')
        self.toggle('ray',302,533,510,'Ray traced indirect light','Existing BVH builder option',self.ray_tracing,free)
        self.line((302,581,1382,581),fill=BORDER)
        if self.gpu[1]=='AMD':
            self.toggle('fsr',302,621,510,'FSR 4 + Frame Generation' if self.console=='series-x' else 'FSR 3 Frame Generation',self.fsr_status.get('text',''),self.fsr_framegen,self.enabled(self.fsr_check))
            self.button('download',1084,603,298,43,'Install official AMD DLLs',self.download_fsr,self.enabled(self.fsr_download))
        elif self.gpu[1]=='NVIDIA':
            self.toggle('dlss',302,621,510,'NVIDIA DLSS','Requires supported RTX and local Streamline files',self.dlss,self.enabled(self.dlss_check))
            self.toggle('fg',866,621,516,'Frame Generation','Requires supported GPU and local dependencies',self.nvidia_fg,self.enabled(self.nvidia_fg_check))
        else: self.txt(302,624,'No verified vendor-specific features available.',17,MUTED)

    def edit_scale(self):
        from tkinter import simpledialog
        val=simpledialog.askfloat('Render scale','Render scale in percent (50–100):',initialvalue=self.scale_var.get(),minvalue=50,maxvalue=100,parent=self.window)
        if val is not None: self.scale_var.set(val); self.refresh_resolution()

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
        self.button('dllmanager',1040,603,342,43,'Manage runtime DLLs',self.dependency_dialog,free)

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
        if os.name!='nt': raise RuntimeError('Runtime maintenance requires Windows.')
        script="$ErrorActionPreference='Stop'; try { if (Get-Process | Where-Object { $_.ProcessName -eq 'victory' }) { exit 10 }; exit 0 } catch { exit 20 }"
        result=subprocess.run([POWER_SHELL,'-NoProfile','-NonInteractive','-Command',script],capture_output=True,timeout=15,creationflags=NO_WINDOW)
        if result.returncode==10: raise RuntimeError('Close the running runtime before maintenance.')
        if result.returncode!=0: raise RuntimeError('Could not verify whether the runtime is running.')

    def inspect_cache(self,action):
        if self.busy or self.fsr_downloading: return
        if self.gpu_pending or not self.game or not self.game.is_file() or not RUNTIME.is_file() or not PLAY_SCRIPT.is_file():
            messagebox.showerror('UMBRA','Select a valid game executable and build the runtime first.',parent=self.window); return
        fsr_requested=fsr_supported(self.console,self.output_var.get(),self.gpu[1]) and self.fsr_framegen.get()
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
                z.writestr('system.json',json.dumps({'hardware':self.hardware,'gpu':self.gpu,'console':self.console,'output':self.output_var.get(),'render_scale':self.scale_var.get(),'ray_tracing':self.ray_tracing.get()},indent=2))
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


    def txt(self,x,y,text,size=18,color='#faf2f8',bold=False,anchor='w',limit=None):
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
        menu=tk.Menu(self.window,tearoff=0,bg='#27233c',fg=FG,activebackground=ACCENT,
                     activeforeground=ACCENT_INK,bd=1,font=self.font(18))
        for value in values:
            def select(v=value):
                var.set(v)
                if callback: callback()
                self.invalidate()
            menu.add_command(label=value,command=select)
        try: menu.tk_popup(self.canvas.winfo_rootx()+self.pt(box[0]),self.canvas.winfo_rooty()+self.pt(box[3]))
        finally: menu.grab_release()


    def hit(self,event):
        x,y=event.x/self.s,event.y/self.s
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


    def select_scale_preset(self, _event=None):
        preset = self.preset_var.get()
        if preset in SCALE_PRESETS:
            self.scale_var.set(SCALE_PRESETS[preset])
        self.refresh_resolution()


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
        if self.gpu[1] != 'AMD': return
        self.manage_dependency('fsr')

    def dependency_dialog(self):
        if self.busy or self.fsr_downloading: return
        dialog = tk.Toplevel(self.window)
        dialog.title('UMBRA | Dependency manager')
        dialog.configure(bg=BG)
        dialog.transient(self.window)
        dialog.grab_set()
        dialog.resizable(False, False)
        body=tk.Frame(dialog,bg=BG,padx=24,pady=20); body.pack(fill='both',expand=True)
        tk.Label(body,text='Runtime dependencies',font=(UI_FONT,18,'bold'),bg=BG,fg=FG).pack(anchor='w')
        dest,active=agility_destination()
        description=('Runtime exports SDK 620 / D3D12: app-local installation available.' if active else
                     'SDK 620 exports not detected: Agility is downloaded to staging only.')
        tk.Label(body,text=description,font=(UI_FONT,10),wraplength=490,justify='left',bg=BG,fg=MUTED).pack(anchor='w',pady=(6,14))
        def choose(component,action='install'):
            dialog.destroy(); self.manage_dependency(component,action)
        for component,label,version in (('agility','Microsoft Agility SDK',AGILITY_VERSION),('dxc','DirectX Shader Compiler (native opt-in)',DXC_VERSION),('fsr','AMD FidelityFX SDK','2.4.0')):
            row=tk.Frame(body,bg=PANEL,padx=12,pady=10); row.pack(fill='x',pady=4)
            tk.Label(row,text=label+'  '+version,bg=PANEL,fg=FG,font=(UI_FONT,10,'bold')).pack(anchor='w')
            actions=tk.Frame(row,bg=PANEL); actions.pack(anchor='w',pady=(7,0))
            ttk.Button(actions,text='Download / install',command=lambda c=component:choose(c),state='normal' if component!='fsr' or self.gpu[1]=='AMD' else 'disabled').pack(side='left',padx=(0,8))
            ttk.Button(actions,text='Restore latest backup',command=lambda c=component:choose(c,'restore')).pack(side='left')
        row=tk.Frame(body,bg=BG); row.pack(fill='x',pady=(14,0))
        ttk.Button(row,text='Verify installed files',command=lambda:choose('', 'verify')).pack(side='left')
        ttk.Button(row,text='Open backups',command=lambda:self.open_path(DLL_BACKUPS)).pack(side='left',padx=8)
        ttk.Button(row,text='Close',command=dialog.destroy).pack(side='right')

    def manage_dependency(self, component, action='install'):
        if self.busy or self.fsr_downloading: return
        if action=='install':
            if component=='fsr' and self.gpu[1]!='AMD': return
            question='Download the pinned official package and verify its DLLs? Existing files will be backed up before replacement.'
            if component=='agility' and not agility_destination()[1]:
                question+='\n\nThe current executable does not advertise SDK 620; the package will be staged only.'
            if component=='dxc': question+='\n\nDXC is stored in a verified folder and used with VICTORY_UMBRA_NATIVE_DXC=1.'
        elif action=='restore': question='Restore the most recent backup for '+component.upper()+'? The original hashes will be checked.'
        else: question=None
        if question and not messagebox.askyesno('UMBRA dependencies',question,parent=self.window): return
        self.fsr_downloading=True
        self.fsr_cancelled.clear()
        self.refresh_resolution()
        self.go.configure(state='disabled')
        self.phase.configure(text='Managing runtime dependencies')
        self.detail.configure(text='Checking that the runtime is closed…')
        def worker():
            try:
                notify=lambda msg:self.events.put(('dependency_progress',msg))
                if action=='restore': result=restore_dependency(component,notify,self.ensure_runtime_idle)
                elif action=='verify': result=verify_dependencies(notify,self.ensure_runtime_idle)
                else: result=install_dependency(component,notify,self.fsr_cancelled,self.ensure_runtime_idle)
            except Exception as error: self.events.put(('dependency_done',False,str(error)))
            else: self.events.put(('dependency_done',True,result))
        threading.Thread(target=worker,daemon=True).start()


    def launch_options(self, fsr_requested):
        resolution = resolution_environment(self.console, self.output_var.get(), self.scale_var.get())
        resolution["UMBRA_INPUT_MODE"] = "real" if self.input_mode.get() == "Native keyboard (TEST)" else "emulated"
        resolution["VICTORY_BVH_BUILDER"] = "1" if self.ray_tracing.get() else "0"
        vendor = self.gpu[1]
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
        return resolution

    def start(self, maintenance=False):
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
        if not self.game or not self.game.is_file():
            return
        try:
            for _,record in dependency_records():
                if record.get('state') in ('pending','restoring'):
                    raise RuntimeError('An interrupted dependency transaction needs recovery. Open System > Manage runtime DLLs and restore '+record['component']+'.')
            exe = self.game.resolve(strict=True)
            sources = shader_sources(exe)
            LOCAL.mkdir(parents=True, exist_ok=True)
            (LOCAL / "last-title.txt").write_text(str(exe), encoding="utf-8")
            resolution = self.launch_options(fsr_requested)
            (LOCAL / "resolution.json").write_text(json.dumps({"output": self.output_var.get(),
                "scale": self.scale_var.get(), "ray_tracing": self.ray_tracing.get()}), encoding="utf-8")
        except (OSError, ValueError, RuntimeError, KeyError) as error:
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
            verify_active_dependency_hashes()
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
            elif action == "dependency_progress":
                self.detail.configure(text=payload[0])
            elif action == "dependency_done":
                self.fsr_downloading=False
                self.unlock()
                self.phase.configure(text="Ready to Launch")
                self.detail.configure(text=payload[1].splitlines()[0])
                if payload[0]: messagebox.showinfo("UMBRA dependencies",payload[1],parent=self.window)
                else: messagebox.showerror("UMBRA dependencies",payload[1],parent=self.window)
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
            if messagebox.askyesno("UMBRA", "Cancel the dependency download? An active replacement or restore will finish safely.", parent=self.window):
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
