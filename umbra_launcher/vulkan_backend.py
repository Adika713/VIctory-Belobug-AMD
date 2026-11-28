"""Opt-in app-local VKD3D-Proton backend. No system or game DLL replacement."""
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import struct
import subprocess
import tempfile
import urllib.request
from datetime import datetime

# SHA-256 from the upstream GitHub release asset listings, not from mirrors.
PACKAGES = (
    ('https://github.com/HansKristian-Work/vkd3d-proton/releases/download/v3.1/vkd3d-proton-3.1.tar.zst',
     'b85ea8219b71093a3924913dd7aae6172333dc0c069983ed510816d67f02120b',
     ('d3d12.dll', 'd3d12core.dll')),
    ('https://github.com/doitsujin/dxvk/releases/download/v3.2/dxvk-3.2.tar.gz',
     '17449ed21602377971289eb2984750699825ac1bac3bbfa2426b2bba0f355692',
     ('dxgi.dll',)),
)
# Official GitHub Actions run 45638272256, 2026-11-25.
# The digest is from the upstream run's artifact table, not the proxy.
NIGHTLY_COMMIT = '71cae091b06571e51446cf2a937f0b04c237c04d'
NIGHTLY_RUN = '45638272256'
NIGHTLY_NAME = 'vkd3d-proton-master-' + NIGHTLY_COMMIT
NIGHTLY_DIGEST = '41c81d3ae8c15f43d945c57990d9e395687a7813ad789b9f00f16c109a25cc86'
NIGHTLY_RUN_URL = 'https://github.com/HansKristian-Work/vkd3d-proton/actions/runs/' + NIGHTLY_RUN
STABLE_PACKAGES = [p[1] for p in PACKAGES]
NIGHTLY_PACKAGES = [NIGHTLY_DIGEST, PACKAGES[1][1]]
DLLS = ('d3d12.dll', 'd3d12core.dll', 'dxgi.dll')
FILES = ('victory.exe', *DLLS)
MAX_PACKAGE = 128 * 1024 * 1024
MAX_DLL = 128 * 1024 * 1024
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def pe64(path, dll):
    with path.open('rb') as stream:
        head = stream.read(64)
        if len(head) != 64 or head[:2] != b'MZ':
            raise ValueError(f'Not a PE file: {path}')
        offset = struct.unpack_from('<I', head, 60)[0]
        if offset > path.stat().st_size - 26:
            raise ValueError(f'Invalid PE header: {path}')
        stream.seek(offset)
        pe = stream.read(26)
    if (pe[:4] != b'PE\0\0' or struct.unpack_from('<H', pe, 4)[0] != 0x8664
            or struct.unpack_from('<H', pe, 24)[0] != 0x20b
            or bool(struct.unpack_from('<H', pe, 22)[0] & 0x2000) != dll):
        raise ValueError(f'Expected x64 {"DLL" if dll else "EXE"}: {path}')


def runtime_dir(root):
    return Path(root) / 'target' / 'umbra-vulkan' / 'runtime'


def verify_folder(folder):
    folder = Path(folder)
    manifest = json.loads((folder / 'manifest.json').read_text(encoding='utf-8'))
    if manifest.get('schema') != 1 or manifest.get('packages') not in (STABLE_PACKAGES, NIGHTLY_PACKAGES):
        raise ValueError('Vulkan package version differs. Rebuild the isolated runtime.')
    hashes = manifest.get('sha256', {})
    if set(hashes) != set(FILES):
        raise ValueError('Invalid Vulkan runtime manifest.')
    for name in FILES:
        path = folder / name
        if not path.is_file() or sha(path) != hashes[name]:
            raise ValueError(f'Vulkan runtime hash mismatch: {name}')
        pe64(path, name != 'victory.exe')
    # Reject unexpected binaries in the application directory, including a
    # stray Microsoft Agility SDK folder, instead of mixing runtimes.
    if {p.name for p in folder.iterdir()} != {*FILES, 'manifest.json'}:
        raise ValueError('Unexpected files in Vulkan runtime directory; rebuild it.')
    return folder / 'victory.exe'


def verified_runtime(root):
    return verify_folder(runtime_dir(root))


def ready(root):
    try:
        verified_runtime(root)
        return True
    except (OSError, ValueError, KeyError, TypeError):
        return False


def download(url, expected, path):
    request = urllib.request.Request(url, headers={'User-Agent': 'UMBRA-Vulkan/1'})
    total = 0
    with urllib.request.urlopen(request, timeout=60) as response, path.open('wb') as out:
        for block in iter(lambda: response.read(1024 * 1024), b''):
            total += len(block)
            if total > MAX_PACKAGE:
                raise ValueError('Vulkan package exceeds size limit.')
            out.write(block)
    if sha(path) != expected:
        raise ValueError(f'Upstream package SHA-256 mismatch: {url}')


