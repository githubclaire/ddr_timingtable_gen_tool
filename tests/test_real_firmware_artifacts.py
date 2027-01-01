"""Parse/replace validation against real built SCP and GPU firmware images.

The test repository itself ships no large firmware binaries.  Tests look for
real build outputs (fresh build root first, legacy ``out`` tree second) and
skip cleanly when an artifact is not present.  Override the search path with
``ARISE2_BUILD_BIN_DIRS`` (``os.pathsep``-separated) when needed.

Covers:
- SCP raw LPDDR4/LPDDR5 tables and packed FWPK timing container
- SCP FIP / FWU_FIP / FWP_FIP containers (raw and FWPK timing payloads)
- GPU mode flash image and its raw timing table
- GUI analysis (``analyze_binary_file``/``analyze_binary_data``) of unmodified
  and modified timing tables carrying MR/ODT override values
- Same-size replacement through ``firmware_image`` preserving all outside
  bytes, followed by re-parse and GUI analysis of the modified image
"""
import glob
import os
import struct
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import firmware_image  # noqa: E402
import gui  # noqa: E402
import orbit_config  # noqa: E402
from orbit_field_registry import ODT_FIELD_BITS  # noqa: E402

ORBIT_OFFSET = orbit_config.EMMC_CM4_TIME_TB_SIZE

