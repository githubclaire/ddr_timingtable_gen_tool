"""Arise2 firmware image (FIP / FWU_FIP / FWPK / GPU flash) timing adapter.

This module is intentionally pure Python (stdlib only) so customers do not
need the TF-A ``fiptool`` binary or its shared-library dependencies to inspect
a firmware image or replace its timing table.

Supported input shapes (detected by content, never by filename):

* raw 4 KiB timing table (the existing generator output)
* ``FWPK`` multi-table container produced by ``pack_configs_tool.py``
* TF-A FIP image (including FWU / provisioning images) whose
  ``UUID_MEM_TIMING_BINARY`` entry contains either a raw timing table or an
  FWPK container
* Arise2 GPU mode full flash image (``gpu_flash_*.bin`` from ``build/gpu.mk``)
  whose 4 KiB timing-table slot is at ``0x7000`` (regular ROM+RAM image) or
  ``0x12000`` (onestage image), with ROM/signed RAM bytes preserved
"""
import hashlib
import os
import struct
import tempfile

# TF-A fip_toc_header_t / fip_toc_entry_t
FIP_TOC_HEADER_MAGIC = 0xAA640001
FIP_TOC_HEADER_FORMAT = '<IIQ'
FIP_TOC_ENTRY_FORMAT = '<16sQQQ'
FIP_TOC_HEADER_SIZE = struct.calcsize(FIP_TOC_HEADER_FORMAT)
FIP_TOC_ENTRY_SIZE = struct.calcsize(FIP_TOC_ENTRY_FORMAT)

# pack_configs_tool.py FWPK container
FWPK_MAGIC = 0x4657504B  # file bytes are "KPWF" on little-endian hosts
FWPK_HEADER_FORMAT = '<II32sI'
FWPK_TOC_ENTRY_FORMAT = '<32sII'
FWPK_HEADER_SIZE = struct.calcsize(FWPK_HEADER_FORMAT)
FWPK_TOC_ENTRY_SIZE = struct.calcsize(FWPK_TOC_ENTRY_FORMAT)

# Maximum total DDR capacity addressable by the fixed DRAM0 (2 GiB) + DRAM1
# (30 GiB, ending at PCIE1_ECM_BASE = 64 GiB) windows.
MAX_RUNTIME_DDR_MB = 32768

# Arise2 GPU mode flash image layouts (build/gpu.mk):
#   regular gpu_flash_*.bin: ROM at 0x0, 4 KiB timing table at 0x7000,
#                            signed RAM image at 0x8000
#   onestage image:         onestage firmware at 0x0, 4 KiB timing table at
#                            0x12000, image at 0x15000
GPU_TIMING_TABLE_SIZE = 0x1000
GPU_FLASH_TIMING_OFFSET = 0x7000
GPU_ONESTAGE_TIMING_OFFSET = 0x12000
GPU_TIMING_LAYOUTS = (
    ('gpu_ramfw', GPU_FLASH_TIMING_OFFSET),
    ('gpu_onestage', GPU_ONESTAGE_TIMING_OFFSET),
)
GPU_RUNTIME_MARKERS = (
    b'[DDR_RT] table accepted',
    b'[DMC] invalid DDR timing table, halting GPU boot',
)

# Raw bytes of UUID_MEM_TIMING_BINARY (firmware_image_package.h).  Match the
# raw 16 bytes; string renderings of UUID arrays can differ by endianness.
MEM_TIMING_UUID_RAW = bytes.fromhex('339abc9cd9b44ac3a70523d71d5f29ce')

# Known TF-A UUIDs (raw bytes as stored in the FIP TOC) used for diagnostics
# only.  Unknown UUID entries are preserved and reported by raw hex.
_FIP_UUID_NAMES = {
    MEM_TIMING_UUID_RAW: 'scp-timing',
    bytes.fromhex('9766fd3d89bee849ae5d78a140608213'): 'scp-fw',
    bytes.fromhex('5ff9ec0b4d223e4da544c39d81c73f0a'): 'bl2',
    bytes.fromhex('47d4086d4cfe98469b952950cbbd5a00'): 'bl31',
    bytes.fromhex('d6d0eea7fcead54b97829934f234b6e4'): 'bl33',
    bytes.fromhex('08b8f1d9c9cf9349a9626fbc6b7265cc'): 'hw-config',
    bytes.fromhex('71408ab218d6874c8b2ec6dccd50f096'): 'fwu-cert',
    bytes.fromhex('659227032f74e6448dff579ac1ff0610'): 'scp-bl2u',
    bytes.fromhex('60b3eb37c1e5ea419df319eda11f6801'): 'bl2u',
    bytes.fromhex('4f511d112be54e49b4c583c2f715840a'): 'ns-bl2u',
}

