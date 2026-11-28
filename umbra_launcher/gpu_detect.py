"""Read-only DXGI adapter discovery; match WDDM counter LUIDs to actual adapters."""
import ctypes as C
from ctypes import wintypes as W
from functools import lru_cache
import os
import re
import uuid

class GUID(C.Structure):
    _fields_ = [('data', C.c_ubyte * 16)]

class LUID(C.Structure):
    _fields_ = [('low', C.c_uint32), ('high', C.c_int32)]

class DESC(C.Structure):
    _fields_ = [('description', C.c_wchar * 128), ('vendor', C.c_uint32),
                ('device', C.c_uint32), ('subsys', C.c_uint32), ('revision', C.c_uint32),
                ('dedicated', C.c_size_t), ('system', C.c_size_t), ('shared', C.c_size_t),
                ('luid', LUID), ('flags', C.c_uint32)]

@lru_cache(maxsize=1)
def adapters():
    if os.name != 'nt':
        return ()
    factory = C.c_void_p()
    def method(obj, slot, restype, *args):
        table = C.cast(obj, C.POINTER(C.POINTER(C.c_void_p))).contents
        return C.WINFUNCTYPE(restype, C.c_void_p, *args)(table[slot])
    found = []
    try:
        create = C.WinDLL('dxgi').CreateDXGIFactory1
        create.argtypes = [C.POINTER(GUID), C.POINTER(C.c_void_p)]
        create.restype = C.c_long
        iid = GUID.from_buffer_copy(uuid.UUID('770aae78-f26f-4dba-a829-253c83d1b387').bytes_le)
        if create(C.byref(iid), C.byref(factory)) < 0 or not factory.value:
            return ()
        for i in range(64):
            adapter = C.c_void_p()
            # IDXGIFactory1::EnumAdapters1 (vtable index 12)
            if method(factory, 12, C.c_long, C.c_uint32, C.POINTER(C.c_void_p))(factory, i, C.byref(adapter)) < 0:
                break
            if not adapter.value:
                break
            try:
                d = DESC()
                # IDXGIAdapter1::GetDesc1 (index 10)
                if method(adapter, 10, C.c_long, C.POINTER(DESC))(adapter, C.byref(d)) >= 0 and not d.flags & 2:
                    found.append(((d.luid.high & 0xffffffff, d.luid.low), d.description.strip(), int(d.dedicated)))
            finally:
                method(adapter, 2, C.c_ulong)(adapter)
    except (OSError, AttributeError, ValueError):
        return tuple(found)
    finally:
        if factory.value:
            method(factory, 2, C.c_ulong)(factory)
    return tuple(found)

LUID_RE = re.compile(r'^pid_(\d+)_luid_(0x[0-9a-f]+)_(0x[0-9a-f]+)(?:_|$)', re.I)

def gpu_name(pid=None, engine_rows=(), memory_rows=(), detected=None):
    detected = adapters() if detected is None else detected
    if not detected:
        return 'GPU unavailable'
    if len(detected) == 1:
        return detected[0][1]
    known = {a[0]: a[1] for a in detected}
    def scores(rows, field):
        result = {}
        for row in rows:
            m = LUID_RE.match(str(row.get('Name', '')))
            if not m or pid is None or int(m[1]) != pid:
                continue
            key = (int(m[2], 16), int(m[3], 16))
            if key not in known:
                continue
            try:
                value = float(row.get(field, 0))
                if value > 0:
                    result[key] = result.get(key, 0) + value
            except (ValueError, TypeError):
                pass
        return result
    # Dedicated allocations identify the render adapter even when a copy engine on
    # another adapter is busy. Fall back to engine activity if unavailable.
    for s in (scores(memory_rows, 'DedicatedUsage'), scores(engine_rows, 'UtilizationPercentage')):
        if s:
            return known[max(s, key=s.get)]
    return 'Multiple GPUs'  # never guess a model when the active adapter is unknown

def short_name(name):
    name = re.sub(r'\b(?:AMD|ATI|NVIDIA|Intel)\s+', '', name, count=1, flags=re.I)
    name = re.sub(r'\b(?:Radeon|GeForce)\s+', '', name, count=1, flags=re.I)
    name = re.sub(r'\s+(?:Graphics|GPU)$', '', name, flags=re.I)
    return name.strip()