def members_for(listing, names):
    """Choose only the release's x64 DLLs; never unpack an arbitrary tree."""
    result = {}
    for raw in listing.splitlines():
        if '\\' in raw or '\x00' in raw or raw.startswith('-'):
            continue
        path = PurePosixPath(raw)
        if path.is_absolute() or '..' in path.parts:
            continue
        parts = [s.lower() for s in path.parts]
        if len(parts) < 2 or parts[-1] not in names:
            continue
        if parts[-2] not in ('x64', 'win64', 'x86_64'):
            continue
        name = parts[-1]
        if name in result:
            raise ValueError(f'Ambiguous x64 release member: {name}')
        result[name] = raw
    if set(result) != set(names):
        raise ValueError(f'Missing x64 DLLs: {set(names) - set(result)}')
    return result


def extract(archive, folder, names):
    # Windows' bundled bsdtar can read gzip and (on current builds) zstd.
    # No install or PATH modification; if this Windows build lacks zstd,
    # fail without replacing the current runtime.
    tar = Path(os.environ['SystemRoot']) / 'System32' / 'tar.exe'
    if not tar.is_file():
        raise RuntimeError('Windows tar.exe missing. A Windows build with zstd-capable tar is required.')
    try:
        listing = subprocess.run([str(tar), '-tf', str(archive)], check=True,
                                 capture_output=True, text=True, encoding='utf-8', timeout=60,
                                 creationflags=NO_WINDOW).stdout
        for name, member in members_for(listing, names).items():
            path = folder / name
            with path.open('wb') as out:
                subprocess.run([str(tar), '-xOf', str(archive), '--', member], check=True,
                               stdout=out, stderr=subprocess.PIPE, timeout=60, creationflags=NO_WINDOW)
            if path.stat().st_size > MAX_DLL:
                raise ValueError(f'Unexpected DLL size: {name}')
            pe64(path, True)
    except subprocess.CalledProcessError as error:
        raise RuntimeError('Windows tar could not read the verified archive (zstd support may be missing).') from error


def environment(base, local, vulkan):
    env = dict(base)
    env.pop('UMBRA_GRAPHICS_BACKEND', None)
    env.pop('UMBRA_VULKAN_PROBE', None)
    if not vulkan:
        return env
    if os.environ.get('UMBRA_FOXHOUND_SAFE') == '1':
        raise RuntimeError('Safe profile is DirectX-only; disable it explicitly before selecting Vulkan.')
    # Preserve data_dir, input, console and resolution. Separate all derived
    # shader/pipeline data, including VKD3D's internal SPIR-V cache.
    cache = Path(os.environ['LOCALAPPDATA']) / 'victory' / 'cache-umbra-vulkan-v1'
    # DXIL translation cache is unchanged; isolate the downstream SPIR-V cache.
    vkcache = cache / 'vkd3d'
    try:
        installed = json.loads((runtime_dir(Path(__file__).resolve().parent.parent) /
                                'manifest.json').read_text(encoding='utf-8'))
        if installed.get('packages') == NIGHTLY_PACKAGES:
            vkcache = cache / ('vkd3d-' + NIGHTLY_COMMIT[:8])
    except (OSError, ValueError, TypeError):
        pass
    logs = Path(local) / 'logs'
    for p in (vkcache, logs):
        p.mkdir(parents=True, exist_ok=True)
    env.update({'UMBRA_GRAPHICS_BACKEND': 'vulkan', 'VICTORY_CACHE_DIR': str(cache),
                'VKD3D_SHADER_CACHE_PATH': str(vkcache), 'DXVK_LOG_PATH': str(logs),
                'VKD3D_DEBUG': 'warn', 'DXVK_LOG_LEVEL': 'warn'})
    # External frame generators and debug layers can access a Microsoft
    # device or private driver interfaces. No effect on original title shaders.
    for key in ('VICTORY_DLSS', 'VICTORY_FRAMEGEN', 'VICTORY_FSR_FRAMEGEN',
                'UMBRA_FSR_SERIES_X', 'VICTORY_MENU_FRAMEGEN', 'VICTORY_FRAMEGEN_X',
                'VICTORY_STREAMLINE_PRESENT', 'VICTORY_D3D12_DEBUG', 'VICTORY_D3D12_GBV',
                'VICTORY_D3D12_DRED', 'VICTORY_D3D12_WARP', 'VICTORY_UMBRA_NATIVE_SEND',
                'VICTORY_INPLACE', 'VICTORY_INPLACE_PROBE'):
        env[key] = '0'
    # Avoid user-supplied unsafe VKD3D options on the initial test.
    for key in ('VKD3D_CONFIG', 'VKD3D_DISABLE_EXTENSIONS', 'VKD3D_FILTER_DEVICE_NAME',
                'VKD3D_VULKAN_DEVICE', 'VKD3D_FRAME_RATE', 'VKD3D_LOG_FILE',
                'DXVK_FILTER_DEVICE_NAME', 'DXVK_CONFIG', 'DXVK_CONFIG_FILE'):
        env.pop(key, None)
    return env


