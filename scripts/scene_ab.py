"""Record paired normal-queue UMBRA runs at a manually selected scene."""
from datetime import datetime, timezone, timedelta
import argparse
import hashlib
import json
import math
import mmap
from pathlib import Path
import subprocess
import sys
import time

from measure_windows import ANSI, KV


def window_rows(path, start, end):
    rows = []
    current = None
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = ANSI.sub("", line)
        if "UMBRA_PERF_INTERVALS ms=" in line and current is not None:
            intervals = json.loads(line.split("UMBRA_PERF_INTERVALS ms=", 1)[1])
            if len(intervals) != int(current["samples"]) or not all(
                math.isfinite(x) and x >= 0 for x in intervals
            ):
                raise ValueError("Invalid frame intervals")
            current["intervals_ms"] = intervals
            current = None
        if "UMBRA_PERF_V1 sample " not in line:
            continue
        current = None
        stamp = datetime.fromisoformat(line.split(" ", 1)[0])
        row = {k: float(v) for k, v in KV.findall(line)}
        if start <= stamp - timedelta(milliseconds=row["elapsed_ms"]) and stamp <= end:
            rows.append(row)
            current = row
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args()
    root = args.project.resolve()
    sys.path.insert(0, str(root / "umbra_launcher"))
    import launcher
    exe = launcher.remembered_game()
    if not exe or not exe.is_file():
        parser.error("Select a game in the normal launcher first.")
    with launcher.RUNTIME.open("rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as binary:
        if binary.find(b"VICTORY_UMBRA_SCALAR_CLAMP") < 0:
            parser.error("Build the patched diag executable first.")
        build = hashlib.sha256(binary).hexdigest()
    profile = launcher.remembered_console()
    output, scale, rt = launcher.remembered_resolution()
    env = launcher.game_environment(exe)
    env.update(launcher.resolution_environment(profile, output, scale))
    env.update(VICTORY_BVH_BUILDER=str(int(rt)), VICTORY_UMBRA_PERF_TRACE="1", VICTORY_UMBRA_RAW_INTERVALS="1",
               VICTORY_FSR_FRAMEGEN="0", VICTORY_FRAMEGEN="0", VICTORY_DLSS="0")
    env.pop("VICTORY_GPU_TIMING", None)
    folder = launcher.LOCAL / "logs" / datetime.now().strftime("scalar-ab-%Y%m%d-%H%M%S-%f")
    folder.mkdir(parents=True, exist_ok=False)
    manifest = dict(binary_sha256=build, console=profile, output=output, scale=scale, rt=rt,
                    settings={k:v for k,v in env.items() if k.startswith("VICTORY_")}, runs=[])
    def save():
        (folder / "results.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8", newline="\n")
    save()
    print(folder, flush=True)
    for i, variant in enumerate([0, 1, 1, 0], start=1):
        log = folder / f"{i}-scalar-{variant}.log"
        input(f"Run {i}/4. Close other game instances, then press Enter to launch. ")
        with log.open("xb") as stream:
            proc = subprocess.Popen([str(launcher.RUNTIME), "run", str(exe), "--execute", "--console", profile],
                                    cwd=root, env=dict(env, VICTORY_UMBRA_SCALAR_CLAMP=str(variant)),
                                    stdout=stream, stderr=subprocess.STDOUT)
            input("Load the same save and camera. Press Enter here, then focus the game within 20 seconds. ")
            begin = datetime.now(timezone.utc) + timedelta(seconds=20)
            end = begin + timedelta(seconds=90)
            while datetime.now(timezone.utc) < end:
                if proc.poll() is not None:
                    raise SystemExit(f"Run ended early. Inspect {log}")
                time.sleep(0.5)
            print("Capture finished. Close the game normally.", flush=True)
            proc.wait()
        rows = window_rows(log, begin, end)
        elapsed = sum(r["elapsed_ms"] for r in rows)
        if elapsed < 85_000 or "single-record clamp unavailable" in log.read_text(encoding="utf-8", errors="replace"):
            raise SystemExit(f"Incomplete capture or GPU fallback. Inspect {log}")
        fps = 1000 * sum(r["frames"] for r in rows) / elapsed
        intervals = sorted(x for r in rows for x in r["intervals_ms"])
        if not intervals:
            raise SystemExit(f"No frame intervals in {log}")
        percentiles = {f"p{p}_ms": intervals[math.ceil(len(intervals) * p / 100) - 1]
                       for p in (50, 95, 99)}
        manifest["runs"].append(dict(log=log.name, variant=variant, begin=begin.isoformat(),
                                     end=end.isoformat(), fps=fps, elapsed_ms=elapsed,
                                     percentiles=percentiles, windows=rows))
        save()
        print(f"{fps:.2f} FPS", flush=True)


if __name__ == "__main__":
    main()
