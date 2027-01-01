"""Static firmware cross-checks for timing-table ODT/MR overrides.

The generator repo is standalone, so these tests locate sibling SCP-firmware /
arise2_gpu checkouts via environment variables or common paths and skip when a
checkout is absent.  They verify that the firmware code which consumes the
timing-table fields matches ``orbit_field_registry`` and documents the current
MR macro wiring state (header include/emission vs active runtime use).
"""
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
import sys
sys.path.insert(0, ROOT)

from orbit_field_registry import ODT_FIELD_BITS, ODT_OVERRIDE_ALL  # noqa: E402

BIT_NAME_BY_FIELD = {
    'odt_dq_code': 'DQ',
    'odt_ca_code': 'CA',
    'odt_soc_code': 'SOC',
    'odt_wck_code': 'WCK',
    'odt_wck_en': 'WCK_EN',
    'odt_nt_dq_code': 'NT_DQ',
    'odt_cs_code': 'CS_CODE',
    'odt_cs_odt_op': 'CS_ODT_OP',
    'odt_x8_odtd_lower': 'X8_LOWER',
    'odt_x8_odtd_upper': 'X8_UPPER',
    'odt_lp4_odte_ck': 'LP4_ODTE_CK',
    'odt_lp4_odte_cs': 'LP4_ODTE_CS',
    'odt_lp4_odtd_ca': 'LP4_ODTD_CA',
}

# (bit name, cfg field, default macro, MR register token, shift macro)
EXPECTED_LP5_CALLS = [
    ('CA', 'odt_ca_code', 'LPDDR5_CA_ODT', 'mr[11]',
     'ORBIT_LPDDR5_CA_ODT_SHIFT'),
    ('DQ', 'odt_dq_code', 'LPDDR5_DQ_ODT', 'mr[11]',
     'ORBIT_LPDDR5_DQ_ODT_SHIFT'),
    ('CS_ODT_OP', 'odt_cs_odt_op', 'LPDDR5_CS_ODT_OP', 'mr[11]',
     'ORBIT_LPDDR5_CS_ODT_OP_SHIFT'),
    ('X8_UPPER', 'odt_x8_odtd_upper', 'LPDDR5_X8_ODTD_UPPER', 'mr[17]',
     'ORBIT_LPDDR5_X8_ODTD_UP_SHIFT'),
    ('X8_LOWER', 'odt_x8_odtd_lower', 'LPDDR5_X8_ODTD_LOWER', 'mr[17]',
     'ORBIT_LPDDR5_X8_ODTD_LO_SHIFT'),
    ('SOC', 'odt_soc_code', 'LPDDR5_SOC_ODT', 'mr[17]',
     'ORBIT_LPDDR5_SOC_ODT_SHIFT'),
    ('WCK', 'odt_wck_code', 'LPDDR5_WCK_ODT', 'mr[18]',
     'ORBIT_LPDDR5_WCK_ODT_SHIFT'),
    ('CS_CODE', 'odt_cs_code', 'LPDDR5_CS_ODT', 'mr[19]',
     'ORBIT_LPDDR5_CS_ODT_SHIFT'),
    ('NT_DQ', 'odt_nt_dq_code', 'LPDDR5_NT_DQ_ODT', 'mr[41]',
     'ORBIT_LPDDR5_NT_DQ_ODT_SHIFT'),
]

EXPECTED_LP4_CALLS = [
    ('CA', 'odt_ca_code', 'LPDDR4_CA_ODT', 'mr11',
     'ORBIT_LPDDR4_CAODT_SHIFT'),
    ('DQ', 'odt_dq_code', 'LPDDR4_DQ_ODT', 'mr11',
     'ORBIT_LPDDR4_DQODT_SHIFT'),
    ('X8_UPPER', 'odt_x8_odtd_upper', 'LPDDR4_X8ODTD_UB', 'mr22',
     'ORBIT_LPDDR4_X8ODTD_UB_SHIFT'),
    ('X8_LOWER', 'odt_x8_odtd_lower', 'LPDDR4_X8ODTD_LB', 'mr22',
     'ORBIT_LPDDR4_X8ODTD_LB_SHIFT'),
    ('LP4_ODTD_CA', 'odt_lp4_odtd_ca', 'LPDDR4_ODTD_CA', 'mr22',
     'ORBIT_LPDDR4_ODTD_CA_SHIFT'),
    ('LP4_ODTE_CS', 'odt_lp4_odte_cs', 'LPDDR4_ODTE_CS', 'mr22',
     'ORBIT_LPDDR4_ODTE_CS_SHIFT'),
    ('LP4_ODTE_CK', 'odt_lp4_odte_ck', 'LPDDR4_ODTE_CK', 'mr22',
     'ORBIT_LPDDR4_ODTE_CK_SHIFT'),
    ('SOC', 'odt_soc_code', 'LPDDR4_SOC_ODT', 'mr22',
     'ORBIT_LPDDR4_SOC_ODT_SHIFT'),
]

