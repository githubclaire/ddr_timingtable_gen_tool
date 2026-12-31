"""Tests for FIP/FWU_FIP/FWPK timing extraction and safe replacement."""
import json
import os
import struct
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import firmware_image  # noqa: E402
import gui  # noqa: E402
import orbit_config  # noqa: E402

LP5_SINGLE = os.path.join(ROOT, 'ddr_timing_table.lpddr5.single.ref.bin')
LP5_DUAL = os.path.join(ROOT, 'ddr_timing_table.lpddr5.dual.ref.bin')
LP4_SINGLE = os.path.join(ROOT, 'ddr_timing_table.lpddr4.single.ref.bin')
LP4_DUAL = os.path.join(ROOT, 'ddr_timing_table.lpddr4.dual.ref.bin')
ORBIT_OFFSET = orbit_config.EMMC_CM4_TIME_TB_SIZE

MEM_TIMING = firmware_image.MEM_TIMING_UUID_RAW
DUMMY_UUID = bytes.fromhex('00112233445566778899aabbccddeeff')
FWU_CERT_UUID = bytes.fromhex('71408ab218d6874c8b2ec6dccd50f096')
CERT_UUID = bytes.fromhex('44be6f045e63e411b28b73d8eaae9656')


def _read(path):
    with open(path, 'rb') as f:
        return f.read()


def _pad_name(name):
    raw = name.encode('utf-8')
    if len(raw) > 32:
        raw = raw[:32]
    return raw.ljust(32, b'\0')


def _align_up(value, align):
    return (value + align - 1) & ~(align - 1)


def build_fwpk(tables, default_table, flags=0):
    """Build a synthetic FWPK container matching pack_configs_tool.py."""
    meta_len = firmware_image.FWPK_HEADER_SIZE + firmware_image.FWPK_TOC_ENTRY_SIZE * len(tables)
    toc = bytearray()
    payloads = bytearray()
    offset = meta_len
    for name, data in tables:
        toc += struct.pack(firmware_image.FWPK_TOC_ENTRY_FORMAT,
                           _pad_name(name), offset, len(data))
        payloads += data
        offset += len(data)
    header = struct.pack(firmware_image.FWPK_HEADER_FORMAT,
                         firmware_image.FWPK_MAGIC, flags,
                         _pad_name(default_table), len(tables))
    return bytes(header) + bytes(toc) + bytes(payloads)


def build_fip(entries, serial=0x12345678, flags=0, align=0x100,
              pad_to=None, terminate=True):
    """entries: list of (uuid_raw, payload_bytes, entry_flags)."""
    n = len(entries)
    meta_len = firmware_image.FIP_TOC_HEADER_SIZE + firmware_image.FIP_TOC_ENTRY_SIZE * n
    toc_len = meta_len + (firmware_image.FIP_TOC_ENTRY_SIZE if terminate else 0)
    offset = _align_up(toc_len, align)
    toc = bytearray()
    payload_blob = bytearray()
    cursor = 0
    for uuid_raw, payload, entry_flags in entries:
        toc += struct.pack(firmware_image.FIP_TOC_ENTRY_FORMAT,
                           uuid_raw, offset, len(payload), entry_flags)
        pad = offset - (toc_len + cursor)
        if pad < 0:
            raise ValueError('invalid synthetic FIP layout')
        payload_blob += b'\0' * pad + payload
        cursor += pad + len(payload)
        offset = _align_up(offset + len(payload), align)
    if terminate:
        toc += struct.pack(firmware_image.FIP_TOC_ENTRY_FORMAT,
                           b'\0' * 16, offset, 0, 0)
    header = struct.pack(firmware_image.FIP_TOC_HEADER_FORMAT,
                         firmware_image.FIP_TOC_HEADER_MAGIC, serial, flags)
    out = bytearray(header + toc)
    if len(out) < toc_len:
        out += b'\0' * (toc_len - len(out))
    out += payload_blob
    if pad_to and len(out) < pad_to:
        out += b'\0' * (pad_to - len(out))
    return bytes(out)


def build_fip_with_timing(timing_payload, *, kind='fip', extra_entries=(), pad_to=None,
                          serial=0x12345678, flags=0):
    entries = []
    if kind == 'fwu_fip':
        entries.append((FWU_CERT_UUID, b'FWUCERTDATA', 0))
    else:
        entries.append((CERT_UUID, b'CERTDATA', 0))
    for uuid_raw, payload, eflags in extra_entries:
        entries.append((uuid_raw, payload, eflags))
    entries.append((MEM_TIMING, timing_payload, 0))
    return build_fip(entries, serial=serial, flags=flags, pad_to=pad_to)


def build_gpu_flash(timing_payload, *, layout='gpu_ramfw', markers=False,
                    size=0x40000):
    """Build a synthetic Arise2 GPU mode full flash image."""
    offset = (firmware_image.GPU_FLASH_TIMING_OFFSET
              if layout == 'gpu_ramfw'
              else firmware_image.GPU_ONESTAGE_TIMING_OFFSET)
    if size < offset + firmware_image.GPU_TIMING_TABLE_SIZE + 0x200:
        raise ValueError('GPU flash size too small')
    out = bytearray(b'\xA5' * size)
    out[0:16] = b'GPUROM_HEADER_00'
    out[offset:offset + len(timing_payload)] = timing_payload
    if markers:
        marker = (b'[DDR_RT] table accepted: %uch OMC%u total=%u MB '
                  b'geometry=%u MB regions=%u\0'
                  b'[DMC] invalid DDR timing table, halting GPU boot\0')
        moff = 0x8000 if layout == 'gpu_ramfw' else 0x15000
        out[moff:moff + len(marker)] = marker
    return bytes(out)


def _flip_byte(data, offset=0x0C, mask=0x01):
    out = bytearray(data)
    out[offset] ^= mask
    return bytes(out)


def _orbit_field_offset(dram_type, two_channel, field):
    cls = orbit_config.make_orbit_config_class(dram_type, two_channel)
    return getattr(cls, field).offset


def _mutate_orbit_field(data, dram_type, two_channel, field, value):
    cls = orbit_config.make_orbit_config_class(dram_type, two_channel)
    field_desc = getattr(cls, field)
    out = bytearray(data)
    off = ORBIT_OFFSET + field_desc.offset
    if field_desc.size == 1:
        out[off] = int(value) & 0xff
    elif field_desc.size == 2:
        struct.pack_into('<H', out, off, int(value) & 0xffff)
    elif field_desc.size == 4:
        struct.pack_into('<I', out, off, int(value) & 0xffffffff)
    else:
        raise ValueError('unsupported test field size')
    return bytes(out)


