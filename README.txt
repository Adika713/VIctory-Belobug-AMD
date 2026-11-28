BLACKSHIFT 0.3 — Native Runtime / victory.exe icon integration

Merge this archive into your existing UMBRA root, without deleting existing files.
Close both launchers and victory.exe. Run BUILD_UMBRA_WITH_ICON.cmd.
This applies the small icon patch to the Native Runtime V1 build.rs, preserves SDK 620
exports, builds target/diag/victory.exe, then builds and starts the Blackshift launcher.
No DLL, game file, shader cache, or original launcher.py is overwritten by extraction.
If git apply fails, stop and inspect apps/victory/build.rs; do not force the patch.
For launcher-only rebuilds use BUILD_UMBRA_NEXT.cmd. The Tauri icon stays Blackshift;
the supplied game artwork is embedded only into victory.exe as seven icon sizes.
To change artwork later, regenerate apps/victory/assets/umbra.res with Windows SDK rc.exe
from umbra.rc in that directory (rc.exe /fo umbra.res umbra.rc).
System: official dependency download, activation, backup, restore and verification reuse
Native Runtime V3 manifests. Graphics: explicit V1-V4 options, safe profile overrides.
V1 defaults on when the DXC files are present (verified before use), other options default
 off unless an explicit environment override is supplied. No FPS claim from this change.
If SDK 620 is exported but missing/mismatched, activate Agility in System first.
Existing V1-V4 runtime patches and their scripts/play.ps1 must remain installed.

UMBRA BLACKSHIFT / 0.3.0 — Windows Rust / Tauri 2 + WebView2
Merge into your current UMBRA root; preserve controls.py, shader_cache.py, scripts/play.ps1 and your existing runtime. Run BUILD_UMBRA_NEXT.cmd. Needs Python 3.11+, Rust MSVC, Visual Studio C++ build tools, WebView2; Git required for updates. Cargo may download dependencies.

Updates: choose Updates, enter your trusted https://github.com/OWNER/REPO URL, Save. No repository is configured by default. Each startup checks the saved repository's default HEAD. Check for updates then Build & install to compile and restart. Opt-in automatic build and installation is available; changing the URL requires saving again. A compatible fork must contain the Tauri Cargo manifest in umbra_launcher/webui, webui, or repository root, with binary name umbra-next. GitHub access is via Git, not a game download. Private repositories require Git credentials already configured. No token field or telemetry. Cargo build scripts execute arbitrary code: use only trusted repositories. This is not a signed-release verification system; SHA-256 verifies local staging integrity, not publisher identity. A successful update changes only the launcher EXE, not Python bridge, source tree, runtime, or game files. New forks that require a different backend need a manual update of those files. Build and install logs: %LOCALAPPDATA%\Umbra\Blackshift\build.log and install.log. The last installed commit is recorded after the EXE swap; initial local build is untracked. Previous EXE retained next to the launcher with .bak suffix; to roll back after a startup failure close the app, rename the current EXE, rename the backup to the original name, and disable automatic updates in %LOCALAPPDATA%\Umbra\Blackshift\updates.json (set auto to false). Failed compilation does not modify the installed EXE. No automatic runtime/game changes. Native Series S/X output only.

Testing: JS syntax, Chromium preview and updater logic with mocked git/cargo; no Windows Rust compiler, Windows taskbar or executable replacement tested in this environment. Original backend dependencies still required. Re-pin the launcher if Windows keeps the old cached taskbar icon.
