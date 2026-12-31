"""UI input -> binary -> load -> compare round-trip coverage.

This is the contract test for the web form.  It parses every control in
templates/gui.html, drives the same parameter dict the browser would submit,
generates a 4 KiB image, loads it through gui.analyze_binary_file(), and
compares every recoverable input against the parsed value.

Fields that cannot be recovered from the image are listed explicitly in
NON_ROUNDTRIP with the reason, so adding a new UI control without deciding
how to verify it fails CI.
"""
import os
import subprocess
import sys
import unittest
from html.parser import HTMLParser

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import gui  # noqa: E402
from tests.test_gui_matrix import (  # noqa: E402
    base_params, _expected_rows, level_table,
)


class FormParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.in_form = False
        self.controls = []
        self._select = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == 'form' and a.get('id') == 'paramsForm':
            self.in_form = True
            return
        if not self.in_form:
            return
        if tag == 'input' and a.get('type') != 'button':
            self.controls.append(('input', a))
        elif tag == 'select':
            self._select = {'name': a.get('name'), 'options': []}
        elif tag == 'option' and self._select is not None:
            self._select['options'].append(a.get('value'))

    def handle_endtag(self, tag):
        if tag == 'select' and self._select is not None:
            self.controls.append(('select', self._select))
            self._select = None
        elif tag == 'form':
            self.in_form = False


def form_controls():
    p = FormParser()
    with open(os.path.join(ROOT, 'templates', 'gui.html')) as f:
        p.feed(f.read())
    out = {}
    for kind, attrs in p.controls:
        name = attrs.get('name')
        if not name:
            continue
        out.setdefault(name, []).append((kind, attrs))
    return out


# GUI control -> orbit_config field.  Values are compared exactly.
EXACT_ORBIT = {
    'orbit-config-density': 'density',
    'orbit-num-rank': 'num_rank',
    'orbit-rank-interleaving': 'rank_interleaving',
    'orbit-reboot-with-mrw': 'reboot_with_mrw',
    'orbit-rfm-en': 'rfm_en',
    'orbit-dsm-en': 'dsm_en',
    'orbit-ca-odt': 'ca_odt',
    'mrr-byte-lane': 'mrr_byte_lane',
    'byte-lane-inversion': 'byte_lane_inversion',
    'odt-override-mask': 'odt_override_mask',
    'odt-dq-code': 'odt_dq_code',
    'odt-ca-code': 'odt_ca_code',
    'odt-soc-code': 'odt_soc_code',
    'odt-wck-code': 'odt_wck_code',
    'odt-wck-en': 'odt_wck_en',
    'odt-nt-dq-code': 'odt_nt_dq_code',
    'odt-cs-code': 'odt_cs_code',
    'odt-cs-odt-op': 'odt_cs_odt_op',
    'odt-x8-odtd-lower': 'odt_x8_odtd_lower',
    'odt-x8-odtd-upper': 'odt_x8_odtd_upper',
    'odt-lp4-odte-ck': 'odt_lp4_odte_ck',
    'odt-lp4-odte-cs': 'odt_lp4_odte_cs',
    'odt-lp4-odtd-ca': 'odt_lp4_odtd_ca',
    'orbit-phy-odt': 'phy_odt',
    'orbit-otd-ck': 'otd_ck',
    'orbit-otd-cs': 'otd_cs',
    'orbit-otd-ca': 'otd_ca',
    'orbit-zq-bg-mode': 'zq_bg_mode',
    'orbit-initial-training': 'initial_training',
    'command-bus-training': 'command_bus_training',
    'ca-vref-training': 'ca_vref_training',
    'prbs-training': 'prbs_training',
    'reboot-with-training': 'reboot_with_training',
    'phy-vref-trn-mode': 'phy_vref_trn_mode',
    'phy-duty-trn-mode': 'phy_duty_trn_mode',
    'dram-vref-trn-mode': 'dram_vref_trn_mode',
    'dram-duty-trn-mode': 'dram_duty_trn_mode',
    'init-zq-calibration': 'init_zq_calibration',
    'zq-calibration': 'zq_calibration',
    'zq-calibration-period': 'zq_calibration_period',
    'periodic-training': 'periodic_training',
    'periodic-training-period': 'periodic_training_period',
    'temp-sensing': 'temp_sensing',
    'temp-sensing-period': 'temp_sensing_period',
    't-refiab': 't_refiab',
    't-refipb': 't_refipb',
    't-zqcal': 't_zqcal',
    'dynamic-power-down': 'dynamic_power_down',
    'dynamic-power-down-threshold': 'dynamic_power_down_threshold',
    'dynamic-self-refresh': 'dynamic_self_refresh',
    'dynamic-self-refresh-threshold': 'dynamic_self_refresh_threshold',
    'phy-low-power': 'phy_low_power',
    'phy-idle-cnt-th': 'phy_idle_cnt_th',
    'regional-clock-gating': 'regional_clock_gating',
    'dram-clock-gating': 'dram_clock_gating',
    'phy-clock-gating': 'phy_clock_gating',
    'dq-width': 'dq_width',
}

