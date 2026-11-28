"""Blackshift runtime dependencies: shared manifest format from Native Runtime V3."""
import hashlib, hmac, struct, urllib.parse, urllib.request, json, os, re, subprocess, tempfile, zipfile, shutil
from datetime import datetime
from pathlib import Path
from rust_legacy_backend import FSR_SDK_URL, FSR_DLLS, FSR_UPSCALER_DLL, fsr_directory, POWER_SHELL, NO_WINDOW
ROOT = Path(__file__).resolve().parent.parent
RUNTIME = ROOT / 'target' / 'diag' / 'victory.exe'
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



def configure(root, runtime):
    global ROOT, RUNTIME, DLL_BACKUPS, DLL_STAGING
    ROOT, RUNTIME = Path(root), Path(runtime)
    DLL_BACKUPS = ROOT / 'umbra_dll_backups'
    DLL_STAGING = ROOT / 'dependencies' / 'verified'


def dependency_status():
    dest, active = agility_destination()
    dxc = DLL_STAGING / ('dxc-' + DXC_VERSION)
    return {'agility_active': active, 'agility_present': all((dest/n).is_file() for n in AGILITY_DLLS),
            'dxc_present': all((dxc/n).is_file() for n in DXC_DLLS),
            'fsr_present': all((fsr_directory()/n).is_file() for n in FSR_DLLS+(FSR_UPSCALER_DLL,)),
            'backup_dir': str(DLL_BACKUPS)}


def native_environment(base, opts):
    """Apply UI settings after play.ps1; safe profile wins, verify selected DXC pair."""
    base.pop('VICTORY_UMBRA_DXC_DIR', None)
    enabled = os.environ.get('UMBRA_FOXHOUND_SAFE') != '1'
    for key, name in [('native_dxc','NATIVE_DXC'), ('card_dxc','CARD_DXC'),
                      ('native_send','NATIVE_SEND'), ('mapping_batch','MAPPING_BATCH')]:
        base['VICTORY_UMBRA_'+name] = '1' if enabled and opts.get(key) is True else '0'
    # V5 correctness experiment, independent of the V1-V4 UI settings.
    # Safe mode always wins; explicit 0 restores the original refresh path.
    base['VICTORY_UMBRA_BOUND_REFRESH'] = '1' if enabled and os.environ.get('VICTORY_UMBRA_BOUND_REFRESH', '1') == '1' else '0'
    if base['VICTORY_UMBRA_NATIVE_DXC']=='1' or base['VICTORY_UMBRA_CARD_DXC']=='1':
        dest=(DLL_STAGING/('dxc-'+DXC_VERSION)).resolve()
        verified_component('dxc',dest,DXC_DLLS)
        base['VICTORY_UMBRA_DXC_DIR']=str(dest)
    return base