# Certificate-bearing entries: a direct timing patch does not update their
# signatures.  Used only to emit a warning; bytes are never modified.
_CERTIFICATE_UUIDS = {
    bytes.fromhex('71408ab218d6874c8b2ec6dccd50f096'): 'trusted-fwu-cert',
    bytes.fromhex('d6e269ea5d63e4118d8c9fbabe9956a5'): 'trusted-boot-fw-cert',
    bytes.fromhex('44be6f045e63e411b28b73d8eaae9656'): 'scp-fw-content-cert',
    bytes.fromhex('e2b20c205e63e4119ce8abccf92bb666'): 'soc-fw-content-cert',
    bytes.fromhex('a49f44115e63e41187283f05722af33d'): 'trusted-os-fw-content-cert',
    bytes.fromhex('8ec4c1f35d63e411a7a987ee40b23fa7'): 'non-trusted-fw-content-cert',
}

# Entries unique to FWU/updater images (used to label the input kind).
_FWU_UUIDS = {
    bytes.fromhex('71408ab218d6874c8b2ec6dccd50f096'),  # trusted-fwu-cert
    bytes.fromhex('659227032f74e6448dff579ac1ff0610'),  # scp-bl2u
    bytes.fromhex('60b3eb37c1e5ea419df319eda11f6801'),  # bl2u
    bytes.fromhex('4f511d112be54e49b4c583c2f715840a'),  # ns-bl2u
}


class ImageToolError(ValueError):
    """Malformed input image or invalid replacement request."""


class ReplacementRejected(ImageToolError):
    """Replacement failed compatibility validation; ``report`` has details."""

    def __init__(self, message, report=None):
        super().__init__(message)
        self.report = report


def _md5(data):
    return hashlib.md5(bytes(data)).hexdigest()


def _decode_name(raw):
    name = bytes(raw).split(b'\0', 1)[0]
    try:
        return name.decode('utf-8')
    except UnicodeDecodeError:
        return name.decode('ascii', errors='replace')


def _as_bytes(data, what='input'):
    if isinstance(data, bytes):
        return data
    if isinstance(data, (bytearray, memoryview)):
        return bytes(data)
    raise ImageToolError('%s must be bytes, got %s' % (what, type(data).__name__))


def _check_non_overlapping(ranges, what):
    """Ranges is a list of (offset, size, label); reject overlaps."""
    active = sorted((o, s, label) for o, s, label in ranges if s)
    for i in range(1, len(active)):
        prev_off, prev_size, prev_label = active[i - 1]
        off, size, label = active[i]
        if off < prev_off + prev_size:
            raise ImageToolError(
                '%s entries overlap: %s [0x%x,0x%x) and %s [0x%x,0x%x)' %
                (what, prev_label, prev_off, prev_off + prev_size,
                 label, off, off + size))


def parse_fip(data):
    """Parse a TF-A FIP TOC and locate its unique memory-timing entry."""
    data = _as_bytes(data, 'FIP data')
    if len(data) < FIP_TOC_HEADER_SIZE:
        raise ImageToolError('FIP image too small: %d bytes' % len(data))
    magic, serial_number, flags = struct.unpack_from(
        FIP_TOC_HEADER_FORMAT, data, 0)
    if magic != FIP_TOC_HEADER_MAGIC:
        raise ImageToolError(
            'not a FIP image: magic 0x%08x (expected 0x%08x)' %
            (magic, FIP_TOC_HEADER_MAGIC))

    entries = []
    pos = FIP_TOC_HEADER_SIZE
    terminated = False
    while pos + FIP_TOC_ENTRY_SIZE <= len(data):
        uuid_raw, offset, size, entry_flags = struct.unpack_from(
            FIP_TOC_ENTRY_FORMAT, data, pos)
        pos += FIP_TOC_ENTRY_SIZE
        if uuid_raw == b'\0' * 16:
            terminated = True
            break
        if offset > len(data) or size > len(data) - offset:
            raise ImageToolError(
                'FIP TOC entry %d out of bounds: offset=0x%x size=0x%x file=0x%x' %
                (len(entries), offset, size, len(data)))
        entries.append({
            'index': len(entries),
            'uuid_raw': uuid_raw,
            'offset': offset,
            'size': size,
            'flags': entry_flags,
        })
    if not terminated:
        raise ImageToolError('FIP TOC missing null-UUID terminator')

    toc_end = pos
    for entry in entries:
        if entry['size'] and entry['offset'] < toc_end:
            raise ImageToolError(
                'FIP entry %d overlaps TOC: offset=0x%x < toc_end=0x%x' %
                (entry['index'], entry['offset'], toc_end))
    _check_non_overlapping(
        [(e['offset'], e['size'], 'entry%d' % e['index']) for e in entries],
        'FIP')

    timing_indices = [
        e['index'] for e in entries if e['uuid_raw'] == MEM_TIMING_UUID_RAW
    ]
    if not timing_indices:
        raise ImageToolError(
            'FIP image has no scp-timing entry (UUID raw %s)' %
            MEM_TIMING_UUID_RAW.hex())
    if len(timing_indices) > 1:
        raise ImageToolError(
            'FIP image has %d scp-timing entries (indices %s); expected exactly 1' %
            (len(timing_indices), timing_indices))

    entries_meta = []
    cert_names = []
    for entry in entries:
        uuid_raw = entry['uuid_raw']
        name = _FIP_UUID_NAMES.get(uuid_raw)
        cert_name = _CERTIFICATE_UUIDS.get(uuid_raw)
        if cert_name:
            cert_names.append(cert_name)
        entries_meta.append({
            'index': entry['index'],
            'uuid_raw': uuid_raw.hex(),
            'uuid_name': name,
            'offset': entry['offset'],
            'size': entry['size'],
            'flags': entry['flags'],
        })

    fwu_present = any(e['uuid_raw'] in _FWU_UUIDS for e in entries)
    timing_entry = entries_meta[timing_indices[0]]
    return {
        'magic': '0x%08x' % magic,
        'serial_number': '0x%08x' % serial_number,
        'flags': flags,
        'entries_count': len(entries),
        'entries': entries_meta,
        'timing_entry_index': timing_indices[0],
        'timing_entry': timing_entry,
        'fip_kind': 'fwu_fip' if fwu_present else 'fip',
        'has_fwu_entries': fwu_present,
        'has_certificates': bool(cert_names),
        'certificate_entries': cert_names,
    }