# Hardware fields where 0 means enable and 1 means disable; the UI checkbox
# is ON when the field is 0 (checked means enabled).
ACTIVE_LOW_GUI = {
    'orbit-otd-ck', 'orbit-otd-cs', 'orbit-otd-ca',
    'odt-lp4-odte-ck', 'odt-lp4-odte-cs', 'odt-lp4-odtd-ca',
}

# Recoverable but not a direct struct field.
DERIVED = {
    'two-channel': 'analysis.two_channel',
    'orbit-default-ch': 'orbit.omc_channel (single channel)',
    'orbit-freq-level': 'timingtable_size / dram_t_ck',
    'orbit-byte-mode': 'chip[0].num_row - density base',
    'orbit-mixed': 'chip[1].num_row (rank 2 only)',
    'dfs-lvl-t-ck-0': 'orbit.dfs_lvl_t_ck[0]',
    'dfs-lvl-t-ck-1': 'orbit.dfs_lvl_t_ck[1]',
    'dfs-lvl-t-ck-2': 'orbit.dfs_lvl_t_ck[2]',
    'omc-freq-ratio': 'orbit.omc_freq_ratio (fixed by DRAM type)',
    'phy-freq-ratio': 'orbit.phy_freq_ratio (fixed by DRAM type)',
}

# Inputs that only influence the timing table or are presentation-only.
NON_ROUNDTRIP = {
    'phy-name': 'not stored in the binary',
    'speed-bin': 'selects memcfg tables; not stored as a field',
    'dram-tck': 'timing calculation input; orbit stores freq-level dram_t_ck',
    'min-dram-tck': 'timing calculation input; not stored',
    'wire-length': 'timing calculation input; not stored',
    'timing-unit': 'ps/MT/s presentation toggle only',
    'wdqs-ctrl-mode': 'affects generated MR values; not exposed as a field',
    'variable-trrd': 'timing calculation input; not stored',
    'txsr-as-1st-ed': 'timing calculation input; not stored',
    'enhanced-nt-odt': 'MR option; not exposed as a field',
    'cpipe-depth': 'timing pipeline input; orbit_config fixes it to 1',
    'wck-pst1-upto': 'SPHY-V9R8 derives PST from the timing table',
    'wck-pst2-upto': 'SPHY-V9R8 derives PST from the timing table',
    'rdqs-pst1-upto': 'SPHY-V9R8 derives PST from the timing table',
    'rdqs-pst2-upto': 'SPHY-V9R8 derives PST from the timing table',
    'dpipe-depth': 'timing pipeline input; orbit_config fixes it to 1',
}

# Timing feature thresholds recoverable from per-entry flags.
TIMING_THRESHOLDS = {
    'write-odt-upto': ('write_odt', '>='),
    'read-dbi-upto': ('read_dbi', '>='),
    'write-dbi-upto': ('write_dbi', '>='),
    'read-lecc-upto': ('read_link_parity', '>'),
    'write-lecc-upto': ('write_link_parity', '>'),
    'rpste-upto': ('rpste', '>='),
    'wpste-upto': ('wpste', '>='),
    'nt-odt-upto': ('nt_odt', '>='),
    'bg-mode-upto': ('bank_mode', 'special'),
}

# LP4-only thresholds (the GUI hides them for LP5).
LP4_TIMING = {
    'rpste-upto': ('rpste', '>='),
    'wpste-upto': ('wpste', '>='),
}

# LP5 WCK/PST/window controls, verified through per-entry fields.
SPECIAL_TIMING = {
    'wck-1to4-upto', 'wck-always-on-from', 'wck-always-on-upto',
    'wck-hf-upto',
}


