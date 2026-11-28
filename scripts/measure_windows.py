"""Summarize UMBRA gameplay windows and retain telemetry at its original cadence."""
import argparse
from collections import defaultdict
import json
import math
from pathlib import Path
import re
from statistics import median

ANSI = re.compile(r"\x1b\[[0-9;]*m")
KV = re.compile(r"\b([\w]+)=(-?\d+(?:\.\d+)?(?:e[+-]?\d+)?)\b", re.I)
DETAILS = {
    "gpu_timestamps": "the card's time by command (timing run)",
    "barriers_recorded": "UMBRA indirect barrier stats",
    "queue_depth_and_present_wait": "submissions prepared by a thread of ours, per frame",
    "queue_idle_and_wait": "the card's clock per frame",
    "upload_backpressure": "waited for flights, per frame",
    "guard_contention": "asking about title memory per frame",
    "heap_contention": "the pass over the heap's views per frame",
    "ram_and_mirrors": "MB private (",
    "gpu_memory": "video memory",
    "pipelines": "without a host pipeline (",
    "settings": "UMBRA_PERF_V1 settings",
    "indirect_merge_opportunities": "could join the one before them",
}


def analyze(path, count, start, warmup):
    windows = []
    observations = defaultdict(list)
    elapsed_from_marker = 0.0
    timing_run = False
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = ANSI.sub("", line)
        timestamp, _, _ = line.partition(" ")
        if "(timing run)" in line:
            timing_run = True
        if DETAILS["settings"] in line:
            observations["settings"].append((timestamp, line))
        if start and timestamp < start:
            continue
        if "UMBRA_PERF_V1 sample " in line:
            row = {k: float(v) for k, v in KV.findall(line)}
            if not {"frames", "elapsed_ms", "fps", "mean_ms"} <= row.keys():
                raise ValueError("Incomplete PERF sample at " + timestamp)
            if elapsed_from_marker >= warmup * 1000:
                windows.append((timestamp, row))
            elapsed_from_marker += row["elapsed_ms"]
        for kind, text in DETAILS.items():
            if kind != "settings" and text in line:
                observations[kind].append((timestamp, line.split(" INFO ", 1)[-1]))
        if any(token in line for token in (" WARN ", " ERROR ")) and any(
            token in line.lower() for token in ("pipeline", "shader")
        ):
            observations["shader_pipeline_warnings"].append((timestamp, line))
    if len(windows) < count:
        raise ValueError(f"{path.name}: {len(windows)} usable windows, need {count}")
    windows = windows[-count:]
    rows = [r for _, r in windows]
    frames = sum(r["frames"] for r in rows)
    elapsed = sum(r["elapsed_ms"] for r in rows)
    keys = sorted(set.intersection(*(set(r) for r in rows)))
    # Keep the details emitted after the final window header too.
    begin, end = windows[0][0], windows[-1][0]
    return {"log": path.name, "timing_run_observed": timing_run, "first_window_end": begin, "last_window_end": end,
            "windows": count, "frames": int(frames), "elapsed_ms": elapsed,
            "weighted_fps": 1000 * frames / elapsed, "weighted_mean_ms": elapsed / frames,
            "window_medians": {k: median(r[k] for r in rows) for k in keys},
            "raw_windows": windows,
            "observations": {k: v if k == "settings" else [e for e in v if e[0] >= begin]
                             for k,v in observations.items()},
            "unavailable": ["executed_helper_dispatch_count", "executed_barrier_count",
                            "run_wide_frame_percentiles_without_raw_frame_intervals"]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("logs", type=Path, nargs="+")
    parser.add_argument("--windows", type=int, default=30)
    parser.add_argument("--start-utc", help="ISO UTC timestamp of the common scene marker")
    parser.add_argument("--warmup", type=float, default=0, help="seconds after scene marker")
    args = parser.parse_args()
    if args.windows < 1 or not math.isfinite(args.warmup) or args.warmup < 0:
        parser.error("windows must be positive and warmup must be finite and nonnegative")
    print(json.dumps([analyze(p, args.windows, args.start_utc, args.warmup) for p in args.logs],
                     indent=2, ensure_ascii=True))
