"""Tests for the Pyodide/browser static deployment path and build script.

These exercise the exact Python functions called from the static GitHub Pages
bridge (web/browser_bridge.js -> web_browser_api.py) and verify the static
site build (assets copied, static mode injected, manifest complete).
"""
import base64
import hashlib
import json
import os
import shutil
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import web_browser_api  # noqa: E402
from tests.test_gui_matrix import base_params  # noqa: E402
from tests import test_firmware_image as tfi  # noqa: E402


class BrowserApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lp5_single = tfi._read(tfi.LP5_SINGLE)
        cls.lp5_dual = tfi._read(tfi.LP5_DUAL)
        cls.lp4_single = tfi._read(tfi.LP4_SINGLE)
        cls.lp4_dual = tfi._read(tfi.LP4_DUAL)

    def _call(self, fn, payload):
        return json.loads(fn(json.dumps(payload)))

    def test_config_and_preview_cmd(self):
        cfg = json.loads(web_browser_api.config())
        self.assertTrue(cfg['success'])
        self.assertTrue(cfg['browser_mode'])
        self.assertTrue(cfg['public_mode'])
        params = base_params('lpddr4')
        params['dfs-lvl-t-ck-0'] = '938'
        params['dfs-lvl-t-ck-1'] = '1631'
        params['dfs-lvl-t-ck-2'] = '2500'
        preview = self._call(web_browser_api.preview_cmd, params)
        self.assertTrue(preview['success'], preview)
        self.assertIn('gen_timing_params', preview['command'])
        self.assertIn('--orbit-config-use-python', preview['command'])

    def test_generate_analyze_roundtrip(self):
        params = base_params('lpddr4')
        params['dfs-lvl-t-ck-0'] = '938'
        params['dfs-lvl-t-ck-1'] = '1631'
        params['dfs-lvl-t-ck-2'] = '2500'
        gen = self._call(web_browser_api.generate, params)
        self.assertTrue(gen['success'], gen)
        self.assertEqual(gen['filename'], 'ddr_timing_table.bin')
        data = base64.b64decode(gen['binary_b64'])
        self.assertEqual(len(data), 0x1000)
        self.assertEqual(gen['binary_md5'], hashlib.md5(data).hexdigest())
        self.assertEqual(gen['binary_size'], 4096)
        analyzed = self._call(web_browser_api.analyze_upload, {
            'name': 'generated.bin',
            'data_b64': gen['binary_b64'],
            'dram_type_override': 'auto',
        })
        self.assertTrue(analyzed['success'], analyzed)
        self.assertEqual(analyzed['data']['dram_type'], 'lpddr4')
        self.assertEqual(analyzed['data']['source']['container_kind'],
                         'timing_table')
        self.assertEqual(len(analyzed['data']['timing_entries']['entries']), 4)

    def test_generate_dq_byte_link_and_swap_fields(self):
        params = base_params('lpddr5')
        params['dq-width'] = '8'
        params['orbit-byte-mode'] = '0'
        bad = self._call(web_browser_api.generate, params)
        self.assertFalse(bad['success'])
        self.assertIn('does not match dq-width', bad.get('message', ''))

        params['orbit-byte-mode'] = '1'
        params['mrr-byte-lane'] = '0xA5'
        params['byte-lane-inversion'] = '0x03'
        gen = self._call(web_browser_api.generate, params)
        self.assertTrue(gen['success'], gen)
        analyzed = self._call(web_browser_api.analyze_upload, {
            'name': 'generated.bin',
            'data_b64': gen['binary_b64'],
            'dram_type_override': 'lpddr5',
        })
        self.assertTrue(analyzed['success'], analyzed)
        orbit = analyzed['data']['orbit']
        self.assertEqual(orbit['dq_width'], 8)
        self.assertEqual(int(orbit['mrr_byte_lane'], 16), 0xA5)
        self.assertEqual(int(orbit['byte_lane_inversion'], 16), 0x03)
        # Default mask 0 persists zeroed ODT tail; explicit single-field
        # override sets only its mask bit and stores that field.
        self.assertEqual(orbit['odt_override_mask'], 0)
        self.assertEqual(orbit['odt_dq_code'], 0)
        params['odt-dq-code'] = '4'
        params['odt-override-mask'] = '1'
        gen2 = self._call(web_browser_api.generate, params)
        self.assertTrue(gen2['success'], gen2)
        analyzed2 = self._call(web_browser_api.analyze_upload, {
            'name': 'generated_odt.bin',
            'data_b64': gen2['binary_b64'],
            'dram_type_override': 'lpddr5',
        })
        self.assertTrue(analyzed2['success'], analyzed2)
        orbit2 = analyzed2['data']['orbit']
        self.assertEqual(orbit2['odt_override_mask'], 1)
        self.assertEqual(orbit2['odt_dq_code'], 4)
        self.assertEqual(orbit2['odt_ca_code'], 0)
        # Direct API call without a mask infers the bit of the supplied field.
        del params['odt-override-mask']
        for _k in list(params):
            if _k.startswith('odt-') and _k != 'odt-dq-code':
                del params[_k]
        gen3 = self._call(web_browser_api.generate, params)
        self.assertTrue(gen3['success'], gen3)
        analyzed3 = self._call(web_browser_api.analyze_upload, {
            'name': 'generated_odt_infer.bin',
            'data_b64': gen3['binary_b64'],
            'dram_type_override': 'lpddr5',
        })
        self.assertTrue(analyzed3['success'], analyzed3)
        orbit3 = analyzed3['data']['orbit']
        self.assertEqual(orbit3['odt_override_mask'], 1)
        self.assertEqual(orbit3['odt_dq_code'], 4)
        self.assertEqual(orbit3['odt_ca_code'], 0)

    def test_analyze_soc_and_gpu_images(self):
        fwpk = tfi.build_fwpk([
            ('timing_table_lpddr4', self.lp4_single),
            ('timing_table_lpddr5', self.lp5_single),
        ], 'timing_table_lpddr5')
        fip = tfi.build_fip_with_timing(fwpk)
        fwu = tfi.build_fip_with_timing(self.lp5_single, kind='fwu_fip')
        gpu = tfi.build_gpu_flash(self.lp5_dual, markers=True)
        for name, data, kind in (
                ('fip.bin', fip, 'fip'),
                ('fwu_fip.bin', fwu, 'fwu_fip'),
                ('fwpk.bin', fwpk, 'fwpk_container'),
                ('gpu_flash.bin', gpu, 'gpu_flash')):
            res = self._call(web_browser_api.analyze_upload, {
                'name': name,
                'data_b64': base64.b64encode(data).decode('ascii'),
                'dram_type_override': 'auto',
            })
            self.assertTrue(res['success'], (name, res))
            self.assertEqual(res['data']['source']['container_kind'], kind,
                             name)

    def test_replace_soc_fip_fwu_fwpk_and_gpu(self):
        fwpk = tfi.build_fwpk([
            ('timing_table_lpddr4', self.lp4_single),
            ('timing_table_lpddr5', self.lp5_single),
        ], 'timing_table_lpddr5')
        fip = tfi.build_fip_with_timing(fwpk)
        fwu = tfi.build_fip_with_timing(self.lp5_single, kind='fwu_fip')
        gpu = tfi.build_gpu_flash(self.lp5_dual, markers=True)
        new_lp4 = tfi._flip_byte(self.lp4_single, 0x0C, 0x02)
        new_lp5 = tfi._flip_byte(self.lp5_single, 0x0C, 0x02)
        new_gpu = tfi._flip_byte(self.lp5_dual, 0x0C, 0x02)
        cases = (
            ('fip.bin', fip, 'lpddr4', new_lp4, 'fip'),
            ('fwu_fip.bin', fwu, 'lpddr5', new_lp5, 'fwu_fip'),
            ('fwpk.bin', fwpk, 'lpddr5', new_lp5, 'fwpk_container'),
            ('gpu_flash.bin', gpu, 'lpddr5', new_gpu, 'gpu_flash'),
        )
        for name, image, table, timing, kind in cases:
            res = self._call(web_browser_api.replace_upload, {
                'input_name': name,
                'input_b64': base64.b64encode(image).decode('ascii'),
                'timing_name': 'new_timing.bin',
                'timing_b64': base64.b64encode(timing).decode('ascii'),
                'table': table,
            })
            self.assertTrue(res['success'], (name, res))
            self.assertEqual(res['report']['input']['container_kind'], kind,
                             name)
            self.assertEqual(res['output_name'], name.rsplit('.', 1)[0] + '.new.bin')
            out = base64.b64decode(res['output_b64'])
            self.assertEqual(len(out), len(image))
            self.assertEqual(res['output_md5'], hashlib.md5(out).hexdigest())
            # No-op protection: re-replacing with the same table emits no output.
            again = self._call(web_browser_api.replace_upload, {
                'input_name': name,
                'input_b64': base64.b64encode(out).decode('ascii'),
                'timing_name': 'same_timing.bin',
                'timing_b64': base64.b64encode(timing).decode('ascii'),
                'table': table,
            })
            self.assertTrue(again['success'], (name, again))
            self.assertFalse(again['report']['written'])
            self.assertNotIn('output_b64', again)

    def test_replace_rejects_incompatible_and_bad_base64(self):
        gpu = tfi.build_gpu_flash(self.lp5_dual, markers=True)
        bad = self._call(web_browser_api.replace_upload, {
            'input_name': 'gpu_flash.bin',
            'input_b64': base64.b64encode(gpu).decode('ascii'),
            'timing_name': 'lp4.bin',
            'timing_b64': base64.b64encode(self.lp4_single).decode('ascii'),
        })
        self.assertFalse(bad['success'])
        self.assertIn('report', bad)
        invalid = self._call(web_browser_api.analyze_upload, {
            'name': 'bad.bin',
            'data_b64': 'not-base64!!!',
        })
        self.assertFalse(invalid['success'])
        self.assertIn('base64', invalid['message'])