def set_dfs_for_level(params):
    level = int(params.get('orbit-freq-level', '0'))
    dram_type = params['dram-type']
    table = level_table(dram_type, level)
    rest = table[1:] + [0] * (3 - len(table[1:]))
    for i in range(3):
        params['dfs-lvl-t-ck-%d' % i] = str(rest[i])


def generate_and_analyze(params):
    if 'dfs-lvl-t-ck-0' not in params:
        set_dfs_for_level(params)
    cmd, _ = gui.build_generate_cmd(params)
    proc = subprocess.run(cmd, cwd=ROOT, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True)
    if proc.returncode != 0:
        raise AssertionError(proc.stdout + proc.stderr)
    result = gui.analyze_binary_file(
        os.path.join(ROOT, 'ddr_timing_table.bin'))
    if not result['success']:
        raise AssertionError(result)
    return result['data']


from orbit_field_registry import default_odt_config as _default_odt_config
_odt_eff4 = _default_odt_config('lpddr4')
odt_effective_defaults_lp4 = {
    k: v for k, v in _odt_eff4.items() if k != 'odt_override_mask'
}


class FormCoverage(unittest.TestCase):
    def test_ui_defaults_match_code_defaults(self):
        """HTML defaults must mirror ddr_config_init()/SCP ddr_config.h."""
        import re
        import orbit_config
        import ddr_config_init
        # Static HTML defaults are the LPDDR4 page defaults.  LPDDR5-specific
        # ODT defaults (DQ=5/SOC=6/WCK=5/NT=3/CS_OP=1) are applied by
        # applyOdtDefaultsForDramType() on DRAM switch and checked below.
        cfg = orbit_config.create_orbit_config('lpddr4', False)
        ddr_config_init.ddr_config_init(cfg, dram_type='lpddr4',
                                        two_channel=False)
        controls = form_controls()
        raw = open(os.path.join(ROOT, 'templates', 'gui.html')).read()
        for gui, field in EXACT_ORBIT.items():
            if field not in [x[0] for x in cfg._fields_]:
                continue
            kind, attrs = controls[gui][0]
            if kind == 'select':
                m = re.search(
                    r'<select[^>]*name="%s"[^>]*>(.*?)</select>' %
                    re.escape(gui), raw, re.S)
                self.assertIsNotNone(m, gui)
                opt = re.search(
                    r'<option[^>]*value="([^"]*)"[^>]*selected', m.group(1))
                if not opt:
                    opt = re.search(
                        r'<option[^>]*selected[^>]*value="([^"]*)"', m.group(1))
                self.assertIsNotNone(opt, gui)
                ui_val = int(opt.group(1))
            elif attrs.get('type') == 'checkbox':
                checked = 1 if 'checked' in attrs else 0
                # Active-low hardware fields (0=enable, 1=disable) map UI ON
                # (checked) to field value 0 and OFF to 1.
                if gui in ACTIVE_LOW_GUI:
                    ui_val = 0 if checked else 1
                else:
                    ui_val = checked
            else:
                ui_val = int(attrs.get('value', '0'), 0)
            code_val = int(getattr(cfg, field))
            if field == 'periodic_training_period':
                # uint16 field: UI shows the effective stored value 32928
                # (source literal 164000 wraps to 32928).
                self.assertEqual(ui_val, 32928)
                self.assertEqual(ui_val & 0xFFFF, code_val)
            elif field in odt_effective_defaults_lp4:
                # ODT defaults display effective mr_config.h values, while the
                # default table leaves mask=0/stored fields=0 (firmware fallback).
                self.assertEqual(code_val, 0)
                self.assertEqual(ui_val, odt_effective_defaults_lp4[field],
                                 '%s (UI default) != effective default' % gui)
            else:
                self.assertEqual(ui_val, code_val,
                                 '%s (UI default) != %s (code default)'
                                 % (gui, field))
        self.assertEqual(cfg.odt_override_mask, 0)
        cfg5 = orbit_config.create_orbit_config('lpddr5', False)
        ddr_config_init.ddr_config_init(cfg5, dram_type='lpddr5',
                                        two_channel=False)
        self.assertEqual(cfg5.odt_override_mask, 0)
        for name in odt_effective_defaults_lp4:
            self.assertEqual(getattr(cfg5, name), 0)
        from orbit_field_registry import default_odt_config
        eff5 = default_odt_config('lpddr5')
        self.assertEqual(eff5['odt_dq_code'], 5)
        self.assertEqual(eff5['odt_ca_code'], 2)
        self.assertEqual(eff5['odt_soc_code'], 6)
        self.assertEqual(eff5['odt_wck_code'], 5)
        self.assertEqual(eff5['odt_wck_en'], 1)
        self.assertEqual(eff5['odt_nt_dq_code'], 3)
        self.assertEqual(eff5['odt_cs_code'], 0)
        self.assertEqual(eff5['odt_cs_odt_op'], 1)

    def test_ui_timing_defaults_match_code(self):
        """Timing threshold defaults must match the generator/build defaults."""
        controls = form_controls()
        raw = open(os.path.join(ROOT, 'templates', 'gui.html')).read()
        expected = {
            'read-lecc-upto': '625',
            'write-lecc-upto': '625',
            'rpste-upto': '0',
            'wpste-upto': '0',
            'nt-odt-upto': '0',
            'wck-hf-upto': '624',
            'wck-pst1-upto': '0',
            'wck-pst2-upto': '0',
            'rdqs-pst1-upto': '0',
            'rdqs-pst2-upto': '0',
        }
        for name, value in expected.items():
            kind, attrs = controls[name][0]
            self.assertEqual(kind, 'input', name)
            self.assertEqual(attrs.get('value'), value, name)
        self.assertIn('checked', controls['variable-trrd'][0][1])
        # LP5 write ODT default is 10000 in the build; LP4 caps at 1249.
        self.assertIn(
            "writeOdtField.value = dramType === 'lpddr5' ? '10000' : '1249'",
            raw)

    def test_odt_fields_are_impedance_dropdowns_and_active_low_mapping(self):
        controls = form_controls()
        for name in ('odt-dq-code', 'odt-ca-code', 'odt-soc-code',
                     'odt-nt-dq-code', 'odt-wck-code', 'odt-cs-code',
                     'orbit-phy-odt'):
            kind, attrs = controls[name][0]
            self.assertEqual(kind, 'select', name)
        raw = open(os.path.join(ROOT, 'templates', 'gui.html')).read()
        for label in ('RZQ/1 (240 Ω)', 'RZQ/2 (120 Ω)', 'RZQ/3 (80 Ω)',
                      'RZQ/4 (60 Ω)', 'RZQ/5 (48 Ω)', 'RZQ/6 (40 Ω)'):
            self.assertIn(label, raw)
        # CS ODT 2-bit code has its own JEDEC mapping.
        self.assertIn('0 — RZQ/3 (80 Ω, default)', raw)
        self.assertIn('1 — RZQ/2 (120 Ω)', raw)
        self.assertIn('2 — RZQ/1 (240 Ω)', raw)
        self.assertIn('3 — RFU (reserved)', raw)
        # Active-low switches: default checkbox state uses the same mapping.
        for name in ACTIVE_LOW_GUI:
            kind, attrs = controls[name][0]
            self.assertEqual(attrs.get('type'), 'checkbox')
        # Code hooks for inverted UI mapping and status badges.
        for marker in ('ACTIVE_LOW_SWITCHES', 'checkboxValueForField',
                       'checkedForFieldValue', 'updateSwitchStates',
                       'updatePhyOdtWarning', 'updateX8OdtdVisibility',
                       'odt-phy-soc-warning', 'id="odtX8OdtdField"'):
            self.assertIn(marker, raw)

    def test_every_control_is_accounted_for(self):
        controls = form_controls()
        accounted = (set(EXACT_ORBIT) | set(DERIVED) | set(NON_ROUNDTRIP) |
                     set(TIMING_THRESHOLDS) | set(LP4_TIMING) | SPECIAL_TIMING)
        missing = sorted(set(controls) - accounted)
        self.assertEqual(missing, [],
                         "UI controls not covered by round-trip mapping: %r"
                         % missing)

    def test_mapping_targets_exist(self):
        controls = form_controls()
        missing = sorted(set(EXACT_ORBIT) - set(controls))
        self.assertEqual(missing, [],
                         "mapping references missing controls: %r" % missing)


