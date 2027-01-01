// Executable behavior checks for the GUI ODT/MR JavaScript.
//
// The repository does not require jsdom, so this harness extracts the real
// functions from templates/gui.html and runs them against a tiny DOM stub.
// Run via tests/test_ui_js_behavior.py (skipped when Node is unavailable).
const fs = require('fs');
const path = require('path');
const assert = require('assert');

const htmlPath = process.argv[2] ||
    path.join(__dirname, '..', '..', 'templates', 'gui.html');
const html = fs.readFileSync(htmlPath, 'utf8');

function extract(startMarker, endMarker) {
    const start = html.indexOf(startMarker);
    if (start < 0) throw new Error('start marker not found: ' + startMarker);
    const end = html.indexOf(endMarker, start + startMarker.length);
    if (end < 0) throw new Error('end marker not found: ' + endMarker);
    return html.slice(start, end);
}

let odtBlock = extract('function onDqWidthChange()', 'function updateSpeedBin()');
const applyBlock = extract('function applyLoadedParams(params)', 'let fpCallback = null;');
const utilBlock = extract('function psToMTs(ps)', 'function switchTab(tab)');
const ensureBlock = extract('function ensureTimingUnitPs()', '// Dual readout display');
// Node 10 cannot parse optional chaining; this single expression only guards
// against a missing radio which the mock always provides.
let convertBlock = extract(
    'function convertTimingParamsToPs(params)', 'function collectFormParams()');
convertBlock = convertBlock.replace(
    "document.querySelector('input[name=\"timing-unit\"]:checked')?.value",
    "document.querySelector('input[name=\"timing-unit\"]:checked').value");

class ClassList {
    constructor() { this.set = new Set(); }
    add(name) { this.set.add(name); }
    remove(name) { this.set.delete(name); }
    contains(name) { return this.set.has(name); }
    toggle(name, force) {
        if (force === undefined) {
            if (this.set.has(name)) this.set.delete(name);
            else this.set.add(name);
        } else if (force) {
            this.set.add(name);
        } else {
            this.set.delete(name);
        }
        return this.set.has(name);
    }
}

class MockElement {
    constructor(name, opts = {}) {
        this.name = name || '';
        this.id = opts.id || '';
        this.tagName = opts.tagName ||
            (opts.type === 'checkbox' ? 'INPUT' : 'INPUT');
        this.type = opts.type || 'text';
        this.value = opts.value !== undefined ? String(opts.value) : '';
        this.checked = opts.checked !== undefined ? !!opts.checked : false;
        this.readOnly = !!opts.readOnly;
        this.title = '';
        this.textContent = '';
        this.style = {};
        this.classList = new ClassList();
        this.attributes = {};
        this._field = null;
    }
    setAttribute(key, value) { this.attributes[key] = String(value); }
    getAttribute(key) { return this.attributes[key]; }
    closest(selector) {
        return selector === '.field' ? this._field : null;
    }
}

const timingRadios = {
    ps: new MockElement('timing-unit', { type: 'radio', value: 'ps' }),
    mt: new MockElement('timing-unit', { type: 'radio', value: 'MTs' }),
};
let psRadioChecked = true;
let mtRadioChecked = false;
Object.defineProperty(timingRadios.ps, 'checked', {
    get() { return psRadioChecked; },
    set(value) {
        psRadioChecked = !!value;
        if (psRadioChecked) mtRadioChecked = false;
    },
});
Object.defineProperty(timingRadios.mt, 'checked', {
    get() { return mtRadioChecked; },
    set(value) {
        mtRadioChecked = !!value;
        if (mtRadioChecked) psRadioChecked = false;
    },
});

const document = {
    byName: new Map(),
    byId: new Map(),
    querySelector(selector) {
        const nameMatch = selector.match(/\[name="([^"]+)"\]/);
        if (!nameMatch) return null;
        const name = nameMatch[1];
        if (name === 'timing-unit') {
            const valueMatch = selector.match(/\[value="([^"]+)"\]/);
            if (valueMatch) return timingRadios[valueMatch[1] === 'MTs' ? 'mt' : 'ps'];
            if (selector.indexOf(':checked') >= 0) {
                if (timingRadios.mt.checked) return timingRadios.mt;
                if (timingRadios.ps.checked) return timingRadios.ps;
                return null;
            }
        }
        return this.byName.get(name) || null;
    },
    getElementById(id) { return this.byId.get(id) || null; },
    querySelectorAll() { return []; },
};

