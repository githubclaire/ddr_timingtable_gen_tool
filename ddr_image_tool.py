#!/usr/bin/env python3
"""CLI for inspecting and replacing timing tables in Arise2 firmware images.

Supported inputs (content-detected, extension-independent):
  * raw 4 KiB timing table
  * FWPK container (ddr_timing_table.bin)
  * FIP image (fip.bin)
  * FWU FIP image (fwu_fip.bin)
  * GPU mode full flash image (gpu_flash_*.bin, timing table at 0x7000;
    onestage image timing table at 0x12000)

Examples:
  ddr_image_tool.py parse fip.bin --json
  ddr_image_tool.py parse fwu_fip.bin --json
  ddr_image_tool.py parse gpu_flash.bin --json
  ddr_image_tool.py parse ddr_timing_table.bin --table lpddr5 --json
  ddr_image_tool.py extract fip.bin --table lpddr5 --output timing_lp5.bin
  ddr_image_tool.py replace --input gpu_flash.bin --timing new_lp5.bin \\
      --output gpu_flash_new.bin --json --report-json report.json
  ddr_image_tool.py replace --input fip.bin --timing new_lp5.bin \\
      --table lpddr5 --output fip_new.bin --json --report-json report.json
"""
import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import firmware_image  # noqa: E402
import gui  # noqa: E402


def _read_file(path):
    if not os.path.exists(path):
        raise firmware_image.ImageToolError('File not found: %s' % path)
    try:
        with open(path, 'rb') as f:
            return f.read()
    except Exception as exc:
        raise firmware_image.ImageToolError('Error reading %s: %s' % (path, exc))


def _parse_and_analyze(path, table=None, dram_type=None, two_channel=None):
    raw = _read_file(path)
    loaded = firmware_image.load_timing_source(
        raw, path=path, table=table, dram_type=dram_type)
    two_ch = None
    if two_channel is not None:
        two_ch = int(two_channel)
    analysis = gui.analyze_timing_data(
        loaded['timing_data'],
        file_path=path,
        file_size=len(raw),
        source=loaded['source'],
        dram_type_override=dram_type,
        two_channel_override=two_ch,
    )
    if not analysis.get('success'):
        return {'success': False, 'message': analysis.get('message', 'analysis failed')}
    return {'success': True, 'data': analysis['data']}


def _source_summary(data):
    data = data or {}
    src = data.get('source') or {}
    lines = []
    lines.append('input_path: %s' % src.get('input_path', data.get('file_path')))
    lines.append('file_size: %s' % src.get('file_size', data.get('file_size')))
    lines.append('container_kind: %s' % src.get('container_kind', 'timing_table'))
    if src.get('container_kind') in ('fip', 'fwu_fip'):
        ent = (src.get('fip') or {}).get('timing_entry') or {}
        lines.append('fip.kind: %s  timing_entry: offset=0x%x size=0x%x (%s)' %
                     (src.get('fip', {}).get('fip_kind'),
                      ent.get('offset', 0), ent.get('size', 0),
                      src.get('timing_payload_kind')))
    if src.get('container_kind') == 'gpu_flash':
        gpu = src.get('gpu') or {}
        lines.append('gpu: layout=%s timing_offset=0x%x timing_size=0x%x '
                     'runtime_parser=%s' %
                     (gpu.get('layout'), gpu.get('timing_offset', 0),
                      gpu.get('timing_size', 0), gpu.get('has_runtime_parser')))
    if src.get('fwpk'):
        fwpk = src['fwpk']
        lines.append('fwpk: default=%s tables=%s' %
                     (fwpk.get('default_table'),
                      [t['name'] for t in fwpk.get('tables', [])]))
    if src.get('selected_table'):
        lines.append('selected_table: %s (offset=0x%x size=0x%x)' %
                     (src.get('selected_table'),
                      src.get('selected_table_absolute_offset', 0),
                      src.get('selected_table_size', 0)))
    lines.append('timing_md5: %s' % src.get('extracted_timing_md5'))
    return '\n'.join(lines)