class FullRoundTrip(unittest.TestCase):
    """Modify every recoverable control at once, then verify after load."""

    def test_all_recoverable_fields(self):
        p = base_params('lpddr5', **{
            'two-channel': '1',
            'orbit-byte-mode': '1',
            'orbit-mixed': '1',
            'orbit-num-rank': '2',
            'orbit-config-density': '16',
            'orbit-freq-level': '0',
            'orbit-reboot-with-mrw': '0',
            'orbit-rfm-en': '0',
            'orbit-dsm-en': '1',
            'orbit-ca-odt': '0',
            'orbit-phy-odt': '7',
            'orbit-otd-ck': '0', 'orbit-otd-cs': '0', 'orbit-otd-ca': '0',
            'orbit-zq-bg-mode': '0',
            'orbit-initial-training': '0',
            'command-bus-training': '0',
            'ca-vref-training': '0',
            'prbs-training': '0',
            'reboot-with-training': '0',
            'phy-vref-trn-mode': '0', 'phy-duty-trn-mode': '0',
            'dram-vref-trn-mode': '0', 'dram-duty-trn-mode': '0',
            'init-zq-calibration': '0',
            'zq-calibration': '1', 'zq-calibration-period': '24000',
            'periodic-training': '1', 'periodic-training-period': '25000',
            'temp-sensing': '1', 'temp-sensing-period': '16000',
            't-refiab': '1234000', 't-refipb': '345000', 't-zqcal': '900000',
            'dynamic-power-down': '0',
            'dynamic-power-down-threshold': '1024',
            'dynamic-self-refresh': '0',
            'dynamic-self-refresh-threshold': '4096',
            'phy-low-power': '1', 'phy-idle-cnt-th': '32',
            'regional-clock-gating': '0', 'dram-clock-gating': '0',
            'phy-clock-gating': '1',
            'dq-width': '8',
            'mrr-byte-lane': '0xFF',
            'byte-lane-inversion': '0x03',
            'odt-override-mask': '8191',
            'odt-dq-code': '4',
            'odt-ca-code': '1',
            'odt-soc-code': '7',
            'odt-wck-code': '4',
            'odt-wck-en': '0',
            'odt-nt-dq-code': '6',
            'odt-cs-code': '2',
            'odt-cs-odt-op': '0',
            'odt-x8-odtd-lower': '1',
            'odt-x8-odtd-upper': '1',
            'odt-lp4-odte-ck': '1',
            'odt-lp4-odte-cs': '1',
            'odt-lp4-odtd-ca': '1',
        })
        data = generate_and_analyze(p)
        orbit = data['orbit']
        self.assertTrue(orbit['available'])

        for gui_name, field in EXACT_ORBIT.items():
            expected = p[gui_name]
            actual = orbit[field]
            if isinstance(actual, str):
                actual = int(actual, 16)
            self.assertEqual(actual, int(str(expected), 0),
                             '%s -> %s mismatch' % (gui_name, field))

        self.assertTrue(data['two_channel'])
        self.assertEqual(orbit['omc_channel'], 2)
        self.assertEqual(orbit['timingtable_size'], 4)
        self.assertEqual(orbit['dram_t_ck'], 1256)  # 6400 set level 0
        self.assertEqual(list(orbit['dfs_lvl_t_ck']), [1672, 2512, 5000])
        self.assertEqual(int(orbit['mrr_byte_lane'], 16), 0xFF)
        self.assertEqual(int(orbit['byte_lane_inversion'], 16), 0x03)
        self.assertEqual(orbit['odt_override_mask'], 0x1FFF)
        self.assertEqual(orbit['odt_dq_code'], 4)
        self.assertEqual(orbit['odt_ca_code'], 1)
        self.assertEqual(orbit['odt_soc_code'], 7)
        self.assertEqual(orbit['odt_wck_code'], 4)
        self.assertEqual(orbit['odt_wck_en'], 0)
        self.assertEqual(orbit['odt_nt_dq_code'], 6)
        self.assertEqual(orbit['odt_cs_code'], 2)
        self.assertEqual(orbit['odt_cs_odt_op'], 0)
        self.assertEqual(orbit['odt_x8_odtd_lower'], 1)
        self.assertEqual(orbit['odt_x8_odtd_upper'], 1)

        # byte mode / mixed inferred from chip geometry
        rows = _expected_rows('lpddr5', 16, 1, 1, 2)
        self.assertEqual([c['num_row'] for c in orbit['chip'][:2]], rows)

        # Periods round-trip through t_ck_display.
        self.assertEqual([e['t_ck_display'] for e in
                          data['timing_entries']['entries']],
                         [int(x) for x in p['periods'].split()])