def parse_fwpk(data):
    """Parse an FWPK multi-table container."""
    data = _as_bytes(data, 'FWPK data')
    if len(data) < FWPK_HEADER_SIZE:
        raise ImageToolError('FWPK container too small: %d bytes' % len(data))
    magic, flags, default_raw, num_tables = struct.unpack_from(
        FWPK_HEADER_FORMAT, data, 0)
    if magic != FWPK_MAGIC:
        raise ImageToolError(
            'not an FWPK container: magic 0x%08x (expected 0x%08x)' %
            (magic, FWPK_MAGIC))
    if num_tables == 0:
        raise ImageToolError('FWPK container has zero tables')
    if num_tables > 4096:
        raise ImageToolError('FWPK container table count unreasonable: %d' % num_tables)
    meta_end = FWPK_HEADER_SIZE + FWPK_TOC_ENTRY_SIZE * num_tables
    if meta_end > len(data):
        raise ImageToolError(
            'FWPK TOC truncated: need 0x%x bytes, file has 0x%x' %
            (meta_end, len(data)))

    tables = []
    seen = set()
    for i in range(num_tables):
        name_raw, offset, size = struct.unpack_from(
            FWPK_TOC_ENTRY_FORMAT, data, FWPK_HEADER_SIZE + FWPK_TOC_ENTRY_SIZE * i)
        name = _decode_name(name_raw)
        if not name:
            raise ImageToolError('FWPK table %d has empty name' % i)
        if name in seen:
            raise ImageToolError('FWPK duplicate table name: %s' % name)
        seen.add(name)
        if size == 0:
            raise ImageToolError('FWPK table %s has zero size' % name)
        if offset < meta_end or offset > len(data) or size > len(data) - offset:
            raise ImageToolError(
                'FWPK table %s out of bounds: offset=0x%x size=0x%x file=0x%x' %
                (name, offset, size, len(data)))
        tables.append({
            'index': i,
            'name': name,
            'offset': offset,
            'size': size,
        })
    _check_non_overlapping(
        [(t['offset'], t['size'], t['name']) for t in tables], 'FWPK')

    default_table = _decode_name(default_raw)
    if not default_table:
        raise ImageToolError('FWPK container has empty default table name')
    if default_table not in seen:
        raise ImageToolError(
            'FWPK default table %r not found in tables %s' %
            (default_table, sorted(seen)))

    return {
        'magic': '0x%08x' % magic,
        'flags': flags,
        'default_table': default_table,
        'table_count': num_tables,
        'tables': tables,
    }


def _normalize_table_name(table, dram_type=None):
    if table is None or table == '' or table == 'auto' or table == 'default':
        if dram_type in ('lpddr4', 'lpddr5'):
            return 'timing_table_' + dram_type
        return None
    if table in ('lpddr4', 'lpddr5'):
        return 'timing_table_' + table
    return str(table)


def select_fwpk_table(fwpk, table=None, dram_type=None):
    """Select a table from parsed FWPK info.

    Precedence: explicit ``table`` (short or full name) > container default.
    ``dram_type`` is an optional explicit selector used by callers when they
    only know the desired DRAM type.
    """
    name = _normalize_table_name(table, dram_type=dram_type)
    if name is None:
        name = fwpk['default_table']
    for entry in fwpk['tables']:
        if entry['name'] == name:
            return entry
    raise ImageToolError(
        'FWPK table %r not found (available: %s)' %
        (name, ', '.join(t['name'] for t in fwpk['tables'])))