const ODT_FIELD_NAMES = [
    'odt-dq-code', 'odt-ca-code', 'odt-soc-code', 'odt-wck-code',
    'odt-wck-en', 'odt-nt-dq-code', 'odt-cs-code', 'odt-cs-odt-op',
    'odt-x8-odtd-lower', 'odt-x8-odtd-upper', 'odt-lp4-odte-ck',
    'odt-lp4-odte-cs', 'odt-lp4-odtd-ca',
];
const ACTIVE_LOW_NAMES = [
    'orbit-otd-ck', 'orbit-otd-cs', 'orbit-otd-ca',
    'odt-lp4-odte-ck', 'odt-lp4-odte-cs', 'odt-lp4-odtd-ca',
];
const STATE_IDS = [
    'orbit-otd-ck-state', 'orbit-otd-cs-state', 'orbit-otd-ca-state',
    'odt-lp4-odte-ck-state', 'odt-lp4-odte-cs-state',
    'odt-lp4-odtd-ca-state', 'odt-cs-odt-op-state',
    'orbit-zq-bg-mode-state', 'odt-x8-state',
];
const LINK_IDS = [
    'odt-ca-link', 'odt-dq-link', 'odt-nt-link', 'odt-wck-link',
];
const MT_FIELDS = [
    'write-odt-upto', 'read-dbi-upto', 'write-dbi-upto',
    'read-lecc-upto', 'write-lecc-upto', 'wck-1to4-upto',
    'wck-always-on-from', 'wck-always-on-upto', 'min-dram-tck',
    'rpste-upto', 'wpste-upto', 'nt-odt-upto', 'bg-mode-upto',
    'wck-hf-upto', 'wck-pst1-upto', 'wck-pst2-upto',
    'rdqs-pst1-upto', 'rdqs-pst2-upto',
];

function addField(name, opts = {}) {
    const el = new MockElement(name, opts);
    document.byName.set(name, el);
    if (opts.id) document.byId.set(opts.id, el);
    if (opts.extraIds) {
        opts.extraIds.forEach(id => document.byId.set(id, el));
    }
    return el;
}

function addId(id, opts = {}) {
    const el = new MockElement('', Object.assign({ id: id }, opts));
    document.byId.set(id, el);
    return el;
}

let timingUnitChangeCalls = 0;
function handleTimingUnitChange() { timingUnitChangeCalls++; }