class IndividualFields(unittest.TestCase):
    """Change one control at a time to catch cross-field masking."""

    CASES = [
        ('lpddr5', {'orbit-config-density': '8'}),
        ('lpddr5', {'orbit-num-rank': '2', 'orbit-rank-interleaving': '0'}),
        ('lpddr5', {'two-channel': '1'}),
        ('lpddr5', {'orbit-default-ch': '1'}),
        ('lpddr5', {'orbit-freq-level': '2',
                    'periods': '364 418 628 2500', 'dram-tck': '1456'}),
        ('lpddr5', {'orbit-freq-level': '4',
                    'periods': '628 2500', 'dram-tck': '2512'}),
        ('lpddr5', {'dq-width': '8', 'orbit-byte-mode': '1',
                    'mrr-byte-lane': '0xFF'}),
        ('lpddr5', {'mrr-byte-lane': '0x11', 'byte-lane-inversion': '0x05'}),
        ('lpddr5', {'odt-override-mask': '8191',
                    'odt-dq-code': '4', 'odt-ca-code': '1',
                    'odt-soc-code': '7', 'odt-wck-code': '4',
                    'odt-wck-en': '0', 'odt-nt-dq-code': '6',
                    'odt-cs-code': '2', 'odt-cs-odt-op': '0'}),
        ('lpddr5', {'odt-dq-code': '4'}),  # single-field mask inference
        ('lpddr4', {'odt-override-mask': '8191',
                    'odt-dq-code': '4', 'odt-soc-code': '5',
                    'odt-x8-odtd-lower': '1', 'odt-x8-odtd-upper': '1',
                    'odt-lp4-odte-ck': '1', 'odt-lp4-odte-cs': '1',
                    'odt-lp4-odtd-ca': '1'}),
        ('lpddr5', {'orbit-mixed': '1', 'orbit-num-rank': '2'}),
        ('lpddr5', {'orbit-phy-odt': '7'}),
        ('lpddr5', {'orbit-otd-ck': '0'}),
        ('lpddr5', {'orbit-initial-training': '0'}),
        ('lpddr5', {'zq-calibration': '0'}),
        ('lpddr5', {'periodic-training': '0'}),
        ('lpddr5', {'temp-sensing': '0'}),
        ('lpddr5', {'dynamic-power-down': '0'}),
        ('lpddr5', {'dynamic-self-refresh': '0'}),
        ('lpddr5', {'phy-low-power': '1'}),
        ('lpddr5', {'regional-clock-gating': '0'}),
        ('lpddr5', {'dram-clock-gating': '0'}),
        ('lpddr5', {'phy-clock-gating': '1'}),
        ('lpddr5', {'periods': '314 333 418 628',
                    'dfs-lvl-t-ck-0': '1332', 'dfs-lvl-t-ck-1': '1672',
                    'dfs-lvl-t-ck-2': '2512'}),
        ('lpddr4', {'orbit-config-density': '4'}),
        ('lpddr4', {'orbit-default-ch': '1'}),
        ('lpddr4', {'dq-width': '8', 'orbit-byte-mode': '1',
                    'mrr-byte-lane': '0xFF'}),
        ('lpddr4', {'orbit-mixed': '1', 'orbit-num-rank': '2'}),
    ]

    def test_cases(self):
        for dram_type, overrides in self.CASES:
            with self.subTest(dram_type=dram_type, overrides=overrides):
                p = base_params(dram_type)
                p.update(overrides)
                data = generate_and_analyze(p)
                orbit = data['orbit']
                self.assertTrue(orbit['available'])

                odt_mask = int(str(p.get('odt-override-mask', '0')), 0)
                odt_fields = [
                    'odt_override_mask', 'odt_dq_code', 'odt_ca_code',
                    'odt_soc_code', 'odt_wck_code', 'odt_wck_en',
                    'odt_nt_dq_code', 'odt_cs_code', 'odt_cs_odt_op',
                    'odt_x8_odtd_lower', 'odt_x8_odtd_upper',
                    'odt_lp4_odte_ck', 'odt_lp4_odte_cs',
                    'odt_lp4_odtd_ca',
                ]
                for gui_name, field in EXACT_ORBIT.items():
                    if gui_name not in p:
                        continue
                    actual = orbit[field]
                    if isinstance(actual, str):
                        actual = int(actual, 16)
                    expected = int(str(p[gui_name]), 0)
                    if field == 'periodic_training_period':
                        expected &= 0xFFFF  # uint16 struct field
                    elif field in odt_fields and field != 'odt_override_mask':
                        bit = odt_fields[1:].index(field)
                        if not (odt_mask & (1 << bit)):
                            expected = 0
                    self.assertEqual(actual, expected,
                                     '%s -> %s' % (gui_name, field))

                if 'orbit-freq-level' in overrides:
                    level = int(overrides['orbit-freq-level'])
                    self.assertEqual(
                        orbit['timingtable_size'],
                        len(level_table(dram_type, level)))
                    self.assertEqual(
                        list(orbit['dfs_lvl_t_ck']),
                        [int(p['dfs-lvl-t-ck-%d' % i]) for i in range(3)])

                if 'two-channel' in overrides:
                    self.assertEqual(data['two_channel'], True)
                    self.assertEqual(orbit['omc_channel'], 2)
                elif 'orbit-default-ch' in overrides:
                    self.assertEqual(orbit['omc_channel'],
                                     int(overrides['orbit-default-ch']))


