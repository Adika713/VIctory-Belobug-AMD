"""Local JSON-lines bridge to existing UMBRA backend; no Tk root for runtime jobs."""
import json, sys, threading, subprocess, os, shutil, traceback
from pathlib import Path
from datetime import datetime
# Only explicitly selected repository roots or the installed bridge directory.
root_override = os.environ.get("UMBRA_ROOT")
if root_override:
    root = Path(root_override).resolve()
    if not (root / "umbra_launcher").is_dir():
        raise RuntimeError("UMBRA_ROOT does not point to a repository root")
    sys.path.insert(0, str(root / "umbra_launcher"))
    sys.path.insert(0, str(root))
import rust_legacy_backend as b
if root_override:
    b.ROOT = root
    b.RUNTIME = root / "target" / "diag" / "victory.exe"
    b.PLAY_SCRIPT = root / "scripts" / "play.ps1"

import runtime_dependencies as deps
import vulkan_backend as vk
import launch_profile as profile
deps.configure(b.ROOT, b.RUNTIME)

def missing_modules():
    return [n + ".py" for n in ("controls", "shader_cache") if getattr(b, n) is None]

def require_modules(*names):
    missing = [n + ".py" for n in names if getattr(b, n) is None]
    if missing:
        raise RuntimeError("Missing backend: " + ", ".join(missing) + ". Merge the original umbra_launcher folder, or set UMBRA_ROOT to the complete repository.")



def emit(kind, **data):
    print(json.dumps(dict(kind=kind, **data), ensure_ascii=True), flush=True)

class Value:
    def __init__(self, value): self.value=value
    def get(self): return self.value

class Events:
    def put(self, event):
        kind, *args=event
        emit(kind, args=args)
        if kind=='error': self.failed=True
    failed=False

class Job:
    def effective_environment(self, exe, resolution):
        env = b.Launcher.effective_environment(self, exe, resolution)
        env = profile.apply(env, os.environ, self.vulkan)
        env = deps.native_environment(env, self.native_opts)
        return vk.environment(env, b.LOCAL, self.vulkan)
    launch_options=b.Launcher.launch_options
    prepare=b.Launcher.prepare
    generate_shaders=b.Launcher.generate_shaders
    warm_pipelines=b.Launcher.warm_pipelines
    run_stage=b.Launcher.run_stage
    ensure_runtime_idle=b.Launcher.ensure_runtime_idle
    def __init__(self, s):
        self.vulkan = s.get("vulkan") is True
        self.native_opts={k: s.get(k) is True for k in ('native_dxc','card_dxc','native_send','mapping_batch')}
        self.console=s['console']; self.gpu=tuple(s['gpu']); self.input_mode=Value(s.get('input','Emulated'))
        self.ray_tracing=Value(bool(s.get('rt'))); self.fsr_framegen=Value(bool(s.get('fsr')))
        self.dlss=Value(bool(s.get('dlss'))); self.nvidia_fg=Value(bool(s.get('fg')))
        self.cancelled=threading.Event(); self.proc_lock=threading.Lock(); self.process=None; self.events=Events()
    def resolve(self,s):
        if not b.RUNTIME.is_file() or not b.PLAY_SCRIPT.is_file(): raise RuntimeError('Runtime or play.ps1 missing.')
        exe=Path(s['game']).resolve(strict=True)
        if not exe.is_file() or exe.suffix.lower()!='.exe': raise ValueError('Select a game executable.')
        if self.vulkan:
            if self.fsr_framegen.get() or self.dlss.get() or self.nvidia_fg.get():
                raise RuntimeError("Disable external FSR/DLSS/frame generation for Vulkan.")
            b.RUNTIME = vk.verified_runtime(b.ROOT)
        fsr=b.fsr_supported(self.console,self.gpu[1]) and self.fsr_framegen.get()
        if fsr and not b.fsr_ready(self.console=='series-x'): raise RuntimeError('AMD dependencies missing. Install them first.')
        return exe,self.launch_options(fsr)

