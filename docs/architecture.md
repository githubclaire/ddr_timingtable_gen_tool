# Architecture

## 1. System Purpose

This repository generates and validates DDR configuration images for Glenfly
Orbit memory controllers and the SPHY-V9R8 PHY, and provides browser/CLI tools
to inspect and replace timing tables in firmware images.

The main product is a **4096-byte (4 KiB)** `ddr_timing_table.bin` containing:

- Timing entries at offset `0x0000` (`0x000..0x7FF`; LP4 entry `0x128`,
  LP5 entry `0x15C`; up to 4 active frequency points stored in orbit config)
- `orbit_config` prefix at offset `0x0800` (1ch: 388 bytes `0x184`, 2ch:
  436 bytes `0x1b4`; remaining bytes zero-filled)
- File size is always 4096 bytes and cannot identify DRAM type/channel.

Supported variants and workflows:

- LPDDR4 and LPDDR5; single-channel and dual-channel orbit-config layouts
- Python orbit-config path and C reference path (byte-identical target)
- Fixed-point frequency plan validation (`freq_plan.py`) shared by CLI, GUI,
  Web API and JSON flows
- Customer-facing MT/s frequency UI with canonical ps payloads
- Local HTTP GUI (`gui.py`) and static pure-browser GitHub Pages build
  (`web_browser_api.py` + `web/browser_bridge.js` + Pyodide)
- Generation, binary analysis, JSON import/export and firmware timing-table
  replacement for SoC FIP/FWU_FIP/FWPK and GPU full flash images

## 2. Main Entry Points

| Entry point | Role |
| --- | --- |
| `gen_timing_params` | Main CLI. Validates frequency plan, computes timing entries, writes helper headers/C output, creates `orbit_config` and the 4 KiB timing table. |
| `gen_ddr_config` | Wrapper that compiles and runs the C reference orbit-config generator. |
| `gui.py` | Local/public HTTP server: serves `templates/gui.html`, `/api/*` browser upload/download endpoints, docs, generation/analyze/replace orchestration. |
| `web_browser_api.py` | Pure-browser API used by the static GitHub Pages build (runs in Pyodide). |
| `deploy/build_pages.py` | Builds self-contained `_site/` (`index.html`, `browser-bridge.js`, `py/`, `docs/`, `vendor/pyodide/`). |
| `ddr_image_tool.py` | CLI `parse` / `extract` / `replace` for raw timing tables, FWPK, FIP/FWU_FIP and GPU full flash images. |
| `firmware_image.py` | Content-based image detection, FIP/FWPK parsing, compatibility checks and byte-preserving replacement. |

### 2.1 Generator CLI Contracts

`gen_timing_params` and `gen_ddr_config` accept two contracts so the same
runtime files can serve both the SCP/GPU firmware build scripts and standalone
debugging:

- **Standalone**: `gen_timing_params [options] periods...` has no leading
  positionals and writes the full 4 KiB `ddr_timing_table.bin` plus
  `orbit_timing_params.c` (default), `orbit_init_gen.h`, and `mr_config_gen.h`.
  `gen_ddr_config <macro_ddr_type> <macro_two_channel> [options]` updates
  `ddr_timing_table.bin` in place at `0x800` (the existing timing table must be
  `<= 0x800` bytes) and truncates to 4096 bytes.
- **Legacy build**: two leading `0/1` tokens on `gen_timing_params` encode
  `<machine_mode> <use_release_timing>`. It writes `timing_table.bin` and
  helper headers (default output `orbit_timing_params.h`); with
  `use_release_timing=1` it parses `release/<dram_type>_timing_params.h` and
  writes only `timing_table.bin`. `gen_ddr_config` takes six positionals
  `<machine_mode> <use_release_config> <macro_ddr_type> <macro_two_channel>
  <macro_freq_level> <macro_default_ch>` and writes `ddr_config.bin` (the
  orbit prefix only) for the build to merge with `timing_table.bin`.