class TimingFlagsRoundTrip(unittest.TestCase):
    """Timing '*-upto' inputs must be recoverable from per-entry flags."""

    def _check_flags(self, data, thresholds, mapping):
        entries = data['timing_entries']['entries']
        for entry in entries:
            tck = entry['t_ck_display']
            read_lecc_on = False
            if 'read-lecc-upto' in thresholds:
                read_lecc_on = thresholds['read-lecc-upto'] > tck
            for gui_name, (field, op) in mapping.items():
                limit = thresholds[gui_name]
                if op == '>=':
                    expected = limit >= tck
                elif op == '>':
                    expected = limit > tck
                else:  # bank_mode encodes !bg_mode (0 = BG, 2 = 16B)
                    expected = 0 if limit >= tck else 2
                if gui_name == 'read-dbi-upto':
                    expected = expected and not read_lecc_on
                actual = entry.get(field)
                if op != 'special':
                    actual = 1 if actual else 0
                self.assertEqual(actual, expected,
                                 '%s at tWCK=%d' % (gui_name, tck))

    def test_lp5_threshold_flags(self):
        thresholds = {
            'write-odt-upto': 418,
            'read-dbi-upto': 556,
            'write-dbi-upto': 314,
            'write-lecc-upto': 417,   # strict '>'
            'read-lecc-upto': 555,    # strict '>'
            'nt-odt-upto': 418,
            'bg-mode-upto': 556,
        }
        p = base_params('lpddr5')
        p.update({k: str(v) for k, v in thresholds.items()})
        data = generate_and_analyze(p)
        self._check_flags(data, thresholds, {
            k: v for k, v in TIMING_THRESHOLDS.items()
            if k not in LP4_TIMING and k in thresholds
        })

    def test_lp4_threshold_flags(self):
        thresholds = {
            'write-odt-upto': 938,
            'read-dbi-upto': 1631,
            'write-dbi-upto': 938,
            'rpste-upto': 1631,
            'wpste-upto': 938,
        }
        p = base_params('lpddr4')
        p.update({k: str(v) for k, v in thresholds.items()})
        data = generate_and_analyze(p)
        mapping = {k: v for k, v in {**TIMING_THRESHOLDS, **LP4_TIMING}.items()
                   if k in thresholds}
        self._check_flags(data, thresholds, mapping)

    def test_lp5_wck_flags(self):
        thresholds = {
            'wck-1to4-upto': 630,
            'wck-hf-upto': 500,
            'wck-always-on-from': 1000,
            'wck-always-on-upto': 630,
        }
        p = base_params('lpddr5')
        p.update({k: str(v) for k, v in thresholds.items()})
        data = generate_and_analyze(p)
        for entry in data['timing_entries']['entries']:
            tck = entry['t_ck_display']
            expected_ratio = 4 if thresholds['wck-1to4-upto'] >= tck else 2
            self.assertEqual(entry['wck_ratio'], expected_ratio)
            self.assertEqual(entry['wck_fm'],
                             1 if thresholds['wck-hf-upto'] >= tck else 0)
            from_eff = (1000000 if thresholds['wck-always-on-from'] == 0
                        else thresholds['wck-always-on-from'])
            upto_eff = (1000000 if thresholds['wck-always-on-upto'] == 0
                        else thresholds['wck-always-on-upto'])
            expected_on = from_eff >= tck and upto_eff <= tck
            self.assertEqual(bool(entry['wck_on']), expected_on)


if __name__ == '__main__':
    unittest.main(verbosity=2)
