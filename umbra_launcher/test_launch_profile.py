import unittest
import launch_profile as p


class ProfileTests(unittest.TestCase):
    def test_default_overrides_filtered_runtime_settings(self):
        base = {'VICTORY_AFFINITY': 'console', 'VICTORY_UMBRA_WAVE13_SHAPES': '1',
                'VICTORY_GAME_DIR': 'keep', 'VICTORY_BVH_BUILDER': '0'}
        result = p.apply(base, {})
        self.assertEqual(len(p.PROFILE), 24)
        self.assertEqual(p.PROFILE, {k: result[k] for k in p.PROFILE})
        self.assertEqual(result['VICTORY_GAME_DIR'], 'keep')
        self.assertEqual(result['VICTORY_BVH_BUILDER'], '0')
        self.assertEqual(result['VICTORY_UMBRA_WAVE13_SHAPES'], '0')
        self.assertEqual(base['VICTORY_AFFINITY'], 'console')

    def test_explicit_overrides(self):
        result = p.apply({}, {'VICTORY_UMBRA_CPU_PATH': '0',
                              'VICTORY_SCRATCH_PRESSURE_MIB': '256'})
        self.assertEqual(result['VICTORY_UMBRA_CPU_PATH'], '0')
        self.assertEqual(result['VICTORY_SCRATCH_PRESSURE_MIB'], '256')

    def test_safe_legacy_and_vulkan(self):
        base = {'VICTORY_AFFINITY': 'console'}
        self.assertEqual(p.apply(base, {'UMBRA_FOXHOUND_SAFE': '1'}), base)
        self.assertEqual(p.apply(base, {'UMBRA_LAUNCH_PROFILE': 'legacy'}), base)
        self.assertEqual(p.apply(base, {}, True), base)
        self.assertFalse(any(p.native_defaults({'UMBRA_FOXHOUND_SAFE': '1'}, True).values()))

    def test_verified_dxc_and_mapping_defaults(self):
        self.assertEqual(p.native_defaults({}, True), p.NATIVE_SWITCHES)
        self.assertFalse(p.native_defaults({}, False)['native_dxc'])
        self.assertFalse(p.native_defaults({'VICTORY_UMBRA_MAPPING_BATCH': '0'}, True)['mapping_batch'])
        self.assertFalse(p.native_defaults({'UMBRA_LAUNCH_PROFILE': 'legacy'}, True)['mapping_batch'])

    def test_snapshot_excludes_secrets(self):
        result = p.snapshot(p.apply({'SECRET': 'hidden', 'VICTORY_GAME_DIR': 'hidden'}, {}))
        self.assertEqual(result, p.PROFILE)


if __name__ == '__main__':
    unittest.main()