function resetDom(opts = {}) {
    document.byName.clear();
    document.byId.clear();
    timingUnitChangeCalls = 0;

    timingRadios.ps.checked = (opts.timingUnit || 'ps') !== 'MTs';
    timingRadios.mt.checked = (opts.timingUnit || 'ps') === 'MTs';

    addField('dq-width', { tagName: 'SELECT', type: 'select-one',
                           value: opts.dq !== undefined ? opts.dq : '16' });
    addField('orbit-byte-mode', { tagName: 'SELECT', type: 'select-one',
                                  value: opts.byteMode !== undefined ? opts.byteMode : '0' });
    addId('dram-type-select', { tagName: 'SELECT', type: 'select-one',
                                value: opts.dramType || 'lpddr5' });

    // Selects
    ['odt-dq-code', 'odt-ca-code', 'odt-soc-code', 'odt-wck-code',
     'odt-nt-dq-code', 'odt-cs-code', 'orbit-phy-odt'].forEach(name => {
        addField(name, { tagName: 'SELECT', type: 'select-one', value: '0' });
    });
    // Inputs (including timing threshold inputs used by linkage)
    MT_FIELDS.forEach(name => addField(name, { value: '0' }));
    document.byName.get('write-odt-upto').value = '10000';
    addField('odt-override-mask', { id: 'odt-override-mask', value: '0' });
    addField('mrr-byte-lane', { value: '0x55' });
    addField('byte-lane-inversion', { value: '0x00' });
    addField('dram-tck', { tagName: 'SELECT', type: 'select-one', value: '1256' });
    ['0', '1', '2'].forEach(i => {
        addField('dfs-lvl-t-ck-' + i,
                 { tagName: 'SELECT', type: 'select-one', value: '0' });
    });
    addField('orbit-phy-odt', { tagName: 'SELECT', type: 'select-one', value: '5' });

    // Checkboxes
    ODT_FIELD_NAMES.forEach(name => {
        if (document.byName.has(name)) return;
        // Seed checkboxes from markup-style defaults; tests explicitly set
        // values where behavior depends on them.
        addField(name, { type: 'checkbox', checked: false });
    });
    ACTIVE_LOW_NAMES.forEach(name => {
        if (document.byName.has(name)) return;
        addField(name, { type: 'checkbox', checked: true });
    });
    addField('orbit-ca-odt', { type: 'checkbox', checked: true,
                              id: 'orbit-ca-odt-cb' });
    addField('orbit-zq-bg-mode', { type: 'checkbox', checked: false });

    // Parent .field objects for override highlighting.
    ODT_FIELD_NAMES.forEach(name => {
        const el = document.byName.get(name);
        if (el) el._field = new MockElement('field-' + name);
    });

    addId('odtX8OdtdField', { tagName: 'DIV' });
    STATE_IDS.forEach(id => addId(id, { tagName: 'SPAN' }));
    LINK_IDS.forEach(id => addId(id, { tagName: 'SPAN' }));
    addId('odtOverrideSummary', { tagName: 'SPAN' });
    addId('odt-phy-soc-warning', { tagName: 'SPAN' });
}

function getRadio(name) { return document.byName.get(name); }
function getMask() {
    return String(document.byId.get('odt-override-mask').value);
}
function getX8Field() { return document.byId.get('odtX8OdtdField'); }

// --- outer stubs required by the extracted functions -----------------------
function getDramType() {
    return document.getElementById('dram-type-select').value === 'lpddr5'
        ? 'lpddr5' : 'lpddr4';
}
function updateConfigSummary() {}
function updateMrrByteLane() {}
function getRequiredByteMode(dq) { return parseInt(dq, 10) === 8 ? '1' : '0'; }
function validateDqByteMode() { return true; }
function validateSwapMaskField() {}
function ensureTimingUnitPs() {
    // Replaced by the real extracted function below via direct eval.
    throw new Error('stub should have been replaced');
}
function toggleDramOptions() {}
function setFreqRatios() {}
function updateDensityOptions() {}
function updatePeriodsLabel() {}
function toggleDsmEn() {}
function toggleDefaultCh() {}
function togglePeriodicTraining() {}
function toggleTempSensing() {}
function toggleZqCalibration() {}
function toggleRankInterleaving() {}
function togglePhyLowPower() {}
function toggleDynamicPowerDown() {}
function toggleDynamicSelfRefresh() {}
function captureTrainingDesired() {}
function loadFrequencyPlanFromValues() {}
function updateDfsLevelDefaults() {}
function updateFieldRanges() {}
function updateAllDualReadouts() {}
function updateFreqViz() {}
function applyTrainingConstraints() {}
function getPeriodsValues() { return ['333', '418', '628', '2500']; }
function setTimingUnit(unit) {
    timingRadios.ps.checked = unit === 'ps';
    timingRadios.mt.checked = unit === 'MTs';
}

let previousDramType = 'lpddr5';

// Evaluate the real GUI code. Function declarations from direct eval become
// visible in this function scope; const/let values stay captured by closures.
eval([
    odtBlock,
    applyBlock,
    utilBlock,
    convertBlock,
    ensureBlock,
].join('\n'));

