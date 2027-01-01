# Detailed Design: Testing and Validation

## 1. Scope

This document summarizes how the repository validates timing generation,
Python/C parity, orbit-config layout, GUI/Web behavior, frequency-plan rules,
firmware parsing/replacement, and static GitHub Pages mode.

The active test suite lives under `tests/` and uses `unittest` style; it can be
run with `python3 -m unittest` (and `pytest` if installed).

## 2. Test Layers

### 2.1 Timing Generation and JEDEC/Golden Validation

Files:

- `tests/test_timing_lpddr4.py`
- `tests/test_timing_lpddr5.py`
- `tests/test_jedec_limits.py`
- `tests/test_timing_report.py`
- `tests/test_golden_refs.py`
- `tests/test_orbit_tables_gen.py`
- `tests/test_config_loader.py`

Purpose:

- verify LPDDR4/LPDDR5 timing calculations and golden SHA256 references
- validate conservative JEDEC limits and generated timing reports
- validate orbit lookup/rate tables and config loading
- validate generated container/helper headers where applicable

### 2.2 Struct Layout and Python/C Parity

Files:

- `tests/test_struct_layout.py` + `tests/test_struct_layout.sh`
- `tests/test_c_python_parity.py`
- `tests/test_build_scp_parity.py`
- `tests/test_original_toolchain_compare.py`
- `tests/test_ddr_config_init.py`
- `tests/test_container_header.py`
- `tests/test_orbit_field_registry.py`

Purpose:

- compile `arise2_omc.h` and compare every field offset against Python
- verify Python/C orbit-config generation is byte-identical
- compare against the frozen legacy oracle (`tests/fixtures/legacy_toolchain.tar.gz`)
  and SCP build assembly, including dual-contract legacy and standalone invocations
- validate defaults/overrides/topology/capacity parameterization and registry
  stability
- `tests/test_odt_mr_matrix.py`: 13-bit ODT/MR override matrix for LP4/LP5
  (individual/combined serialization, mask/default fill semantics, CLI/JSON
  validation, active-low fields, C-path rejection of Python-only overrides,
  `mr_config_gen.h`/`orbit_init_gen.h` emission, GUI analysis of generated tables)

### 2.3 Binary Parsing and Timing-Table Field Comparison

Files:

- `tests/test_timing_parse_compare.py`
- `tests/test_gui_matrix.py`
- `tests/test_timing_parse_compare.py` / `tools/compare_timing_parse.py`

Purpose:

- compare every `timing_param` field against an independent ctypes parser
- parse generated/reference LP4/LP5 binaries and identify DRAM type/channel from
  orbit content (never file size)
- cover density arrays, threshold flags and auto-identification matrix

### 2.4 GUI Validation, Parameter Coverage and Frequency Plan

Files:

- `tests/test_gui_validation.py`
- `tests/test_ui_roundtrip.py`
- `tests/test_ui_param_coverage.py`
- `tests/test_frequency_plan.py`
- `tests/test_gui_server.py`
- `tests/test_docs_render.py`

Purpose:

- verify HTML field ranges/tooltips, validation coverage and unit-toggle list
- classify every form control for round-trip behavior (completeness gate)
- execute every UI parameter/select option/threshold and dynamic Periods slot
- validate fixed-point frequency supports, presets, Periods conversion,
  supported-list/PLL/rate-map checks and `--min-dram-tck`
- exercise real HTTP server endpoints (`/api/generate`, `/api/analyze-upload`,
  `/preview-cmd`, docs routes, public-mode 403 behavior, legacy path endpoints)

The UI uses **MT/s** display with canonical ps internal/JSON/API values;
tests assert the MT/s conversion helpers, unit conversion list and canonical
payload conversion (`convertTimingParamsToPs`). `test_ddr_config_init` /
`test_gui_validation` also cover the 0..7 PHY ODT range, backend/CLI
rejection of out-of-range values, HTML default sync with `ddr_config_init`,
and browser smoke covers the main-tCK training gate and MR/ODT help text.
Additional coverage includes the DQ Width <-> Byte Mode linkage (UI auto-sync
and mismatch rejection at UI/API/CLI/C-template level), `mrr_byte_lane` /
`byte_lane_inversion` 0..0xFF validation and round-trip, MR ODT Codes mask-0/partial-mask semantics and CLI/UI round-trip, and rich-document
HTML rendering.