def _probe_gpu_flash(data):
    """Detect a GPU-mode full flash image and locate its 4 KiB timing slot.

    Detection is content-based: the input must be larger than the timing slot
    and the 4 KiB block at a known GPU layout offset must parse as a valid
    timing table with an orbit_config prefix.  FIP/FWPK/raw-table inputs are
    handled before this probe.
    """
    for layout, offset in GPU_TIMING_LAYOUTS:
        if offset + GPU_TIMING_TABLE_SIZE > len(data):
            continue
        table = data[offset:offset + GPU_TIMING_TABLE_SIZE]
        if not any(table):
            continue
        try:
            import gui  # lazy import to avoid module import cycle
            result = gui.analyze_timing_data(
                table, file_path='<gpu flash timing table>')
        except Exception:
            continue
        if not result.get('success'):
            continue
        analysis = result.get('data') or {}
        if not analysis.get('orbit_available'):
            continue
        entries = (analysis.get('timing_entries') or {}).get('entries') or []
        if not entries:
            continue
        return {
            'layout': layout,
            'offset': offset,
            'timing': table,
            'analysis': analysis,
        }
    return None


def load_timing_source(data, path=None, table=None, dram_type=None):
    """Load raw/FWPK/FIP/FWU_FIP/GPU-flash bytes and extract one timing table.

    Returns ``{'timing_data': bytes, 'source': metadata_dict}``.  The input
    type is detected from content only.
    """
    data = _as_bytes(data, 'input image')
    if len(data) == 0:
        raise ImageToolError('input image is empty')
    input_path = path if path is not None else '<memory>'

    if data[:4] == b'DDRT':
        raise ImageToolError(
            'DDRT container is not supported yet; expected raw timing table, '
            'FWPK container or FIP/FWU_FIP image')

    # FIP / FWU_FIP
    if len(data) >= 4 and struct.unpack_from('<I', data, 0)[0] == FIP_TOC_HEADER_MAGIC:
        fip = parse_fip(data)
        entry = fip['timing_entry']
        entry_offset = entry['offset']
        entry_size = entry['size']
        payload = data[entry_offset:entry_offset + entry_size]
        warnings = []
        if fip['has_certificates']:
            warnings.append(
                'FIP contains certificate entries (%s); direct timing replacement '
                'does not update signatures/certificates; secure-boot images must '
                'be re-signed by the signing flow' %
                ', '.join(fip['certificate_entries']))
        if fip['fip_kind'] == 'fwu_fip':
            warnings.append(
                'FWU_FIP timing entry is used by the FWU/updater stage, separate '
                'from fip.bin; direct patching may affect FWU signature checks')

        if len(payload) < 4:
            raise ImageToolError(
                'FIP scp-timing entry too small: %d bytes' % len(payload))
        if struct.unpack_from('<I', payload, 0)[0] == FWPK_MAGIC:
            fwpk = parse_fwpk(payload)
            tbl = select_fwpk_table(fwpk, table=table, dram_type=dram_type)
            timing = payload[tbl['offset']:tbl['offset'] + tbl['size']]
            selected_table = tbl['name']
            selected_rel_offset = tbl['offset']
            selected_abs_offset = entry_offset + tbl['offset']
            selected_size = tbl['size']
            timing_payload_kind = 'fwpk'
        else:
            if payload[:4] == b'DDRT':
                raise ImageToolError('DDRT timing payload is not supported')
            fwpk = None
            timing = payload
            selected_table = None
            selected_rel_offset = None
            selected_abs_offset = entry_offset
            selected_size = entry_size
            timing_payload_kind = 'raw'

        source = {
            'input_path': input_path,
            'file_size': len(data),
            'container_kind': fip['fip_kind'],
            'timing_payload_kind': timing_payload_kind,
            'timing_payload_offset': entry_offset,
            'timing_payload_size': entry_size,
            'timing_payload_md5': _md5(payload),
            'selected_table': selected_table,
            'selected_table_offset': selected_rel_offset,
            'selected_table_absolute_offset': selected_abs_offset,
            'selected_table_size': selected_size,
            'extracted_timing_md5': _md5(timing),
            'fip': fip,
            'fwpk': fwpk,
            'warnings': warnings,
        }
        return {'timing_data': timing, 'source': source}

    # Standalone FWPK container (ddr_timing_table.bin)
    if len(data) >= 4 and struct.unpack_from('<I', data, 0)[0] == FWPK_MAGIC:
        fwpk = parse_fwpk(data)
        tbl = select_fwpk_table(fwpk, table=table, dram_type=dram_type)
        timing = data[tbl['offset']:tbl['offset'] + tbl['size']]
        source = {
            'input_path': input_path,
            'file_size': len(data),
            'container_kind': 'fwpk_container',
            'timing_payload_kind': 'fwpk',
            'timing_payload_offset': 0,
            'timing_payload_size': len(data),
            'timing_payload_md5': _md5(data),
            'selected_table': tbl['name'],
            'selected_table_offset': tbl['offset'],
            'selected_table_absolute_offset': tbl['offset'],
            'selected_table_size': tbl['size'],
            'extracted_timing_md5': _md5(timing),
            'fip': None,
            'fwpk': fwpk,
            'warnings': [],
        }
        return {'timing_data': timing, 'source': source}

    # Arise2 GPU mode full flash image (ROM + timing slot + signed RAM image)
    gpu_probe = _probe_gpu_flash(data)
    if gpu_probe is not None:
        timing = gpu_probe['timing']
        offset = gpu_probe['offset']
        has_parser = all(marker in data for marker in GPU_RUNTIME_MARKERS)
        warnings = []
        if not has_parser:
            warnings.append(
                'GPU flash image does not contain runtime DDR parser markers '
                '([DDR_RT] table accepted / halting GPU boot); replacing its '
                'timing table cannot enable runtime capacity/OMC selection on '
                'legacy GPU firmware')
        source = {
            'input_path': input_path,
            'file_size': len(data),
            'container_kind': 'gpu_flash',
            'timing_payload_kind': 'gpu_timing_table',
            'timing_payload_offset': offset,
            'timing_payload_size': GPU_TIMING_TABLE_SIZE,
            'timing_payload_md5': _md5(timing),
            'selected_table': 'gpu_timing_table',
            'selected_table_offset': None,
            'selected_table_absolute_offset': offset,
            'selected_table_size': GPU_TIMING_TABLE_SIZE,
            'extracted_timing_md5': _md5(timing),
            'fip': None,
            'fwpk': None,
            'gpu': {
                'layout': gpu_probe['layout'],
                'timing_offset': offset,
                'timing_size': GPU_TIMING_TABLE_SIZE,
                'has_runtime_parser': has_parser,
                'dram_type': gpu_probe['analysis'].get('dram_type'),
                'two_channel': gpu_probe['analysis'].get('two_channel'),
            },
            'warnings': warnings,
        }
        return {'timing_data': timing, 'source': source}

    # Raw timing table (existing generator output / legacy layouts)
    if len(data) < 32:
        raise ImageToolError('file too small to be a timing table: %d bytes' % len(data))
    source = {
        'input_path': input_path,
        'file_size': len(data),
        'container_kind': 'timing_table',
        'timing_payload_kind': 'raw',
        'timing_payload_offset': 0,
        'timing_payload_size': len(data),
        'timing_payload_md5': _md5(data),
        'selected_table': None,
        'selected_table_offset': None,
        'selected_table_absolute_offset': 0,
        'selected_table_size': len(data),
        'extracted_timing_md5': _md5(data),
        'fip': None,
        'fwpk': None,
        'warnings': [],
    }
    return {'timing_data': data, 'source': source}