def status():
    gpus=b.detect_gpus(); folder,fg=b.nvidia_dependencies()
    hardware={}
    try:
        ps="[Console]::OutputEncoding=[System.Text.Encoding]::UTF8; $c=Get-CimInstance Win32_Processor; $o=Get-CimInstance Win32_OperatingSystem; [pscustomobject]@{cpu=($c.Name -join ', '); ram=$o.TotalVisibleMemorySize; free=$o.FreePhysicalMemory; virtual=$o.FreeVirtualMemory} | ConvertTo-Json -Compress"
        r=subprocess.run([b.POWER_SHELL,'-NoProfile','-NonInteractive','-Command',ps],capture_output=True,encoding='utf-8',timeout=15,creationflags=b.NO_WINDOW,check=True)
        d=json.loads(r.stdout.lstrip('\ufeff')); hardware={'cpu':d['cpu'],'ram':round(int(d['ram'])/1048576,1),'free':round(int(d['free'])/1048576,1),'virtual':round(int(d['virtual'])/1048576,1)}
    except Exception: pass
    logs=b.LOCAL/'logs'; logs.mkdir(parents=True,exist_ok=True)
    entries=sorted(logs.glob('*.log'),key=lambda p:p.stat().st_mtime,reverse=True)[:20]
    game=b.remembered_game()
    dep_status=deps.dependency_status()
    dep_status["vulkan_present"] = vk.ready(b.ROOT)
    native_defaults=profile.native_defaults(os.environ, dep_status['dxc_present'])
    emit('status',dependencies=dep_status,native_defaults=native_defaults,missing=missing_modules(),root=str(b.ROOT),game=str(game or ''),console=b.remembered_console(),rt=b.remembered_ray_tracing(),gpus=gpus,hardware=hardware,runtime=b.RUNTIME.is_file(),script=b.PLAY_SCRIPT.is_file(),fsr_s=b.fsr_ready(False),fsr_x=b.fsr_ready(True),dlss=bool(folder),fg=fg,logs=[str(p) for p in entries],log_dir=str(logs))

def main():
    action=sys.argv[1]; s=json.loads(sys.stdin.readline() or '{}')
    if action=='status': status(); return
    if action=='controls':
        require_modules('controls')
        import tkinter as tk
        root=tk.Tk(); root.withdraw(); b.controls.Controls(root,b.LOCAL,b.BG); root.mainloop(); return
    if action == 'dep-vulkan':
        b.Launcher.ensure_runtime_idle(None)
        vk.install(b.ROOT, lambda msg: emit('detail', args=[msg]))
        status(); emit('done',args=['Vulkan runtime installed. Select Vulkan in Graphics.']); return
    if action in ('install','dep-agility','dep-dxc','dep-fsr','restore-agility','restore-dxc','restore-fsr','dep-verify'):
        idle=lambda: b.Launcher.ensure_runtime_idle(None)
        notify=lambda msg:emit('detail',args=[msg])
        idle()
        if action=='dep-verify': result=deps.verify_dependencies(notify,idle)
        elif action.startswith('restore-'): result=deps.restore_dependency(action.split('-',1)[1],notify,idle)
        else:
            component='fsr' if action=='install' else action.split('-',1)[1]
            if component=='fsr' and s.get('gpu',['','Unknown'])[1]!='AMD': raise RuntimeError('AMD GPU required.')
            result=deps.install_dependency(component,notify,threading.Event(),idle,s.get('console')=='series-x')
        status(); emit('done',args=[result]); return
    require_modules('controls', *(['shader_cache'] if action in ('launch','prepare') else []))
    job=Job(s); job.ensure_runtime_idle()
    if action in ('launch','prepare'):
        deps.verify_active_dependency_hashes()
        if s.get('fsr') is True and s.get('gpu',['','Unknown'])[1]=='AMD':
            deps.verified_component('fsr',b.fsr_directory(),deps.FSR_DLLS+(deps.FSR_UPSCALER_DLL,))
    exe,env=job.resolve(s)
    if action in ('launch','prepare'):
        b.LOCAL.mkdir(parents=True,exist_ok=True)
        (b.LOCAL/'last-title.txt').write_text(str(exe),encoding='utf-8'); (b.LOCAL/'last-console.txt').write_text(job.console,encoding='utf-8')
        (b.LOCAL/'resolution.json').write_text(json.dumps({'ray_tracing':job.ray_tracing.get()}),encoding='utf-8')
        job.prepare(exe,b.shader_sources(exe),job.console,env,action=='prepare')
        if job.events.failed: sys.exit(1)
    elif action in ('inspect','clear'):
        cache,_=b.shader_configuration(job.effective_environment(exe,env))
        if cache.name.lower()!='shaders' or cache.parent==cache: raise ValueError('Unexpected cache path.')
        if action=='clear' and cache.is_dir():
            if cache.is_symlink() or (hasattr(cache,'is_junction') and cache.is_junction()) or cache.resolve()!=cache: raise ValueError('Unsafe cache path.')
            game=exe.parent.resolve()
            if cache==game or cache in game.parents or game in cache.parents: raise ValueError('Cache overlaps game installation.')
            backup=cache.with_name('shaders.backup-'+datetime.now().strftime('%Y%m%d-%H%M%S-%f')); cache.rename(backup)
            emit('detail',args=['Backup: '+str(backup)])
        emit('cache',path=str(cache),exists=cache.is_dir())
    else: raise ValueError('Unknown action.')

if __name__=='__main__':
    try: main()
    except Exception as e: emit('error',args=[str(e)]); sys.exit(1)