Executable front-end JS behavior:

- `tests/test_ui_js_behavior.py` + `tests/js/odt_ui_harness.js` extract the
  real ODT/MR/reset/load/MT-s toggle blocks from `templates/gui.html` and run
  them in Node with a minimal DOM stub (skips cleanly if Node is unavailable).
  Covers active-low `Enabled (0)`/`Disabled (1)` mapping, `markOdtOverride`
  mask bits/highlights, X8 ODTD visibility and clearing bits 8/9 when
  interactively switched to x16, loaded JSON/binary mask preservation
  (including explicit `mask=0`), LP4/LP5 defaults and `resetOdtOverrides`,
  and MT/s conversions unit-toggle behavior.

### 2.5 Firmware Image Parsing and Replacement

Files:

- `tests/test_firmware_image.py`
- `tests/test_real_firmware_artifacts.py`
- `tests/test_firmware_odt_static.py`

Purpose:

- synthetic raw/FWPK/FIP/FWU_FIP/GPU flash builders and malformed TOC cases
- content auto-detection order (FIP/FWU_FIP → FWPK → GPU flash → raw)
- GPU `0x7000`/`0x12000` probing and runtime-parser marker warnings
- same-size replacement, outside-target zero-byte proof, re-parse verification
- compatibility checks for DRAM type/channel/runtime topology/capacity bounds
- CLI and GUI/API replacement flows, no-op/force/overwrite safety
- real built artifacts (`test_real_firmware_artifacts.py`): parses SCP raw
  LP4/LP5 tables, packed FWPK table, `fwu_fip.bin`/`fwp_fip.bin`/`fip.bin`,
  and GPU flash/table through `gui.analyze_binary_file`/`analyze_timing_data`;
  mutates all 13 ODT override fields (mask `0x1FFF`) plus MR-like orbit fields,
  replaces through `firmware_image.replace_timing_in_bytes`, proves only target
  bytes changed, and reparses/analyzes the result. Skips cleanly when real
  artifacts are absent; paths can be overridden with `ARISE2_BUILD_BIN_DIRS`
  (defaults search the fresh build root and `arise2/out/Arise2-chip/bin`).
- static firmware cross-checks (`test_firmware_odt_static.py`): compares
  SCP/GPU `arise2_omc.h` override constants to `orbit_field_registry`, checks
  `orbit_init.c` consumes all 13 bits with MR mappings and fallback to
  compile-time defaults, checks `sphy_v9r8_functions.c` CBT consumption of
  NT_DQ/WCK/WCK_EN, checks `mr_config_gen.h` include chain, and documents the
  current MR macro state (`LPDDR4_WDQS_CTRL_MODE` unused;
  `LPDDR5_ENHANCED_NT_ODT` MR0 check commented out). Skips cleanly when
  sibling checkouts are absent; select them with `ARISE2_SCP_FIRMWARE` /
  `ARISE2_GPU_FIRMWARE`.

### 2.6 Static Site / Browser API

Files:

- `tests/test_web_browser_api.py`
- `deploy/build_pages.py`
- `web/browser_bridge.js`
- `web_browser_api.py`

Purpose:

- build a self-contained static site (`index.html`, `browser-bridge.js`, `py/`,
  `docs/`, `vendor/pyodide/`)
- verify browser API generate/analyze/replace behavior and reject invalid paths
- ensure customer docs are copied into `_site/docs/` as both raw `.md` and styled rendered `.html`
- verify Markdown rendering (tables, lists, quotes, code, escaping, `.md`->`.html` links, default styling) via `test_docs_render`
- manual/headless browser smoke tests exercise the same static build (LP4/LP5
  frequency selection, MT/s↔ps toggle, JSON load warnings, Pyodide generation,
  analysis and firmware replacement downloads)

## 3. Running the Tests