function testPolarityAndStates() {
    resetDom();
    assert.strictEqual(checkboxValueForField('orbit-otd-ck', true), '0');
    assert.strictEqual(checkboxValueForField('orbit-otd-ck', false), '1');
    assert.strictEqual(checkboxValueForField('odt-lp4-odte-ck', true), '0');
    assert.strictEqual(checkboxValueForField('odt-lp4-odte-cs', false), '1');
    assert.strictEqual(checkboxValueForField('odt-lp4-odtd-ca', true), '0');
    assert.strictEqual(checkboxValueForField('odt-wck-en', true), '1');
    assert.strictEqual(checkboxValueForField('odt-wck-en', false), '0');
    assert.strictEqual(checkedForFieldValue('orbit-otd-ck', '0'), true);
    assert.strictEqual(checkedForFieldValue('orbit-otd-ck', '1'), false);
    assert.strictEqual(checkedForFieldValue('odt-wck-en', '1'), true);
    assert.strictEqual(checkedForFieldValue('odt-wck-en', '0'), false);

    const expectations = [
        ['orbit-otd-ck', 'orbit-otd-ck-state'],
        ['orbit-otd-cs', 'orbit-otd-cs-state'],
        ['orbit-otd-ca', 'orbit-otd-ca-state'],
        ['odt-lp4-odte-ck', 'odt-lp4-odte-ck-state'],
        ['odt-lp4-odte-cs', 'odt-lp4-odte-cs-state'],
        ['odt-lp4-odtd-ca', 'odt-lp4-odtd-ca-state'],
    ];
    expectations.forEach(([name, stateId]) => {
        const el = getRadio(name);
        const state = document.getElementById(stateId);
        setOdtField(name, 0);
        assert.strictEqual(el.checked, true, name + ' raw 0 must check box');
        updateSwitchStates();
        assert.strictEqual(state.textContent, 'Enabled (0)', name + ' raw 0 label');
        assert.strictEqual(state.classList.contains('switch-on'), true);
        setOdtField(name, 1);
        assert.strictEqual(el.checked, false, name + ' raw 1 must uncheck box');
        updateSwitchStates();
        assert.strictEqual(state.textContent, 'Disabled (1)', name + ' raw 1 label');
        assert.strictEqual(state.classList.contains('switch-on'), false);
    });

    const csOp = getRadio('odt-cs-odt-op');
    csOp.checked = false;
    updateSwitchStates();
    assert.strictEqual(document.getElementById('odt-cs-odt-op-state').textContent, 'Basic (0)');
    csOp.checked = true;
    updateSwitchStates();
    assert.strictEqual(document.getElementById('odt-cs-odt-op-state').textContent, 'Option (1)');
    const zq = getRadio('orbit-zq-bg-mode');
    zq.checked = false;
    updateSwitchStates();
    assert.strictEqual(document.getElementById('orbit-zq-bg-mode-state').textContent, 'Normal (0)');
    zq.checked = true;
    updateSwitchStates();
    assert.strictEqual(document.getElementById('orbit-zq-bg-mode-state').textContent, 'Background (1)');
}

function testMarkOdtOverrideBits() {
    resetDom();
    const bitMap = {
        'odt-dq-code': 0, 'odt-ca-code': 1, 'odt-soc-code': 2,
        'odt-wck-code': 3, 'odt-wck-en': 4, 'odt-nt-dq-code': 5,
        'odt-cs-code': 6, 'odt-cs-odt-op': 7, 'odt-x8-odtd-lower': 8,
        'odt-x8-odtd-upper': 9, 'odt-lp4-odte-ck': 10,
        'odt-lp4-odte-cs': 11, 'odt-lp4-odtd-ca': 12,
    };
    ODT_FIELD_NAMES.forEach(name => {
        resetDom();
        markOdtOverride(name);
        assert.strictEqual(getMask(), String(1 << bitMap[name]), name);
        assert.strictEqual(document.getElementById('odtOverrideSummary').textContent,
                           '1 / 13 overrides active — highlighted fields only');
        assert.ok(document.querySelector('[name="' + name + '"]').closest('.field')
                  .classList.contains('odt-overridden'), name + ' highlight');
    });
    resetDom();
    ODT_FIELD_NAMES.forEach(markOdtOverride);
    assert.strictEqual(getMask(), '8191');
    assert.strictEqual(document.getElementById('odtOverrideSummary').textContent,
                       '13 / 13 overrides active — highlighted fields only');
}

