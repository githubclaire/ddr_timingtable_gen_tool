# Detailed Design: GUI, Static Web and Binary Analysis

## 1. Scope

This document covers the browser UI, local/public server API, static
GitHub Pages mode, and reverse analysis / firmware replacement flows.

Primary files:

- `gui.py`
- `web_browser_api.py`
- `web/browser_bridge.js`
- `deploy/build_pages.py`
- `templates/gui.html`
- `firmware_image.py`
- `ddr_image_tool.py`
- `freq_plan.py`

## 2. Backend Design

The backend deliberately uses only the Python standard library:

- `http.server` / `socketserver`
- `subprocess`
- `json`, `struct`, `base64`, `tempfile`

There is no mandatory web framework such as Flask.

### 2.1 Local / Server Mode (`gui.py`)

`gui.py` serves the single-page UI and provides both legacy path APIs and
browser-safe upload/download APIs. The public deployment uses
`DDR_GUI_PUBLIC=1`, which disables filesystem path browsing and returns HTTP
403 for legacy path endpoints.

### 2.2 Static Mode (`web_browser_api.py` + `web/browser_bridge.js`)

`deploy/build_pages.py` builds a self-contained `_site/`:

```text
_site/
├── index.html
├── browser-bridge.js
├── py/                  # root Python modules + gen_timing_params + manifest
├── docs/                # customer guides
└── vendor/pyodide/      # pinned Pyodide 0.26.4 assets
```

Inside the browser, `browser-bridge.js` intercepts `/api/*`, `/preview-cmd`
and `/api/config` requests and dispatches them to `web_browser_api.py` running
inside Pyodide. Generation uses the Python orbit-config path
(`--orbit-config-use-python`); analysis/replacement uses pure Python
`gui.analyze_binary_data` + `firmware_image.py`. Uploaded files stay in browser
memory; results are downloaded via Blob URLs. No runtime third-party CDN is
used (Pyodide assets are same-origin under `vendor/pyodide/`).

## 3. HTTP Endpoints

### 3.1 Browser-Safe Endpoints (Available in Public and Static Modes)

| Endpoint | Method | Role |
| --- | --- | --- |
| `/` | GET | Serves the single-page HTML UI from `templates/gui.html`. |
| `/healthz` | GET | Health check JSON (local/public service). |
| `/api/config` | GET | Runtime config: public/static mode, limits, version. |
| `/preview-cmd` | POST | Returns the CLI command preview for current form values. |
| `/api/generate` | POST | Validates frequency plan/fields, generates 4 KiB timing table in an isolated temp workdir, returns base64 + metadata. |
| `/api/analyze-upload` | POST | Base64 upload; detects raw/FWPK/FIP/FWU_FIP/GPU flash, parses timing entries + orbit config, returns JSON. |
| `/api/replace-upload` | POST | Base64 input firmware + new timing table; validates and returns replacement report + output base64. |
| `/docs/*.html` / `/docs/*.md` | GET | Serves customer guides rendered as styled HTML via `docs_render.py` (`customer-frequency-plan-guide`, `firmware-timing-replace-guide`, `training-odt-constraints`). |

### 3.2 Legacy Local-Only Endpoints

Available only when the server is not in public mode; return HTTP 403 under
`DDR_GUI_PUBLIC=1`:

| Endpoint | Method | Role |
| --- | --- | --- |
| `/generate` | POST | Legacy local generate endpoint. |
| `/analyze` | POST | Reads a server-side file path and parses it. |
| `/replace-timing` | POST | Legacy path-based replacement endpoint. |
| `/browse`, `/save-json`, `/load-json-path` | POST | Server-side filesystem dialogs/helpers. |

Public mode route allowlist/403 behavior is covered by `tests/test_gui_server.py`.

## 4. Frontend Design

`templates/gui.html` is a single-file UI that combines layout/styling, form
controls, client-side validation, unit conversion, JSON save/load, analysis
inspector and replacement modal.

Main sections/cards:

- DRAM type override and Basic / Pipe / Timing Thresholds
- Frequency Plan (fixed-point dropdowns and derived Periods / Data Rates)
- Advanced / Debug Frequency Options (collapsed by default)
- Memory Topology (Freq Level presets, density, ranks, channels, capacity)
- LPDDR4 / LPDDR5 options, training and power-management options
- `Load / Analyze Image...` and `Replace Timing in Firmware...` actions
- Inspector tab with source metadata, timing entries and orbit fields

### 4.1 Units and Conversion

- **Main Frequency** and **DFS Levels** are constrained `<select>` dropdowns
  showing fixed supported points in **MT/s (Gbps)** plus internal tCK/tWCK ps
  reference in the option label.