- Legacy mode stages generated `orbit_init_gen.h`/`mr_config_gen.h` in a
  temporary include directory ahead of the firmware or release include paths,
  preserving legacy `include/`/`release/` header behavior. `DDR_TYPE == 2`
  selects LPDDR4 and every other value selects LPDDR5.
- On the C orbit path, custom ODT/MRR/lane overrides, non-preset
  `--dram-tck`, and `--orbit-config-json` are rejected; the Python path
  (`--orbit-config-use-python`) is required for those.

## 3. High-Level Component Model

### 3.1 Timing Generation Subsystem

- `gen_timing_params`
- `timing.py`
- `dram_config.py`
- `lpddr4_config.py`
- `lpddr5_config.py`
- `phy_config.py`
- `sphy_v9r8_config.py`
- `orbit_defines.py`
- `freq_plan.py`: fixed supported frequency points, presets and cross-field
  frequency-plan validation (single source for CLI/GUI/Web API).

This subsystem converts user parameters into packed timing-table entries.

### 3.2 Orbit-Config Subsystem

- `orbit_config.py` (ctypes schema)
- `ddr_config_init.py`
- `ddr_config.h.template`
- `ddr_config_bin.c`
- `gen_ddr_config`
- `arise2_omc.h`
- `arise2_config.h`

This subsystem builds the `orbit_config` structure serialized at offset `0x800`
(prefix through the appended ODT override tail immediately before `prbs_result`; runtime `prbs_result`/`train_result` omitted; default ODT tail is all zero = `mr_config.h` defaults).

### 3.3 GUI, Static Web and Binary Analysis Subsystem

- `gui.py`
- `templates/gui.html`
- `docs_render.py`: stdlib Markdown-to-styled-HTML renderer for customer docs
- `web/browser_bridge.js`
- `web_browser_api.py`
- `deploy/build_pages.py`

`templates/gui.html` is shared by both the local/public server and the static
GitHub Pages build. In static mode, `browser_bridge.js` intercepts `/api/*` and
`/preview-cmd` and runs the same Python modules inside Pyodide; customer files
remain in browser memory/local downloads.

### 3.4 Firmware Image Replacement Subsystem

- `firmware_image.py`
- `ddr_image_tool.py`
- GUI `Replace Timing in Firmware...` modal and `/api/replace-upload`

Detection is content-based (never filename-based):

1. `DDRT` container → rejected as unsupported
2. TF-A FIP magic `0xAA640001` → SoC FIP / FWU_FIP (`scp-timing` UUID entry;
   payload may be nested FWPK or raw)
3. FWPK magic `0x4657504B` → standalone multi-table container
4. Otherwise probe GPU mode full flash: 4 KiB slot at `0x7000` (`gpu_ramfw`) or
   `0x12000` (`gpu_onestage`), validated by `gui.analyze_timing_data()`
5. Otherwise raw timing table (usable for analysis/new-table source, rejected as
   replacement input firmware)

Replacement requires exact slot size, validates DRAM type/channel/runtime
topology compatibility, writes input to a copy, proves zero changed bytes
outside the target slot and re-parses the output. Customer-facing details:
`docs/firmware-timing-replace-guide.md`.

### 3.5 Validation and Reference Assets

- `tests/test_*.py`, `tests/test_struct_layout.sh`
- Ground-truth/golden references and parser comparison tools

This subsystem validates Python/C compatibility, GUI round-trips, parser
correctness, frequency-plan constraints, static-site behavior, firmware image
replacement and parameter coverage. Newer layers include executable JS tests
for the ODT/MR GUI behavior (`tests/test_ui_js_behavior.py` +
`tests/js/odt_ui_harness.js`), a 13-bit ODT/MR serialization/CLI/JSON/C-path
matrix (`tests/test_odt_mr_matrix.py`), real built firmware parse/replace
round-trips (`tests/test_real_firmware_artifacts.py`, skipped when artifacts are
absent), and static cross-checks of SCP/GPU firmware ODT/MR consumption
(`tests/test_firmware_odt_static.py`).

## 4. Runtime Flows

