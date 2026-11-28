"""Track a completed Victory shader scan without reading the game files again."""
from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path

HEX = re.compile(r"[0-9a-f]+")
STAMP_NAME = "shader-cache-ready-v1.json"


def identity(runtime: Path, sources: list[Path], cache: Path, shader_key: str | None = None) -> dict:
    files = []
    for path in sources if shader_key else [runtime, *sources]:
        meta = path.stat()
        files.append([str(path), meta.st_size, meta.st_mtime_ns])
    result = {"cache": str(cache), "files": files}
    if shader_key:
        result["shader_key"] = shader_key
    return result


def counts(cache: Path) -> dict[str, int]:
    """Count final cache entries by bucket. Ignore temporary files."""
    buckets = {}
    try:
        with os.scandir(cache) as dirs:
            for directory in dirs:
                prefix = directory.name
                if len(prefix) != 2 or not HEX.fullmatch(prefix) or not directory.is_dir():
                    continue
                with os.scandir(directory.path) as entries:
                    count = sum(
                        len(entry.name) == 62 and HEX.fullmatch(entry.name) is not None
                        and entry.is_file()
                        for entry in entries
                    )
                if count:
                    buckets[prefix] = count
    except OSError:
        return {}
    return buckets


def ready(local: Path, cache: Path, current: dict) -> int | None:
    try:
        stamp = json.loads((local / STAMP_NAME).read_text(encoding="utf-8"))
        if stamp["identity"] != current or stamp["total"] <= 0 or not stamp["buckets"]:
            return None
        found = counts(cache)
        if all(found.get(name, 0) >= count for name, count in stamp["buckets"].items()):
            return stamp["total"]
    except (AttributeError, KeyError, OSError, TypeError, ValueError):
        pass
    return None


def record(local: Path, cache: Path, current: dict, total: int) -> None:
    buckets = counts(cache)
    if sum(buckets.values()) < total:
        return
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="\n", dir=local, delete=False,
        ) as output:
            tmp = Path(output.name)
            json.dump({"identity": current, "total": total, "buckets": buckets}, output)
        tmp.replace(local / STAMP_NAME)
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)