EXPECTED_PHY_OVERRIDES = [
    ('ORBIT_ODT_OVERRIDE_NT_DQ', 'odt_nt_dq_code', 'LPDDR5_NT_DQ_ODT'),
    ('ORBIT_ODT_OVERRIDE_WCK', 'odt_wck_code', 'LPDDR5_WCK_ODT'),
    ('ORBIT_ODT_OVERRIDE_WCK_EN', 'odt_wck_en', '1'),
]


def _firmware_roots():
    roots = []
    for env_name in ('ARISE2_SCP_FIRMWARE', 'ARISE2_GPU_FIRMWARE'):
        value = os.environ.get(env_name)
        if value:
            roots.append((env_name, value))
    if not os.environ.get('ARISE2_SCP_FIRMWARE'):
        roots.append(('SCP', '/home/se/git/arise2/SCP-firmware'))
    if not os.environ.get('ARISE2_GPU_FIRMWARE'):
        roots.append(('GPU', '/home/se/git/arise2/arise2_gpu'))
    # Keep only existing checkouts, preserving order, one entry per label.
    out = []
    seen = set()
    for label, path in roots:
        if label in seen:
            continue
        if os.path.isdir(path):
            seen.add(label)
            out.append((label, path))
    return out


class FirmwareStaticBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.roots = _firmware_roots()

    def roots_or_skip(self):
        if not self.roots:
            self.skipTest('no SCP-firmware/arise2_gpu checkout found')
        return self.roots

    def read_repo_file(self, root, relpath):
        path = os.path.join(root, relpath)
        if not os.path.isfile(path):
            self.skipTest('firmware file missing: %s' % path)
        with open(path, encoding='utf-8', errors='replace') as f:
            return f.read()


class OdtHeaderConstantsStatic(FirmwareStaticBase):
    def test_orbit_override_constants_match_registry(self):
        expected = {}
        for field, bit in ODT_FIELD_BITS.items():
            expected['ORBIT_ODT_OVERRIDE_' + BIT_NAME_BY_FIELD[field]] = bit
        for label, root in self.roots_or_skip():
            with self.subTest(target=label):
                header = self.read_repo_file(
                    root,
                    'product/arise2/module/arise2_omc/include/arise2_omc.h')
                parsed = {}
                for name, bit in re.findall(
                        r'#define\s+(ORBIT_ODT_OVERRIDE_\w+)\s+'
                        r'\(1u\s*<<\s*(\d+)\)', header):
                    parsed[name] = int(bit)
                self.assertEqual(parsed, expected)
                m = re.search(
                    r'#define\s+ORBIT_ODT_OVERRIDE_ALL\s+(0x[0-9A-Fa-f]+)',
                    header)
                self.assertIsNotNone(m)
                self.assertEqual(int(m.group(1), 16), ODT_OVERRIDE_ALL)
                self.assertEqual(
                    sum(1 << bit for bit in expected.values()),
                    ODT_OVERRIDE_ALL)