# Values distinct from SCP/GPU effective defaults and inside field ranges.
ODT_VALUES = {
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

# MR-related orbit options stored directly in the prefix (not behind the ODT
# override mask).  Values are analyzed back through the GUI payload.
MR_FIELD_VALUES = {
    'otd_ck': 0,
    'otd_cs': 1,
    'otd_ca': 0,
    'ca_odt': 1,
    'phy_odt': 7,
}

MR_FIELD_VALUES_LP5 = dict(MR_FIELD_VALUES, zq_bg_mode=0)


def _bin_dirs():
    env = os.environ.get('ARISE2_BUILD_BIN_DIRS') or os.environ.get(
        'ARISE2_BUILD_BIN_DIR')
    if env:
        return [p for p in env.split(os.pathsep) if p]
    return [
        '/tmp/opencode/arise2_build_root/out/Arise2-chip/bin',
        os.path.abspath(os.path.join(
            ROOT, '..', 'arise2', 'out', 'Arise2-chip', 'bin')),
        '/home/se/git/arise2/out/Arise2-chip/bin',
    ]


def _find_artifact(name_or_pattern, dirs=None):
    dirs = dirs if dirs is not None else _bin_dirs()
    for directory in dirs:
        path = os.path.join(directory, name_or_pattern)
        if any(ch in name_or_pattern for ch in '*?['):
            matches = sorted(glob.glob(path))
            for match in matches:
                if os.path.isfile(match) and os.access(match, os.R_OK):
                    return match
            continue
        if os.path.isfile(path) and os.access(path, os.R_OK):
            return path
    return None


def _read(path):
    with open(path, 'rb') as f:
        return f.read()


def _mutate_field(data, dram_type, two_channel, field, value):
    cls = orbit_config.make_orbit_config_class(dram_type, two_channel)
    desc = getattr(cls, field)
    out = bytearray(data)
    off = ORBIT_OFFSET + desc.offset
    if desc.size == 1:
        out[off] = int(value) & 0xFF
    elif desc.size == 2:
        struct.pack_into('<H', out, off, int(value) & 0xFFFF)
    elif desc.size == 4:
        struct.pack_into('<I', out, off, int(value) & 0xFFFFFFFF)
    else:
        raise ValueError('unsupported field size for %s' % field)
    return bytes(out)


def _modified_timing_table(data, dram_type, two_channel):
    out = _mutate_field(data, dram_type, two_channel, 'odt_override_mask',
                        0x1FFF)
    for field, value in ODT_VALUES.items():
        out = _mutate_field(out, dram_type, two_channel, field, value)
    mr_values = (MR_FIELD_VALUES_LP5 if dram_type == 'lpddr5'
                 else MR_FIELD_VALUES)
    for field, value in mr_values.items():
        out = _mutate_field(out, dram_type, two_channel, field, value)
    return out


def _assert_modified_orbit(test, data, dram_type, two_channel):
    test.assertTrue(data.get('success'), data)
    payload = data['data']
    test.assertEqual(payload['dram_type'], dram_type)
    test.assertEqual(payload['two_channel'], two_channel)
    test.assertTrue(payload['orbit_available'])
    orbit = payload['orbit']
    test.assertEqual(orbit['odt_override_mask'], 0x1FFF)
    for field, value in ODT_VALUES.items():
        test.assertEqual(orbit[field], value, field)
    mr_values = (MR_FIELD_VALUES_LP5 if dram_type == 'lpddr5'
                 else MR_FIELD_VALUES)
    for field, value in mr_values.items():
        test.assertEqual(orbit[field], value, field)
    test.assertGreaterEqual(len(payload['timing_entries']['entries']), 1)


def _assert_modified_file(test, path, expected_container, dram_type,
                          two_channel, selected_table=None):
    result = gui.analyze_binary_file(path)
    _assert_modified_orbit(test, result, dram_type, two_channel)
    source = result['data']['source']
    test.assertEqual(source['container_kind'], expected_container)
    if selected_table is not None:
        test.assertEqual(source['selected_table'], selected_table)


class RealArtifactBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bin_dirs = _bin_dirs()

    def artifact(self, pattern):
        path = _find_artifact(pattern, self.bin_dirs)
        if not path:
            self.skipTest(
                'real firmware artifact %r not found in %s' %
                (pattern, ', '.join(self.bin_dirs)))
        return path


class RealScpTableTests(RealArtifactBase):
    def test_raw_scp_tables_analyze_as_orbit_lp4_and_lp5(self):
        for pattern, dram_type, dfs, periods in (
            ('ddr_timing_table_lpddr4.bin', 'lpddr4',
             [938, 1631, 2500], '471 938 1631 2500'),
            ('ddr_timing_table_lpddr5.bin', 'lpddr5',
             [1672, 2512, 5000], '333 418 628 2500'),
        ):
            path = self.artifact(pattern)
            raw = _read(path)
            self.assertEqual(len(raw), 4096)
            result = gui.analyze_binary_data(raw, os.path.basename(path))
            self.assertTrue(result['success'], result)
            data = result['data']
            self.assertEqual(data['dram_type'], dram_type)
            self.assertTrue(data['two_channel'])
            self.assertTrue(data['orbit_available'])
            self.assertEqual(data['source']['container_kind'], 'timing_table')
            self.assertEqual(data['source']['timing_payload_kind'], 'raw')
            self.assertEqual(data['basic']['periods'], periods)
            self.assertEqual(len(data['timing_entries']['entries']), 4)
            orbit = data['orbit']
            self.assertEqual(orbit['density'], 16)
            self.assertEqual(orbit['num_rank'], 1)
            self.assertEqual(orbit['dq_width'], 16)
            self.assertEqual(orbit['byte_mode'], 0)
            self.assertEqual(orbit['dfs_lvl_t_ck'], dfs)
            self.assertEqual(orbit['timingtable_size'], 4)
            # Default table: legacy zero tail keeps mr_config.h defaults.
            self.assertEqual(orbit['odt_override_mask'], 0)
            for field in ODT_FIELD_BITS:
                self.assertEqual(orbit[field], 0, field)
            self.assertEqual(orbit['otd_ck'], 1)
            self.assertEqual(orbit['otd_cs'], 1)
            self.assertEqual(orbit['otd_ca'], 1)
            self.assertEqual(orbit['ca_odt'], 1)
            self.assertEqual(orbit['phy_odt'], 5)
            self.assertEqual(orbit['zq_bg_mode'], 1)

            file_result = gui.analyze_binary_file(path)
            self.assertTrue(file_result['success'], file_result)
            self.assertEqual(file_result['data']['dram_type'], dram_type)
            self.assertEqual(file_result['data']['file_size'], 4096)

    def test_packed_scp_timing_table_selects_lp5_and_both_entries(self):
        path = self.artifact('ddr_timing_table.bin')
        raw = _read(path)
        source = firmware_image.load_timing_source(raw, path=path)['source']
        self.assertEqual(source['container_kind'], 'fwpk_container')
        self.assertEqual(source['timing_payload_kind'], 'fwpk')
        self.assertEqual(source['selected_table'], 'timing_table_lpddr5')
        fwpk = firmware_image.parse_fwpk(raw)
        tables = {t['name']: t for t in fwpk['tables']}
        self.assertEqual(set(tables), {'timing_table_lpddr4',
                                       'timing_table_lpddr5'})
        self.assertEqual(tables['timing_table_lpddr5']['size'], 4096)
        self.assertEqual(tables['timing_table_lpddr4']['size'], 4096)

        result = gui.analyze_binary_file(path)
        self.assertTrue(result['success'], result)
        data = result['data']
        self.assertEqual(data['dram_type'], 'lpddr5')
        self.assertTrue(data['two_channel'])
        self.assertTrue(data['orbit_available'])
        self.assertEqual(data['source']['container_kind'], 'fwpk_container')
        self.assertEqual(data['source']['selected_table'],
                         'timing_table_lpddr5')
        self.assertEqual(data['source']['extracted_timing_md5'],
                         source['extracted_timing_md5'])
        self.assertEqual(data['orbit']['odt_override_mask'], 0)
        self.assertEqual(len(data['timing_entries']['entries']), 4)

        lp4 = gui.analyze_binary_file(path, table='lpddr4')
        self.assertTrue(lp4['success'], lp4)
        self.assertEqual(lp4['data']['dram_type'], 'lpddr4')
        self.assertEqual(lp4['data']['source']['selected_table'],
                         'timing_table_lpddr4')
        self.assertEqual(lp4['data']['basic']['periods'], '471 938 1631 2500')

    def test_raw_tables_modified_mr_odt_parse_through_gui(self):
        for pattern, dram_type in (
            ('ddr_timing_table_lpddr4.bin', 'lpddr4'),
            ('ddr_timing_table_lpddr5.bin', 'lpddr5'),
            ('gpu_ddr_timing_table.bin', 'lpddr5'),
        ):
            path = self.artifact(pattern)
            raw = _read(path)
            base = gui.analyze_timing_data(raw)
            self.assertTrue(base['success'], base)
            two_channel = base['data']['two_channel']
            modified = _modified_timing_table(raw, dram_type, two_channel)
            _assert_modified_orbit(
                self, gui.analyze_timing_data(modified),
                dram_type, two_channel)
            _assert_modified_orbit(
                self, gui.analyze_binary_data(modified, pattern),
                dram_type, two_channel)
            with tempfile.TemporaryDirectory() as td:
                out_path = os.path.join(td, pattern)
                with open(out_path, 'wb') as f:
                    f.write(modified)
                _assert_modified_file(
                    self, out_path, 'timing_table',
                    dram_type, two_channel)


class RealScpContainerTests(RealArtifactBase):
    CONTAINER_SPECS = [
        ('fwu_fip.bin', 'fwu_fip', 'raw'),
        # Provisioning FIP keeps the single raw payload path.
        ('fwp_fip.bin', 'fip', 'raw'),
        ('fip.bin', 'fip', 'fwpk'),
    ]

    def test_real_scp_containers_parse_through_gui(self):
        found = 0
        for pattern, container_kind, payload_kind in self.CONTAINER_SPECS:
            path = _find_artifact(pattern, self.bin_dirs)
            if not path:
                continue
            found += 1
            raw = _read(path)
            loaded = firmware_image.load_timing_source(raw, path=path)
            source = loaded['source']
            self.assertEqual(source['container_kind'], container_kind)
            self.assertEqual(source['timing_payload_kind'], payload_kind)
            if payload_kind == 'fwpk':
                self.assertTrue(source.get('selected_table'))

            result = gui.analyze_binary_file(path)
            self.assertTrue(result['success'], result)
            data = result['data']
            self.assertEqual(data['source']['container_kind'],
                             source['container_kind'])
            self.assertEqual(data['source']['timing_payload_kind'],
                             source['timing_payload_kind'])
            self.assertEqual(data['source']['timing_payload_offset'],
                             source['timing_payload_offset'])
            self.assertEqual(data['source']['timing_payload_size'],
                             source['timing_payload_size'])
            self.assertEqual(data['dram_type'], 'lpddr5')
            self.assertTrue(data['orbit_available'])
            self.assertEqual(len(data['timing_entries']['entries']), 4)
            self.assertEqual(data['orbit']['odt_override_mask'], 0)
            for field in ODT_FIELD_BITS:
                self.assertEqual(data['orbit'][field], 0, field)
        if not found:
            self.skipTest('no real SCP FIP/FWU_FIP/FWP_FIP containers found')

    def test_real_scp_containers_replace_modified_mr_odt_and_reparse(self):
        found = 0
        for pattern, container_kind, payload_kind in self.CONTAINER_SPECS:
            path = _find_artifact(pattern, self.bin_dirs)
            if not path:
                continue
            found += 1
            raw = _read(path)
            loaded = firmware_image.load_timing_source(raw, path=path)
            source = loaded['source']
            old_table = loaded['timing_data']
            old_analysis = gui.analyze_timing_data(old_table)
            self.assertTrue(old_analysis['success'], old_analysis)
            dram_type = old_analysis['data']['dram_type']
            two_channel = old_analysis['data']['two_channel']
            modified = _modified_timing_table(
                old_table, dram_type, two_channel)

            table_arg = source.get('selected_table')
            out, report = firmware_image.replace_timing_in_bytes(
                raw, modified, table=table_arg)
            self.assertTrue(report['success'], report)
            self.assertTrue(report['output']['verified_unchanged_outside_target'])
            self.assertGreater(report['output']['changed_bytes'], 0)
            self.assertFalse(report['output']['noop'])
            self.assertEqual(len(out), len(raw))
            target_off = source['selected_table_absolute_offset']
            target_size = source['selected_table_size']
            for i, (a, b) in enumerate(zip(raw, out)):
                if a != b:
                    self.assertGreaterEqual(i, target_off)
                    self.assertLess(i, target_off + target_size)

            # Non-target FWPK tables remain byte-identical.
            if source['timing_payload_kind'] == 'fwpk' and table_arg:
                old_fwpk = firmware_image.parse_fwpk(
                    raw[source['timing_payload_offset']:
                        source['timing_payload_offset'] +
                        source['timing_payload_size']])
                new_fwpk = firmware_image.parse_fwpk(
                    out[source['timing_payload_offset']:
                        source['timing_payload_offset'] +
                        source['timing_payload_size']])
                for old_t, new_t in zip(old_fwpk['tables'], new_fwpk['tables']):
                    self.assertEqual(old_t['name'], new_t['name'])
                    if old_t['name'] == table_arg:
                        continue
                    self.assertEqual(
                        raw[source['timing_payload_offset'] +
                            old_t['offset']:
                            source['timing_payload_offset'] +
                            old_t['offset'] + old_t['size']],
                        out[source['timing_payload_offset'] +
                            new_t['offset']:
                            source['timing_payload_offset'] +
                            new_t['offset'] + new_t['size']])

            reparsed = firmware_image.load_timing_source(
                out, path='<replaced>', table=table_arg)
            self.assertEqual(reparsed['timing_data'], modified)
            self.assertEqual(reparsed['source']['container_kind'],
                             source['container_kind'])
            _assert_modified_orbit(
                self, gui.analyze_binary_data(out, pattern),
                dram_type, two_channel)
            with tempfile.TemporaryDirectory() as td:
                out_path = os.path.join(td, pattern)
                with open(out_path, 'wb') as f:
                    f.write(out)
                _assert_modified_file(
                    self, out_path, source['container_kind'],
                    dram_type, two_channel, table_arg)
        if not found:
            self.skipTest('no real SCP FIP/FWU_FIP/FWP_FIP containers found')


class RealGpuFlashTests(RealArtifactBase):
    def test_gpu_table_and_flash_parse_through_gui(self):
        table_path = _find_artifact('gpu_ddr_timing_table.bin', self.bin_dirs)
        flash_path = _find_artifact('gpu_flash_*.bin', self.bin_dirs)
        if not table_path and not flash_path:
            self.skipTest('no real GPU timing table or flash image found')

        expected_table_orbit = {
            'density': 8,
            'num_rank': 1,
            'dq_width': 16,
            'byte_mode': 0,
            'dram_t_ck': 1332,
            'dfs_lvl_t_ck': [1672, 2512, 5000],
            'timingtable_size': 4,
            'odt_override_mask': 0,
            'otd_ck': 0,
            'otd_cs': 0,
            'otd_ca': 0,
            'ca_odt': 1,
            'phy_odt': 6,
            'zq_bg_mode': 1,
            'num_of_region': 2,
        }
        if table_path:
            raw_table = _read(table_path)
            self.assertEqual(len(raw_table), 4096)
            result = gui.analyze_binary_file(table_path)
            self.assertTrue(result['success'], result)
            data = result['data']
            self.assertEqual(data['dram_type'], 'lpddr5')
            self.assertTrue(data['two_channel'])
            self.assertTrue(data['orbit_available'])
            self.assertEqual(data['source']['container_kind'], 'timing_table')
            self.assertEqual(data['basic']['periods'], '333 418 628 2500')
            self.assertEqual(len(data['timing_entries']['entries']), 4)
            for field, value in expected_table_orbit.items():
                self.assertEqual(data['orbit'][field], value, field)
            for field in ODT_FIELD_BITS:
                self.assertEqual(data['orbit'][field], 0, field)

        if flash_path:
            raw_flash = _read(flash_path)
            loaded = firmware_image.load_timing_source(
                raw_flash, path=flash_path)
            source = loaded['source']
            self.assertEqual(source['container_kind'], 'gpu_flash')
            self.assertEqual(source['timing_payload_kind'], 'gpu_timing_table')
            self.assertEqual(source['timing_payload_offset'], 0x7000)
            self.assertEqual(source['timing_payload_size'], 4096)
            self.assertEqual(source['timing_payload_kind'], 'gpu_timing_table')
            self.assertEqual(source['gpu']['layout'], 'gpu_ramfw')
            self.assertEqual(source['gpu']['timing_offset'], 0x7000)
            self.assertEqual(source['gpu']['timing_size'], 4096)
            self.assertTrue(source['gpu']['has_runtime_parser'])
            self.assertEqual(source['gpu']['dram_type'], 'lpddr5')
            self.assertTrue(source['gpu']['two_channel'])
            if table_path:
                self.assertEqual(loaded['timing_data'], _read(table_path))

            result = gui.analyze_binary_file(flash_path)
            self.assertTrue(result['success'], result)
            data = result['data']
            self.assertEqual(data['source']['container_kind'], 'gpu_flash')
            self.assertEqual(data['source']['timing_payload_offset'], 0x7000)
            self.assertEqual(data['source']['timing_payload_size'], 4096)
            self.assertEqual(data['dram_type'], 'lpddr5')
            self.assertTrue(data['two_channel'])
            self.assertTrue(data['orbit_available'])
            self.assertEqual(data['basic']['periods'], '333 418 628 2500')
            self.assertEqual(len(data['timing_entries']['entries']), 4)
            for field, value in expected_table_orbit.items():
                self.assertEqual(data['orbit'][field], value, field)
            self.assertEqual(result['data']['source']['gpu']['layout'],
                             'gpu_ramfw')

    def test_gpu_flash_replace_modified_mr_odt_and_reparse(self):
        flash_path = _find_artifact('gpu_flash_*.bin', self.bin_dirs)
        if not flash_path:
            self.skipTest('no real GPU flash image found')
        raw = _read(flash_path)
        loaded = firmware_image.load_timing_source(raw, path=flash_path)
        source = loaded['source']
        old_table = loaded['timing_data']
        old_analysis = gui.analyze_timing_data(old_table)
        self.assertTrue(old_analysis['success'], old_analysis)
        dram_type = old_analysis['data']['dram_type']
        two_channel = old_analysis['data']['two_channel']
        self.assertEqual(dram_type, 'lpddr5')
        modified = _modified_timing_table(old_table, dram_type, two_channel)

        out, report = firmware_image.replace_timing_in_bytes(raw, modified)
        self.assertTrue(report['success'], report)
        self.assertTrue(report['output']['verified_unchanged_outside_target'])
        self.assertGreater(report['output']['changed_bytes'], 0)
        self.assertFalse(report['output']['noop'])
        self.assertEqual(len(out), len(raw))
        target_off = source['selected_table_absolute_offset']
        target_size = source['selected_table_size']
        self.assertEqual(target_off, 0x7000)
        self.assertEqual(target_size, 4096)
        changed = [i for i, (a, b) in enumerate(zip(raw, out)) if a != b]
        self.assertTrue(changed)
        self.assertTrue(all(target_off <= i < target_off + target_size
                            for i in changed))

        reparsed = firmware_image.load_timing_source(out, path='<replaced>')
        self.assertEqual(reparsed['timing_data'], modified)
        self.assertEqual(reparsed['source']['container_kind'], 'gpu_flash')
        self.assertEqual(reparsed['source']['gpu']['layout'], 'gpu_ramfw')
        self.assertTrue(reparsed['source']['gpu']['has_runtime_parser'])
        self.assertEqual(reparsed['source']['timing_payload_offset'], 0x7000)
        _assert_modified_orbit(
            self, gui.analyze_binary_data(out, 'gpu_flash'),
            dram_type, two_channel)
        with tempfile.TemporaryDirectory() as td:
            out_path = os.path.join(td, os.path.basename(flash_path))
            with open(out_path, 'wb') as f:
                f.write(out)
            result = gui.analyze_binary_file(out_path)
            _assert_modified_orbit(self, result, dram_type, two_channel)
            src = result['data']['source']
            self.assertEqual(src['container_kind'], 'gpu_flash')
            self.assertEqual(src['gpu']['layout'], 'gpu_ramfw')
            self.assertEqual(src['timing_payload_offset'], 0x7000)


if __name__ == '__main__':
    unittest.main(verbosity=2)
