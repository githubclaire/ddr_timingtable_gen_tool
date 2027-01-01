"""Browser-side (Pyodide) API for the DDR Timing Table Generator.

This module exposes the same upload/download operations as the local HTTP
server's ``/api/*`` endpoints, but runs entirely inside the browser via
Pyodide.  It is used by the static GitHub Pages build (``deploy/build_pages.py``
copies this file and all generator modules into ``_site/py/``).

Only the Python standard library is used; generation invokes the existing
pure-Python ``gen_timing_params --orbit-config-use-python`` path instead of
spawning a subprocess/gcc.
"""

import base64
import binascii
import contextlib
import hashlib
import io
import json
import os
import runpy
import sys
import tempfile

import gui
import firmware_image


def _decode_b64_field(value, field):
    """Strict base64 decode with the same size cap as the local server."""
    if not isinstance(value, str) or not value:
        raise ValueError('%s is required' % field)
    if len(value) > (gui.MAX_REQUEST_BYTES * 4 // 3 + 64):
        raise ValueError('%s exceeds maximum upload size' % field)
    try:
        data = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError('invalid base64 in %s: %s' % (field, exc))
    if len(data) > gui.MAX_REQUEST_BYTES:
        raise ValueError('%s exceeds maximum upload size' % field)
    return data


def _parse_request(request_json):
    params = json.loads(request_json or '{}')
    if not isinstance(params, dict):
        raise ValueError('JSON body must be an object')
    return params


def _dumps(obj):
    return json.dumps(obj, separators=(',', ':'))


def analyze_upload(request_json):
    """Analyze uploaded raw/FWPK/FIP/FWU_FIP/GPU-flash bytes."""
    try:
        params = _parse_request(request_json)
        name = os.path.basename(str(params.get('name') or 'upload.bin')) or 'upload.bin'
        data = _decode_b64_field(params.get('data_b64'), 'data_b64')
        result = gui.analyze_binary_data(
            data,
            filename=name,
            dram_type_override=params.get('dram_type_override', 'auto'),
            two_channel_override=params.get('two_channel_override'),
            table=params.get('table') or None,
        )
        return _dumps(result)
    except Exception as exc:
        return _dumps({'success': False, 'message': str(exc)})


def replace_upload(request_json):
    """Replace the timing table in FIP/FWU_FIP/FWPK/GPU flash bytes.

    Mirrors ``DDRHandler._handle_replace_upload`` (including dry_run/force/
    allow_incompatible and the no-op protection) without touching a server
    filesystem.
    """
    try:
        params = _parse_request(request_json)
        input_name = os.path.basename(
            str(params.get('input_name') or 'firmware.bin')) or 'firmware.bin'
        timing_name = os.path.basename(
            str(params.get('timing_name') or 'timing.bin')) or 'timing.bin'
        input_data = _decode_b64_field(params.get('input_b64'), 'input_b64')
        timing_data = _decode_b64_field(params.get('timing_b64'), 'timing_b64')
        table = params.get('table') or None
        allow_incompatible = bool(params.get('allow_incompatible', False))
        dry_run = bool(params.get('dry_run', False))
        force = bool(params.get('force', False))
        try:
            old_src = firmware_image.load_timing_source(
                input_data, path=input_name, table=table)
            target_table = old_src['source'].get('selected_table')
            new_src = firmware_image.load_timing_source(
                timing_data, path=timing_name,
                table=target_table or table)
            out_bytes, report = firmware_image.replace_timing_in_bytes(
                input_data, new_src['timing_data'],
                table=target_table or table,
                allow_incompatible=allow_incompatible)
            report['dry_run'] = dry_run
            result = {'success': True, 'report': report}
            if dry_run:
                report['written'] = False
            elif report['output']['noop'] and not force:
                report['written'] = False
                report['note'] = (
                    'no-op: new timing table is identical; output not generated')
            else:
                report['written'] = True
                out_name = os.path.basename(str(params.get('output_name') or ''))
                if not out_name:
                    stem = os.path.splitext(input_name)[0] or 'firmware'
                    out_name = stem + '.new.bin'
                result.update({
                    'output_name': out_name,
                    'output_b64': base64.b64encode(out_bytes).decode('ascii'),
                    'output_md5': report['output']['md5'],
                    'output_size': len(out_bytes),
                })
            return _dumps(result)
        except firmware_image.ReplacementRejected as exc:
            return _dumps({'success': False, 'message': str(exc),
                           'report': exc.report})
        except firmware_image.ImageToolError as exc:
            return _dumps({'success': False, 'message': str(exc)})
    except Exception as exc:
        return _dumps({'success': False, 'message': str(exc)})


def preview_cmd(request_json):
    """Return the equivalent CLI command shown in the UI."""
    try:
        params = _parse_request(request_json)
        cmd, _ = gui.build_generate_cmd(params, write_json=False)
        parts = list(cmd)
        if parts:
            parts[0] = 'python3'
        return _dumps({'success': True, 'command': ' '.join(parts)})
    except Exception as exc:
        return _dumps({'success': False, 'message': str(exc)})


def generate(request_json):
    """Run gen_timing_params in-process and return the generated table."""
    td = None
    old_cwd = None
    old_argv = None
    try:
        params = _parse_request(request_json)
        td = tempfile.mkdtemp(prefix='ddr_gui_gen_')
        cmd, _ = gui.build_generate_cmd(
            params, workdir=td, absolute_script=True, write_json=True)
        script_path = cmd[1]
        old_cwd = os.getcwd()
        old_argv = sys.argv
        os.chdir(td)
        sys.argv = [script_path] + list(cmd[2:])
        out = io.StringIO()
        err = io.StringIO()
        rc = 0
        error_message = None
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                runpy.run_path(script_path, run_name='__main__')
        except SystemExit as exc:
            if exc.code is None:
                rc = 0
            elif isinstance(exc.code, int):
                rc = exc.code
            else:
                rc = 1
                error_message = str(exc.code)
        except Exception as exc:
            rc = 1
            error_message = '%s: %s' % (type(exc).__name__, exc)
        finally:
            os.chdir(old_cwd)
            sys.argv = old_argv
        stdout_text = out.getvalue()
        stderr_text = err.getvalue()
        log_tail = '\n'.join(
            (stdout_text + ('\n' + stderr_text if stderr_text else '')).splitlines()[-20:])
        if rc != 0:
            tail = ((stderr_text + '\n' + stdout_text).strip())[-2000:]
            if error_message:
                tail = (error_message + '\n' + tail).strip()[-2000:]
            return _dumps({
                'success': False,
                'message': 'gen_timing_params failed: ' + tail,
                'log': log_tail,
            })
        bin_path = os.path.join(td, 'ddr_timing_table.bin')
        if not os.path.isfile(bin_path):
            return _dumps({
                'success': False,
                'message': 'gen_timing_params did not produce ddr_timing_table.bin',
                'log': log_tail,
            })
        with open(bin_path, 'rb') as f:
            data = f.read()
        digest = hashlib.md5(data).hexdigest()
        return _dumps({
            'success': True,
            'message': 'Generated ddr_timing_table.bin (%d bytes, MD5 %s)' %
                       (len(data), digest),
            'filename': 'ddr_timing_table.bin',
            'binary_b64': base64.b64encode(data).decode('ascii'),
            'binary_md5': digest,
            'binary_size': len(data),
            'log': '\n'.join(stdout_text.splitlines()[-20:]),
        })
    except Exception as exc:
        return _dumps({
            'success': False,
            'message': 'Error running gen_timing_params: %s' % exc,
        })
    finally:
        if old_cwd is not None:
            try:
                os.chdir(old_cwd)
            except Exception:
                pass
        if old_argv is not None:
            sys.argv = old_argv
        if td is not None:
            try:
                import shutil
                shutil.rmtree(td, ignore_errors=True)
            except Exception:
                pass


def config(request_json=None):
    """Return static config metadata for the browser build."""
    return _dumps({
        'success': True,
        'version': gui.TOOL_VERSION,
        'public_mode': True,
        'browser_mode': True,
        'max_upload_bytes': gui.MAX_REQUEST_BYTES,
    })
