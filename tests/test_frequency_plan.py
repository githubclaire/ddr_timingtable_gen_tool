"""Frequency-plan linkage/validation tests (freq_level / dram_t_ck / DFS)."""
import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import freq_plan  # noqa: E402
import gui  # noqa: E402
from orbit_config import create_orbit_config  # noqa: E402
from ddr_config_init import ddr_config_init  # noqa: E402
from tests.test_gui_matrix import base_params  # noqa: E402


class FrequencyPlanValidationTests(unittest.TestCase):
    def test_all_presets_are_valid(self):
        for dt in ('lpddr4', 'lpddr5'):
            for level in range(5):
                with self.subTest(dt=dt, level=level):
                    main, dfs, size = freq_plan.derive_plan_from_level(dt, level)
                    periods = freq_plan.level_period_preset(dt, level)
                    wck = 630 if dt == 'lpddr5' else None
                    min_tck = 314 if dt == 'lpddr5' else 468
                    errors = freq_plan.validate_frequency_plan(
                        dt, periods, wck, main, dfs, size,
                        min_dram_tck=min_tck)
                    self.assertEqual(errors, [])

    def test_convert_lp5_periods_and_ratio(self):
        entries = freq_plan.convert_periods(
            'lpddr5', [314, 418, 628, 2500], 630)
        self.assertEqual([e['ratio'] for e in entries], [4, 4, 4, 2])
        self.assertEqual([e['t_ck'] for e in entries],
                         [1256, 1672, 2512, 5000])
        # Lowering wck-1to4-upto below 628 changes 628*4 -> 628*2 = 1256.
        bad = freq_plan.convert_periods('lpddr5', [628], 625)
        self.assertEqual(bad[0]['t_ck'], 1256)

    def test_reject_missing_main_or_dfs(self):
        # level 1 expects main 1332 but periods are level 0 (main 1256).
        errs = freq_plan.validate_frequency_plan(
            'lpddr5', [314, 418, 628, 2500], 630,
            1332, [1672, 2512, 5000], 4, min_dram_tck=314)
        self.assertTrue(any('dram_t_ck=1332 is not present' in e
                            for e in errs), errs)
        # custom DFS 1332 missing from periods.
        errs = freq_plan.validate_frequency_plan(
            'lpddr5', [314, 418, 628, 2500], 630,
            1256, [1332, 2512, 5000], 4, min_dram_tck=314)
        self.assertTrue(any('dfs_lvl_t_ck[0]=1332 is not present' in e
                            for e in errs), errs)

    def test_reject_order_duplicate_and_unused_slots(self):
        # DFS must be strictly slower (larger tCK) than main and increasing.
        errs = freq_plan.validate_frequency_plan(
            'lpddr5', [314, 418, 628, 2500], 630,
            1256, [2512, 1672, 5000], 4, min_dram_tck=314)
        self.assertTrue(any('strictly increasing' in e for e in errs), errs)
        errs = freq_plan.validate_frequency_plan(
            'lpddr5', [314, 418, 628, 2500], 630,
            1256, [1256, 2512, 5000], 4, min_dram_tck=314)
        self.assertTrue(any('must be unique' in e for e in errs), errs)
        errs = freq_plan.validate_frequency_plan(
            'lpddr5', [314, 418, 628, 2500], 630,
            1256, [1672, 2512, 5000], 2, min_dram_tck=314)
        self.assertTrue(any('must be 0' in e for e in errs), errs)
        errs = freq_plan.validate_frequency_plan(
            'lpddr5', [314, 418, 628, 2500], 630,
            1256, [0, 2512, 5000], 3, min_dram_tck=314)
        self.assertTrue(any('contiguous' in e for e in errs), errs)
        errs = freq_plan.validate_frequency_plan(
            'lpddr5', [314, 418, 628, 2500], 630,
            1256, [1672, 2512, 5000], 4, min_dram_tck=400)
        self.assertTrue(any('below min-dram-tck' in e for e in errs), errs)

    def test_reject_unsupported_pll_or_rate_map_point(self):
        # 1500 is not in SCP PLL table / rate map.
        errs = freq_plan.validate_frequency_plan(
            'lpddr5', [314, 418, 628, 2500], 630,
            1256, [1500, 2512, 5000], 4, min_dram_tck=314)
        self.assertTrue(any('not present' in e for e in errs), errs)
        self.assertTrue(any('not in SCP ddr_t_ck_rate_map' in e or
                            'not in SCP PLL lookup table' in e
                            for e in errs), errs)
        # PLL table supports 1428/2224 too (custom points not in presets).
        errs = freq_plan.validate_frequency_plan(
            'lpddr5', [314, 357, 418, 556], 630,
            1256, [1428, 1672, 2224], 4, min_dram_tck=314)
        self.assertEqual(errs, [])

    def test_custom_main_override_and_dfs_size_derivation(self):
        cfg = create_orbit_config('lpddr5', False)
        ddr_config_init(cfg, dram_type='lpddr5', ddr_freq_level=0,
                        dram_t_ck=1428,
                        dfs_lvl_t_ck=[1428, 2224, 0])
        self.assertEqual(cfg.dram_t_ck, 1428)
        self.assertEqual(list(cfg.dfs_lvl_t_ck), [1428, 2224, 0])
        self.assertEqual(cfg.timingtable_size, 3)

    def test_gui_rejects_mismatched_plan_and_accepts_supported_custom(self):
        p = base_params('lpddr5')
        p['periods'] = '314 418 556 2500'  # 628 needed for 2512
        with self.assertRaises(ValueError) as cm:
            gui.build_generate_cmd(p)
        self.assertIn('frequency plan validation failed', str(cm.exception))

        # Supported custom main 1456 with matching timing entries; level 0
        # preset DFS [1672,2512,5000] all present.
        p = base_params('lpddr5', **{
            'dram-tck': '1456', 'periods': '364 418 628 2500',
            'dfs-lvl-t-ck-0': '1672', 'dfs-lvl-t-ck-1': '2512',
            'dfs-lvl-t-ck-2': '5000',
        })
        with tempfile.TemporaryDirectory() as td:
            cmd, _ = gui.build_generate_cmd(
                p, workdir=td, absolute_script=True)
            proc = subprocess.run(cmd, cwd=td, capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            with open(os.path.join(td, 'ddr_timing_table.bin'), 'rb') as f:
                data = f.read()
            result = gui.analyze_binary_data(data)
            self.assertTrue(result['success'], result)
            orbit = result['data']['orbit']
            self.assertEqual(orbit['dram_t_ck'], 1456)
            self.assertEqual(list(orbit['dfs_lvl_t_ck']),
                             [1672, 2512, 5000])
            self.assertEqual(orbit['timingtable_size'], 4)

    def test_cli_explicit_level_mismatch_exits_nonzero(self):
        # The direct generator also enforces the check when a frequency
        # level/override is explicitly supplied (SCP/GUI paths).
        args = [
            sys.executable, os.path.join(ROOT, 'gen_timing_params'),
            '--dram-type', 'lpddr5', '--phy-name', 'sphy-v9r8',
            '--speed-bin', '6400', '--dq-width', '16',
            '--orbit-config-density', '16', '--wire-length', '10',
            '--omc-freq-ratio', '1', '--phy-freq-ratio', '1',
            '--wck-1to4-upto', '630', '--wck-always-on-from', '0',
            '--wck-always-on-upto', '630',
            '--orbit-freq-level', '1', '--orbit-config-use-python',
            '--read-dbi-upto', '10000', '--write-dbi-upto', '10000',
            '--write-odt-upto', '10000', '--write-lecc-upto', '625',
            '--read-lecc-upto', '625', '--cpipe-depth', '1',
            '--dpipe-depth', '1',
            '314', '418', '628', '2500',
        ]
        with tempfile.TemporaryDirectory() as td:
            proc = subprocess.run(args, cwd=td, capture_output=True, text=True)
            self.assertNotEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn('frequency plan validation failed', proc.stderr)
            self.assertIn('dram_t_ck=1332', proc.stderr)


if __name__ == '__main__':
    unittest.main(verbosity=2)
