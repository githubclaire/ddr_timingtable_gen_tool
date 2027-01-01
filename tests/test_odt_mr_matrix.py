"""Full MR/ODT override matrix, CLI/JSON contracts and MR header generation.

Covers all 13 append-only ODT override mask bits individually and combined for
LPDDR4/LPDDR5, explicit mask=0 fallback, range validation, Python/JSON/C orbit
path boundaries, active-low ODT fields, and the MR helper-header macros.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from orbit_config import (  # noqa: E402
    create_orbit_config, make_orbit_config_class, orbit_config_prefix_size,
)
from orbit_field_registry import (  # noqa: E402
    ODT_DEFAULTS, ODT_DEFAULT_MASK, ODT_FIELD_BITS, ODT_OVERRIDE_ALL,
    default_odt_config, validate_orbit_values,
)
from ddr_config_init import (  # noqa: E402
    ddr_config_init, generate_orbit_config_binary,
)
import gui  # noqa: E402
from gui import _load_cfg_from_data  # noqa: E402

EXPECTED_BITS = [
    ('odt_dq_code', 0),
    ('odt_ca_code', 1),
    ('odt_soc_code', 2),
    ('odt_wck_code', 3),
    ('odt_wck_en', 4),
    ('odt_nt_dq_code', 5),
    ('odt_cs_code', 6),
    ('odt_cs_odt_op', 7),
    ('odt_x8_odtd_lower', 8),
    ('odt_x8_odtd_upper', 9),
    ('odt_lp4_odte_ck', 10),
    ('odt_lp4_odte_cs', 11),
    ('odt_lp4_odtd_ca', 12),
]

ODT_CLI_FLAGS = {
    'odt_override_mask': '--orbit-odt-override-mask',
    'odt_dq_code': '--orbit-odt-dq-code',
    'odt_ca_code': '--orbit-odt-ca-code',
    'odt_soc_code': '--orbit-odt-soc-code',
    'odt_wck_code': '--orbit-odt-wck-code',
    'odt_wck_en': '--orbit-odt-wck-en',
    'odt_nt_dq_code': '--orbit-odt-nt-dq-code',
    'odt_cs_code': '--orbit-odt-cs-code',
    'odt_cs_odt_op': '--orbit-odt-cs-odt-op',
    'odt_x8_odtd_lower': '--orbit-odt-x8-odtd-lower',
    'odt_x8_odtd_upper': '--orbit-odt-x8-odtd-upper',
    'odt_lp4_odte_ck': '--orbit-odt-lp4-odte-ck',
    'odt_lp4_odte_cs': '--orbit-odt-lp4-odte-cs',
    'odt_lp4_odtd_ca': '--orbit-odt-lp4-odtd-ca',
}

# Values exercising the top of each range and distinct from defaults.
CUSTOM_VALUES = {
    'odt_dq_code': 4,
    'odt_ca_code': 1,
    'odt_soc_code': 5,
    'odt_wck_code': 2,
    'odt_wck_en': 0,
    'odt_nt_dq_code': 6,
    'odt_cs_code': 2,
    'odt_cs_odt_op': 0,
    'odt_x8_odtd_lower': 1,
    'odt_x8_odtd_upper': 1,
    'odt_lp4_odte_ck': 1,
    'odt_lp4_odte_cs': 1,
    'odt_lp4_odtd_ca': 1,
}

BASES = {
    'lpddr5': [
        '--dram-type', 'lpddr5', '--phy-name', 'sphy-v9r8',
        '--speed-bin', '6400', '--dq-width', '16',
        '--wire-length', '10',
        '--cpipe-depth', '1', '--dpipe-depth', '1',
        '--omc-freq-ratio', '1', '--phy-freq-ratio', '1',
        '--wck-1to4-upto', '630', '--wck-always-on-from', '0',
        '--wck-always-on-upto', '630',
    ],
    'lpddr4': [
        '--dram-type', 'lpddr4', '--phy-name', 'sphy-v9r8',
        '--speed-bin', '4266', '--dq-width', '16',
        '--wire-length', '10',
        '--cpipe-depth', '1', '--dpipe-depth', '1',
        '--omc-freq-ratio', '2', '--phy-freq-ratio', '2',
    ],
}
PERIODS = {
    'lpddr5': ['314', '418', '628', '2500'],
    'lpddr4': ['471', '938', '1631', '2500'],
}


def _run_gen(args, cwd=ROOT):
    return subprocess.run(
        [sys.executable, os.path.join(ROOT, 'gen_timing_params')] + args,
        cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


def _read_prefix(path, dram_type):
    with open(path, 'rb') as f:
        data = f.read()
    return _load_cfg_from_data(data, dram_type, False)


class OdtRegistryContract(unittest.TestCase):
    def test_mask_bits_and_defaults_match_contract(self):
        self.assertEqual(ODT_OVERRIDE_ALL, 0x1FFF)
        self.assertEqual(ODT_DEFAULT_MASK, 0)
        self.assertEqual([(k, ODT_FIELD_BITS[k]) for k, _ in
                          EXPECTED_BITS][0], EXPECTED_BITS[0])
        self.assertEqual(ODT_FIELD_BITS, dict(EXPECTED_BITS))
        for dt in ('lpddr4', 'lpddr5'):
            d = default_odt_config(dt)
            self.assertEqual(d, ODT_DEFAULTS[dt])
            self.assertEqual(d['odt_override_mask'], 0)
            for field, _ in EXPECTED_BITS:
                self.assertIn(field, d)

    def test_validate_orbit_values_ranges(self):
        self.assertEqual(validate_orbit_values(CUSTOM_VALUES), [])
        self.assertEqual(validate_orbit_values({
            'odt_override_mask': 0x1FFF,
            'odt_cs_code': 3,
            'odt_dq_code': 7,
            'odt_wck_en': 1,
        }), [])
        for field, bad in (
            ('odt_override_mask', 0x2000),
            ('odt_override_mask', -1),
            ('odt_dq_code', 8),
            ('odt_ca_code', 8),
            ('odt_soc_code', 8),
            ('odt_wck_code', 8),
            ('odt_nt_dq_code', 8),
            ('odt_cs_code', 4),
            ('odt_cs_odt_op', 2),
            ('odt_wck_en', 2),
            ('odt_x8_odtd_lower', 2),
            ('odt_x8_odtd_upper', 2),
            ('odt_lp4_odte_ck', 2),
            ('odt_lp4_odte_cs', 2),
            ('odt_lp4_odtd_ca', 2),
        ):
            errors = validate_orbit_values({field: bad})
            self.assertTrue(errors, '%s=%r should be rejected' % (field, bad))


class OdtSerializationMatrix(unittest.TestCase):
    def _roundtrip_prefix(self, dram_type, **kwargs):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, 'ddr.bin')
            with open(path, 'wb') as f:
                f.write(b'\0' * 0x700)
            generate_orbit_config_binary(
                dram_type, False, 16, output_file=path, **kwargs)
            with open(path, 'rb') as f:
                data = f.read()
            self.assertEqual(len(data), 0x1000)
            return _load_cfg_from_data(data, dram_type, False)

    def test_each_of_13_bits_individually(self):
        for dt in ('lpddr4', 'lpddr5'):
            for field, bit in EXPECTED_BITS:
                value = CUSTOM_VALUES[field]
                cfg = self._roundtrip_prefix(dt, **{field: value})
                self.assertEqual(cfg.odt_override_mask, 1 << bit,
                                 '%s/%s mask' % (dt, field))
                self.assertEqual(getattr(cfg, field), value,
                                 '%s/%s value' % (dt, field))
                for other, _ in EXPECTED_BITS:
                    if other == field:
                        continue
                    self.assertEqual(getattr(cfg, other), 0,
                                     '%s/%s leaked into %s' % (dt, field, other))

    def test_all_13_bits_combined_mask_0x1fff(self):
        for dt in ('lpddr4', 'lpddr5'):
            kwargs = dict(CUSTOM_VALUES)
            kwargs['odt_override_mask'] = 0x1FFF
            cfg = self._roundtrip_prefix(dt, **kwargs)
            self.assertEqual(cfg.odt_override_mask, 0x1FFF)
            for field, _ in EXPECTED_BITS:
                self.assertEqual(getattr(cfg, field), CUSTOM_VALUES[field],
                                 '%s/%s combined' % (dt, field))

    def test_mask_zero_discards_values_and_partial_mask_zeros_rest(self):
        for dt in ('lpddr4', 'lpddr5'):
            kwargs = dict(CUSTOM_VALUES)
            kwargs['odt_override_mask'] = 0
            cfg = self._roundtrip_prefix(dt, **kwargs)
            self.assertEqual(cfg.odt_override_mask, 0)
            for field, _ in EXPECTED_BITS:
                self.assertEqual(getattr(cfg, field), 0,
                                 '%s/%s mask=0' % (dt, field))
            # Only bit 0 (DQ) selected; supplied values for other bits must
            # not be stored.
            kwargs['odt_override_mask'] = 1
            cfg2 = self._roundtrip_prefix(dt, **kwargs)
            self.assertEqual(cfg2.odt_override_mask, 1)
            self.assertEqual(cfg2.odt_dq_code, CUSTOM_VALUES['odt_dq_code'])
            for field, bit in EXPECTED_BITS:
                if bit == 0:
                    continue
                self.assertEqual(getattr(cfg2, field), 0,
                                 '%s/%s unselected' % (dt, field))

    def test_partial_mask_fills_missing_selected_fields_from_defaults(self):
        for dt in ('lpddr4', 'lpddr5'):
            defaults = default_odt_config(dt)
            cfg = self._roundtrip_prefix(
                dt, odt_override_mask=0x1FFF, odt_dq_code=4)
            self.assertEqual(cfg.odt_dq_code, 4)
            for field, _ in EXPECTED_BITS:
                if field == 'odt_dq_code':
                    continue
                self.assertEqual(getattr(cfg, field), defaults[field],
                                 '%s/%s default fill' % (dt, field))

    def test_invalid_field_values_rejected_by_init(self):
        cfg = create_orbit_config('lpddr5', False)
        for field, bad in (
            ('odt_override_mask', 0x2000),
            ('odt_dq_code', 8),
            ('odt_ca_code', 8),
            ('odt_soc_code', 8),
            ('odt_wck_code', 8),
            ('odt_wck_en', 2),
            ('odt_nt_dq_code', 8),
            ('odt_cs_code', 4),
            ('odt_cs_odt_op', 2),
            ('odt_x8_odtd_lower', 2),
            ('odt_x8_odtd_upper', 2),
            ('odt_lp4_odte_ck', 2),
            ('odt_lp4_odte_cs', 2),
            ('odt_lp4_odtd_ca', 2),
        ):
            with self.assertRaises(ValueError, msg='%s=%r' % (field, bad)):
                ddr_config_init(cfg, dram_type='lpddr5', **{field: bad})


class OdtCliAndJsonMatrix(unittest.TestCase):
    def _run_python(self, dt, extra):
        args = BASES[dt] + ['--orbit-config-use-python'] + extra + PERIODS[dt]
        proc = _run_gen(args)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        return proc

    def test_cli_all_13_overrides_lp4_and_lp5(self):
        for dt in ('lpddr4', 'lpddr5'):
            extra = ['--orbit-odt-override-mask', '0x1fff']
            for field, flag in ODT_CLI_FLAGS.items():
                if field == 'odt_override_mask':
                    continue
                value = CUSTOM_VALUES[field]
                extra.extend([flag, '0x%x' % value if value > 9 else str(value)])
            self._run_python(dt, extra)
            cfg = _read_prefix(os.path.join(ROOT, 'ddr_timing_table.bin'), dt)
            self.assertEqual(cfg.odt_override_mask, 0x1FFF)
            for field, _ in EXPECTED_BITS:
                self.assertEqual(getattr(cfg, field), CUSTOM_VALUES[field],
                                 '%s/%s CLI' % (dt, field))

    def test_json_overrides_all_fields_and_validation(self):
        for dt in ('lpddr4', 'lpddr5'):
            payload = dict(CUSTOM_VALUES)
            payload['odt_override_mask'] = 0x1FFF
            with tempfile.NamedTemporaryFile(
                    mode='w', suffix='.json', delete=False) as jf:
                json.dump(payload, jf)
                jpath = jf.name
            try:
                self._run_python(dt, ['--orbit-config-json', jpath])
            finally:
                os.unlink(jpath)
            cfg = _read_prefix(os.path.join(ROOT, 'ddr_timing_table.bin'), dt)
            self.assertEqual(cfg.odt_override_mask, 0x1FFF)
            for field, _ in EXPECTED_BITS:
                self.assertEqual(getattr(cfg, field), CUSTOM_VALUES[field],
                                 '%s/%s JSON' % (dt, field))

        # JSON supplies ODT fields without a mask: mask bits inferred, other
        # mask bits remain clear.
        with tempfile.NamedTemporaryFile(
                mode='w', suffix='.json', delete=False) as jf:
            json.dump({'odt_dq_code': 4, 'odt_ca_code': 1}, jf)
            jpath = jf.name
        try:
            self._run_python('lpddr5', ['--orbit-config-json', jpath])
        finally:
            os.unlink(jpath)
        cfg = _read_prefix(os.path.join(ROOT, 'ddr_timing_table.bin'), 'lpddr5')
        self.assertEqual(cfg.odt_override_mask, (1 << 0) | (1 << 1))
        self.assertEqual(cfg.odt_dq_code, 4)
        self.assertEqual(cfg.odt_ca_code, 1)
        self.assertEqual(cfg.odt_soc_code, 0)

        # Invalid JSON ODT values are rejected after merging.
        for bad in ({'odt_dq_code': 8}, {'odt_cs_code': 4},
                    {'odt_override_mask': 0x2000},
                    {'odt_x8_odtd_lower': 2}):
            with tempfile.NamedTemporaryFile(
                    mode='w', suffix='.json', delete=False) as jf:
                json.dump(bad, jf)
                jpath = jf.name
            try:
                proc = _run_gen(BASES['lpddr5'] + [
                    '--orbit-config-use-python', '--orbit-config-json', jpath,
                ] + PERIODS['lpddr5'])
            finally:
                os.unlink(jpath)
            self.assertNotEqual(proc.returncode, 0, bad)
            self.assertIn('orbit_config validation failed',
                          proc.stdout + proc.stderr)

    def test_invalid_cli_odt_values_rejected(self):
        for extra in (
            ['--orbit-odt-dq-code', '8'],
            ['--orbit-odt-ca-code', '8'],
            ['--orbit-odt-soc-code', '8'],
            ['--orbit-odt-wck-code', '8'],
            ['--orbit-odt-nt-dq-code', '8'],
            ['--orbit-odt-cs-code', '4'],
            ['--orbit-odt-wck-en', '2'],
            ['--orbit-odt-cs-odt-op', '2'],
            ['--orbit-odt-x8-odtd-lower', '2'],
            ['--orbit-odt-x8-odtd-upper', '2'],
            ['--orbit-odt-lp4-odte-ck', '2'],
            ['--orbit-odt-lp4-odte-cs', '2'],
            ['--orbit-odt-lp4-odtd-ca', '2'],
            ['--orbit-odt-override-mask', '0x2000'],
        ):
            proc = _run_gen(BASES['lpddr5'] + [
                '--orbit-config-use-python'] + extra + PERIODS['lpddr5'])
            self.assertNotEqual(proc.returncode, 0, extra)
            self.assertIn('orbit_config validation failed',
                          proc.stdout + proc.stderr)

    def test_c_path_rejects_python_only_overrides(self):
        c_base = BASES['lpddr5'] + PERIODS['lpddr5']
        rejects = [
            (['--orbit-odt-override-mask', '0x1fff'],
             '--orbit-odt-override-mask'),
            (['--orbit-odt-dq-code', '4'], '--orbit-odt-dq-code'),
            (['--orbit-odt-ca-code', '1'], '--orbit-odt-ca-code'),
            (['--orbit-odt-soc-code', '5'], '--orbit-odt-soc-code'),
            (['--orbit-odt-wck-code', '4'], '--orbit-odt-wck-code'),
            (['--orbit-odt-wck-en', '0'], '--orbit-odt-wck-en'),
            (['--orbit-odt-nt-dq-code', '4'], '--orbit-odt-nt-dq-code'),
            (['--orbit-odt-cs-code', '2'], '--orbit-odt-cs-code'),
            (['--orbit-odt-cs-odt-op', '0'], '--orbit-odt-cs-odt-op'),
            (['--orbit-odt-x8-odtd-lower', '1'], '--orbit-odt-x8-odtd-lower'),
            (['--orbit-odt-x8-odtd-upper', '1'], '--orbit-odt-x8-odtd-upper'),
            (['--orbit-odt-lp4-odte-ck', '1'], '--orbit-odt-lp4-odte-ck'),
            (['--orbit-odt-lp4-odte-cs', '1'], '--orbit-odt-lp4-odte-cs'),
            (['--orbit-odt-lp4-odtd-ca', '1'], '--orbit-odt-lp4-odtd-ca'),
            (['--orbit-mrr-byte-lane', '0xA5'], '--orbit-mrr-byte-lane'),
            (['--orbit-byte-lane-inversion', '0x01'],
             '--orbit-byte-lane-inversion'),
        ]
        for extra, flag in rejects:
            proc = _run_gen(c_base + extra)
            self.assertNotEqual(proc.returncode, 0, flag)
            self.assertIn(flag, proc.stdout + proc.stderr)
            self.assertIn('--orbit-config-use-python',
                          proc.stdout + proc.stderr)

        # JSON overrides are Python-only too; the C path must not silently
        # ignore them.
        with tempfile.NamedTemporaryFile(
                mode='w', suffix='.json', delete=False) as jf:
            json.dump({'odt_dq_code': 4}, jf)
            jpath = jf.name
        try:
            proc = _run_gen(c_base + ['--orbit-config-json', jpath])
        finally:
            os.unlink(jpath)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn('--orbit-config-json', proc.stdout + proc.stderr)
        self.assertIn('--orbit-config-use-python',
                      proc.stdout + proc.stderr)

        # Non-preset --dram-tck is rejected on the C path.  Use period
        # presets consistent with 1456 ps so frequency-plan validation passes
        # and reaches the C-path rejection itself.
        proc = _run_gen(BASES['lpddr5'] + ['--dram-tck', '1456',
                                            '364', '418', '628', '2500'])
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn('custom --dram-tck', proc.stdout + proc.stderr)

    def test_c_path_accepts_defaults_and_matching_preset(self):
        # One real C-path compile with an explicit preset matching the level.
        proc = _run_gen(BASES['lpddr5'] + [
            '--dram-tck', '1256', '--orbit-freq-level', '0'] + PERIODS['lpddr5'])
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        cfg = _read_prefix(os.path.join(ROOT, 'ddr_timing_table.bin'), 'lpddr5')
        self.assertEqual(cfg.odt_override_mask, 0)
        self.assertEqual(cfg.odt_dq_code, 0)

    def test_active_low_otd_fields_serialized_verbatim(self):
        # Generator stores raw 0/1 exactly; UI maps ON=enabled to 0.
        for dt, extra in (
            ('lpddr5', ['--orbit-otd-ck', '0', '--orbit-otd-cs', '0',
                        '--orbit-otd-ca', '1']),
            ('lpddr4', ['--orbit-odt-override-mask', '0x1c00',
                        '--orbit-odt-lp4-odte-ck', '0',
                        '--orbit-odt-lp4-odte-cs', '1',
                        '--orbit-odt-lp4-odtd-ca', '0']),
        ):
            self._run_python(dt, extra)
            cfg = _read_prefix(os.path.join(ROOT, 'ddr_timing_table.bin'), dt)
            if dt == 'lpddr5':
                self.assertEqual((cfg.otd_ck, cfg.otd_cs, cfg.otd_ca),
                                 (0, 0, 1))
            else:
                self.assertEqual(cfg.odt_override_mask, 0x1C00)
                self.assertEqual((cfg.odt_lp4_odte_ck, cfg.odt_lp4_odte_cs,
                                  cfg.odt_lp4_odtd_ca), (0, 1, 0))


    def test_generated_modified_table_parsed_by_gui_for_both_dram_types(self):
        """End-to-end CLI -> generated 4 KiB -> GUI analysis with MR/ODT."""
        for dt in ('lpddr4', 'lpddr5'):
            extra = ['--orbit-odt-override-mask', '0x1fff']
            for field, flag in ODT_CLI_FLAGS.items():
                if field == 'odt_override_mask':
                    continue
                value = CUSTOM_VALUES[field]
                extra.extend([flag, str(value)])
            extra.extend([
                '--orbit-otd-ck', '0', '--orbit-otd-cs', '1',
                '--orbit-otd-ca', '0', '--orbit-ca-odt', '1',
                '--orbit-phy-odt', '7',
            ])
            if dt == 'lpddr5':
                extra.extend(['--orbit-zq-bg-mode', '0'])
            with tempfile.TemporaryDirectory() as td:
                proc = _run_gen(BASES[dt] + ['--orbit-config-use-python'] +
                                extra + PERIODS[dt], cwd=td)
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                path = os.path.join(td, 'ddr_timing_table.bin')
                with open(path, 'rb') as f:
                    raw = f.read()
                for result in (
                    gui.analyze_timing_data(raw),
                    gui.analyze_binary_data(raw, 'generated.bin'),
                    gui.analyze_binary_file(path),
                ):
                    self.assertTrue(result['success'], result)
                    data = result['data']
                    self.assertEqual(data['dram_type'], dt)
                    self.assertFalse(data['two_channel'])
                    self.assertTrue(data['orbit_available'])
                    orbit = data['orbit']
                    self.assertEqual(orbit['odt_override_mask'], 0x1FFF)
                    for field, _ in EXPECTED_BITS:
                        self.assertEqual(orbit[field], CUSTOM_VALUES[field],
                                         '%s/%s GUI' % (dt, field))
                    self.assertEqual(
                        (orbit['otd_ck'], orbit['otd_cs'], orbit['otd_ca']),
                        (0, 1, 0))
                    self.assertEqual(orbit['ca_odt'], 1)
                    self.assertEqual(orbit['phy_odt'], 7)
                    if dt == 'lpddr5':
                        self.assertEqual(orbit['zq_bg_mode'], 0)
                    self.assertTrue(data['timing_entries']['entries'])


class MrConfigHeaderGeneration(unittest.TestCase):
    def _gen_in_temp(self, dt, extra=()):
        with tempfile.TemporaryDirectory() as td:
            args = BASES[dt] + ['--orbit-config-use-python'] + PERIODS[dt] + list(extra)
            proc = _run_gen(args, cwd=td)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            files = sorted(os.listdir(td))
            self.assertEqual(files, [
                'ddr_timing_table.bin', 'mr_config_gen.h',
                'orbit_init_gen.h', 'orbit_timing_params.c'])
            with open(os.path.join(td, 'mr_config_gen.h')) as f:
                mr = f.read()
            with open(os.path.join(td, 'orbit_init_gen.h')) as f:
                orbit = f.read()
            return mr, orbit, proc.stdout

    def test_mr_config_gen_defaults_and_switches(self):
        for dt in ('lpddr4', 'lpddr5'):
            mr, orbit, _ = self._gen_in_temp(dt)
            self.assertIn('#define LPDDR4_WDQS_CTRL_MODE 0\n', mr)
            self.assertIn('#define LPDDR5_ENHANCED_NT_ODT 0\n', mr)
            self.assertIn('#define OMC_NUM_TIMING_PARAMS 21\n', mr)
            self.assertIn('#define OMC_NUM_DERATE_PARAMS 2\n', mr)
            self.assertIn('#define OMC_NUM_DFI_TIMING_PARAMS 8\n', mr)
            self.assertIn('#define DEFAULT_DENSITY    16\n', orbit)
            self.assertIn('#define ORBIT_BYTE_MODE    0\n', orbit)

            mr2, orbit2, _ = self._gen_in_temp(
                dt, ['--wdqs-ctrl-mode', '1', '--enhanced-nt-odt',
                     '--dq-width', '8'])
            self.assertIn('#define LPDDR4_WDQS_CTRL_MODE 1\n', mr2)
            self.assertIn('#define LPDDR5_ENHANCED_NT_ODT 1\n', mr2)
            self.assertIn('#define ORBIT_BYTE_MODE    1\n', orbit2)

    def test_mr_config_h_omc_default_density_standalone(self):
        # Standalone default density is 16 when --densities is omitted; first
        # --densities value wins when orbit density is not explicit.
        mr, orbit, _ = self._gen_in_temp('lpddr5', ['--densities', '8', '16'])
        self.assertIn('#define DEFAULT_DENSITY    8\n', orbit)
        self.assertIn('#define DENSITY_8', orbit)
        self.assertIn('#define LPDDR4_WDQS_CTRL_MODE 0\n', mr)


if __name__ == '__main__':
    unittest.main(verbosity=2)