function testX8VisibilityTransitions() {
    const maskEl = () => document.getElementById('odt-override-mask');
    const lo = () => document.querySelector('[name="odt-x8-odtd-lower"]');
    const hi = () => document.querySelector('[name="odt-x8-odtd-upper"]');
    const dqEl = () => document.querySelector('[name="dq-width"]');
    const bmEl = () => document.querySelector('[name="orbit-byte-mode"]');

    // x8 keeps mask bits 8/9 and checkbox values; hidden-but-preserve mode
    // keeps both when loading an x16 non-interactive state.
    resetDom({ dq: '8', byteMode: '1' });
    maskEl().value = '8191';
    lo().checked = true;
    hi().checked = true;
    updateX8OdtdVisibility(false);
    assert.strictEqual(getX8Field().style.display, '');
    assert.strictEqual(getMask(), '8191');
    assert.strictEqual(lo().checked, true);
    assert.strictEqual(hi().checked, true);
    updateX8OdtdVisibility(true);
    assert.strictEqual(getX8Field().style.display, '');
    assert.strictEqual(getMask(), '8191');
    assert.strictEqual(lo().checked, true);
    assert.strictEqual(hi().checked, true);

    // Non-interactive x16 path preserves loaded mask/checkbox values.
    resetDom({ dq: '16', byteMode: '0' });
    maskEl().value = '768';
    lo().checked = true;
    hi().checked = true;
    updateX8OdtdVisibility(false);
    assert.strictEqual(getX8Field().style.display, 'none');
    assert.strictEqual(getMask(), '768');
    assert.strictEqual(lo().checked, true);
    assert.strictEqual(hi().checked, true);

    // Interactive x16 transition clears bits 8/9 and unchecks both boxes.
    updateX8OdtdVisibility(true);
    assert.strictEqual(getX8Field().style.display, 'none');
    assert.strictEqual(getMask(), '0');
    assert.strictEqual(lo().checked, false);
    assert.strictEqual(hi().checked, false);

    // Clearing only bits 8/9 leaves the other 11 mask bits intact.
    maskEl().value = '8191';
    lo().checked = true;
    hi().checked = true;
    updateX8OdtdVisibility(true);
    assert.strictEqual(getMask(), String(8191 & ~(1 << 8) & ~(1 << 9)));
    assert.strictEqual(lo().checked, false);
    assert.strictEqual(hi().checked, false);

    // onDqWidthChange(16) forces byte-mode 0 and performs the clearing path;
    // switching back to x8 shows the field but does not restore cleared bits.
    resetDom({ dq: '8', byteMode: '1' });
    maskEl().value = '768';
    lo().checked = true;
    hi().checked = true;
    dqEl().value = '16';
    onDqWidthChange();
    assert.strictEqual(bmEl().value, '0');
    assert.strictEqual(getX8Field().style.display, 'none');
    assert.strictEqual(getMask(), '0');
    assert.strictEqual(lo().checked, false);
    assert.strictEqual(hi().checked, false);
    dqEl().value = '8';
    onDqWidthChange();
    assert.strictEqual(bmEl().value, '1');
    assert.strictEqual(getX8Field().style.display, '');
    assert.strictEqual(getMask(), '0');
    assert.strictEqual(lo().checked, false);
    assert.strictEqual(hi().checked, false);

    // onByteModeChange(false) also clears; onByteModeChange(true) shows.
    resetDom({ dq: '8', byteMode: '1' });
    maskEl().value = '768';
    lo().checked = true;
    hi().checked = true;
    bmEl().value = '0';
    onByteModeChange();
    assert.strictEqual(getX8Field().style.display, 'none');
    assert.strictEqual(getMask(), '0');
    assert.strictEqual(lo().checked, false);
    assert.strictEqual(hi().checked, false);
    bmEl().value = '1';
    onByteModeChange();
    assert.strictEqual(getX8Field().style.display, '');
    assert.strictEqual(getMask(), '0');
}