def _analysis_summary(data):
    data = data or {}
    basic = data.get('basic') or {}
    orbit = data.get('orbit') or {}
    entries = (data.get('timing_entries') or {}).get('entries') or []
    lines = [
        'dram_type: %s  two_channel: %s  orbit_available: %s' %
        (data.get('dram_type'), data.get('two_channel'), data.get('orbit_available')),
        'periods: %s  timing_entries: %d' %
        (basic.get('periods'), len(entries)),
        'orbit: omc_channel=%s density=%s num_rank=%s dq_width=%s '
        'num_of_region=%s region_start=%s region_end=%s' %
        (orbit.get('omc_channel'), orbit.get('density'), orbit.get('num_rank'),
         orbit.get('dq_width'), orbit.get('num_of_region'),
         orbit.get('region_start'), orbit.get('region_end')),
    ]
    for w in (data.get('source') or {}).get('warnings') or []:
        lines.append('warning: %s' % w)
    return '\n'.join(lines)


def _report_summary(report):
    lines = []
    lines.append('success: %s' % report.get('success'))
    lines.append('input: container=%s timing_payload=%s entry_offset=%s entry_size=%s md5=%s' %
                 (report.get('input', {}).get('container_kind'),
                  report.get('input', {}).get('timing_payload_kind'),
                  report.get('input', {}).get('timing_entry_offset'),
                  report.get('input', {}).get('timing_entry_size'),
                  report.get('input', {}).get('md5')))
    gpu = (report.get('input') or {}).get('gpu')
    if gpu:
        lines.append('gpu: layout=%s timing_offset=0x%x timing_size=0x%x runtime_parser=%s' %
                     (gpu.get('layout'), gpu.get('timing_offset', 0),
                      gpu.get('timing_size', 0), gpu.get('has_runtime_parser')))
    target = report.get('target') or {}
    lines.append('target: table=%s offset=%s size=%s old_md5=%s new_md5=%s' %
                 (target.get('table_name'), target.get('absolute_offset'),
                  target.get('size'), target.get('old_md5'), target.get('new_md5')))
    out = report.get('output') or {}
    if out:
        lines.append('output: size=%s md5=%s changed_bytes=%s noop=%s verified=%s' %
                     (out.get('file_size'), out.get('md5'),
                      out.get('changed_bytes'), out.get('noop'),
                      out.get('verified_unchanged_outside_target')))
    if 'written' in report:
        lines.append('written: %s%s' % (report['written'],
                     (' (%s)' % report['note']) if report.get('note') else ''))
    for w in report.get('warnings') or []:
        lines.append('warning: %s' % w)
    for e in (report.get('compatibility') or {}).get('errors') or []:
        lines.append('compat_error: %s' % e)
    return '\n'.join(lines)


def cmd_parse(args):
    try:
        result = _parse_and_analyze(
            args.input, table=args.table, dram_type=args.dram_type,
            two_channel=args.two_channel)
    except Exception as exc:
        result = {'success': False, 'message': str(exc)}
    if args.json:
        print(json.dumps(result, indent=2, sort_keys=False))
    elif result.get('success'):
        print(_source_summary(result['data']))
        print(_analysis_summary(result['data']))
    else:
        print('ERROR: %s' % result.get('message'), file=sys.stderr)
    return 0 if result.get('success') else 1


def cmd_extract(args):
    try:
        raw = _read_file(args.input)
        loaded = firmware_image.load_timing_source(
            raw, path=args.input, table=args.table, dram_type=args.dram_type)
        firmware_image.write_file_atomic(
            args.output, loaded['timing_data'], force=args.force)
    except Exception as exc:
        print('ERROR: %s' % exc, file=sys.stderr)
        return 1
    info = {
        'success': True,
        'input': args.input,
        'output': args.output,
        'size': len(loaded['timing_data']),
        'md5': firmware_image._md5(loaded['timing_data']),
        'source': loaded['source'],
    }
    if args.json:
        print(json.dumps(info, indent=2))
    else:
        print('Extracted %d bytes (MD5 %s) -> %s' %
              (info['size'], info['md5'], info['output']))
        print(_source_summary({'source': loaded['source']}))
    return 0