- **Periods / Data Rates** is auto-derived read-only from Main + active DFS
  (plus optional debug-only extra rows); it displays MT/s/Gbps prominently and
  LP5 `tWCK → tCK (ratio)` / LP4 `tCK` ps in small text.
- Timing Thresholds has a `ps ↔ MT/s` radio toggle. The conversion formula is
  `MT/s = 2,000,000 / period_ps`, `Gbps = MT/s / 1000` (period is LP5 tWCK or
  LP4 tCK; LP5 WCK ratio/internal tCK are handled by the tool).
  - In ps mode, each editable threshold field shows a dual readout in MT/s/Gbps.
  - In MT/s mode, fields and unit labels switch to MT/s and show the ps readout.
  - Fixed dropdowns and auto-derived Periods always keep ps values internally.
- JSON/API/generator payloads are always canonical **ps**:
  `convertTimingParamsToPs()` converts MT/s threshold fields before saving JSON
  or POSTing generation requests; `timing-unit` is not stored in JSON.
- Loading JSON or analyzing a binary supplies canonical ps values;
  `ensureTimingUnitPs()` switches the display back to ps first so incoming ps
  values are never misinterpreted as MT/s.
- Training/ODT/MR validation and help:
  - `orbit-phy-odt` is constrained to 0..7 (3-bit PHY ODT code); all numeric
    fields are validated on blur and again on Generate (`validateTimingRanges`,
    including collapsed cards), with field-level error messages created by
    `ensureFieldErrorSpans()`. Backend validation lives in
    `orbit_field_registry.validate_orbit_values()` + `ddr_config_init()` +
    `gen_timing_params` (CLI/config/JSON overrides).
  - `applyTrainingConstraints()` mirrors firmware main-tCK gates for
    `command_bus_training` / `ca_vref_training` (LP4 469..938 ps; LP5 tWCK
    <=363 ps), warning on `initial_training=0`; it auto-disables/clears
    ineligible checkboxes and restores user intent when main tCK becomes valid.
  - Field tooltips, the PHY ODT help panel and the `Field Guide` modal
    (`#mrOdtGuide`) list ODT/MR definitions (MR17/MR11/MR22/MR3/MR18/MR10, MR ODT Codes overrides with default mask 0 and enable linkage,
    ZQ_CON6 DS0/1_TERM etc.). Full details: `docs/training-odt-constraints.md`.
  - Customer docs are rendered by `docs_render.py` into styled standalone HTML
    (font sizes/colors, responsive tables, TOC, navigation, code blocks) for
    both local server and static GitHub Pages; raw `.md` files are retained as
    source/download copies. Defaults for temp sensing / periodic training /
    self-refresh thresholds are synced with effective code values
    (`periodic_training_period` UI default = 32928 = 164000 & 0xffff).
  - DQ Width <-> Byte Mode linkage: changing DQ Width updates Byte Mode
    (`dq_width==8` -> x8/1, other widths -> x16/0) and resets the default MRR
    byte lane; mismatched values (manual edit or loaded JSON/binary) show an
    inline error and block Generate; backend/CLI/C template reject mismatches.
  - Board swap fields: `mrr-byte-lane` and `byte-lane-inversion` are visible
    0..0xFF uppercase/lowercase hex or decimal inputs with field-level
    validation; UI fills defaults from DQ width and `0x00`.
- Frequency selection cannot be arbitrary: `freq_plan.py` and the matching
  frontend validation enforce supported points, exact Periods conversion,
  Main/DFS ordering/continuity/uniqueness and maximum 4 active points.
  Unsupported/inconsistent loaded JSON/binary values keep their original values,
  display warnings and require re-selection before generation.

### 4.2 Analyze and Replace UI

- `Load / Analyze Image...` reads the selected file as base64/binary, calls
  `/api/analyze-upload`, fills form fields, renders source info and displays
  timing entries (heading shows MT/s/Gbps and t_ck) and orbit fields.
- `Replace Timing in Firmware...` opens a modal with firmware input, new timing
  table input, optional target table (`Auto / default`, `lpddr4`, `lpddr5`),
  output filename, diagnostic `allow_incompatible` and `force` checkboxes.
- The modal displays detection summary/warnings/errors from the replacement
  report and downloads the resulting firmware via browser Blob (input file is
  never overwritten).
- The modal links to `docs/firmware-timing-replace-guide.html`; the Frequency
  Plan card links to `docs/customer-frequency-plan-guide.html`.

## 5. Generate Flow

### 5.1 Frontend

`generate()`:

1. validates required fields and `validateTimingRanges()`
2. validates the fixed-point frequency plan (mirrors `freq_plan.py`, rejects
   loaded values still needing re-selection)
