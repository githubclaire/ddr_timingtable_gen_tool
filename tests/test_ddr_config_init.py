"""Direct unit coverage for ddr_config_init / orbit_config serialization."""
import ctypes
import os
import struct
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from orbit_config import (  # noqa: E402
    create_orbit_config, make_orbit_config_class, orbit_config_prefix_size,
    EMMC_CM4_TIME_TB_SIZE, TIMING_TABLE_BIN_SIZE,
)
from ddr_config_init import (  # noqa: E402
    ddr_config_init, generate_orbit_config_binary, _t_ck_set,
    calculate_target_ddr_size_mb,
)
from gui import _load_cfg_from_data  # noqa: E402
from orbit_config import DRAM0_BASE, DRAM0_SIZE, DRAM1_BASE  # noqa: E402


class DefaultsAndOverrides(unittest.TestCase):
    def test_lp5_defaults(self):
        cfg = create_orbit_config('lpddr5', False)
        ddr_config_init(cfg, dram_type='lpddr5', density=16)
        self.assertEqual(cfg.rclk_t_ck, 20000)
        self.assertEqual(cfg.dram_t_ck, 1256)
        self.assertEqual(cfg.timingtable_size, 4)
        self.assertEqual(list(cfg.dfs_lvl_t_ck), [1672, 2512, 5000])
        self.assertEqual(cfg.density, 16)
        self.assertEqual(cfg.density_code, 7)  # LP5 positional == canonical
        self.assertEqual(cfg.num_rank, 1)
        self.assertEqual(cfg.phy_odt, 5)
        self.assertEqual(cfg.link_err_cnt_th, 2)
        self.assertEqual(cfg.bg_intr_size, 2)  # PAGE_SIZE_16
        self.assertEqual(cfg.initial_training, 1)
        self.assertEqual(cfg.zq_calibration_period, 160000)
        self.assertEqual(cfg.temp_sensing_period, 32000)
        self.assertEqual(cfg.periodic_training_period, 32928)
        self.assertEqual(cfg.dynamic_power_down_threshold, 65535)
        self.assertEqual(cfg.dynamic_self_refresh_threshold, 32768)
        self.assertEqual(cfg.phy_idle_cnt_th, 128)
        self.assertEqual(cfg.t_refiab, 3904000)
        self.assertEqual(cfg.t_refipb, 488000)
        self.assertEqual(cfg.t_zqcal, 1000000)
        self.assertEqual(cfg.regional_clock_gating, 0)
        self.assertEqual(cfg.dram_clock_gating, 0)

    def test_lp4_defaults(self):
        cfg = create_orbit_config('lpddr4', False)
        ddr_config_init(cfg, dram_type='lpddr4', density=8)
        # Original SCP toolchain positional mapping: [2,3,4,6,8,12,16]
        self.assertEqual(cfg.density_code, 4)
        self.assertEqual(cfg.dram_t_ck, 471)
        self.assertEqual(cfg.bg_intr_size, 0)
        self.assertEqual(cfg.link_err_cnt_th, 0)
        self.assertEqual(cfg.lpddr4_rpre, 0)
        self.assertEqual(list(cfg.dfs_lvl_t_ck), [938, 1631, 2500])

    def test_freq_levels_and_tables(self):
        lp5 = {
            0: [1256, 1672, 2512, 5000],
            1: [1332, 1672, 2512, 5000],
            2: [1456, 1672, 2512, 5000],
            3: [1672, 2512, 5000],
            4: [2512, 5000],
        }
        lp4 = {
            0: [471, 938, 1631, 2500],
            1: [471, 938, 1631, 2500],
            2: [938, 1631, 2500],
            3: [1631, 2500],
            4: [2500],
        }
        for dram_type, tables in (('lpddr5', lp5), ('lpddr4', lp4)):
            for level, table in tables.items():
                cfg = create_orbit_config(dram_type, False)
                ddr_config_init(cfg, dram_type=dram_type,
                                ddr_freq_level=level)
                self.assertEqual(cfg.dram_t_ck, table[0])
                self.assertEqual(cfg.timingtable_size, len(table))
                self.assertEqual(
                    list(cfg.dfs_lvl_t_ck),
                    (table[1:] + [0, 0, 0])[:3])
        # Legacy lp5_freq_set is ignored; level 0 is the 6400 set.
        cfg = create_orbit_config('lpddr5', False)
        ddr_config_init(cfg, dram_type='lpddr5', lp5_freq_set='6000')
        self.assertEqual(cfg.dram_t_ck, 1256)

    def test_two_channel_and_default_ch(self):
        cfg = create_orbit_config('lpddr5', True)
        ddr_config_init(cfg, dram_type='lpddr5', two_channel=True)
        self.assertEqual(cfg.omc_channel, 2)
        self.assertEqual(cfg.base_addr_id[0], 0x51120000)
        self.assertEqual(cfg.base_addr_id[2], 0x51140000)
        self.assertEqual(cfg.region_start[0], 0x0040000000)
        # 2ch/16Gb/rank1 = 8192MB total -> high region = 6GiB.
        self.assertEqual(cfg.num_of_region, 2)
        self.assertEqual(cfg.region_end[1], (DRAM1_BASE + 6 * 1024**3 - 1) // 2)

        cfg = create_orbit_config('lpddr4', False)
        ddr_config_init(cfg, dram_type='lpddr4', default_ch=1)
        self.assertEqual(cfg.omc_channel, 1)
        self.assertEqual(cfg.base_addr, 0x51140000)
        self.assertEqual(cfg.base_addr_id[0], 0x51140000)

    def test_capacity_derivation_and_regions(self):
        self.assertEqual(calculate_target_ddr_size_mb(16, 1, 0, 16, False), 4096)
        self.assertEqual(calculate_target_ddr_size_mb(16, 1, 0, 16, True), 8192)
        self.assertEqual(calculate_target_ddr_size_mb(8, 2, 0, 16, True), 8192)
        self.assertEqual(calculate_target_ddr_size_mb(8, 2, 1, 16, True), 12288)
        self.assertEqual(calculate_target_ddr_size_mb(16, 1, 0, 8, True), 16384)

        # 1ch 16Gb rank1 = 4GiB: low 2GiB + high 2GiB.
        cfg = create_orbit_config('lpddr5', False)
        ddr_config_init(cfg, dram_type='lpddr5', density=16)
        self.assertEqual(cfg.num_of_region, 2)
        self.assertEqual(cfg.region_start[0], DRAM0_BASE)
        self.assertEqual(cfg.region_end[0], DRAM0_BASE + DRAM0_SIZE - 1)
        self.assertEqual(cfg.region_start[1], DRAM1_BASE)
        self.assertEqual(cfg.region_end[1], DRAM1_BASE + 2 * 1024**3 - 1)

        # 1ch 8Gb rank1 = 2GiB: high region disabled.
        cfg = create_orbit_config('lpddr5', False)
        ddr_config_init(cfg, dram_type='lpddr5', density=8)
        self.assertEqual(cfg.num_of_region, 1)
        self.assertEqual(cfg.region_start[0], DRAM0_BASE)
        self.assertEqual(cfg.region_end[0], DRAM0_BASE + 2 * 1024**3 - 1)
        self.assertEqual(cfg.region_start[1], 0)
        self.assertEqual(cfg.region_end[1], 0)

        # 2ch 4Gb rank1 = 2GiB total, single region with 2ch address halving.
        cfg = create_orbit_config('lpddr5', True)
        ddr_config_init(cfg, dram_type='lpddr5', density=4, two_channel=True)
        self.assertEqual(cfg.num_of_region, 1)
        self.assertEqual(cfg.region_end[0], (DRAM0_BASE + 2 * 1024**3 - 1) // 2)
        self.assertEqual(cfg.region_end[1], 0)

        # 2ch 2Gb rank1 = 1GiB total (< DRAM0_SIZE).
        cfg = create_orbit_config('lpddr5', True)
        ddr_config_init(cfg, dram_type='lpddr5', density=2, two_channel=True)
        self.assertEqual(cfg.num_of_region, 1)
        self.assertEqual(cfg.region_end[0],
                         (DRAM0_BASE + 1 * 1024**3 - 1) // 2)

        # 2ch 8Gb rank1 = 4GiB total: low 2GiB + high 2GiB.
        cfg = create_orbit_config('lpddr5', True)
        ddr_config_init(cfg, dram_type='lpddr5', density=8, two_channel=True)
        self.assertEqual(cfg.num_of_region, 2)
        self.assertEqual(cfg.region_end[1],
                         (DRAM1_BASE + 2 * 1024**3 - 1) // 2)

        # Explicit target override (e.g. board/haPS target size).
        cfg = create_orbit_config('lpddr5', False)
        ddr_config_init(cfg, dram_type='lpddr5',
                        target_ddr_size_mb=2048)
        self.assertEqual(cfg.num_of_region, 1)
        self.assertEqual(cfg.region_end[0], DRAM0_BASE + 2 * 1024**3 - 1)

    def test_geometry_and_mixed(self):
        cfg = create_orbit_config('lpddr5', True)
        ddr_config_init(cfg, dram_type='lpddr5', density=16,
                        num_rank=2, byte_mode=1, mixed=1, dq_width=8)
        self.assertEqual(cfg.chip[0].num_row, 17)
        self.assertEqual(cfg.chip[1].num_row, 18)
        self.assertEqual(cfg.dq_width, 8)
        self.assertEqual(cfg.mrr_byte_lane, 0xFF)
        self.assertEqual(cfg.chip[0].size, 32)
        self.assertEqual(cfg.chip[1].size, 64)

    def test_scalar_overrides(self):
        cfg = create_orbit_config('lpddr5', False)
        ddr_config_init(cfg, dram_type='lpddr5', dfs_lvl_t_ck=[1500, 1700, 2600],
                        dynamic_power_down_threshold=4096,
                        t_refiab=1234567, zq_bg_mode=0)
        self.assertEqual(list(cfg.dfs_lvl_t_ck), [1500, 1700, 2600])
        self.assertEqual(cfg.dynamic_power_down_threshold, 4096)
        self.assertEqual(cfg.t_refiab, 1234567)
        self.assertEqual(cfg.zq_bg_mode, 0)

    def test_invalid_inputs(self):
        cfg = create_orbit_config('lpddr5', False)
        with self.assertRaises(ValueError):
            ddr_config_init(cfg, dram_type='lpddr5', ddr_freq_level=5)
        with self.assertRaises(ValueError):
            ddr_config_init(cfg, dram_type='lpddr5', lp5_freq_set='1111')
        with self.assertRaises(ValueError):
            _t_ck_set('lpddr5', 0, 'bad')
        with self.assertRaises(ValueError):
            ddr_config_init(cfg, dram_type='lpddr5', periodic_training_period=65536)
        with self.assertRaises(ValueError):
            ddr_config_init(cfg, dram_type='lpddr5', dynamic_self_refresh_threshold=65536)
        with self.assertRaises(ValueError):
            ddr_config_init(cfg, dram_type='lpddr5', dynamic_power_down_threshold=65536)
        # byte_mode is linked to dq_width (x8 iff dq_width == 8).
        with self.assertRaises(ValueError):
            ddr_config_init(cfg, dram_type='lpddr5', dq_width=8, byte_mode=0)
        with self.assertRaises(ValueError):
            ddr_config_init(cfg, dram_type='lpddr5', dq_width=16, byte_mode=1)
        with self.assertRaises(ValueError):
            ddr_config_init(cfg, dram_type='lpddr5', byte_mode=2)
        # Board swap fields are 8-bit masks.
        ddr_config_init(cfg, dram_type='lpddr5', mrr_byte_lane=0xA5,
                        byte_lane_inversion=0x03)
        self.assertEqual(cfg.mrr_byte_lane, 0xA5)
        self.assertEqual(cfg.byte_lane_inversion, 0x03)
        with self.assertRaises(ValueError):
            ddr_config_init(cfg, dram_type='lpddr5', mrr_byte_lane=0x100)
        with self.assertRaises(ValueError):
            ddr_config_init(cfg, dram_type='lpddr5', byte_lane_inversion=-1)

    def test_phy_odt_3bit_range_and_cli_validation(self):
        cfg = create_orbit_config('lpddr5', False)
        ddr_config_init(cfg, dram_type='lpddr5', phy_odt=7)
        self.assertEqual(cfg.phy_odt, 7)
        with self.assertRaises(ValueError):
            ddr_config_init(cfg, dram_type='lpddr5', phy_odt=8)
        with self.assertRaises(ValueError):
            ddr_config_init(cfg, dram_type='lpddr5', phy_odt=-1)
        # CLI path also rejects out-of-range values instead of truncating.
        import subprocess
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        proc = subprocess.run(
            [sys.executable, os.path.join(root, 'gen_timing_params'),
             '--dram-type', 'lpddr5', '--phy-name', 'sphy-v9r8',
             '--speed-bin', '6400', '--dq-width', '16',
             '--orbit-config-density', '16',
             '--wire-length', '10', '--cpipe-depth', '1', '--dpipe-depth', '1',
             '--omc-freq-ratio', '1', '--phy-freq-ratio', '1',
             '--orbit-phy-odt', '8', '--orbit-config-use-python',
             '314', '418', '628', '2500'],
            cwd=root, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn('phy_odt=8', proc.stderr + proc.stdout)

    def test_dq_width_byte_mode_link_and_swap_cli(self):
        import subprocess
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        common = [
            '--dram-type', 'lpddr5', '--phy-name', 'sphy-v9r8',
            '--speed-bin', '6400', '--wire-length', '10',
            '--cpipe-depth', '1', '--dpipe-depth', '1',
            '--omc-freq-ratio', '1', '--phy-freq-ratio', '1',
            '--orbit-config-density', '16', '--orbit-config-use-python',
            '314', '418', '628', '2500']

        def run_with(dq_args):
            return subprocess.run(
                [sys.executable, os.path.join(root, 'gen_timing_params')] +
                common[:6] + dq_args + common[6:],
                cwd=root, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True)

        # Explicit mismatch is rejected.
        proc = run_with(['--dq-width', '8', '--orbit-byte-mode', '0'])
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn('mismatch', (proc.stdout + proc.stderr).lower())
        # Omitted --orbit-byte-mode is derived from --dq-width.
        proc = run_with(['--dq-width', '8'])
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        # Board swap masks: valid hex accepted; out-of-range rejected.
        proc = run_with(['--dq-width', '16', '--orbit-mrr-byte-lane', '0xA5',
                         '--orbit-byte-lane-inversion', '0x03'])
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        proc = run_with(['--dq-width', '16', '--orbit-mrr-byte-lane', '256'])
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn('mrr_byte_lane=256', proc.stdout + proc.stderr)


class OdtOverrideTests(unittest.TestCase):
    def test_default_mask_zero_and_legacy_tail(self):
        for dram_type in ('lpddr4', 'lpddr5'):
            cfg = create_orbit_config(dram_type, False)
            ddr_config_init(cfg, dram_type=dram_type)
            self.assertEqual(cfg.odt_override_mask, 0)
            for name in (
                'odt_dq_code', 'odt_ca_code', 'odt_soc_code',
                'odt_wck_code', 'odt_wck_en', 'odt_nt_dq_code',
                'odt_cs_code', 'odt_cs_odt_op', 'odt_x8_odtd_lower',
                'odt_x8_odtd_upper', 'odt_lp4_odte_ck',
                'odt_lp4_odte_cs', 'odt_lp4_odtd_ca',
            ):
                self.assertEqual(getattr(cfg, name), 0, '%s/%s' % (dram_type, name))

    def test_single_field_infers_mask_bit(self):
        cfg = create_orbit_config('lpddr5', False)
        ddr_config_init(cfg, dram_type='lpddr5', odt_dq_code=4)
        self.assertEqual(cfg.odt_override_mask, 1 << 0)
        self.assertEqual(cfg.odt_dq_code, 4)
        self.assertEqual(cfg.odt_ca_code, 0)
        cfg4 = create_orbit_config('lpddr4', False)
        ddr_config_init(cfg4, dram_type='lpddr4',
                        odt_lp4_odte_ck=1, odt_x8_odtd_upper=1)
        self.assertEqual(cfg4.odt_override_mask, (1 << 10) | (1 << 9))
        self.assertEqual(cfg4.odt_lp4_odte_ck, 1)
        self.assertEqual(cfg4.odt_x8_odtd_upper, 1)
        self.assertEqual(cfg4.odt_dq_code, 0)

    def test_explicit_mask_selects_fields_and_fills_defaults(self):
        cfg = create_orbit_config('lpddr5', False)
        ddr_config_init(cfg, dram_type='lpddr5', odt_override_mask=0x1FFF)
        self.assertEqual(cfg.odt_override_mask, 0x1FFF)
        self.assertEqual(cfg.odt_dq_code, 5)
        self.assertEqual(cfg.odt_ca_code, 2)
        self.assertEqual(cfg.odt_soc_code, 6)
        self.assertEqual(cfg.odt_wck_code, 5)
        self.assertEqual(cfg.odt_wck_en, 1)
        self.assertEqual(cfg.odt_nt_dq_code, 3)
        self.assertEqual(cfg.odt_cs_odt_op, 1)
        # Explicit mask 0 ignores supplied field values.
        cfg2 = create_orbit_config('lpddr5', False)
        ddr_config_init(cfg2, dram_type='lpddr5', odt_override_mask=0,
                        odt_dq_code=4, odt_ca_code=1)
        self.assertEqual(cfg2.odt_override_mask, 0)
        self.assertEqual(cfg2.odt_dq_code, 0)
        self.assertEqual(cfg2.odt_ca_code, 0)
        # Out of range rejected.
        with self.assertRaises(ValueError):
            ddr_config_init(cfg2, dram_type='lpddr5', odt_dq_code=8)
        with self.assertRaises(ValueError):
            ddr_config_init(cfg2, dram_type='lpddr5',
                            odt_override_mask=0x2000)

    def test_cli_single_override_and_mask(self):
        import subprocess
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        base = [
            sys.executable, os.path.join(root, 'gen_timing_params'),
            '--dram-type', 'lpddr5', '--phy-name', 'sphy-v9r8',
            '--speed-bin', '6400', '--dq-width', '16',
            '--orbit-config-density', '16', '--wire-length', '10',
            '--cpipe-depth', '1', '--dpipe-depth', '1',
            '--omc-freq-ratio', '1', '--phy-freq-ratio', '1',
            '--orbit-config-use-python', '314', '418', '628', '2500']
        proc = subprocess.run(base + ['--orbit-odt-dq-code', '4'],
                              cwd=root, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        with open(os.path.join(root, 'ddr_timing_table.bin'), 'rb') as f:
            data = f.read()
        cfg = _load_cfg_from_data(data, 'lpddr5', False)
        self.assertEqual(cfg.odt_override_mask, 1)
        self.assertEqual(cfg.odt_dq_code, 4)
        self.assertEqual(cfg.odt_ca_code, 0)
        # Default (no ODT flags) keeps mask 0 and zero tail fields.
        proc = subprocess.run(base, cwd=root, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        with open(os.path.join(root, 'ddr_timing_table.bin'), 'rb') as f:
            data = f.read()
        cfg = _load_cfg_from_data(data, 'lpddr5', False)
        self.assertEqual(cfg.odt_override_mask, 0)
        self.assertEqual(cfg.odt_dq_code, 0)


class Serialization(unittest.TestCase):
    def test_prefix_sizes(self):
        self.assertEqual(orbit_config_prefix_size('lpddr4', False), 388)
        self.assertEqual(orbit_config_prefix_size('lpddr4', True), 436)
        self.assertEqual(orbit_config_prefix_size('lpddr5', False), 388)
        self.assertEqual(orbit_config_prefix_size('lpddr5', True), 436)

    def test_binary_is_4k_and_prefix_only(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, 'ddr.bin')
            with open(path, 'wb') as f:
                f.write(b'\0' * 0x700)  # timing-table stub
            generate_orbit_config_binary('lpddr5', False, 16, output_file=path)
            self.assertEqual(os.path.getsize(path), TIMING_TABLE_BIN_SIZE)
            with open(path, 'rb') as f:
                data = f.read()
            cfg = _load_cfg_from_data(data, 'lpddr5', False)
            self.assertEqual(cfg.density, 16)
            # bytes after the prefix are zero padding
            prefix = orbit_config_prefix_size('lpddr5', False)
            self.assertEqual(data[0x800 + prefix:0x1000],
                             b'\0' * (0x1000 - 0x800 - prefix))

    def test_rejects_oversized_timing_table(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, 'ddr.bin')
            with open(path, 'wb') as f:
                f.write(b'\0' * 0x900)
            with self.assertRaises(ValueError):
                generate_orbit_config_binary('lpddr5', False, 16, output_file=path)

    def test_rejects_wrong_offset(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, 'ddr.bin')
            with open(path, 'wb') as f:
                f.write(b'\0' * 0x700)
            with self.assertRaises(ValueError):
                generate_orbit_config_binary('lpddr5', False, 16,
                                             output_file=path, offset=0x1000)


if __name__ == '__main__':
    unittest.main(verbosity=2)