def cmd_replace(args):
    try:
        input_bytes = _read_file(args.input)
        timing_bytes = _read_file(args.timing)
        old_src = firmware_image.load_timing_source(
            input_bytes, path=args.input, table=args.table, dram_type=args.dram_type)
        target_table = old_src['source'].get('selected_table')
        new_src = firmware_image.load_timing_source(
            timing_bytes, path=args.timing,
            table=target_table or args.table, dram_type=args.dram_type)
        out_bytes, report = firmware_image.replace_timing_in_bytes(
            input_bytes,
            new_src['timing_data'],
            table=target_table or args.table,
            allow_incompatible=args.allow_incompatible,
        )
        report['dry_run'] = bool(args.dry_run)
        if args.dry_run:
            report['written'] = False
        else:
            if os.path.abspath(args.input) == os.path.abspath(args.output):
                raise firmware_image.ImageToolError(
                    '--input and --output must differ (in-place replacement is refused)')
            if report['output']['noop'] and not args.force:
                report['written'] = False
                report['note'] = 'no-op: new timing table is identical; output not written'
            else:
                firmware_image.write_file_atomic(
                    args.output, out_bytes, force=args.force)
                report['written'] = True
        result = {'success': True, 'report': report}
    except firmware_image.ReplacementRejected as exc:
        result = {'success': False, 'message': str(exc), 'report': exc.report}
    except firmware_image.ImageToolError as exc:
        result = {'success': False, 'message': str(exc)}
    except Exception as exc:
        result = {'success': False, 'message': str(exc)}

    if args.report_json and result.get('report') is not None:
        try:
            with open(args.report_json, 'w') as f:
                json.dump(result['report'], f, indent=2)
        except Exception as exc:
            print('WARNING: failed to write report JSON %s: %s' % (args.report_json, exc),
                  file=sys.stderr)
    if args.json:
        print(json.dumps(result, indent=2))
    elif result.get('success'):
        print(_report_summary(result['report']))
    else:
        print('ERROR: %s' % result.get('message'), file=sys.stderr)
        if result.get('report'):
            print(_report_summary(result['report']), file=sys.stderr)
    return 0 if result.get('success') else 1


def build_parser():
    parser = argparse.ArgumentParser(
        description='Inspect and replace timing tables in Arise2 '
                    'FIP/FWU_FIP/FWPK/GPU flash images')
    sub = parser.add_subparsers(dest='command', required=True)

    p = sub.add_parser('parse', help='parse timing table / FWPK / FIP / FWU_FIP / GPU flash')
    p.add_argument('input', help='input file')
    p.add_argument('--table', default=None,
                   help='table name for FWPK/FIP (lpddr4, lpddr5, or full name)')
    p.add_argument('--dram-type', choices=['lpddr4', 'lpddr5'], default=None,
                   help='explicit DRAM type (also selects matching FWPK table)')
    p.add_argument('--two-channel', choices=['0', '1'], default=None,
                   help='explicit two-channel override for analysis')
    p.add_argument('--json', action='store_true', help='print full JSON result')
    p.set_defaults(func=cmd_parse)

    p = sub.add_parser('extract', help='extract one 4 KiB timing table')
    p.add_argument('input', help='input file')
    p.add_argument('-o', '--output', required=True, help='output timing table path')
    p.add_argument('--table', default=None, help='table name (lpddr4/lpddr5/full name)')
    p.add_argument('--dram-type', choices=['lpddr4', 'lpddr5'], default=None,
                   help='explicit DRAM type (also selects matching FWPK table)')
    p.add_argument('--force', action='store_true', help='overwrite existing output')
    p.add_argument('--json', action='store_true', help='print JSON result')
    p.set_defaults(func=cmd_extract)

    p = sub.add_parser('replace', help='replace timing table in FIP/FWU_FIP/FWPK/GPU flash')
    p.add_argument('--input', '-i', required=True,
                   help='input FIP/FWU_FIP/FWPK/GPU flash image')
    p.add_argument('--timing', '-t', required=True,
                   help='new timing table (raw 4 KiB or FWPK container)')
    p.add_argument('--table', default=None,
                   help='target/input table name for FWPK containers')
    p.add_argument('--dram-type', choices=['lpddr4', 'lpddr5'], default=None,
                   help='explicit DRAM type for analysis/table selection')
    p.add_argument('--output', '-o', required=True, help='output new firmware image')
    p.add_argument('--dry-run', action='store_true',
                   help='validate and report, but do not write output')
    p.add_argument('--force', action='store_true',
                   help='overwrite existing output (and write no-op output)')
    p.add_argument('--allow-incompatible', action='store_true',
                   help='allow type/channel/OMC/region mismatches (not recommended)')
    p.add_argument('--report-json', default=None, help='write replacement report JSON')
    p.add_argument('--json', action='store_true', help='print JSON result')
    p.set_defaults(func=cmd_replace)
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == '__main__':
    sys.exit(main())