function testOdtDefaultsAndReset() {
    resetDom();
    applyOdtDefaultsForDramType('lpddr5');
    assert.strictEqual(document.querySelector('[name="odt-dq-code"]').value, '5');
    assert.strictEqual(document.querySelector('[name="odt-ca-code"]').value, '2');
    assert.strictEqual(document.querySelector('[name="odt-soc-code"]').value, '6');
    assert.strictEqual(document.querySelector('[name="odt-wck-code"]').value, '5');
    assert.strictEqual(document.querySelector('[name="odt-wck-en"]').checked, true);
    assert.strictEqual(document.querySelector('[name="odt-nt-dq-code"]').value, '3');
    assert.strictEqual(document.querySelector('[name="odt-cs-code"]').value, '0');
    assert.strictEqual(document.querySelector('[name="odt-cs-odt-op"]').checked, true);
    assert.strictEqual(document.querySelector('[name="odt-x8-odtd-lower"]').checked, false);
    assert.strictEqual(document.querySelector('[name="odt-x8-odtd-upper"]').checked, false);
    assert.strictEqual(document.querySelector('[name="odt-lp4-odte-ck"]').checked, true);
    assert.strictEqual(document.querySelector('[name="odt-lp4-odte-cs"]').checked, true);
    assert.strictEqual(document.querySelector('[name="odt-lp4-odtd-ca"]').checked, true);
    assert.strictEqual(getMask(), '0');
    assert.strictEqual(document.getElementById('odt-cs-odt-op-state').textContent, 'Option (1)');

    applyOdtDefaultsForDramType('lpddr4');
    assert.strictEqual(document.querySelector('[name="odt-dq-code"]').value, '3');
    assert.strictEqual(document.querySelector('[name="odt-ca-code"]').value, '2');
    assert.strictEqual(document.querySelector('[name="odt-soc-code"]').value, '4');
    assert.strictEqual(document.querySelector('[name="odt-wck-code"]').value, '0');
    assert.strictEqual(document.querySelector('[name="odt-wck-en"]').checked, false);
    assert.strictEqual(document.querySelector('[name="odt-nt-dq-code"]').value, '0');
    assert.strictEqual(document.querySelector('[name="odt-cs-code"]').value, '0');
    assert.strictEqual(document.querySelector('[name="odt-cs-odt-op"]').checked, false);
    assert.strictEqual(getMask(), '0');
    assert.strictEqual(document.getElementById('odt-cs-odt-op-state').textContent, 'Basic (0)');

    // resetOdtOverrides uses the current DRAM type and returns to mask 0.
    resetDom({ dramType: 'lpddr4' });
    document.getElementById('odt-override-mask').value = '8191';
    resetOdtOverrides();
    assert.strictEqual(getMask(), '0');
    assert.strictEqual(document.querySelector('[name="odt-dq-code"]').value, '3');
    assert.strictEqual(document.querySelector('[name="odt-soc-code"]').value, '4');
}