### 4.1 Generation Flow

```text
CLI, GUI or Web API request (canonical ps + internal tCK)
  -> freq_plan validation (supported points, exact Periods match, order/size)
  -> gen_timing_params
     -> parse_args()
     -> GenTimingParam(args)
        -> choose PHY model (sphy_v9r8_config)
        -> choose DRAM model (lpddr4_config or lpddr5_config)
        -> calculate timing entries for each requested period
        -> write orbit_timing_params.c / orbit_init_gen.h / mr_config_gen.h
        -> pack timing entries into ddr_timing_table.bin
        -> generate_orbit_config_bin(args)
           -> Python path: ddr_config_init.generate_orbit_config_binary(...)
           -> C path: gen_ddr_config (2 positionals) -> gcc -> ddr_config_bin.c
  -> 4096-byte timing table returned/downloaded
```

Legacy build invocations detect the two leading `0/1` tokens, write
`timing_table.bin` (plus helper headers), and leave orbit generation to the
separate six-positional `gen_ddr_config` step that produces `ddr_config.bin`;
`use_release_timing=1` skips timing calculation and copies the release header
entries. The C standalone path writes the orbit prefix in place at `0x800` and
truncates to 4096 bytes, while the C legacy path
(`-DDDR_CONFIG_LEGACY_BIN=1`) writes the prefix bytes as `ddr_config.bin`.
The GUI/Web API always uses the Python orbit-config path; JSON overrides are
rejected on the C path with an explicit error. The browser UI shows
frequency points in **MT/s** (`MT/s = 2,000,000 / period_ps`), derives Periods automatically and converts threshold
MT/s input back to canonical ps before JSON save or generation requests.

### 4.2 Local / Server Web Flow

```text
Browser
  -> GET /                     (templates/gui.html)
  -> POST /api/generate        (generate 4 KiB table in isolated temp workdir)
  -> POST /api/analyze-upload  (raw/FWPK/FIP/FWU_FIP/GPU flash analysis)
  -> POST /api/replace-upload  (replace timing table, return output base64 + report)
  -> POST /preview-cmd, GET /api/config, GET /healthz
  -> GET /docs/*.md            (customer guides)
```

In `DDR_GUI_PUBLIC=1` mode, filesystem path endpoints (`/browse`, `/save-json`,
`/load-json-path`, `/analyze`, `/replace-timing`, `/generate`) return HTTP 403;
browser upload/download endpoints are the safe interface.

### 4.3 Static GitHub Pages Flow

```text
deploy/build_pages.py
  -> _site/index.html + browser-bridge.js + py/* + docs/* + vendor/pyodide/*
  -> GitHub Actions deploy-pages.yml publishes gh-pages
Browser
  -> fetches local _site assets, loads Pyodide and py/* modules
  -> /api/* requests bridged to web_browser_api.py in browser
  -> analysis/replacement/generation happens locally; files never upload
```

### 4.4 GUI Analyze and Replace Flows

```text
Analyze:
  upload/select image
  -> firmware_image.load_timing_source / gui.analyze_binary_data
  -> infer DRAM type/channel from orbit content
  -> parse timing entries, orbit prefix and source metadata
  -> display summary/inspector and refill form fields

Replace:
  select firmware + new timing table (+ optional target table/name)
  -> firmware_image.replace_timing_in_bytes
  -> size check + compatibility check + target-only byte write
  -> full-file diff proof (changed bytes only inside target slot)
  -> re-parse output and verify target equals new table
  -> report + downloadable output copy (never overwrites input)
```

## 5. Binary Outputs and Layout

### 5.1 Timing Table Region

- Starts at offset `0x0000`
- Entry size depends on DRAM type because density-array lengths differ:
  - LPDDR4: `0x128` bytes (`296`)
  - LPDDR5: `0x15C` bytes (`348`)
- Each entry contains:
  - frequency and period metadata
  - 21 packed timing words
  - 2 derate words
  - 8 DFI timing words
  - density-dependent timing arrays
  - trailing per-entry flags and latency bytes