def _validate_runtime_topology(analysis):
    """Validate orbit_config topology/capacity consistency for a timing table.

    Returns a list of error strings.  Physical geometry comes from chip[] and
    num_rank; the runtime capacity is the OMC region cut, which may be smaller
    than the physical geometry (e.g. 1/2 GiB region cut on 4 GiB parts).
    Channel mode is fixed per firmware binary, while 1ch OMC0/OMC1 selection
    and total capacity are runtime-configurable.
    """
    errors = []
    orbit = analysis.get('orbit') or {}
    two_channel = bool(analysis.get('two_channel'))

    if two_channel:
        if orbit.get('omc_channel') != 2:
            errors.append(
                'invalid 2-channel omc_channel: %r (expected 2)' %
                orbit.get('omc_channel'))
        num_omc = 4
    else:
        if orbit.get('omc_channel') not in (0, 1):
            errors.append(
                'invalid 1-channel omc_channel: %r (expected 0 or 1)' %
                orbit.get('omc_channel'))
        num_omc = 2

    num_rank = orbit.get('num_rank', 0)
    if num_rank not in (1, 2):
        errors.append('invalid num_rank: %r (expected 1 or 2)' % num_rank)
        return errors

    chips = orbit.get('chip') or []
    chip_sum = 0
    for idx in range(num_rank):
        try:
            size = int(chips[idx].get('size', 0))
        except (IndexError, AttributeError, TypeError, ValueError):
            size = 0
        if size <= 0:
            errors.append('invalid chip[%d].size: %r' % (idx, size))
            return errors
        chip_sum += size

    # 128 MB per Gb slice across 2 OMC slices (1ch) or 4 (2ch).
    geometry_mb = 128 * num_omc * chip_sum
    geometry_bytes = geometry_mb << 20

    regions = orbit.get('num_of_region')
    starts = list(orbit.get('region_start') or [])
    ends = list(orbit.get('region_end') or [])
    if len(starts) < 2:
        starts += [0] * (2 - len(starts))
    if len(ends) < 2:
        ends += [0] * (2 - len(ends))
    if regions not in (1, 2):
        errors.append('invalid num_of_region: %r (expected 1 or 2)' % regions)
        return errors

    div = 2 if two_channel else 1
    total_bytes = 0
    for idx in range(regions):
        if ends[idx] < starts[idx]:
            errors.append('region%d end < start: [0x%x,0x%x]' %
                          (idx, starts[idx], ends[idx]))
            return errors
        total_bytes += (ends[idx] - starts[idx] + 1) * div
    if total_bytes <= 0 or (total_bytes & ((1 << 20) - 1)):
        errors.append('region capacity is not MB-aligned: %d bytes' % total_bytes)
        return errors

    total_mb = total_bytes >> 20
    if total_mb < 1024:
        errors.append(
            'capacity too small: %d MB (minimum supported is 1024 MB)' %
            total_mb)
    if total_mb > MAX_RUNTIME_DDR_MB:
        errors.append(
            'capacity %d MB exceeds maximum supported 32768 MB '
            '(DRAM0 2GB + DRAM1 30GB window)' % total_mb)
    if total_bytes > geometry_bytes:
        errors.append(
            'capacity %d MB exceeds chip geometry %d MB' %
            (total_mb, geometry_mb))

    dram0_base = 0x80000000
    dram0_size = 0x80000000
    dram1_base = 0x0880000000
    has_high = total_bytes > dram0_size
    low_bytes = dram0_size if has_high else total_bytes
    expected_regions = 2 if has_high else 1
    if regions != expected_regions:
        errors.append(
            'region count mismatch: table=%r expected=%d for %d MB' %
            (regions, expected_regions, total_mb))
        return errors
    exp_start0 = dram0_base // div
    exp_end0 = (dram0_base + low_bytes - 1) // div
    if starts[0] != exp_start0 or ends[0] != exp_end0:
        errors.append(
            'region0/geometry mismatch for %d MB: table=[0x%x,0x%x] '
            'expected=[0x%x,0x%x]' %
            (total_mb, starts[0], ends[0], exp_start0, exp_end0))
    if has_high:
        high_bytes = total_bytes - dram0_size
        exp_start1 = dram1_base // div
        exp_end1 = (dram1_base + high_bytes - 1) // div
        if starts[1] != exp_start1 or ends[1] != exp_end1:
            errors.append(
                'region1/geometry mismatch for %d MB: table=[0x%x,0x%x] '
                'expected=[0x%x,0x%x]' %
                (total_mb, starts[1], ends[1], exp_start1, exp_end1))
    elif starts[1] != 0 or ends[1] != 0:
        errors.append(
            'unused region1 must be zero for %d MB: table=[0x%x,0x%x]' %
            (total_mb, starts[1], ends[1]))
    return errors