def _mutate_orbit_array_item(data, dram_type, two_channel, field, index, value):
    cls = orbit_config.make_orbit_config_class(dram_type, two_channel)
    field_desc = getattr(cls, field)
    out = bytearray(data)
    if field_desc.size == 1:
        elem_size = 1
        fmt = '<B'
    elif field_desc.size == 2:
        elem_size = 2
        fmt = '<H'
    elif field_desc.size == 4:
        elem_size = 4
        fmt = '<I'
    else:
        elem_size = 8
        fmt = '<Q'
    off = ORBIT_OFFSET + field_desc.offset + index * elem_size
    struct.pack_into(fmt, out, off, int(value))
    return bytes(out)


def _make_small_capacity_table(data, dram_type, two_channel, total_mb):
    """Keep physical geometry; cut OMC region capacity to total_mb (<=2GiB)."""
    div = 2 if two_channel else 1
    out = _mutate_orbit_field(data, dram_type, two_channel, 'num_of_region', 1)
    out = _mutate_orbit_array_item(out, dram_type, two_channel, 'region_start', 0,
                                   0x80000000 // div)
    out = _mutate_orbit_array_item(out, dram_type, two_channel, 'region_end', 0,
                                   (0x80000000 + (total_mb << 20) - 1) // div)
    out = _mutate_orbit_array_item(out, dram_type, two_channel, 'region_start', 1, 0)
    out = _mutate_orbit_array_item(out, dram_type, two_channel, 'region_end', 1, 0)
    return out


def _mutate_orbit_chip_size(data, dram_type, two_channel, index, value):
    cls = orbit_config.make_orbit_config_class(dram_type, two_channel)
    chip_desc = getattr(cls, 'chip')
    out = bytearray(data)
    off = ORBIT_OFFSET + chip_desc.offset + index * 20  # chip_config is 20 bytes
    struct.pack_into('<I', out, off, int(value) & 0xffffffff)
    return bytes(out)


def _make_capacity_table_with_high(data, dram_type, two_channel, total_mb):
    """Set a valid one- or two-region table for any MB capacity > 2GiB."""
    div = 2 if two_channel else 1
    out = _mutate_orbit_field(data, dram_type, two_channel, 'num_of_region', 2)
    out = _mutate_orbit_array_item(out, dram_type, two_channel, 'region_start', 0,
                                   0x80000000 // div)
    out = _mutate_orbit_array_item(out, dram_type, two_channel, 'region_end', 0,
                                   (0x80000000 + 0x80000000 - 1) // div)
    high_bytes = (total_mb << 20) - 0x80000000
    out = _mutate_orbit_array_item(out, dram_type, two_channel, 'region_start', 1,
                                   0x880000000 // div)
    out = _mutate_orbit_array_item(out, dram_type, two_channel, 'region_end', 1,
                                   (0x880000000 + high_bytes - 1) // div)
    return out


class FirmwareImageTestBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lp5_single = _read(LP5_SINGLE)
        cls.lp5_dual = _read(LP5_DUAL)
        cls.lp4_single = _read(LP4_SINGLE)
        cls.lp4_dual = _read(LP4_DUAL)


class LoadInputTests(FirmwareImageTestBase):
    def test_load_raw_timing_table(self):
        loaded = firmware_image.load_timing_source(self.lp5_single, path='raw.bin')
        self.assertEqual(loaded['timing_data'], self.lp5_single)
        src = loaded['source']
        self.assertEqual(src['container_kind'], 'timing_table')
        self.assertEqual(src['timing_payload_kind'], 'raw')
        self.assertIsNone(src['selected_table'])
        self.assertEqual(src['extracted_timing_md5'],
                         firmware_image._md5(self.lp5_single))

    def test_load_fwpk_default_and_explicit_table(self):
        blob = build_fwpk([
            ('timing_table_lpddr4', self.lp4_single),
            ('timing_table_lpddr5', self.lp5_single),
        ], 'timing_table_lpddr5')
        loaded = firmware_image.load_timing_source(blob, path='tables.bin')
        self.assertEqual(loaded['timing_data'], self.lp5_single)
        self.assertEqual(loaded['source']['container_kind'], 'fwpk_container')
        self.assertEqual(loaded['source']['selected_table'], 'timing_table_lpddr5')
        self.assertEqual(loaded['source']['selected_table_offset'], 0x7C + 4096)

        loaded4 = firmware_image.load_timing_source(blob, table='lpddr4')
        self.assertEqual(loaded4['timing_data'], self.lp4_single)
        self.assertEqual(loaded4['source']['selected_table'], 'timing_table_lpddr4')

        loaded4_full = firmware_image.load_timing_source(blob, table='timing_table_lpddr4')
        self.assertEqual(loaded4_full['timing_data'], self.lp4_single)

        with self.assertRaises(firmware_image.ImageToolError):
            firmware_image.load_timing_source(blob, table='lpddr6')

    def test_load_fip_with_fwpk_payload(self):
        fwpk = build_fwpk([
            ('timing_table_lpddr4', self.lp4_single),
            ('timing_table_lpddr5', self.lp5_single),
        ], 'timing_table_lpddr5')
        fip = build_fip_with_timing(fwpk, pad_to=0x3000, flags=0x1234,
                                    extra_entries=[(DUMMY_UUID, b'OTHER', 0x77)])
        loaded = firmware_image.load_timing_source(fip, path='fip.bin')
        src = loaded['source']
        self.assertEqual(src['container_kind'], 'fip')
        self.assertEqual(src['timing_payload_kind'], 'fwpk')
        self.assertEqual(src['selected_table'], 'timing_table_lpddr5')
        self.assertEqual(src['timing_payload_size'], len(fwpk))
        self.assertEqual(loaded['timing_data'], self.lp5_single)
        self.assertEqual(src['fip']['flags'], 0x1234)
        self.assertTrue(src['fip']['has_certificates'])
        self.assertTrue(any('certificate' in w.lower() for w in src['warnings']))
        self.assertEqual(src['fip']['entries_count'], 3)
        # selected table can be overridden
        loaded4 = firmware_image.load_timing_source(fip, table='lpddr4')
        self.assertEqual(loaded4['timing_data'], self.lp4_single)

    def test_load_fwu_fip_with_raw_payload(self):
        fwu = build_fip_with_timing(self.lp5_dual, kind='fwu_fip',
                                    pad_to=0x3000, flags=0x55)
        loaded = firmware_image.load_timing_source(fwu, path='fwu_fip.bin')
        src = loaded['source']
        self.assertEqual(src['container_kind'], 'fwu_fip')
        self.assertEqual(src['timing_payload_kind'], 'raw')
        self.assertIsNone(src['selected_table'])
        self.assertEqual(src['timing_payload_size'], 4096)
        self.assertEqual(loaded['timing_data'], self.lp5_dual)
        self.assertTrue(any('fwu' in w.lower() for w in src['warnings']))

    def test_reject_ddrt_and_bad_inputs(self):
        with self.assertRaises(firmware_image.ImageToolError):
            firmware_image.load_timing_source(b'DDRT' + b'\0' * 100)
        with self.assertRaises(firmware_image.ImageToolError):
            firmware_image.load_timing_source(b'')
        with self.assertRaises(firmware_image.ImageToolError):
            firmware_image.load_timing_source(b'\x00' * 16)

    def test_load_gpu_flash_regular_and_onestage(self):
        gpu = build_gpu_flash(self.lp5_dual, layout='gpu_ramfw', markers=False)
        loaded = firmware_image.load_timing_source(gpu, path='gpu_flash.bin')
        self.assertEqual(loaded['timing_data'], self.lp5_dual)
        src = loaded['source']
        self.assertEqual(src['container_kind'], 'gpu_flash')
        self.assertEqual(src['timing_payload_kind'], 'gpu_timing_table')
        self.assertEqual(src['selected_table'], 'gpu_timing_table')
        self.assertEqual(src['selected_table_absolute_offset'], 0x7000)
        self.assertEqual(src['selected_table_size'], 0x1000)
        self.assertEqual(src['gpu']['layout'], 'gpu_ramfw')
        self.assertEqual(src['gpu']['timing_offset'], 0x7000)
        self.assertFalse(src['gpu']['has_runtime_parser'])
        self.assertTrue(any('runtime DDR parser' in w for w in src['warnings']))

        marked = build_gpu_flash(self.lp5_dual, layout='gpu_ramfw', markers=True)
        loaded_marked = firmware_image.load_timing_source(marked, path='gpu_marked.bin')
        self.assertTrue(loaded_marked['source']['gpu']['has_runtime_parser'])
        self.assertEqual(loaded_marked['source']['warnings'], [])

        onestage = build_gpu_flash(self.lp5_dual, layout='gpu_onestage',
                                   markers=True, size=0x20000)
        loaded_onestage = firmware_image.load_timing_source(
            onestage, path='gpu_onestage.bin')
        self.assertEqual(loaded_onestage['timing_data'], self.lp5_dual)
        self.assertEqual(loaded_onestage['source']['container_kind'], 'gpu_flash')
        self.assertEqual(loaded_onestage['source']['selected_table_absolute_offset'],
                         0x12000)
        self.assertEqual(loaded_onestage['source']['gpu']['layout'], 'gpu_onestage')


class FipFwpkValidationTests(FirmwareImageTestBase):
    def test_fip_missing_or_duplicate_timing_uuid(self):
        missing = build_fip([(DUMMY_UUID, b'X' * 64, 0)])
        with self.assertRaisesRegex(firmware_image.ImageToolError, 'no scp-timing'):
            firmware_image.load_timing_source(missing)
        dup = build_fip([(MEM_TIMING, self.lp5_single, 0),
                         (MEM_TIMING, self.lp5_single, 0)])
        with self.assertRaisesRegex(firmware_image.ImageToolError, 'scp-timing entries'):
            firmware_image.load_timing_source(dup)

    def test_fip_malformed_toc(self):
        valid = build_fip_with_timing(self.lp5_single)
        unterminated = struct.pack(
            firmware_image.FIP_TOC_HEADER_FORMAT,
            firmware_image.FIP_TOC_HEADER_MAGIC, 1, 0) + struct.pack(
            firmware_image.FIP_TOC_ENTRY_FORMAT, DUMMY_UUID, 0, 0, 0)
        with self.assertRaisesRegex(firmware_image.ImageToolError, 'missing null-UUID'):
            firmware_image.load_timing_source(unterminated)
        # out-of-bounds entry offset
        bad = bytearray(valid)
        struct.pack_into('<Q', bad, 16 + 16, len(valid) + 0x100)
        with self.assertRaisesRegex(firmware_image.ImageToolError, 'out of bounds'):
            firmware_image.load_timing_source(bytes(bad))
        # overlapping entries: point second entry at first payload
        two = build_fip_with_timing(self.lp5_single, extra_entries=[(DUMMY_UUID, b'Y' * 0x100, 0)])
        first_off = struct.unpack_from('<Q', two, 16 + 16)[0]
        bad2 = bytearray(two)
        # second TOC entry offset field: header 16 + entry0 40 + uuid 16
        struct.pack_into('<Q', bad2, 16 + 40 + 16, first_off)
        with self.assertRaisesRegex(firmware_image.ImageToolError, 'overlap'):
            firmware_image.load_timing_source(bytes(bad2))

    def test_fwpk_malformed(self):
        valid = build_fwpk([('timing_table_lpddr5', self.lp5_single)],
                           'timing_table_lpddr5')
        # zero tables
        zero = bytearray(valid[:44])
        struct.pack_into('<I', zero, 40, 0)
        with self.assertRaisesRegex(firmware_image.ImageToolError, 'zero tables'):
            firmware_image.load_timing_source(bytes(zero))
        # bad default table
        bad_default = bytearray(valid)
        bad_default[8:8 + 32] = _pad_name('timing_table_missing')
        with self.assertRaisesRegex(firmware_image.ImageToolError, 'default table'):
            firmware_image.load_timing_source(bytes(bad_default))
        # truncated TOC
        with self.assertRaises(firmware_image.ImageToolError):
            firmware_image.load_timing_source(valid[:44 + 10])
        # out-of-bounds table offset
        bad_off = bytearray(valid)
        struct.pack_into('<I', bad_off, 44 + 32, len(valid) + 0x100)
        with self.assertRaisesRegex(firmware_image.ImageToolError, 'out of bounds'):
            firmware_image.load_timing_source(bytes(bad_off))
        # duplicate names
        dup = build_fwpk([('timing_table_lpddr5', self.lp5_single),
                          ('timing_table_lpddr5', self.lp5_single)],
                         'timing_table_lpddr5')
        with self.assertRaisesRegex(firmware_image.ImageToolError, 'duplicate'):
            firmware_image.load_timing_source(dup)


class ReplacementTests(FirmwareImageTestBase):
    def _fip_with_two_tables(self):
        fwpk = build_fwpk([
            ('timing_table_lpddr4', self.lp4_single),
            ('timing_table_lpddr5', self.lp5_single),
        ], 'timing_table_lpddr5')
        return build_fip_with_timing(
            fwpk, pad_to=0x4000, serial=0xABCDEF01, flags=0x22,
            extra_entries=[(DUMMY_UUID, b'OTHERDATA' * 8, 0x77)])

    def test_replace_fip_fwpk_table_preserves_other_bytes(self):
        fip = self._fip_with_two_tables()
        new_lp5 = _flip_byte(self.lp5_single, 0x0C, 0x5A)
        out, report = firmware_image.replace_timing_in_bytes(
            fip, new_lp5, table='lpddr5')
        self.assertEqual(len(out), len(fip))
        self.assertTrue(report['success'])
        self.assertFalse(report['output']['noop'])
        self.assertTrue(report['output']['verified_unchanged_outside_target'])
        self.assertGreater(report['output']['changed_bytes'], 0)
        in_src = firmware_image.load_timing_source(fip, path='in')['source']
        target_off = in_src['selected_table_absolute_offset']
        target_size = in_src['selected_table_size']
        for i, (a, b) in enumerate(zip(fip, out)):
            if a != b:
                self.assertGreaterEqual(i, target_off)
                self.assertLess(i, target_off + target_size)

        # The replaced LP5 table is exactly new_lp5; LP4 table and default,
        # padding and other entries remain byte-identical.
        parsed = firmware_image.load_timing_source(out, table='lpddr5')
        self.assertEqual(parsed['timing_data'], new_lp5)
        parsed4 = firmware_image.load_timing_source(out, table='lpddr4')
        self.assertEqual(parsed4['timing_data'], self.lp4_single)

    def test_replace_fip_fwpk_selection_and_noop_and_allow_incompatible(self):
        fip = self._fip_with_two_tables()
        new_lp5 = _flip_byte(self.lp5_single, 0x0C, 0x01)
        out, report = firmware_image.replace_timing_in_bytes(
            fip, new_lp5, table='lpddr5')
        self.assertEqual(firmware_image.load_timing_source(out, table='lpddr5')['timing_data'],
                         new_lp5)
        self.assertEqual(firmware_image.load_timing_source(out, table='lpddr4')['timing_data'],
                         self.lp4_single)
        self.assertEqual(firmware_image.load_timing_source(out)['timing_data'], new_lp5)
        # no-op
        out_same, report_same = firmware_image.replace_timing_in_bytes(
            fip, self.lp5_single, table='lpddr5')
        self.assertTrue(report_same['output']['noop'])
        self.assertEqual(out_same, fip)
        self.assertEqual(report_same['output']['changed_bytes'], 0)
        # wrong DRAM type rejected by default
        with self.assertRaises(firmware_image.ReplacementRejected) as cm:
            firmware_image.replace_timing_in_bytes(fip, self.lp4_single, table='lpddr5')
        self.assertTrue(any('dram_type mismatch' in e for e in cm.exception.report['compatibility']['errors']))
        out2, report2 = firmware_image.replace_timing_in_bytes(
            fip, self.lp4_single, table='lpddr5', allow_incompatible=True)
        self.assertEqual(firmware_image.load_timing_source(out2, table='lpddr5')['timing_data'],
                         self.lp4_single)
        self.assertTrue(report2['compatibility']['errors'])
        self.assertTrue(any('allowed incompatible' in w for w in report2['warnings']))

    def test_replace_fwu_fip_raw_table_preserves_cert_and_entries(self):
        # Use 2ch raw table as fwu_fip payload; modify a byte for replacement.
        fwu = build_fip_with_timing(self.lp5_dual, kind='fwu_fip', pad_to=0x3000)
        new = _flip_byte(self.lp5_dual, 0x0C, 0x33)
        out, report = firmware_image.replace_timing_in_bytes(fwu, new)
        self.assertEqual(len(out), len(fwu))
        self.assertIn('fwu_fip', report['input']['container_kind'])
        self.assertIsNone(report['target']['table_name'])
        in_src = firmware_image.load_timing_source(fwu)['source']
        off = in_src['timing_payload_offset']
        size = in_src['timing_payload_size']
        for i, (a, b) in enumerate(zip(fwu, out)):
            if a != b:
                self.assertGreaterEqual(i, off)
                self.assertLess(i, off + size)
        # Parse output back: FWU cert entry and kind preserved, timing replaced.
        re_src = firmware_image.load_timing_source(out)
        self.assertEqual(re_src['source']['container_kind'], 'fwu_fip')
        self.assertEqual(re_src['timing_data'], new)
        self.assertEqual(re_src['source']['fip']['has_certificates'], True)

    def test_replace_size_mismatch_and_incompatible_fields(self):
        fip = build_fip_with_timing(build_fwpk(
            [('timing_table_lpddr5', self.lp5_single)],
            'timing_table_lpddr5'))
        with self.assertRaisesRegex(firmware_image.ImageToolError, 'does not match target slot size'):
            firmware_image.replace_timing_in_bytes(fip, self.lp5_single[:-1], table='lpddr5')
        # 1ch OMC0<->OMC1 switch is a supported runtime change.
        omc1 = _mutate_orbit_field(self.lp5_single, 'lpddr5', False, 'omc_channel', 1)
        self.assertTrue(gui.analyze_timing_data(omc1)['success'])
        out, report = firmware_image.replace_timing_in_bytes(
            build_fip_with_timing(omc1), self.lp5_single)
        self.assertTrue(report['success'])
        self.assertTrue(report['compatibility']['compatible'])
        self.assertTrue(any(c['field'] == 'omc_channel'
                            for c in report['compatibility']['changes']))
        self.assertTrue(any('runtime topology change omc_channel' in w
                            for w in report['warnings']))
        self.assertEqual(firmware_image.load_timing_source(out)['timing_data'],
                         self.lp5_single)
        # Runtime capacity cut (geometry stays 4GiB, OMC region cut to 1GiB).
        one_gb = _make_small_capacity_table(self.lp5_single, 'lpddr5', False, 1024)
        out2, report2 = firmware_image.replace_timing_in_bytes(
            build_fip_with_timing(self.lp5_single), one_gb)
        self.assertTrue(report2['success'])
        self.assertTrue(report2['compatibility']['compatible'])
        changed_fields = [c['field'] for c in report2['compatibility']['changes']]
        self.assertIn('num_of_region', changed_fields)
        self.assertIn('region_end', changed_fields)
        self.assertEqual(firmware_image.load_timing_source(out2)['timing_data'], one_gb)
        # Invalid region edit (not MB aligned) is rejected by topology validation.
        region = bytearray(self.lp5_single)
        off = ORBIT_OFFSET + _orbit_field_offset('lpddr5', False, 'region_end')
        region[off] ^= 1
        with self.assertRaises(firmware_image.ReplacementRejected) as cm2:
            firmware_image.replace_timing_in_bytes(
                build_fip_with_timing(self.lp5_single), bytes(region))
        self.assertTrue(any('region' in e
                            for e in cm2.exception.report['compatibility']['errors']))
        # Capacity below the 1GiB firmware floor is rejected.
        too_small = _make_small_capacity_table(self.lp5_single, 'lpddr5', False, 512)
        with self.assertRaises(firmware_image.ReplacementRejected) as cm_small:
            firmware_image.replace_timing_in_bytes(
                build_fip_with_timing(self.lp5_single), too_small)
        self.assertTrue(any('capacity too small' in e
                            for e in cm_small.exception.report['compatibility']['errors']))
        # 2ch/1ch mismatch remains rejected (channel count is compile-time).
        with self.assertRaises(firmware_image.ReplacementRejected) as cm3:
            firmware_image.replace_timing_in_bytes(
                build_fip_with_timing(self.lp5_single), self.lp5_dual)
        self.assertTrue(any('two_channel mismatch' in e
                            for e in cm3.exception.report['compatibility']['errors']))

    def test_odt_override_changes_reported_as_allowed_warnings(self):
        # Customer ODT override tail change is allowed but reported for
        # board validation, matching other customer-tunable orbit fields.
        mutated = _mutate_orbit_field(
            self.lp5_single, 'lpddr5', False, 'odt_override_mask', 1)
        mutated = _mutate_orbit_field(
            mutated, 'lpddr5', False, 'odt_dq_code', 4)
        out, report = firmware_image.replace_timing_in_bytes(
            build_fip_with_timing(self.lp5_single), mutated)
        self.assertTrue(report['success'])
        self.assertTrue(report['compatibility']['compatible'])
        changed = [c['field'] for c in report['compatibility']['changes']]
        self.assertIn('odt_override_mask', changed)
        self.assertIn('odt_dq_code', changed)
        self.assertTrue(any('allowed customer change odt_override_mask' in w
                            for w in report['warnings']))
        self.assertEqual(firmware_image.load_timing_source(out)['timing_data'],
                         mutated)

    def test_runtime_topology_2ch_capacity_and_validation(self):
        dual_fip = build_fip_with_timing(self.lp5_dual)
        # 2ch 8GiB table cut to 2GiB (single low region, encoded /2).
        two_gb = _make_small_capacity_table(self.lp5_dual, 'lpddr5', True, 2048)
        out, report = firmware_image.replace_timing_in_bytes(dual_fip, two_gb)
        self.assertTrue(report['success'])
        self.assertTrue(report['compatibility']['compatible'])
        changed = [c['field'] for c in report['compatibility']['changes']]
        self.assertIn('num_of_region', changed)
        self.assertIn('region_start', changed)
        self.assertIn('region_end', changed)
        self.assertEqual(firmware_image.load_timing_source(out)['timing_data'], two_gb)
        # 2ch OMC channel must be 2; 0 is rejected without allow-incompatible.
        bad_omc = _mutate_orbit_field(self.lp5_dual, 'lpddr5', True, 'omc_channel', 0)
        with self.assertRaises(firmware_image.ReplacementRejected) as cm_omc:
            firmware_image.replace_timing_in_bytes(dual_fip, bad_omc)
        self.assertTrue(any('invalid 2-channel omc_channel' in e
                            for e in cm_omc.exception.report['compatibility']['errors']))
        # Below-1GiB 2ch table rejected.
        too_small = _make_small_capacity_table(self.lp5_dual, 'lpddr5', True, 512)
        with self.assertRaises(firmware_image.ReplacementRejected) as cm_small:
            firmware_image.replace_timing_in_bytes(dual_fip, too_small)
        self.assertTrue(any('capacity too small' in e
                            for e in cm_small.exception.report['compatibility']['errors']))
        # 1ch table must not be accepted into a 2ch firmware by default.
        with self.assertRaises(firmware_image.ReplacementRejected) as cm_ch:
            firmware_image.replace_timing_in_bytes(dual_fip, self.lp5_single)
        self.assertTrue(any('two_channel mismatch' in e
                            for e in cm_ch.exception.report['compatibility']['errors']))

    def test_runtime_topology_32gb_max_capacity_guard(self):
        # A 2ch table with enough physical geometry for 32GiB: chip[0].size=64Gb.
        max_table = _mutate_orbit_chip_size(
            self.lp5_dual, 'lpddr5', True, 0, 64)
        max_table = _make_capacity_table_with_high(
            max_table, 'lpddr5', True, 32768)
        res = gui.analyze_timing_data(max_table, file_path='<max32g>')
        self.assertTrue(res['success'])
        out, report = firmware_image.replace_timing_in_bytes(
            build_fip_with_timing(self.lp5_dual), max_table)
        self.assertTrue(report['success'])
        self.assertTrue(report['compatibility']['compatible'])
        self.assertEqual(firmware_image.load_timing_source(out)['timing_data'],
                         max_table)

        # 33GiB with matching geometry is still rejected by the 32GiB ceiling.
        over_table = _mutate_orbit_chip_size(
            self.lp5_dual, 'lpddr5', True, 0, 66)
        over_table = _make_capacity_table_with_high(
            over_table, 'lpddr5', True, 33792)
        with self.assertRaises(firmware_image.ReplacementRejected) as cm:
            firmware_image.replace_timing_in_bytes(
                build_fip_with_timing(self.lp5_dual), over_table)
        self.assertTrue(any('maximum supported 32768 MB' in e
                            for e in cm.exception.report['compatibility']['errors']))

    def test_replace_rejects_malformed_new_table_even_with_allow_incompatible(self):
        fip = build_fip_with_timing(self.lp5_single)
        with self.assertRaises(firmware_image.ReplacementRejected) as cm:
            firmware_image.replace_timing_in_bytes(
                fip, b'\0' * 4096, allow_incompatible=True)
        self.assertTrue(cm.exception.report['compatibility']['fatal_errors'])

    def test_replace_gpu_flash_regular_and_onestage(self):
        new = _flip_byte(self.lp5_dual, 0x0C, 0x02)
        for layout, offset, size in (
                ('gpu_ramfw', 0x7000, 0x40000),
                ('gpu_onestage', 0x12000, 0x20000)):
            gpu = build_gpu_flash(self.lp5_dual, layout=layout,
                                  markers=True, size=size)
            out, report = firmware_image.replace_timing_in_bytes(gpu, new)
            self.assertEqual(len(out), len(gpu))
            self.assertEqual(out[offset:offset + 0x1000], new)
            self.assertEqual(out[:offset], gpu[:offset])
            self.assertEqual(out[offset + 0x1000:], gpu[offset + 0x1000:])
            self.assertTrue(report['success'])
            self.assertEqual(report['input']['container_kind'], 'gpu_flash')
            self.assertEqual(report['input']['gpu']['layout'], layout)
            self.assertEqual(report['input']['gpu']['timing_offset'], offset)
            self.assertEqual(report['target']['absolute_offset'], offset)
            self.assertEqual(report['target']['size'], 0x1000)
            self.assertTrue(report['output']['verified_unchanged_outside_target'])
            reparsed = firmware_image.load_timing_source(out, path='out.bin')
            self.assertEqual(reparsed['timing_data'], new)
            self.assertEqual(reparsed['source']['container_kind'], 'gpu_flash')
            self.assertEqual(reparsed['source']['gpu']['layout'], layout)

    def test_replace_gpu_flash_size_incompatible_and_noop(self):
        gpu = build_gpu_flash(self.lp5_dual, markers=True)
        with self.assertRaises(firmware_image.ImageToolError):
            firmware_image.replace_timing_in_bytes(gpu, self.lp5_dual[:-1])
        with self.assertRaises(firmware_image.ReplacementRejected):
            firmware_image.replace_timing_in_bytes(gpu, self.lp4_single)
        out, report = firmware_image.replace_timing_in_bytes(
            gpu, self.lp4_single, allow_incompatible=True)
        self.assertEqual(out[0x7000:0x8000], self.lp4_single)
        self.assertEqual(out[:0x7000], gpu[:0x7000])
        self.assertEqual(out[0x8000:], gpu[0x8000:])
        self.assertTrue(report['compatibility']['allow_incompatible'])
        out_same, report_same = firmware_image.replace_timing_in_bytes(
            gpu, self.lp5_dual)
        self.assertEqual(out_same, gpu)
        self.assertTrue(report_same['output']['noop'])

    def test_timing_only_compatibility_degrades_to_warning(self):
        timing_only = bytearray(self.lp5_single)
        timing_only[0x800:] = b'\0' * (len(timing_only) - 0x800)
        timing_only = bytes(timing_only)
        # Verify it is indeed timing-only
        res = gui.analyze_timing_data(timing_only, file_path='timing_only.bin')
        self.assertTrue(res['success'])
        self.assertFalse(res['data']['orbit_available'])
        new = _flip_byte(timing_only, 0x0C, 0x77)
        fip = build_fip_with_timing(timing_only)
        out, report = firmware_image.replace_timing_in_bytes(fip, new)
        self.assertIn('orbit_config unavailable', ' '.join(report['warnings']))
        self.assertTrue(report['success'])
        self.assertEqual(firmware_image.load_timing_source(out)['timing_data'], new)

    def test_analyze_binary_file_accepts_container_inputs(self):
        fwpk = build_fwpk([
            ('timing_table_lpddr4', self.lp4_single),
            ('timing_table_lpddr5', self.lp5_single),
        ], 'timing_table_lpddr5')
        fip = build_fip_with_timing(fwpk)
        fwu = build_fip_with_timing(self.lp5_single, kind='fwu_fip')
        with tempfile.TemporaryDirectory() as td:
            p_fip = os.path.join(td, 'fip.bin')
            p_fwu = os.path.join(td, 'fwu_fip.bin')
            p_fwpk = os.path.join(td, 'tables.bin')
            for p, d in ((p_fip, fip), (p_fwu, fwu), (p_fwpk, fwpk)):
                with open(p, 'wb') as f:
                    f.write(d)
            r = gui.analyze_binary_file(p_fip)
            self.assertTrue(r['success'], r)
            self.assertEqual(r['data']['source']['container_kind'], 'fip')
            self.assertEqual(r['data']['source']['selected_table'], 'timing_table_lpddr5')
            self.assertEqual(r['data']['source']['file_size'], len(fip))
            self.assertEqual(r['data']['file_size'], len(fip))
            r4 = gui.analyze_binary_file(p_fip, table='lpddr4')
            self.assertEqual(r4['data']['dram_type'], 'lpddr4')
            self.assertEqual(r4['data']['source']['selected_table'], 'timing_table_lpddr4')
            r_fwu = gui.analyze_binary_file(p_fwu)
            self.assertTrue(r_fwu['success'])
            self.assertEqual(r_fwu['data']['source']['container_kind'], 'fwu_fip')
            self.assertEqual(r_fwu['data']['source']['timing_payload_kind'], 'raw')
            r_fwpk = gui.analyze_binary_file(p_fwpk, table='lpddr4')
            self.assertEqual(r_fwpk['data']['dram_type'], 'lpddr4')
            self.assertEqual(r_fwpk['data']['orbit']['region_start'], [0x80000000, 0x880000000])


class CliTests(FirmwareImageTestBase):
    def _run(self, *args):
        return subprocess.run([sys.executable, os.path.join(ROOT, 'ddr_image_tool.py')] + list(args),
                              cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              text=True, timeout=60)

    def test_cli_parse_extract_replace(self):
        fwpk = build_fwpk([
            ('timing_table_lpddr4', self.lp4_single),
            ('timing_table_lpddr5', self.lp5_single),
        ], 'timing_table_lpddr5')
        fip = build_fip_with_timing(fwpk, pad_to=0x2000)
        new = _flip_byte(self.lp5_single, 0x0C, 0x01)
        with tempfile.TemporaryDirectory() as td:
            p_fip = os.path.join(td, 'fip.bin')
            p_new = os.path.join(td, 'new_lp5.bin')
            p_out = os.path.join(td, 'fip_new.bin')
            p_rep = os.path.join(td, 'report.json')
            p_ext = os.path.join(td, 'extracted.bin')
            for p, d in ((p_fip, fip), (p_new, new)):
                with open(p, 'wb') as f:
                    f.write(d)
            p = self._run('parse', p_fip, '--json')
            self.assertEqual(p.returncode, 0, p.stderr)
            parsed = json.loads(p.stdout)
            self.assertTrue(parsed['success'])
            self.assertEqual(parsed['data']['source']['container_kind'], 'fip')
            self.assertEqual(parsed['data']['source']['selected_table'], 'timing_table_lpddr5')

            e = self._run('extract', p_fip, '--table', 'lpddr5', '--output', p_ext, '--json')
            self.assertEqual(e.returncode, 0, e.stderr)
            self.assertEqual(_read(p_ext), self.lp5_single)

            r = self._run('replace', '--input', p_fip, '--timing', p_new,
                          '--table', 'lpddr5', '--output', p_out,
                          '--report-json', p_rep, '--json')
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            rep = json.loads(r.stdout)
            self.assertTrue(rep['success'])
            self.assertTrue(rep['report']['written'])
            self.assertTrue(os.path.exists(p_out))
            self.assertEqual(firmware_image.load_timing_source(_read(p_out), table='lpddr5')['timing_data'], new)

            # dry-run does not write
            p_dry = os.path.join(td, 'dry.bin')
            d = self._run('replace', '--input', p_fip, '--timing', p_new,
                          '--table', 'lpddr5', '--output', p_dry, '--dry-run', '--json')
            self.assertEqual(d.returncode, 0, d.stdout + d.stderr)
            self.assertFalse(os.path.exists(p_dry))

            # existing output refused without --force
            r2 = self._run('replace', '--input', p_fip, '--timing', p_new,
                           '--table', 'lpddr5', '--output', p_out, '--json')
            self.assertNotEqual(r2.returncode, 0)
            # force overwrites
            r3 = self._run('replace', '--input', p_fip, '--timing', p_new,
                           '--table', 'lpddr5', '--output', p_out, '--force', '--json')
            self.assertEqual(r3.returncode, 0, r3.stdout + r3.stderr)

            # in-place refused
            r4 = self._run('replace', '--input', p_fip, '--timing', p_new,
                           '--table', 'lpddr5', '--output', p_fip, '--json')
            self.assertNotEqual(r4.returncode, 0)

            # incompatible rejected with report JSON
            p_bad = os.path.join(td, 'bad.bin')
            r5 = self._run('replace', '--input', p_fip, '--timing', LP4_SINGLE,
                           '--table', 'lpddr5', '--output', p_bad, '--json')
            self.assertNotEqual(r5.returncode, 0)
            bad = json.loads(r5.stdout)
            self.assertFalse(bad['success'])
            self.assertIn('report', bad)
            self.assertFalse(os.path.exists(p_bad))


class GpuCliAndGuiTests(FirmwareImageTestBase):
    def _run(self, *args):
        return subprocess.run(
            [sys.executable, os.path.join(ROOT, 'ddr_image_tool.py')] + list(args),
            capture_output=True, text=True)

    def test_cli_gpu_flash_parse_extract_replace(self):
        gpu = build_gpu_flash(self.lp5_dual, markers=True)
        new = _flip_byte(self.lp5_dual, 0x0C, 0x02)
        with tempfile.TemporaryDirectory() as td:
            p_gpu = os.path.join(td, 'gpu_flash.bin')
            p_new = os.path.join(td, 'new.bin')
            p_ext = os.path.join(td, 'timing.bin')
            p_out = os.path.join(td, 'gpu_flash_new.bin')
            for p, d in ((p_gpu, gpu), (p_new, new)):
                with open(p, 'wb') as f:
                    f.write(d)
            r = self._run('parse', p_gpu, '--json')
            self.assertEqual(r.returncode, 0, r.stderr)
            parsed = json.loads(r.stdout)
            self.assertEqual(parsed['data']['source']['container_kind'], 'gpu_flash')
            self.assertEqual(parsed['data']['source']['gpu']['timing_offset'], 0x7000)
            r = self._run('extract', p_gpu, '--output', p_ext, '--json')
            self.assertEqual(r.returncode, 0, r.stderr)
            with open(p_ext, 'rb') as f:
                self.assertEqual(f.read(), self.lp5_dual)
            r = self._run('replace', '--input', p_gpu, '--timing', p_new,
                          '--output', p_out, '--json')
            self.assertEqual(r.returncode, 0, r.stderr)
            rep = json.loads(r.stdout)['report']
            self.assertEqual(rep['input']['container_kind'], 'gpu_flash')
            self.assertEqual(rep['target']['absolute_offset'], 0x7000)
            with open(p_out, 'rb') as f:
                out = f.read()
            self.assertEqual(out[0x7000:0x8000], new)
            self.assertEqual(out[:0x7000], gpu[:0x7000])
            self.assertEqual(out[0x8000:], gpu[0x8000:])

    def test_gui_path_endpoints_gpu_flash(self):
        gpu = build_gpu_flash(self.lp5_dual, markers=True)
        new = _flip_byte(self.lp5_dual, 0x0C, 0x02)
        srv = gui.ReuseAddrTCPServer(('127.0.0.1', 0), gui.DDRHandler)
        port = srv.server_address[1]
        th = threading.Thread(target=srv.serve_forever)
        th.daemon = True
        th.start()
        try:
            def post(path, payload):
                req = urllib.request.Request(
                    'http://127.0.0.1:%d%s' % (port, path),
                    data=json.dumps(payload).encode(),
                    headers={'Content-Type': 'application/json'})
                with urllib.request.urlopen(req, timeout=30) as resp:
                    return json.loads(resp.read().decode())
            with tempfile.TemporaryDirectory() as td:
                p_gpu = os.path.join(td, 'gpu_flash.bin')
                p_new = os.path.join(td, 'new.bin')
                p_out = os.path.join(td, 'gpu_flash_new.bin')
                for p, d in ((p_gpu, gpu), (p_new, new)):
                    with open(p, 'wb') as f:
                        f.write(d)
                a = post('/analyze', {'file_path': p_gpu,
                                      'dram_type_override': 'auto'})
                self.assertTrue(a['success'], a)
                self.assertEqual(a['data']['source']['container_kind'], 'gpu_flash')
                self.assertEqual(a['data']['source']['gpu']['layout'], 'gpu_ramfw')
                r = post('/replace-timing', {
                    'input_path': p_gpu, 'timing_path': p_new,
                    'output_path': p_out})
                self.assertTrue(r['success'], r)
                self.assertEqual(r['report']['input']['container_kind'], 'gpu_flash')
                self.assertTrue(r['report']['written'])
                with open(p_out, 'rb') as f:
                    out = f.read()
                self.assertEqual(out[0x7000:0x8000], new)
                self.assertEqual(out[:0x7000], gpu[:0x7000])
                self.assertEqual(out[0x8000:], gpu[0x8000:])
        finally:
            srv.shutdown()
            srv.server_close()
            th.join(timeout=2)

    def test_gui_upload_endpoints_gpu_flash(self):
        import base64
        gpu = build_gpu_flash(self.lp5_dual, markers=True)
        new = _flip_byte(self.lp5_dual, 0x0C, 0x02)
        srv = gui.ReuseAddrTCPServer(('127.0.0.1', 0), gui.DDRHandler)
        port = srv.server_address[1]
        th = threading.Thread(target=srv.serve_forever)
        th.daemon = True
        th.start()
        try:
            def post(path, payload):
                req = urllib.request.Request(
                    'http://127.0.0.1:%d%s' % (port, path),
                    data=json.dumps(payload).encode(),
                    headers={'Content-Type': 'application/json'})
                with urllib.request.urlopen(req, timeout=30) as resp:
                    return json.loads(resp.read().decode())
            a = post('/api/analyze-upload', {
                'name': 'gpu_flash.bin',
                'data_b64': base64.b64encode(gpu).decode(),
                'dram_type_override': 'auto',
            })
            self.assertTrue(a['success'], a)
            self.assertEqual(a['data']['source']['container_kind'], 'gpu_flash')
            self.assertEqual(a['data']['source']['gpu']['layout'], 'gpu_ramfw')
            r = post('/api/replace-upload', {
                'input_name': 'gpu_flash.bin',
                'input_b64': base64.b64encode(gpu).decode(),
                'timing_name': 'new_timing.bin',
                'timing_b64': base64.b64encode(new).decode(),
            })
            self.assertTrue(r['success'], r)
            self.assertEqual(r['report']['input']['container_kind'], 'gpu_flash')
            self.assertEqual(r['output_name'], 'gpu_flash.new.bin')
            out = base64.b64decode(r['output_b64'])
            self.assertEqual(len(out), len(gpu))
            self.assertEqual(out[0x7000:0x8000], new)
            self.assertEqual(out[:0x7000], gpu[:0x7000])
            self.assertEqual(out[0x8000:], gpu[0x8000:])
            bad = post('/api/replace-upload', {
                'input_name': 'gpu_flash.bin',
                'input_b64': base64.b64encode(gpu).decode(),
                'timing_name': 'lp4.bin',
                'timing_b64': base64.b64encode(self.lp4_single).decode(),
            })
            self.assertFalse(bad['success'])
            self.assertIn('report', bad)
        finally:
            srv.shutdown()
            srv.server_close()
            th.join(timeout=2)


class GuiEndpointTests(FirmwareImageTestBase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.server = gui.ReuseAddrTCPServer(('127.0.0.1', 0), gui.DDRHandler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever)
        cls.thread.daemon = True
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=2)

    def _post(self, path, payload):
        req = urllib.request.Request(
            'http://127.0.0.1:%d%s' % (self.port, path),
            data=json.dumps(payload).encode(),
            headers={'Content-Type': 'application/json'})
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode())

    def test_analyze_and_replace_endpoints(self):
        fwpk = build_fwpk([
            ('timing_table_lpddr4', self.lp4_single),
            ('timing_table_lpddr5', self.lp5_single),
        ], 'timing_table_lpddr5')
        fip = build_fip_with_timing(fwpk)
        new = _flip_byte(self.lp5_single, 0x0C, 0x02)
        with tempfile.TemporaryDirectory() as td:
            p_fip = os.path.join(td, 'fip.bin')
            p_new = os.path.join(td, 'new.bin')
            p_out = os.path.join(td, 'out.bin')
            for p, d in ((p_fip, fip), (p_new, new)):
                with open(p, 'wb') as f:
                    f.write(d)
            a = self._post('/analyze', {'file_path': p_fip, 'dram_type_override': 'auto',
                                        'two_channel_override': None, 'table': 'lpddr4'})
            self.assertTrue(a['success'], a)
            self.assertEqual(a['data']['dram_type'], 'lpddr4')
            self.assertEqual(a['data']['source']['selected_table'], 'timing_table_lpddr4')

            r = self._post('/replace-timing', {
                'input_path': p_fip, 'timing_path': p_new,
                'output_path': p_out, 'table': 'lpddr5'})
            self.assertTrue(r['success'], r)
            self.assertTrue(r['report']['written'])
            self.assertEqual(firmware_image.load_timing_source(_read(p_out), table='lpddr5')['timing_data'], new)

            # reject incompatible
            p_lp4 = os.path.join(td, 'lp4.bin')
            with open(p_lp4, 'wb') as f:
                f.write(self.lp4_single)
            p_bad = os.path.join(td, 'bad.bin')
            bad = self._post('/replace-timing', {
                'input_path': p_fip, 'timing_path': p_lp4,
                'output_path': p_bad, 'table': 'lpddr5'})
            self.assertFalse(bad['success'])
            self.assertIn('report', bad)


if __name__ == '__main__':
    unittest.main(verbosity=2)