3. collects form fields/checkboxes and auto-derived Periods
4. converts MT/s threshold inputs back to canonical ps via
   `convertTimingParamsToPs()`
5. POSTs JSON to `/api/generate` and shows generated table in Inspector/download
6. also requests `/preview-cmd` to display the equivalent CLI command

### 5.2 Backend

`build_generate_cmd()` / `web_browser_api.py`:

1. parses and validates frequency parameters (`freq_plan.py`)
2. writes `orbit_config_override.json` in an isolated temporary directory
3. builds a `gen_timing_params` argument list with
   `--orbit-config-json` + `--orbit-config-use-python`
4. runs generation (subprocess in server mode; direct Python call/CLI-equivalent
   in Pyodide static mode)
5. returns JSON with base64 timing table, size, MD5 and message/log

The GUI reuses the CLI as the integration boundary, keeping browser and CLI
behavior aligned while avoiding duplicated timing math.

## 6. Analyze Flow

### 6.1 Content Detection

`firmware_image.load_timing_source()` detects input by content, never by
filename/extension:

1. `DDRT` magic → unsupported error
2. FIP magic `0xAA640001` → parse TOC:
   - locate exactly one `UUID_MEM_TIMING_BINARY` (`scp-timing`) entry
   - classify as `fwu_fip` when FWU-specific UUIDs exist, else `fip`
   - nested payload may be FWPK (`lpddr4`/`lpddr5` table selection) or raw
3. FWPK magic `0x4657504B` → standalone multi-table container
4. `_probe_gpu_flash()` → checks `0x7000` (`gpu_ramfw`) then `0x12000`
   (`gpu_onestage`) 4 KiB slot; requires non-zero block, successful
   `gui.analyze_timing_data()`, `orbit_available=true` and at least one timing
   entry; checks runtime parser markers for warning status
5. Otherwise raw timing table if at least 32 bytes

### 6.2 Timing Entry Parsing

`parse_timing_entries(data, dram_type)`:

- selects entry size (`0x128` LP4 / `0x15C` LP5)
- reads selected density from orbit config when available
- selects density-indexed values from each entry's own density arrays
- scans entries and filters invalid ones
- returns per-entry timing fields, density-dependent values, density and
  display period (LP5 binary stores internal tCK; GUI shows tWCK after
  dividing by `wck_ratio`)

### 6.3 Orbit-Config Parsing

`analyze_binary_file()` / `analyze_binary_data()` also parse the orbit prefix
using offsets derived from the DRAM type/channel layout and build grouped JSON
sections:

- `basic`
- `pipe`
- `timing`
- `timing_entries`
- `orbit` (including `available`, `freq_level`, `lp5_freq_set`, `chip`, etc.)

Not every original generation parameter is recoverable from the binary, so the
response includes a `non_parseable_fields` list. DRAM type/channel inference
uses orbit content rather than file size.

## 7. Replacement Flow

`firmware_image.replace_timing_in_bytes()`:

1. detects/loads source firmware via `load_timing_source()` (raw timing table
   is rejected as replacement input)
2. requires exact target slot size (GPU always 4096 bytes)
3. runs compatibility checks (`validate_timing_compatibility`):
   - reject DRAM type/channel mismatch and invalid runtime topology
   - allow same-type/channel runtime capacity/OMC/region/rank/density changes
     as warned changes requiring board validation
   - report field changes; `allow_incompatible` is diagnostic only
4. writes only the target range into a copy and byte-diffs input/output to
   prove zero changes outside target (handles truncated ranges with full scan)
5. re-parses output to confirm target equals new table and size is unchanged
6. returns report with `container_kind` (`fip`/`fwu_fip`/`fwpk_container`/
   `gpu_flash`), GPU layout/timing offset, hashes, changed ranges and warnings

See `docs/firmware-timing-replace-guide.md` for customer-facing field/error
documentation.

## 8. Design Characteristics

### 8.1 Strengths

- Very small dependency footprint; works locally, on a server, or fully static
  on GitHub Pages via Pyodide
- UI stays close to actual CLI behavior and uses one frequency-plan validator
- Firmware analysis/replacement shares the same backend between local server,
  static mode and CLI
- Reverse analysis is built into the same tool, useful for bring-up/debugging

### 8.2 Current Constraints

- Legacy server generation shells out to `gen_timing_params`; static mode uses
  the Python-only orbit path directly
- Binary parsing still duplicates some layout knowledge and reconstructs some
  fields heuristically
- Some original form inputs cannot be recovered from a binary, so analyzer
  output mixes parsed values and defaults
- Replacement compatibility checks cover DRAM/channel/topology but are not a
  full replacement for complete timing/JEDEC/frequency-plan semantic
  validation on the firmware side