function testApplyLoadedParams() {
    // Explicit mask 0 is preserved; supplied ODT field stays; missing ODT
    // fields fill from DRAM-type defaults without adding mask bits.
    resetDom({ dramType: 'lpddr5' });
    applyLoadedParams({
        'dram-type': 'lpddr5',
        'odt-override-mask': '0',
        'odt-dq-code': '4',
    });
    assert.strictEqual(getMask(), '0');
    assert.strictEqual(document.querySelector('[name="odt-dq-code"]').value, '4');
    assert.strictEqual(document.querySelector('[name="odt-ca-code"]').value, '2');
    assert.strictEqual(document.querySelector('[name="odt-soc-code"]').value, '6');
    assert.strictEqual(document.querySelector('[name="odt-nt-dq-code"]').value, '3');
    assert.strictEqual(document.querySelector('[name="odt-wck-en"]').checked, true);

    // Absent/empty mask infers only bits for explicitly supplied fields.
    resetDom({ dramType: 'lpddr4' });
    applyLoadedParams({
        'dram-type': 'lpddr4',
        'odt-override-mask': '',
        'odt-dq-code': '4',
        'odt-ca-code': '1',
    });
    assert.strictEqual(getMask(), '3');
    assert.strictEqual(document.querySelector('[name="odt-dq-code"]').value, '4');
    assert.strictEqual(document.querySelector('[name="odt-ca-code"]').value, '1');
    assert.strictEqual(document.querySelector('[name="odt-soc-code"]').value, '4');

    // Loaded x8 JSON with bits 8/9 keeps values and shows the X8 section.
    resetDom({ dramType: 'lpddr5', dq: '8', byteMode: '1' });
    applyLoadedParams({
        'dram-type': 'lpddr5',
        'dq-width': '8',
        'orbit-byte-mode': '1',
        'odt-override-mask': '768',
        'odt-dq-code': '4',
        'odt-x8-odtd-lower': '1',
        'odt-x8-odtd-upper': '1',
    });
    assert.strictEqual(getMask(), '768');
    assert.strictEqual(document.querySelector('[name="odt-x8-odtd-lower"]').checked, true);
    assert.strictEqual(document.querySelector('[name="odt-x8-odtd-upper"]').checked, true);
    assert.strictEqual(getX8Field().style.display, '');
    assert.strictEqual(document.querySelector('[name="odt-dq-code"]').value, '4');

    // Loaded x16 JSON with x8 bits: non-interactive load preserves the loaded
    // mask bits instead of silently rewriting/clearing the value.
    resetDom({ dramType: 'lpddr5', dq: '16', byteMode: '0' });
    applyLoadedParams({
        'dram-type': 'lpddr5',
        'dq-width': '16',
        'orbit-byte-mode': '0',
        'odt-override-mask': '768',
        'odt-x8-odtd-lower': '1',
        'odt-x8-odtd-upper': '1',
    });
    assert.strictEqual(getMask(), '768');
    assert.strictEqual(document.querySelector('[name="odt-x8-odtd-lower"]').checked, true);
    assert.strictEqual(document.querySelector('[name="odt-x8-odtd-upper"]').checked, true);
    assert.strictEqual(getX8Field().style.display, 'none');

    // Missing orbit-byte-mode is derived from dq-width=8, so x8 controls show.
    resetDom({ dramType: 'lpddr5', dq: '16', byteMode: '0' });
    applyLoadedParams({
        'dram-type': 'lpddr5',
        'dq-width': '8',
        'odt-override-mask': '768',
        'odt-x8-odtd-lower': '1',
        'odt-x8-odtd-upper': '1',
    });
    assert.strictEqual(document.querySelector('[name="orbit-byte-mode"]').value, '1');
    assert.strictEqual(getMask(), '768');
    assert.strictEqual(getX8Field().style.display, '');

    // Explicit observed LP4 x8 bits preserve all override fields as loaded.
    resetDom({ dramType: 'lpddr4', dq: '16', byteMode: '0' });
    applyLoadedParams({
        'dram-type': 'lpddr4',
        'dq-width': '16',
        'orbit-byte-mode': '0',
        'odt-override-mask': '8191',
        'odt-dq-code': '4',
        'odt-ca-code': '1',
        'odt-soc-code': '5',
        'odt-wck-code': '2',
        'odt-wck-en': '0',
        'odt-nt-dq-code': '6',
        'odt-cs-code': '2',
        'odt-cs-odt-op': '0',
        'odt-x8-odtd-lower': '1',
        'odt-x8-odtd-upper': '1',
        'odt-lp4-odte-ck': '1',
        'odt-lp4-odte-cs': '1',
        'odt-lp4-odtd-ca': '1',
    });
    assert.strictEqual(getMask(), '8191');
    assert.strictEqual(document.querySelector('[name="odt-dq-code"]').value, '4');
    assert.strictEqual(document.querySelector('[name="odt-ca-code"]').value, '1');
    assert.strictEqual(document.querySelector('[name="odt-soc-code"]').value, '5');
    assert.strictEqual(document.querySelector('[name="odt-wck-code"]').value, '2');
    assert.strictEqual(document.querySelector('[name="odt-wck-en"]').checked, false);
    assert.strictEqual(document.querySelector('[name="odt-nt-dq-code"]').value, '6');
    assert.strictEqual(document.querySelector('[name="odt-cs-code"]').value, '2');
    assert.strictEqual(document.querySelector('[name="odt-cs-odt-op"]').checked, false);
    assert.strictEqual(document.querySelector('[name="odt-x8-odtd-lower"]').checked, true);
    assert.strictEqual(document.querySelector('[name="odt-x8-odtd-upper"]').checked, true);
    // Active-low LP4 switches map loaded raw 1 -> Disabled (1).
    assert.strictEqual(document.querySelector('[name="odt-lp4-odte-ck"]').checked, false);
    assert.strictEqual(document.querySelector('[name="odt-lp4-odte-cs"]').checked, false);
    assert.strictEqual(document.querySelector('[name="odt-lp4-odtd-ca"]').checked, false);
    assert.strictEqual(document.getElementById('odt-lp4-odte-ck-state').textContent,
                       'Disabled (1)');
    assert.strictEqual(document.getElementById('odt-x8-state').textContent,
                       'Lower: Disable (1) · Upper: Disable (1)');
}