def validate_timing_compatibility(old_table_bytes, new_table_bytes,
                                  allow_incompatible=False):
    """Compare old/new 4 KiB timing tables for replacement safety.

    Hard mismatches (DRAM type, channel, OMC channel, capacity regions) are
    returned in ``errors``; allowed customer changes are in ``warnings`` /
    ``changes``.  If orbit_config is unavailable, field comparisons degrade to
    warnings rather than silently passing.
    """
    old_table_bytes = _as_bytes(old_table_bytes, 'old timing table')
    new_table_bytes = _as_bytes(new_table_bytes, 'new timing table')
    result = {
        'compatible': False,
        'allow_incompatible': bool(allow_incompatible),
        'errors': [],
        'fatal_errors': [],
        'warnings': [],
        'changes': [],
        'checked_fields': [],
    }
    try:
        import gui  # lazy import to avoid module import cycle
        old_res = gui.analyze_timing_data(
            old_table_bytes, file_path='<old timing table>')
        new_res = gui.analyze_timing_data(
            new_table_bytes, file_path='<new timing table>')
    except Exception as exc:  # defensive: malformed tables shouldn't crash tool
        result['fatal_errors'].append('failed to parse timing table: %s' % exc)
        return result
    if not old_res.get('success') or not new_res.get('success'):
        result['fatal_errors'].append(
            'failed to analyze timing table: old=%s new=%s' %
            (old_res.get('message', 'ok'), new_res.get('message', 'ok')))
        return result

    old = old_res['data']
    new = new_res['data']
    old_orbit = old.get('orbit') or {}
    new_orbit = new.get('orbit') or {}
    old_entries = (old.get('timing_entries') or {}).get('entries') or []
    new_entries = (new.get('timing_entries') or {}).get('entries') or []
    if not old_entries:
        result['fatal_errors'].append('old timing table has no valid timing entries')
    if not new_entries:
        result['fatal_errors'].append('new timing table has no valid timing entries')
    if old.get('dram_type') != new.get('dram_type'):
        result['errors'].append(
            'dram_type mismatch: old=%s new=%s' %
            (old.get('dram_type'), new.get('dram_type')))
    result['checked_fields'].append('dram_type')

    old_orbit_available = bool(old.get('orbit_available'))
    new_orbit_available = bool(new.get('orbit_available'))
    if old_orbit_available and new_orbit_available:
        if old.get('two_channel') != new.get('two_channel'):
            result['errors'].append(
                'two_channel mismatch: old=%s new=%s' %
                (old.get('two_channel'), new.get('two_channel')))
        result['checked_fields'].append('two_channel')
        # Validate the new table's own topology/capacity consistency.
        result['errors'].extend(_validate_runtime_topology(new))
        result['checked_fields'].extend(
            ['omc_channel', 'num_of_region', 'region_start', 'region_end'])
        # Runtime-capacity / 1ch OMC changes are allowed: the firmware reads
        # these fields from the timing table at boot.  Report them as
        # warnings/changes so the caller can log and validate on board.
        for field in ('omc_channel', 'num_of_region', 'region_start', 'region_end'):
            if old_orbit.get(field) != new_orbit.get(field):
                result['changes'].append({
                    'field': field,
                    'old': old_orbit.get(field),
                    'new': new_orbit.get(field),
                })
                result['warnings'].append(
                    'runtime topology change %s: %r -> %r; board validation required' %
                    (field, old_orbit.get(field), new_orbit.get(field)))
        # Allowed customer changes -> warnings (not blocking)
        odt_fields = (
            'odt_override_mask', 'odt_dq_code', 'odt_ca_code',
            'odt_soc_code', 'odt_wck_code', 'odt_wck_en',
            'odt_nt_dq_code', 'odt_cs_code', 'odt_cs_odt_op',
            'odt_x8_odtd_lower', 'odt_x8_odtd_upper',
            'odt_lp4_odte_ck', 'odt_lp4_odte_cs', 'odt_lp4_odtd_ca',
        )
        for field in ('density', 'num_rank', 'mixed', 'byte_mode', 'dq_width',
                      *odt_fields):
            if old_orbit.get(field) != new_orbit.get(field):
                result['changes'].append({
                    'field': field,
                    'old': old_orbit.get(field),
                    'new': new_orbit.get(field),
                })
                result['warnings'].append(
                    'allowed customer change %s: %r -> %r; board validation required' %
                    (field, old_orbit.get(field), new_orbit.get(field)))
        for field in ('dram_t_ck', 'dfs_lvl_t_ck', 'timingtable_size'):
            if old_orbit.get(field) != new_orbit.get(field):
                result['changes'].append({
                    'field': field,
                    'old': old_orbit.get(field),
                    'new': new_orbit.get(field),
                })
        old_periods = (old.get('basic') or {}).get('periods')
        new_periods = (new.get('basic') or {}).get('periods')
        if old_periods != new_periods:
            result['changes'].append({
                'field': 'periods',
                'old': old_periods,
                'new': new_periods,
            })
    else:
        result['warnings'].append(
            'orbit_config unavailable in old/new timing table; channel/omc/region '
            'compatibility checks skipped (requires explicit confirmation)')

    result['compatible'] = not result['errors'] and not result['fatal_errors']
    return result