class BuildPagesTests(unittest.TestCase):
    def test_build_site_with_fake_pyodide(self):
        sys.path.insert(0, os.path.join(ROOT, 'deploy'))
        import build_pages
        with tempfile.TemporaryDirectory() as td:
            pyo = os.path.join(td, 'pyo')
            os.makedirs(pyo)
            for name, _checksum in build_pages.PYODIDE_FILES:
                with open(os.path.join(pyo, name), 'wb') as f:
                    f.write(b'fake-' + name.encode())
            out = os.path.join(td, 'site')
            build_pages.build_site(out, pyodide_dir=pyo, download=False)
            with open(os.path.join(out, 'index.html')) as f:
                index = f.read()
            self.assertIn('window.DDR_STATIC_MODE = true', index)
            self.assertIn('browser-bridge.js', index)
            self.assertIn('id="replaceModal"', index)
            self.assertIn('id="replFirmwareFile"', index)
            self.assertTrue(os.path.isfile(os.path.join(out, 'browser-bridge.js')))
            self.assertTrue(os.path.isfile(os.path.join(out, '.nojekyll')))
            for base_name, needle in (
                    ('customer-frequency-plan-guide', '客户频率修改参考'),
                    ('firmware-timing-replace-guide', '固件类型识别'),
                    ('training-odt-constraints', 'Training / ODT / MR')):
                guide_md = os.path.join(out, 'docs', base_name + '.md')
                self.assertTrue(os.path.isfile(guide_md), guide_md)
                with open(guide_md, encoding='utf-8') as f:
                    self.assertIn(needle, f.read())
                guide_html = os.path.join(out, 'docs', base_name + '.html')
                self.assertTrue(os.path.isfile(guide_html), guide_html)
                with open(guide_html, encoding='utf-8') as f:
                    rendered = f.read()
                self.assertIn('<!DOCTYPE html>', rendered)
                self.assertIn('<style>', rendered)
                self.assertIn('<div class="table-wrap">', rendered)
                self.assertIn(needle, rendered)
            with open(os.path.join(out, 'py', 'manifest.json')) as f:
                manifest = json.load(f)
            for required in ('web_browser_api.py', 'gui.py', 'firmware_image.py',
                             'gen_timing_params', 'orbit_config.py',
                             'ddr_config_init.py'):
                self.assertIn(required, manifest['files'])
                self.assertTrue(os.path.isfile(os.path.join(out, 'py', required)))
            for name, _checksum in build_pages.PYODIDE_FILES:
                self.assertTrue(os.path.isfile(
                    os.path.join(out, 'vendor', 'pyodide', name)))


if __name__ == '__main__':
    unittest.main(verbosity=2)