def install(root, notify=print):
    if os.name != 'nt':
        raise RuntimeError('Vulkan runtime setup requires Windows.')
    root = Path(root).resolve()
    if not (root / 'Cargo.toml').is_file() or not (root / 'apps' / 'victory' / 'build.rs').is_file():
        raise ValueError('Expected the UMBRA workspace with Native Runtime V1.')
    # A fresh process check even when run outside the launcher.
    ps = Path(os.environ['SystemRoot']) / 'System32' / 'WindowsPowerShell' / 'v1.0' / 'powershell.exe'
    def idle():
        command = "$ErrorActionPreference='Stop'; if (Get-Process -Name victory -ErrorAction SilentlyContinue) { exit 10 }; exit 0"
        subprocess.run([str(ps), '-NoProfile', '-NonInteractive', '-Command', command], check=True,
                       timeout=15, creationflags=NO_WINDOW)
    idle()
    final = runtime_dir(root)
    parent = final.parent
    parent.mkdir(parents=True, exist_ok=True)
    build = Path(os.environ.get('UMBRA_VULKAN_BUILD_DIR', str(root / 'target' / 'umbra-vulkan-build'))).resolve()
    native_target = (root / 'target').resolve()
    if build == native_target or build == (root / 'target' / 'diag').resolve():
        raise ValueError('Vulkan build directory must be separate from native Cargo output.')
    # Isolated Cargo output: the existing target/diag/victory.exe is never touched.
    env = os.environ.copy()
    env['UMBRA_AGILITY_620'] = '0'
    env['UMBRA_MIMALLOC'] = '0'
    build_log = parent / 'build.log'
    with tempfile.TemporaryDirectory(prefix='stage-', dir=parent) as td:
        stage = Path(td)
        app = stage / 'runtime'
        app.mkdir()
        packages = STABLE_PACKAGES
        if ready(root):
            packages = json.loads((final / 'manifest.json').read_text(encoding='utf-8'))['packages']
            notify('Reusing installed, verified Vulkan DLLs')
            for name in DLLS:
                shutil.copy2(final / name, app / name)
                pe64(app / name, True)
        else:
            for url, digest, names in PACKAGES:
                archive = stage / url.rsplit('/', 1)[-1]
                notify('Downloading and checking ' + archive.name)
                download(url, digest, archive)
                extract(archive, app, names)
        notify('Building isolated Vulkan victory.exe; see ' + str(build_log))
        with build_log.open('wb') as out:
            subprocess.run(['cargo', 'build', '--locked', '--profile', 'diag', '-p', 'victory',
                            '--features', 'diagnostics', '--target', 'x86_64-pc-windows-msvc',
                            '--target-dir', str(build)], cwd=root, env=env, check=True,
                           stdout=out, stderr=subprocess.STDOUT)
        exe = build / 'x86_64-pc-windows-msvc' / 'diag' / 'victory.exe'
        shutil.copy2(exe, app / 'victory.exe')
        pe64(app / 'victory.exe', False)
        manifest = {'schema': 1, 'packages': packages,
                    'sha256': {name: sha(app / name) for name in FILES}}
        (app / 'manifest.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8')
        # Check that the real local DLLs actually initialise before promotion.
        probe_env = environment(env, Path(os.environ['LOCALAPPDATA']) / 'victory', True)
        probe_env['UMBRA_VULKAN_PROBE'] = '1'
        probe = subprocess.run([str(app / 'victory.exe'), 'config', '--shader-key'], cwd=root,
                               env=probe_env, capture_output=True, text=True, encoding='utf-8',
                               errors='replace', timeout=120, creationflags=NO_WINDOW)
        log = parent / 'install-preflight.log'
        log.write_text(probe.stdout + '\n' + probe.stderr, encoding='utf-8')
        import re
        if (probe.returncode or 'UMBRA Vulkan backend verified' not in probe.stdout + probe.stderr
                or 'UMBRA Vulkan GPU copy verified' not in probe.stdout + probe.stderr
                or not re.search(r'shader_key\s*:\s*[0-9a-f]{64}', probe.stdout)):
            raise RuntimeError(f'Vulkan preflight failed; no runtime replaced. See {log}')
        idle()
        backup = parent / ('runtime.backup-' + datetime.now().strftime('%Y%m%d-%H%M%S-%f'))
        if final.exists():
            final.rename(backup)
        try:
            app.rename(final)
            verified_runtime(root)
        except Exception:
            if final.exists():
                final.rename(stage / 'failed-runtime')
            if backup.exists():
                backup.rename(final)
            raise
    notify('Vulkan runtime verified and installed. Native DirectX files unchanged.')


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--update-vkd3d', action='store_true')
    group.add_argument('--rollback-vkd3d', action='store_true')
    parser.add_argument('--archive', type=Path, help='Original upstream artifact ZIP, if already downloaded')
    args = parser.parse_args()
    root = Path(__file__).resolve().parent.parent
    if args.update_vkd3d or args.rollback_vkd3d:
        from vulkan_update import replace_runtime
        replace_runtime(root, archive=args.archive, rollback=args.rollback_vkd3d)
    elif args.archive:
        parser.error('--archive requires --update-vkd3d')
    else:
        install(root)
