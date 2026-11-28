"""Blackshift runtime defaults from the 2026-11-28 local launch profile.

The four native feature switches remain owned by the launcher and its verified
DLL manager. Agility 620 is a build-time setting, not a runtime switch.
"""

PROFILE = {
    'VICTORY_AFFINITY': 'free',
    'VICTORY_DESCRIPTOR_NORMALIZE': '0',
    'VICTORY_FAULT_UNLOCKED': '0',
    'VICTORY_LEVELS_ON_DEMAND': '0',
    'VICTORY_LIST_RAW_FIX': '1',
    'VICTORY_OWNERLESS_VIEWS': '0',
    'VICTORY_PLACED_ORDER': '1',
    'VICTORY_PORT_CONSTANTS': '1',
    'VICTORY_PORT_CONSTANTS_ORDER': '1',
    'VICTORY_SCRATCH_PRESSURE_MIB': '128',
    'VICTORY_UMBRA_CPU_PATH': '1',
    'VICTORY_UMBRA_DEPENDENCY_BATCH': '0',
    'VICTORY_UMBRA_DIRTY_REFRESH': '1',
    'VICTORY_UMBRA_IDLE_LIST_TRIM': '1',
    'VICTORY_UMBRA_INDIRECT_BARRIER': '1',
    'VICTORY_UMBRA_INDIRECT_SPARSE': '1',
    'VICTORY_UMBRA_LIST_MEMORY_RECLAIM': '0',
    'VICTORY_UMBRA_MEMORY_LAYOUT': '0',
    'VICTORY_UMBRA_MEMORY_MIPS': '0',
    'VICTORY_UMBRA_PERF_TRACE': '1',
    'VICTORY_UMBRA_PLACED_CONSTANTS': '1',
    'VICTORY_UMBRA_QUIET_PIPELINES': '1',
    'VICTORY_UMBRA_SAME_LIST_CUT': '0',
    'VICTORY_UMBRA_SCALAR_CLAMP': '1',
}
NATIVE_SWITCHES = {
    'native_dxc': True,
    'card_dxc': False,
    'native_send': False,
    'mapping_batch': True,
}
MARKER = 'UMBRA_LAUNCH_PROFILE_ACTIVE'


def active(parent):
    return (parent.get('UMBRA_FOXHOUND_SAFE') != '1' and
            parent.get('UMBRA_LAUNCH_PROFILE', 'blackshift').lower() == 'blackshift')


def apply(base, parent, vulkan=False):
    """Apply after play.ps1 filtering, before the verified dependency manager."""
    env = dict(base)
    env.pop(MARKER, None)
    if vulkan or not active(parent):
        return env
    # Explicit inherited values are deliberate A/B overrides, including 0.
    env.update({key: parent.get(key, value) for key, value in PROFILE.items()})
    if env['VICTORY_DESCRIPTOR_NORMALIZE'] != '1' and 'VICTORY_UMBRA_WAVE13_SHAPES' in env:
        env['VICTORY_UMBRA_WAVE13_SHAPES'] = '0'
    env[MARKER] = 'blackshift'
    return env


def native_defaults(parent, dxc_present):
    """UI defaults only: checked dependencies and user selections still win."""
    if parent.get('UMBRA_FOXHOUND_SAFE') == '1':
        return dict.fromkeys(NATIVE_SWITCHES, False)
    result = {}
    for key, default in NATIVE_SWITCHES.items():
        if key == 'mapping_batch' and not active(parent):
            default = False
        result[key] = parent.get('VICTORY_UMBRA_' + key.upper(), '1' if default else '0') == '1'
    for key in ('native_dxc', 'card_dxc'):
        result[key] = result[key] and bool(dxc_present)
    return result


def snapshot(env):
    """Only the allowlisted runtime keys, never paths, secrets or full env."""
    keys = list(PROFILE) + ['VICTORY_UMBRA_' + key.upper() for key in NATIVE_SWITCHES]
    return {key: env[key] for key in sorted(keys) if key in env}