def _diff_ranges(old_data, new_data, max_ranges=256):
    if len(old_data) != len(new_data):
        raise ImageToolError('internal error: replacement changed file size')
    ranges = []
    changed = 0
    start = None
    for i, (a, b) in enumerate(zip(old_data, new_data)):
        if a != b:
            changed += 1
            if start is None:
                start = i
        elif start is not None:
            ranges.append({'offset': start, 'length': i - start})
            start = None
    if start is not None:
        ranges.append({'offset': start, 'length': len(old_data) - start})
    truncated = len(ranges) > max_ranges
    return {
        'changed_bytes': changed,
        'changed_ranges': ranges[:max_ranges],
        'changed_ranges_truncated': truncated,
        'changed_ranges_total': len(ranges),
    }


def replace_timing_in_bytes(input_data, new_table_bytes, table=None,
                            allow_incompatible=False):
    """Replace one timing table in FIP/FWU_FIP/FWPK bytes.

    ``new_table_bytes`` must be the raw timing table (normally 4 KiB) whose
    size exactly matches the target slot.  Returns ``(output_bytes, report)``.
    Raises :class:`ReplacementRejected` if compatibility validation fails and
    :class:`ImageToolError` for malformed inputs.
    """
    input_data = _as_bytes(input_data, 'input image')
    new_table_bytes = _as_bytes(new_table_bytes, 'new timing table')
    src = load_timing_source(input_data, path='<input>', table=table)
    source = src['source']
    if source['container_kind'] == 'timing_table':
        raise ImageToolError(
            'replacement input must be a FIP/FWU_FIP, FWPK or GPU flash image, '
            'not a raw timing table')
    old_table = src['timing_data']
    target_name = source.get('selected_table')
    target_abs = source.get('selected_table_absolute_offset')
    target_size = source.get('selected_table_size')
    if target_abs is None or target_size is None:
        raise ImageToolError('could not locate target timing table in input image')
    if len(new_table_bytes) != target_size:
        raise ImageToolError(
            'new timing table size %d does not match target slot size %d (same-size replacement only)' %
            (len(new_table_bytes), target_size))

    compat = validate_timing_compatibility(
        old_table, new_table_bytes, allow_incompatible=allow_incompatible)
    warnings = list(source.get('warnings') or [])
    warnings.extend(compat.get('warnings') or [])
    if compat.get('errors') and allow_incompatible:
        warnings.extend(
            'allowed incompatible replacement: %s' % err
            for err in compat['errors'])

    input_report = {
        'file_size': len(input_data),
        'md5': _md5(input_data),
        'container_kind': source['container_kind'],
        'timing_payload_kind': source['timing_payload_kind'],
        'timing_entry_offset': source['timing_payload_offset'],
        'timing_entry_size': source['timing_payload_size'],
    }
    if source.get('gpu'):
        input_report['gpu'] = source['gpu']
    report_base = {
        'input': input_report,
        'target': {
            'table_name': target_name,
            'absolute_offset': target_abs,
            'size': target_size,
            'old_md5': _md5(old_table),
            'new_md5': _md5(new_table_bytes),
        },
        'compatibility': compat,
        'warnings': warnings,
    }
    if compat.get('fatal_errors'):
        report = dict(report_base)
        report['success'] = False
        report['errors'] = list(compat['fatal_errors']) + list(compat.get('errors') or [])
        raise ReplacementRejected(
            'replacement rejected: ' + '; '.join(report['errors']), report=report)
    if compat.get('errors') and not allow_incompatible:
        report = dict(report_base)
        report['success'] = False
        report['errors'] = list(compat['errors'])
        raise ReplacementRejected(
            'replacement rejected: ' + '; '.join(compat['errors']), report=report)

    if target_abs < 0 or target_abs + target_size > len(input_data):
        raise ImageToolError('internal error: target range out of bounds')
    old_slice = input_data[target_abs:target_abs + target_size]
    if old_slice != old_table:
        raise ImageToolError(
            'internal error: extracted target table does not match input bytes')

    output = bytearray(input_data)
    output[target_abs:target_abs + target_size] = new_table_bytes
    out_bytes = bytes(output)
    if len(out_bytes) != len(input_data):
        raise ImageToolError('internal error: replacement changed file size')

    diff = _diff_ranges(input_data, out_bytes)
    for rng in diff['changed_ranges']:
        if rng['offset'] < target_abs or rng['offset'] + rng['length'] > target_abs + target_size:
            raise ImageToolError(
                'internal error: replacement changed bytes outside target timing payload')
    if diff['changed_bytes'] and diff['changed_ranges_truncated']:
        # The truncated range list cannot be used for the outside-range proof;
        # do a direct full-file scan for safety.
        outside = any(
            a != b for i, (a, b) in enumerate(zip(input_data, out_bytes))
            if i < target_abs or i >= target_abs + target_size)
        if outside:
            raise ImageToolError(
                'internal error: replacement changed bytes outside target timing payload')

    # Re-parse output: target table must equal new bytes; all other bytes were
    # already proven identical above.
    reparse = load_timing_source(out_bytes, path='<output>', table=target_name)
    if reparse['timing_data'] != new_table_bytes:
        raise ImageToolError(
            'internal error: output target table does not match new timing table')
    if len(reparse['timing_data']) != target_size:
        raise ImageToolError('internal error: output target table size changed')

    noop = out_bytes == input_data
    report = dict(report_base)
    report.update({
        'success': True,
        'output': {
            'file_size': len(out_bytes),
            'md5': _md5(out_bytes),
            'changed_bytes': diff['changed_bytes'],
            'changed_ranges': diff['changed_ranges'],
            'changed_ranges_truncated': diff['changed_ranges_truncated'],
            'changed_ranges_total': diff['changed_ranges_total'],
            'noop': noop,
            'verified_unchanged_outside_target': True,
        },
    })
    return out_bytes, report


def write_file_atomic(path, data, force=False):
    """Write ``data`` to ``path`` atomically; refuse overwrite without force."""
    abspath = os.path.abspath(path)
    if os.path.exists(abspath) and not force:
        raise ImageToolError(
            'output file already exists: %s (use --force to overwrite)' % path)
    dirname = os.path.dirname(abspath) or '.'
    fd, tmp_path = tempfile.mkstemp(prefix='.tmp_ddr_img_', dir=dirname)
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, abspath)
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise
    return abspath