class OrbitInitOdtConsumptionStatic(FirmwareStaticBase):
    def test_orbit_init_consumes_all_13_override_bits_with_mr_mapping(self):
        all_bits = {'ORBIT_ODT_OVERRIDE_' + BIT_NAME_BY_FIELD[field]
                    for field in ODT_FIELD_BITS}
        for label, root in self.roots_or_skip():
            with self.subTest(target=label):
                source = self.read_repo_file(
                    root,
                    'product/arise2/module/arise2_omc/src/orbit_init.c')

                # Resolver semantics: mask bit clear -> compile-time default.
                helper = re.search(
                    r'static inline uint8_t orbit_odt_ov\([^)]*\)\s*\{'
                    r'(.*?)\n\}', source, re.S)
                self.assertIsNotNone(helper)
                body = ' '.join(helper.group(1).split())
                self.assertIn('cfg->odt_override_mask & bit', body)
                self.assertIn('? (uint8_t)field : def', body)

                call_pat = re.compile(
                    r'orbit_odt_ov\(\s*cfg\s*,\s*'
                    r'(ORBIT_ODT_OVERRIDE_\w+)\s*,\s*'
                    r'cfg->(\w+)\s*,\s*([A-Z0-9_]+)\s*\)')
                seen = set()
                found_bits = set()
                for line in source.splitlines():
                    m = call_pat.search(line)
                    if not m:
                        continue
                    bit_name, field, default_macro = m.groups()
                    found_bits.add(bit_name)
                    match = None
                    for expected in EXPECTED_LP5_CALLS + EXPECTED_LP4_CALLS:
                        exp_bit, exp_field, exp_default, mr_token, shift = expected
                        if ('ORBIT_ODT_OVERRIDE_' + exp_bit == bit_name and
                                exp_field == field and
                                exp_default == default_macro and
                                mr_token in line and shift in line):
                            match = expected
                            break
                    self.assertIsNotNone(
                        match,
                        'unexpected ODT override call in %s: %r' % (label, line))
                    key = (bit_name, field, default_macro)
                    self.assertNotIn(key, seen, 'duplicate call %r' % (key,))
                    seen.add(key)

                expected_keys = set()
                for bit_name, field, default_macro, _, _ in (
                        EXPECTED_LP5_CALLS + EXPECTED_LP4_CALLS):
                    expected_keys.add((
                        'ORBIT_ODT_OVERRIDE_' + bit_name,
                        field, default_macro))
                self.assertEqual(seen, expected_keys)

                # WCK_EN is a gating condition around the MR18 WCK code.
                self.assertIn(
                    '!proc_cbt && '
                    '((cfg->odt_override_mask & ORBIT_ODT_OVERRIDE_WCK_EN) '
                    '? cfg->odt_wck_en : 1)',
                    ' '.join(source.split()))
                found_bits.add('ORBIT_ODT_OVERRIDE_WCK_EN')
                self.assertEqual(found_bits, all_bits)

                # LP5 gating: CA ODT / write ODT / NT ODT / CBT skip.
                compact = ' '.join(source.split())
                self.assertIn(
                    'if (cfg->ca_odt) mr[11] |= orbit_odt_ov(cfg, '
                    'ORBIT_ODT_OVERRIDE_CA', compact)
                self.assertIn(
                    'if (tp->write_odt) mr[11] |= orbit_odt_ov(cfg, '
                    'ORBIT_ODT_OVERRIDE_DQ', compact)
                self.assertIn(
                    'if (!proc_cbt && tp->nt_odt) mr[41] |= orbit_odt_ov(cfg, '
                    'ORBIT_ODT_OVERRIDE_NT_DQ', compact)
                # LP4 gating: CA ODT / write ODT.
                self.assertIn(
                    'if (cfg->ca_odt) mr11 |= orbit_odt_ov(cfg, '
                    'ORBIT_ODT_OVERRIDE_CA', compact)
                self.assertIn(
                    'if (tp->write_odt) mr11 |= orbit_odt_ov(cfg, '
                    'ORBIT_ODT_OVERRIDE_DQ', compact)

    def test_phy_consumes_nt_dq_wck_and_wck_enable_in_cbt(self):
        expected_bits = {entry[0] for entry in EXPECTED_PHY_OVERRIDES}
        for label, root in self.roots_or_skip():
            with self.subTest(target=label):
                source = self.read_repo_file(
                    root,
                    'product/arise2/module/arise2_phy_v9r8/src/'
                    'sphy_v9r8_functions.c')
                parsed = set()
                pat = re.compile(
                    r'\(cfg->odt_override_mask\s*&\s*'
                    r'(ORBIT_ODT_OVERRIDE_\w+)\)\s*\?\s*'
                    r'\(uint8_t\)\s*cfg->(\w+)\s*:\s*([A-Za-z0-9_]+)')
                for bit_name, field, default_macro in pat.findall(source):
                    parsed.add((bit_name, field, default_macro))
                self.assertEqual(parsed, set(EXPECTED_PHY_OVERRIDES))
                self.assertEqual(
                    {entry[0] for entry in EXPECTED_PHY_OVERRIDES},
                    expected_bits)
                compact = ' '.join(source.split())
                self.assertIn(
                    'if (cfg->command_bus_training)', compact)
                self.assertIn('#ifdef DRAM_TYPE_LPDDR5', source)
                self.assertIn(
                    'if (tp->nt_odt) { bits = 0; '
                    'bits |= odt_nt_dq << ORBIT_LPDDR5_NT_DQ_ODT_SHIFT; '
                    'orbit_mrw_command(cfg, rank_en, 41, bits);', compact)
                self.assertIn(
                    'if (odt_wck_en && odt_wck > 0) { bits = cfg->lp5_mr18; '
                    'bits |= odt_wck << ORBIT_LPDDR5_WCK_ODT_SHIFT; '
                    'orbit_mrw_command(cfg, rank_en, 18, bits);', compact)