function testDataRateAndUnitToggle() {
    resetDom();
    assert.strictEqual(psToMTs(314), 6369);
    assert.strictEqual(psToMTs(0), 0);
    assert.strictEqual(MTsToPs(6400), 313);
    assert.strictEqual(MTsToPs(0), 0);
    assert.strictEqual(formatDataRate(6400), '6400 MT/s');
    assert.strictEqual(formatDataRate(6400, true), '≈ 6400 MT/s');
    assert.strictEqual(formatDataRate(0), '? MT/s');

    // MT/s display converts editable threshold params back to ps on collect;
    // select/read-only fields and periods are not converted.
    resetDom({ timingUnit: 'MTs' });
    document.querySelector('[name="wck-always-on-from"]').readOnly = true;
    document.querySelector('[name="wck-always-on-upto"]').tagName = 'SELECT';
    const params = convertTimingParamsToPs({
        'write-odt-upto': '625',
        'write-lecc-upto': '625',
        'nt-odt-upto': '0',
        'wck-always-on-from': '625',
        'wck-always-on-upto': '625',
        'min-dram-tck': '3200',
        'foo': '123',
        'periods': 'stale',
    });
    assert.strictEqual(params['write-odt-upto'], '3200');
    assert.strictEqual(params['write-lecc-upto'], '3200');
    assert.strictEqual(params['nt-odt-upto'], '0');
    assert.strictEqual(params['wck-always-on-from'], '625');
    assert.strictEqual(params['wck-always-on-upto'], '625');
    assert.strictEqual(params['min-dram-tck'], '625');
    assert.strictEqual(params['foo'], '123');
    assert.strictEqual(params['periods'], '333 418 628 2500');

    // ps display passes canonical ps values through unchanged.
    setTimingUnit('ps');
    const psParams = convertTimingParamsToPs({
        'write-odt-upto': '3200',
        'write-lecc-upto': '3200',
        'min-dram-tck': '625',
        'periods': 'stale',
    });
    assert.strictEqual(psParams['write-odt-upto'], '3200');
    assert.strictEqual(psParams['write-lecc-upto'], '3200');
    assert.strictEqual(psParams['min-dram-tck'], '625');
    assert.strictEqual(psParams['periods'], '333 418 628 2500');

    // ensureTimingUnitPs switches the radio back to ps before a load.
    resetDom({ timingUnit: 'MTs' });
    ensureTimingUnitPs();
    assert.strictEqual(timingRadios.ps.checked, true);
    assert.strictEqual(timingRadios.mt.checked, false);
    assert.strictEqual(timingUnitChangeCalls, 1, 'MT/s mode must trigger conversion handler');
    resetDom({ timingUnit: 'ps' });
    ensureTimingUnitPs();
    assert.strictEqual(timingRadios.ps.checked, true);
    assert.strictEqual(timingUnitChangeCalls, 0, 'ps mode must not trigger handler');
}

function runAllTests() {
    const tests = [
        testPolarityAndStates,
        testMarkOdtOverrideBits,
        testX8VisibilityTransitions,
        testOdtDefaultsAndReset,
        testApplyLoadedParams,
        testDataRateAndUnitToggle,
    ];
    let checks = 0;
    tests.forEach(fn => {
        fn();
        checks++;
    });
    console.log('OK ' + checks + ' GUI ODT/MR JS behavior groups passed');
}

runAllTests();