```bash
cd /home/se/git/ddr_timingtable_gen_tool

# Full suite
make test
# or:
python3 -m unittest discover -s tests -p 'test_*.py' -v

# Focused groups
python3 -m unittest tests.test_frequency_plan -v
python3 -m unittest tests.test_gui_validation tests.test_ui_roundtrip tests.test_ui_param_coverage -v
python3 -m unittest tests.test_ui_js_behavior -v
python3 -m unittest tests.test_gui_matrix tests.test_gui_server -v
python3 -m unittest tests.test_web_browser_api -v
python3 -m unittest tests.test_firmware_image -v
python3 -m unittest tests.test_real_firmware_artifacts tests.test_firmware_odt_static -v
python3 -m unittest tests.test_odt_mr_matrix -v
python3 -m unittest tests.test_timing_parse_compare tests.test_c_python_parity tests.test_build_scp_parity tests.test_original_toolchain_compare -v
./tests/test_struct_layout.sh
```

Optional environment overrides for environment-dependent artifact tests:

- `ARISE2_BUILD_BIN_DIRS` (`os.pathsep`-separated) for
  `test_real_firmware_artifacts.py`
- `ARISE2_BUILD_OUT_DIRS` for generated `mr_config_gen.h` checks in
  `test_firmware_odt_static.py`
- `ARISE2_SCP_FIRMWARE` / `ARISE2_GPU_FIRMWARE` for firmware static checks

Refresh golden references only after an intentional numerical/layout change:

```bash
python3 tools/refresh_golden_refs.py
```

## 4. Runtime Assumptions and Known Caveats

- Tests assume execution from the repository root and write temporary/generated
  files in the root or temp directories as designed.
- `tests/test_struct_layout.py` / `.sh` require a C compiler and the local
  `arise2_omc.h` header.
- `tests/test_gui_matrix.test_original_repo_4k_images_auto_identify` reads
  `/home/se/git/arise2/out/Arise2-chip/bin/ddr_timing_table_lpddr{4,5}.bin`
  and expects default 2ch artifacts; if the last build produced 1ch/low-capacity
  artifacts, rebuild default 2ch outputs first.
- `tests/test_ui_js_behavior.py` invokes `node` (v10+; the harness rewrites the
  single optional-chaining expression in `convertTimingParamsToPs` for older
  Node) and skips when Node is unavailable.
- `tests/test_real_firmware_artifacts.py` and `tests/test_firmware_odt_static.py`
  skip cleanly when real build outputs or sibling firmware checkouts are
  absent; they are not required to pass offline from a clean generator-only
  checkout. The full offline suite passes in the current workspace with these
  artifacts present (235 tests at the time of writing); environment-dependent
  tests that locate `out/` artifacts still depend on the last firmware build.
- `tests/test_original_toolchain_compare.py` extracts the frozen legacy oracle
  fixture and verifies legacy-generator byte parity without requiring the
  original toolchain checkout.
- GUI/static tests may run headless Firefox; browser-side code can be verified
  with a local static server and injected probe against the built `_site/`
  without touching hardware.

## 5. Validation Strategy by Artifact

| Artifact | How it is validated |
| --- | --- |
| `ddr_timing_table.bin` | direct byte comparison, size checks, parser checks, golden refs |
| timing-entry layout | independent ctypes parser comparison and offset validation |
| `orbit_config` layout | Python/C/original-toolchain byte comparisons and struct-offset diffs |
| Frequency plan | `test_frequency_plan` + GUI/API generation validation |
| GUI form mapping | generate/analyze round-trip, parameter coverage and control classification |
| Static Pages build | `test_web_browser_api` + local headless-browser smoke against built `_site/` |
| Firmware replacement | `test_firmware_image` (synthetic content detection, compatibility, byte invariants) + `test_real_firmware_artifacts` (real SCP/GPU parse/replace/reparse) |
| ODT/MR behavior | `test_odt_mr_matrix` (13-bit serialization/CLI/JSON/C-path) + `test_ui_js_behavior` (real GUI JS) + `test_firmware_odt_static` (firmware consumption) |
| Generator contracts | `test_c_python_parity`, `test_build_scp_parity`, `test_original_toolchain_compare`, `test_odt_mr_matrix` (legacy vs standalone) |

## 6. Current Gaps

- No CI job yet runs the full headless-browser UI suite on every push.
- Some legacy/static HTML checks rely on string assertions in addition to
  executable tests.
- Full-board hardware validation remains a separate workflow (see
  `docs/runtime-ddr-config-changes.md` and the board-test records); offline tests
  cannot prove runtime firmware behavior on real hardware.