class MrConfigHeaderWiringStatic(FirmwareStaticBase):
    def test_mr_config_gen_header_is_included_by_firmware_headers(self):
        for label, root in self.roots_or_skip():
            with self.subTest(target=label):
                for relpath in (
                    'product/arise2/module/arise2_omc/include/orbit_init.h',
                    'product/arise2/module/arise2_omc/include/arise2_omc.h',
                ):
                    text = self.read_repo_file(root, relpath)
                    self.assertIn('#include "mr_config_gen.h"', text)

    def test_mr_switch_macros_are_emitted_but_not_actively_used(self):
        """Documents current firmware wiring of the two MR switch macros.

        ``mr_config_gen.h`` is included and generator-emitted, while current
        firmware does not reference ``LPDDR4_WDQS_CTRL_MODE`` at all and keeps
        the ``LPDDR5_ENHANCED_NT_ODT`` MR0 check commented out.
        """
        for label, root in self.roots_or_skip():
            with self.subTest(target=label):
                product_dir = os.path.join(root, 'product', 'arise2')
                wdqs_refs = []
                enhanced_lines = []
                for dirpath, _, filenames in os.walk(product_dir):
                    for filename in filenames:
                        if not filename.endswith(('.c', '.h')):
                            continue
                        path = os.path.join(dirpath, filename)
                        with open(path, encoding='utf-8', errors='replace') as f:
                            for lineno, line in enumerate(f, 1):
                                if 'LPDDR4_WDQS_CTRL_MODE' in line:
                                    wdqs_refs.append(
                                        (os.path.relpath(path, root), lineno,
                                         line.strip()))
                                if 'LPDDR5_ENHANCED_NT_ODT' in line:
                                    enhanced_lines.append(
                                        (os.path.relpath(path, root), lineno,
                                         line.strip()))
                self.assertEqual(
                    wdqs_refs, [],
                    'LPDDR4_WDQS_CTRL_MODE is expected to be unused in '
                    'current firmware: %r' % (wdqs_refs,))
                self.assertTrue(enhanced_lines)
                for relpath, lineno, line in enhanced_lines:
                    self.assertIn(
                        '// if (LPDDR5_ENHANCED_NT_ODT',
                        line,
                        '%s:%d should remain the commented MR0 check' %
                        (relpath, lineno))


class RealBuildHeaderArtifacts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        env = os.environ.get('ARISE2_BUILD_OUT_DIRS')
        if env:
            cls.out_dirs = [p for p in env.split(os.pathsep) if p]
        else:
            cls.out_dirs = [
                '/tmp/opencode/arise2_build_root/out/Arise2-chip',
            ]

    def _find(self, relpath):
        for out_dir in self.out_dirs:
            path = os.path.join(out_dir, relpath)
            if os.path.isfile(path):
                return path
        return None

    def test_real_build_generated_mr_config_headers(self):
        lp4_path = self._find('ddr_gen_lpddr4/mr_config_gen.h')
        lp5_path = self._find('ddr_gen_lpddr5/mr_config_gen.h')
        if not lp4_path and not lp5_path:
            self.skipTest('no real build generated mr_config_gen.h headers')
        if lp4_path:
            with open(lp4_path) as f:
                lp4 = f.read()
            self.assertIn('#define LPDDR4_WDQS_CTRL_MODE 1\n', lp4)
            self.assertIn('#define LPDDR5_ENHANCED_NT_ODT 0\n', lp4)
            self.assertIn('#define OMC_NUM_TIMING_PARAMS 21\n', lp4)
            self.assertIn('#define OMC_NUM_DERATE_PARAMS 2\n', lp4)
            self.assertIn('#define OMC_NUM_DFI_TIMING_PARAMS 8\n', lp4)
            self.assertIn('#define OMC_NUM_DENSITIES 7', lp4)
        if lp5_path:
            with open(lp5_path) as f:
                lp5 = f.read()
            self.assertIn('#define LPDDR4_WDQS_CTRL_MODE 0\n', lp5)
            self.assertIn('#define LPDDR5_ENHANCED_NT_ODT 0\n', lp5)
            self.assertIn('#define OMC_NUM_TIMING_PARAMS 21\n', lp5)
            self.assertIn('#define OMC_NUM_DERATE_PARAMS 2\n', lp5)
            self.assertIn('#define OMC_NUM_DFI_TIMING_PARAMS 8\n', lp5)
            self.assertIn('#define OMC_NUM_DENSITIES 10', lp5)


if __name__ == '__main__':
    unittest.main(verbosity=2)