- Orbit active frequency points are limited to 4 (`timingtable_size` 1..4),
  stored in the first four entries searched by `orbit_init()/orbit_dfs()`.

### 5.2 Orbit-Config Region

- Starts at offset `0x0800`
- Only the prefix through the ODT override tail (immediately before `prbs_result`) is written: 1ch 388 bytes (`0x184`), 2ch 436 bytes (`0x1b4`); remaining bytes in the 4 KiB image are zero. Default tail is all zero (mask=0), preserving legacy/default bytes.
- Layout varies by DRAM type and channel mode (LPDDR5 fields, channel/rank
  arrays and address base slots).

## 6. Directory and File Roles

### 6.1 Primary Runtime Files

- `gen_timing_params`: main CLI and timing binary writer
- `gui.py`: local/public HTTP server and binary analyzer
- `web_browser_api.py`, `web/browser_bridge.js`, `deploy/build_pages.py`:
  static GitHub Pages pure-browser mode
- `freq_plan.py`: fixed frequency points, presets and validation
- `firmware_image.py`, `ddr_image_tool.py`: image detection/replacement/CLI
- `orbit_config.py`: Python `ctypes` struct factory for orbit-config variants
- `ddr_config_init.py`: Python equivalent of `ddr_config_init`
- `lpddr4_config.py` / `lpddr5_config.py`: DRAM-specific timing rules
- `sphy_v9r8_config.py`: PHY-specific timing behavior

### 6.2 C Reference Path

- `ddr_config.h.template`: templated C implementation of orbit-config initialization
- `ddr_config_bin.c`: writes the C struct into `ddr_timing_table.bin` at `0x800`
  in standalone mode, or writes the prefix bytes as `ddr_config.bin` in legacy
  mode (`-DDDR_CONFIG_LEGACY_BIN=1`)
- `gen_ddr_config`: gcc wrapper accepting the six-positional legacy contract
  or the two-positional standalone contract, staging generated helper headers
  separately for legacy firmware/release includes
- `arise2_omc.h`, `arise2_config.h`: standalone root support headers
  (tracked toolchain `include/`/`release/` headers remain untouched)

### 6.3 Generated Artifacts in the Repo Root

- `ddr_timing_table.bin` (standalone; `timing_table.bin` legacy)
- `ddr_config.bin` (legacy `gen_ddr_config` prefix output)
- `orbit_timing_params.c` (standalone; `orbit_timing_params.h` legacy)
- `orbit_init_gen.h`
- `mr_config_gen.h` (includes `LPDDR4_WDQS_CTRL_MODE` and `LPDDR5_ENHANCED_NT_ODT`)
- `orbit_config_override.json`

### 6.4 Non-Runtime or Historical Material

- `archives/`, old plans/reports/doc/prompt material
- offset/debug helpers and Python 2 compatibility scripts

These files are useful for investigation, but are not part of the core
generation/deployment path.

## 7. Architectural Characteristics

### 7.1 Strengths

- Domain logic is mostly table-driven rather than scattered through conditionals.
- Python and C orbit-config implementations are intentionally kept comparable.
- The GUI is dependency-light: Python standard library on the backend, plain
  HTML/JS on the frontend; the same UI also runs fully client-side via Pyodide.
- The repository contains broad compatibility, regression, parser and web coverage.

### 7.2 Current Tradeoffs

- The codebase is script-oriented rather than package-oriented.
- The timing generator, orbit-config generator, GUI, analyzer and image tools
  still duplicate some schema/offset knowledge.
- File-based integration is simple but produces root-level generated artifacts.
- Reverse parsing is heuristic/offset-driven, not fully schema-driven.
- Full test runs include a few environment-dependent/pre-existing failures
  (see `detailed-design-testing.md`).

## 8. External Dependencies

- Python 3 standard library for the main runtime
- `gcc` for the C reference orbit-config path
- A modern browser for the GUI (and Pyodide 0.26.4 for static mode)
- `python3 -m unittest` for tests (`pytest` is optional if installed)
