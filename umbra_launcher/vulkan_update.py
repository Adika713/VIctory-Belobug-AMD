"""Transactional VKD3D update: keep the built EXE, DXVK, and DXIL cache."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import urllib.request
import zipfile
from datetime import datetime
from vulkan_backend import (NIGHTLY_NAME, NIGHTLY_RUN, NIGHTLY_DIGEST, NIGHTLY_RUN_URL,
    NIGHTLY_COMMIT, NIGHTLY_PACKAGES, STABLE_PACKAGES, FILES, MAX_DLL, NO_WINDOW,
    sha, pe64, runtime_dir, verify_folder, download, members_for, environment)

REPO = 'HansKristian-Work/vkd3d-proton'
API = 'https://api.github.com/repos/' + REPO
PAIR = ('d3d12.dll', 'd3d12core.dll')


def get_artifact(path):
    # Public repository metadata; no credentials are collected or sent.
    req = urllib.request.Request(API + '/actions/runs/' + NIGHTLY_RUN + '/artifacts',
        headers={'User-Agent': 'UMBRA-Vulkan/2', 'Accept': 'application/vnd.github+json'})
    try:
        with urllib.request.urlopen(req, timeout=20) as response:
            data = json.loads(response.read(1024 * 1024))
        rows = [a for a in data['artifacts'] if a['name'] == NIGHTLY_NAME and not a['expired']]
        if len(rows) != 1:
            raise ValueError('Pinned artifact unavailable or expired')
        row = rows[0]
        if row.get('digest') not in (None, 'sha256:' + NIGHTLY_DIGEST):
            raise ValueError('Upstream artifact digest changed')
        artifact_id = int(row['id'])
        if artifact_id <= 0:
            raise ValueError('Invalid artifact ID')
        # This public proxy serves the original GitHub ZIP. The pinned digest
        # must match byte for byte before extraction; no trust in proxy content.
        download('https://nightly.link/' + REPO + '/actions/artifacts/' + str(artifact_id) + '.zip',
                 NIGHTLY_DIGEST, path)
    except Exception as exc:
        path.unlink(missing_ok=True)
        raise RuntimeError('Automatic artifact download failed: ' + str(exc) + '\n'
            'Download the original ZIP from ' + NIGHTLY_RUN_URL + '\n'
            'Then rerun with --archive "PATH_TO_ZIP". No files have been replaced.') from exc


def unpack_pair(archive, folder):
    if sha(archive) != NIGHTLY_DIGEST:
        raise ValueError('Official artifact SHA256 mismatch; refusing all DLLs')
    with zipfile.ZipFile(archive) as z:
        names = members_for('\n'.join(z.namelist()), PAIR)
        for name, member in names.items():
            info = z.getinfo(member)
            if not 0 < info.file_size <= MAX_DLL or info.is_dir():
                raise ValueError('Invalid DLL size: ' + name)
            dest = folder / name
            with z.open(info) as src, dest.open('wb') as out:
                shutil.copyfileobj(src, out, 1024 * 1024)
            pe64(dest, True)


def idle():
    ps = Path(os.environ['SystemRoot']) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
    subprocess.run([str(ps), '-NoProfile', '-NonInteractive', '-Command',
        "if (Get-Process -Name victory,UMBRA_NEXT -ErrorAction SilentlyContinue) { exit 10 }; exit 0"],
        check=True, timeout=15, creationflags=NO_WINDOW)


def probe(root, app, packages):
    env = environment(os.environ.copy(), Path(os.environ['LOCALAPPDATA']) / 'victory', True)
    cache = Path(env['VICTORY_CACHE_DIR']) / ('vkd3d-' + NIGHTLY_COMMIT[:8] if packages == NIGHTLY_PACKAGES else 'vkd3d')
    cache.mkdir(parents=True, exist_ok=True)
    env['VKD3D_SHADER_CACHE_PATH'] = str(cache)
    for key in ('VKD3D_SHADER_DUMP_PATH', 'VKD3D_SHADER_OVERRIDE', 'VKD3D_QA_HASHES'):
        env.pop(key, None)
    env['UMBRA_VULKAN_PROBE'] = '1'
    env['VKD3D_DEBUG'] = 'info'
    run = subprocess.run([str(app / 'victory.exe'), 'config', '--shader-key'], cwd=root,
        env=env, capture_output=True, text=True, encoding='utf-8', errors='replace',
        timeout=120, creationflags=NO_WINDOW)
    log = runtime_dir(root).parent / 'update-preflight.log'
    combined = run.stdout + '\n' + run.stderr
    log.write_text(combined, encoding='utf-8')
    if (run.returncode or 'UMBRA Vulkan GPU copy verified' not in combined
            or 'UMBRA Vulkan backend verified' not in combined
            or not re.search(r'shader_key\s*:\s*[0-9a-f]{64}', run.stdout)
            or (packages == NIGHTLY_PACKAGES and NIGHTLY_COMMIT[:8] not in combined.lower())):
        raise RuntimeError('Updated runtime preflight failed. Existing runtime untouched. See ' + str(log))


def promote(final, app, stage):
    backup = final.parent / ('runtime.backup-' + datetime.now().strftime('%Y%m%d-%H%M%S-%f'))
    final.rename(backup)
    try:
        app.rename(final)
        verify_folder(final)
    except Exception:
        if final.exists():
            final.rename(stage / 'failed-runtime')
        backup.rename(final)
        raise
    return backup


def replace_runtime(root, archive=None, rollback=False):
    if os.name != 'nt':
        raise RuntimeError('Windows required')
    if rollback and archive:
        raise ValueError('--archive cannot be used with rollback')
    root = Path(root).resolve()
    final = runtime_dir(root)
    idle()
    verify_folder(final)
    manifest = json.loads((final / 'manifest.json').read_text(encoding='utf-8'))
    packages = STABLE_PACKAGES if rollback else NIGHTLY_PACKAGES
    if manifest['packages'] == packages:
        print('Requested VKD3D version is already installed.')
        return
    with tempfile.TemporaryDirectory(prefix='vkd3d-update-', dir=final.parent) as td:
        stage = Path(td)
        app = stage / 'runtime'
        shutil.copytree(final, app)
        if rollback:
            for candidate in sorted(final.parent.glob('runtime.backup-*'), reverse=True):
                try:
                    verify_folder(candidate)
                    if json.loads((candidate / 'manifest.json').read_text(encoding='utf-8'))['packages'] != packages:
                        continue
                except (OSError, ValueError, TypeError, KeyError):
                    continue
                for name in PAIR:
                    shutil.copy2(candidate / name, app / name)
                break
            else:
                raise RuntimeError('No verified stable backup found; existing runtime untouched')
        else:
            if archive is None:
                archive = stage / (NIGHTLY_NAME + '.zip')
                print('Downloading pinned upstream VKD3D build ...', flush=True)
                get_artifact(archive)
            unpack_pair(Path(archive), app)
        hashes = {name: sha(app / name) for name in FILES}
        for name in ('victory.exe', 'dxgi.dll'):
            if hashes[name] != manifest['sha256'][name]:
                raise ValueError('Unexpected change to ' + name)
        (app / 'manifest.json').write_text(json.dumps({'schema': 1, 'packages': packages,
            'sha256': hashes}, indent=2), encoding='utf-8')
        verify_folder(app)
        print('Running GPU preflight (no Cargo build) ...', flush=True)
        probe(root, app, packages)
        idle()
        backup = promote(final, app, stage)
    print('VKD3D runtime updated. EXE and DXGI unchanged. Backup:', backup)
