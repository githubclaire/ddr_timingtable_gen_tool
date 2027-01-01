# DDR Timing Table Generation Tool

Unified tool for generating DDR timing tables and orbit configuration binaries for Glenfly's Orbit memory controllers and SPHY-V9R8 PHY.

Key documentation:

- [Customer frequency modification guide](docs/customer-frequency-plan-guide.md) — customer-facing MT/s UI, supported fixed frequency points, presets, constraints and valid/invalid examples (Chinese).
- [Firmware timing replacement guide](docs/firmware-timing-replace-guide.md) — SoC FIP/FWU_FIP/FWPK vs GPU full-flash content auto-detection, target slots, validation/report fields and troubleshooting (Chinese).
- [Training / ODT / MR constraints](docs/training-odt-constraints.md) — training option gates, PHY ODT 0..7 range and board overrides, ODT/CA ODT/MR register definitions, unknown-board debug notes and MR-open design (Chinese).
- [Timing table controllable variables and examples](docs/timing-table-variables-and-examples.md) — timing_param / orbit_config fields, CLI/JSON/GUI/replacement examples.
- [Runtime DDR configuration changes and rationale](docs/runtime-ddr-config-changes.md) — runtime capacity / 1ch OMC0/OMC1 changes across SCP/AP/generator, verification results, and GPU-mode port status.
- [Customer customization plan](docs/customer-customization-plan.md) — customer adaptation constraints, implementation details, board-test matrix and risks.
- [Web deployment](docs/web-deployment.md) — static GitHub Pages/Pyodide deployment and local public-mode server operation.

## Features

- **Unified CLI**: Single command generates both timing parameters and orbit configuration
- **Binary Compatibility**: Python and C implementations produce identical output
- **Flexible Configuration**: CLI arguments, JSON overrides, or Python/C implementation choice
- **DRAM Support**: LPDDR4 and LPDDR5 with single/dual channel configurations
- **Dynamic Structs**: Python implementation creates orbit_config classes based on DRAM type

## Quick Start

```bash
# Generate timing table with default orbit config (C implementation)
python3 gen_timing_params --dram-type lpddr4 --densities 8 --phy-name sphy-v9r8 1000

# Use Python implementation with custom parameters
python3 gen_timing_params --dram-type lpddr4 --densities 8 --phy-name sphy-v9r8 \
    --orbit-config-use-python --orbit-rank-interleaving 0 --orbit-num-rank 1 1000

# Use JSON overrides (JSON overrides require the Python orbit path)
python3 gen_timing_params --dram-type lpddr4 --densities 8 --phy-name sphy-v9r8 \
    --orbit-config-use-python --orbit-config-json custom_config.json 1000
```

## Architecture

### Core Components
- `gen_timing_params`: Main unified UI (modified original + orbit config integration)
- `gui.py`: Web-based GUI (runs in browser at http://localhost:5010; public HTTPS/server deployment see `docs/web-deployment.md`)
- `web_browser_api.py` + `web/browser_bridge.js` + `deploy/build_pages.py`: static GitHub Pages pure-browser (Pyodide) build; files stay in the browser
- `docs_render.py`: dependency-free Markdown renderer producing styled HTML docs (font sizes/colors/tables/nav/TOC) for both the HTTP server and static GitHub Pages build
- `orbit_config.py`: Python ctypes implementation of orbit_config struct
- `ddr_config_init.py`: Python implementation of ddr_config_init() 
- `gen_ddr_config`: Original C compiler wrapper
- `ddr_config_bin.c`: C binary generator

### Binary Output
- **Per-DRAM image**: 4096 bytes, matching the SCP build
  - Timing table: offset 0x000..0x7FF (max 6 LP4 / 5 LP5 entries)
  - Orbit config prefix: offset 0x800, length 388 bytes (single) / 436 bytes (dual)
  - Remaining bytes: zero padding to 4 KiB
- **Runtime-only data**: `prbs_result` / `train_result` are not written to the image
- **Config prefix**: ends at `offsetof(struct orbit_config, prbs_result)`, including the appended partial ODT override tail (`odt_override_mask` + 13 uint16 fields; default all zero = firmware `mr_config.h` defaults)

The full `orbit_config` ctypes struct is 3144 bytes (single) / 5944 bytes (dual);
only the configuration prefix is serialized.  The GUI accepts both the 4 KiB SCP
image and older full-struct images, identifying DRAM type/channel from the
orbit prefix content instead of file size.

### Source of truth
The orbit_config layout and defaults track these SCP-firmware headers:

- `product/arise2/module/arise2_omc/include/arise2_omc.h` (struct layout)
- `product/arise2/module/arise2_omc/include/ddr_config.h` (defaults / boot-frequency logic)

`tests/test_struct_layout.sh` compiles the C header and diffs every field offset against `orbit_config.py`, so layout drift is caught automatically. `tests/test_c_python_parity.py` checks the Python and C generators produce byte-identical binaries.

## CLI Parameters

### Generator Contracts (Legacy Build vs Standalone)

The generator supports both the legacy SCP/GPU build contract and the standalone debugging contract:

- **Standalone `gen_timing_params`**: `gen_timing_params [options] periods...` (no leading positionals). Writes a 4 KiB `ddr_timing_table.bin` (timing at `0x000`, orbit prefix at `0x800`), always writes `orbit_init_gen.h` and `mr_config_gen.h`, and defaults `-o/--output` to `orbit_timing_params.c`.
- **Legacy build `gen_timing_params`**: two leading `0/1` tokens select `<machine_mode> <use_release_timing>` (`gen_timing_params 1 0 ...`). Writes `timing_table.bin` (and defaults output to `orbit_timing_params.h`); `use_release_timing=1` reads `release/<dram_type>_timing_params.h` and emits only `timing_table.bin` without orbit-config generation. Legacy orbit density defaults to 16 Gb unless `--orbit-config-density` is given.
- **Standalone `gen_ddr_config`**: `gen_ddr_config <macro_ddr_type> <macro_two_channel> [options]`. Reads existing `ddr_timing_table.bin`, writes the orbit prefix in place at `0x800`, and truncates to 4096 bytes; the timing table must already exist and be `<= 0x800` bytes.
- **Legacy build `gen_ddr_config`**: six positionals `<machine_mode> <use_release_config> <macro_ddr_type> <macro_two_channel> <macro_freq_level> <macro_default_ch>`. Writes `ddr_config.bin` (orbit prefix only) for the build script to combine with `timing_table.bin`; `use_release_config=1` resolves static `include/` and `release/` headers, while `use_release_config=0` resolves the SCP/GPU firmware headers. Generated `orbit_init_gen.h`/`mr_config_gen.h` are staged in a temporary include directory so standalone support headers cannot shadow firmware headers.
- `DDR_TYPE == 2` selects LPDDR4 and all other values select LPDDR5 (`arise2_omc.h`), so legacy `1`/`2` and standalone `5`/`2` macro values are both compatible.
- On the C orbit path, custom `--orbit-odt-*`, `--orbit-mrr-byte-lane`, `--orbit-byte-lane-inversion`, non-preset `--dram-tck`, and `--orbit-config-json` are rejected; use `--orbit-config-use-python` for those. `--orbit-config-json` is never silently ignored.

### Timing Parameters (Original)
All original `gen_timing_params` arguments supported:
- `--dram-type`: LPDDR4 or LPDDR5
- `--densities`: List of target densities (Gb)
- `--phy-name`: PHY name (e.g., sphy-v9r8)
- `--periods`: Target tCK/tWCK values (ps)
- Plus timing feature flags, LPDDR4/5 options, etc.

### Orbit Configuration (New)
- `--two-channel`: Enable two-channel mode
- `--orbit-byte-mode`: Byte mode (0=x16, 1=x8); linked to `--dq-width` (`dq-width=8` requires 1, others 0; omitted derives)
- `--orbit-mrr-byte-lane`: MRR byte-lane select mask (0..0xFF; default derived from `--dq-width`: 32->0x11, 8->0xFF, else 0x55; board routing dependent; Python orbit path for override)
- `--orbit-byte-lane-inversion`: MRR byte-lane bit-inversion mask (0..0xFF; default 0; board routing dependent; Python orbit path for override)
- `--orbit-mixed`: Mixed rank density flag
- `--orbit-rank-interleaving`: Rank interleaving enable
- `--orbit-num-rank`: Number of ranks (max 2, default 1)
- `--orbit-reboot-with-mrw`: Reboot with MRW (default 1)
- `--orbit-rfm-en`: RFM enable (LPDDR4/LPDDR5, default 1)
- `--orbit-dsm-en`: DSM enable (LPDDR5 Deep Sleep Mode)
- `--orbit-ca-odt`: CA ODT enable (default 1)
- `--orbit-phy-odt`: PHY ODT value (default 5)
- `--orbit-otd-ck/--orbit-otd-cs/--orbit-otd-ca`: CK/CS/CA ODT termination (default 1)
- MR ODT Codes partial overrides: `--orbit-odt-override-mask` (default 0 = firmware `mr_config.h` defaults; 0x1FFF selects fields), `--orbit-odt-dq-code`, `--orbit-odt-ca-code`, `--orbit-odt-soc-code`, `--orbit-odt-wck-code`, `--orbit-odt-wck-en`, `--orbit-odt-nt-dq-code`, `--orbit-odt-cs-code`, `--orbit-odt-cs-odt-op`, `--orbit-odt-x8-odtd-lower/upper`, `--orbit-odt-lp4-odte-ck/cs`, `--orbit-odt-lp4-odtd-ca` (require `--orbit-config-use-python`; single explicit field infers its mask bit)
- `--orbit-zq-bg-mode`: LPDDR5 ZQ background mode (default 1)
- `--orbit-default-ch`: Single-channel default OMC (0 or 1)
- `--orbit-freq-level`: `DDR_FREQ_LEVEL` 0-4; selects the boot/DFS table.
  LPDDR5: 0=6400, 1=6000, 2=5500, 3=4800, 4=3200. LPDDR4: 0/1=4246,
  2=2133, 3=1226, 4=800-only. Mirrors SCP-firmware `ddr_config.h`.
- `--orbit-lp5-freq-set`: deprecated/ignored (kept for CLI compatibility);
  use `--orbit-freq-level` to choose the LPDDR5 boot set.
- **Frequency-plan linkage / validation** (`freq_plan.py`): the UI exposes fixed
  supported-point dropdowns for Main Frequency (shown in MT/s) and DFS
  Levels (options filtered by DRAM type/order; `0` = unused) and auto-derives
  read-only Periods / Data Rates; selecting a Freq Level preset applies Main +
  DFS + matching Periods together. Advanced / Debug Frequency Options (collapsed)
  holds `min-dram-tck`, `wck-1to4-upto` and optional extra unused Period rows.
  Loaded JSON/binary values with unsupported or mismatched points show a warning
  and require re-selection before Generate.
  Before generating (GUI/Web API and CLI when an explicit level / `--dram-tck` /
  JSON override is supplied), the tool verifies:
  Periods converted to internal `t_ck` contain main + all active DFS exactly
  (first 4 timing rows searched by `orbit_init`), main/DFS are unique and
  strictly ordered (main fastest), active DFS slots are contiguous, total
  active points <= 4, and every active point is supported by the current SCP
  firmware's table-only PLL lookup + `ddr_t_ck_rate_map`
  (LP5: 1256/1332/1428/1456/1672/2224/2512/5000; LP4: 471/938/1631/2500;
  other custom frequencies require firmware PLL/rate-map updates or PLL solver).
  `--dram-tck` overrides orbit `dram_t_ck` (custom values require
  `--orbit-config-use-python`); `--min-dram-tck` enforces
  `period >= min-dram-tck`.
- `--orbit-initial-training`, `--orbit-command-bus-training`, `--orbit-ca-vref-training`,
  `--orbit-prbs-training`, `--orbit-reboot-with-training`: training controls (default 1)
- `--orbit-phy-vref-trn-mode`, `--orbit-phy-duty-trn-mode`,
  `--orbit-dram-vref-trn-mode`, `--orbit-dram-duty-trn-mode`: calibration modes (default 1)
- `--orbit-init-zq-calibration`, `--orbit-zq-calibration`: ZQ calibration (default 1)
- `--orbit-config-density`: Density (Gb) for orbit_config (defaults to first --densities or 16)
- `--orbit-default-ch`: Single-channel OMC selection (0=OMC0, 1=OMC1; runtime-selectable in 1ch firmware when generated table is used)
- `--target-ddr-size`: Total DDR capacity in MB (default derived from topology; valid range 1024..32768 MB and <= geometry, MB-aligned). Determines `num_of_region/region_start/region_end` (single region <=2GB, DRAM0 2GB + DRAM1 remainder >2GB; 2ch stores addresses /2)
- `--orbit-config-json`: JSON file with field overrides; requires `--orbit-config-use-python` (the C orbit path rejects it explicitly instead of ignoring the file)
- `--orbit-config-use-python`: Use Python instead of C implementation
- Frequency-plan defaults: the GUI and SCP/GPU build use `--wck-1to4-upto 630` and explicit timing thresholds (`read/write-lecc-upto 625`, `write-odt-upto` 10000 LP5 / 1249 LP4), while bare CLI defaults preserve upstream values (`--wck-1to4-upto 625`, `--read/write-lecc-upto 0`, `--write-odt-upto 0`). Direct CLI frequency-plan validation runs only when `--orbit-freq-level`, `--dram-tck`, `--orbit-config-json` (or equivalent `--config` keys) is supplied; include `--wck-1to4-upto 630` for LP5 presets containing `628` targeting internal `2512`. Legacy `--wck-always-on-from/upto` defaults are `1000000/1000000`; standalone defaults are `1/0`.
- Runtime capacity/1ch OMC changes are validated by `firmware_image.py` when replacing a table into a FIP/FWU_FIP/FWPK/GPU flash image (allowed as warned changes for same DRAM type/channel); see `docs/runtime-ddr-config-changes.md` and `docs/timing-table-variables-and-examples.md`

## Web GUI

Run the web-based GUI locally:

```bash
python3 gui.py
```

Then open http://localhost:5010 in your browser.

Features:
- All CLI parameters exposed in categorized sections
- Fixed-point frequency plan UI in customer-friendly **MT/s** units: Main Frequency and DFS Levels dropdowns (supported points only; tCK/tWCK ps shown as reference in option labels), auto-derived read-only Periods/Data Rates rows (MT/s prominent, tWCK/tCK ps secondary), Preset/Custom indicator; Advanced / Debug Frequency Options card for min-dram-tck, wck-1to4-upto and extra unused Period rows
- ps / **MT/s** unit toggle for editable timing thresholds (MT/s = 2,000,000 / period_ps; fixed frequency dropdowns/auto Periods stay in ps internally)
- Training/ODT/MR constraints in UI: PHY ODT restricted to 0..7 with range errors; CBT/CA Vref auto-gated by Main Frequency; Field Guide/help lists ODT/MR definitions; DQ Width <-> Byte Mode linked (DQ8=x8/1, others=x16/0); board MRR byte-lane/inversion fields exposed with 0..0xFF validation; MR ODT Codes partial overrides linked to write-odt/CA ODT/NT-ODT/WCK enable, default mask 0 = `mr_config.h` defaults (see `docs/training-odt-constraints.md`)
- DRAM type override dropdown for manual selection
- Tooltips on all labels
- Save/Load JSON configuration (browser download/upload)
- Generate binary with modified parameters (browser download)
- Frequency Plan links `Freq Level` -> Main Frequency (`dram_t_ck`) + DFS Levels + auto Periods; Main/DFS dropdowns show MT/s with internal tCK/tWCK ps reference, only offer supported points, and validate against exact timing entries / SCP PLL/rate-map before generation; unsupported loaded values require re-selection
- Analyze generated binary / FIP / FWU_FIP / FWPK / GPU flash image (browser upload)
- Replace timing table in FIP/FWU_FIP/FWPK/GPU flash image (browser upload + download)
- zq_bg_mode field (LPDDR5)
- Boot frequency control: `freq-level` (0-4) selects the boot/DFS table
  (LP5 0=6400, 1=6000, 2=5500, 3=4800, 4=3200); DFS levels auto-fill from it
- Training/ODT controls matching current `ddr_config.h` defaults
  (initial/command-bus/CA-vref/PRBS/reboot training, PHY ODT, OTD CK/CS/CA)
- Visibility toggles:
  - zq-calibration-period (shows when zq-calibration checked)
  - periodic-training-period (shows when periodic-training checked)
  - temp-sensing-period (shows when temp-sensing checked)
  - dsm-en (shows only for LPDDR5)
  - rank-interleaving (shows when num-rank=2)

Public/external mode:
- Set `DDR_GUI_PUBLIC=1` to disable server-side filesystem path APIs
  (`/browse`, `/save-json`, `/load-json-path`, `/analyze`, `/replace-timing`,
  `/generate` return 403); the browser UI uses safe upload/download APIs:
  - `POST /api/analyze-upload` (`name`, `data_b64`, optional `table`)
  - `POST /api/generate` (same fields as the form; isolated temp workdir)
  - `POST /api/replace-upload` (`input_b64`/`timing_b64` or uploaded files,
    returns `output_b64` + report)
  - `GET /healthz`, `GET /api/config`
- Bind address/port via `DDR_GUI_HOST` / `DDR_GUI_PORT`; HTML is served with
  `Cache-Control: no-store` and optional gzip so local updates are visible on
  the next browser load without client-side installation.
- **Static pure-browser deployment (GitHub Pages)**: `python3 deploy/build_pages.py --output _site`
  builds a self-contained site; the GitHub Actions workflow publishes it to `gh-pages` on
  `master` push. The UI's upload/analyze/generate/replace operations run locally in the browser
  via Pyodide (`web_browser_api.py`), so customer files never leave their machine. See
  `docs/web-deployment.md` for enabling Pages, updating, and migrating to a server later.
- The UI `Replace Timing in Firmware...` modal supports SoC FIP/FWU_FIP/FWPK and GPU full flash
  images (auto-selected `scp-timing` / 4 KiB slot) with byte-preservation validation and download.
- Customer frequency-edit guide (MT/s UI, supported frequency points,
  constraints, valid/invalid examples): `docs/customer-frequency-plan-guide.md`
  (also served on the web UI as a styled page: `docs/customer-frequency-plan-guide.html`).
- Customer firmware replacement guide (SoC FIP/FWU_FIP/FWPK vs GPU full flash
  auto-detection, target slots, compatibility/safety reports): `docs/firmware-timing-replace-guide.md`
  (also served on the web UI as a styled page: `docs/firmware-timing-replace-guide.html`).
- Training / ODT / MR constraints guide (training gates, PHY ODT 0..7 + board
  overrides, ODT/CA ODT/MR definitions, unknown-board debug notes, default-value sync): `docs/training-odt-constraints.md`
  (also served on the web UI as a styled page: `docs/training-odt-constraints.html`).
- See `docs/web-deployment.md` for the deployed systemd user services,
  external tunnel/URL, update flow, and permanent-domain/server options.

## Firmware Image (FIP / FWU_FIP / GPU Flash) Inspection and Replacement

`ddr_image_tool.py` (backed by `firmware_image.py`) works with five input
shapes, detected by **content** rather than filename:

- raw 4 KiB timing table (existing generator output)
- FWPK multi-table container (`ddr_timing_table.bin`, 8316 bytes)
- TF-A FIP image (`fip.bin`; `scp-timing` payload is usually an FWPK container)
- FWU FIP image (`fwu_fip.bin`; `scp-timing` payload may be a raw 4 KiB table)
- Arise2 GPU mode full flash image (`gpu_flash_*.bin`): regular ROM+RAM image
  with the 4 KiB timing table at `0x7000`, or onestage image with table at
  `0x12000`; ROM/signed RAM bytes are preserved byte-for-byte

All inputs can be parsed into the same timing/orbit parameters:

```bash
# Parse JSON (includes source metadata, selected FWPK table, timing entries)
python3 ddr_image_tool.py parse fip.bin --json
python3 ddr_image_tool.py parse fwu_fip.bin --json
python3 ddr_image_tool.py parse gpu_flash.bin --json
python3 ddr_image_tool.py parse ddr_timing_table.bin --table lpddr5 --json

# Extract one 4 KiB timing table
python3 ddr_image_tool.py extract fip.bin --table lpddr5 --output timing_lp5.bin
python3 ddr_image_tool.py extract gpu_flash.bin --output timing_lp5.bin

# Replace timing in a firmware image (writes a new file, never in-place)
python3 ddr_image_tool.py replace --input gpu_flash.bin --timing new_lp5.bin \
    --output gpu_flash_new.bin --json --report-json replace_report.json
python3 ddr_image_tool.py replace --input fip.bin --timing new_lp5.bin \
    --table lpddr5 --output fip_new.bin --json --report-json replace_report.json
```

GPU flash replacement behavior:
- Auto-detects regular (`0x7000`) and onestage (`0x12000`) layouts by
  validating the 4 KiB timing table + orbit_config content.
- Only replaces the 4 KiB timing slot; all ROM/signed-RAM bytes and the file
  size are verified unchanged; size mismatch or hard incompatibility is
  rejected by the same compatibility rules as FIP/FWPK.
- Legacy GPU flash without runtime parser markers (`[DDR_RT] table accepted` /
  halting message) is still supported for table patching but emits a warning:
  replacing the table alone cannot add runtime capacity/OMC selection to old
  firmware.

Safety/validation behavior of `replace`:

- Same-size slot replacement only (normal timing tables are 4096 bytes; FWPK
  container metadata is preserved; other FIP entries, TOC, padding and
  certificates are untouched).
- Rejects `--input == --output` and existing `--output` without `--force`;
  `--dry-run` validates and reports without writing; no-op is not written by
  default.
- Compatibility check rejects hard mismatches `dram_type` and `two_channel`,
  and rejects a new table whose own runtime topology is invalid (1ch OMC must
  be 0/1, 2ch OMC must be 2; rank 1/2; chip geometry >0; region layout/capacity
  consistent; capacity MB-aligned in 1024..32768 MB and <= geometry). For the
  same DRAM type/channel, runtime `omc_channel`, `num_of_region`,
  `region_start`/`region_end` and density/rank/dq/byte/period/frequency changes
  are allowed but reported as `changes` and `warnings` (`board validation
  required`). `--allow-incompatible` is only an explicit dangerous override
  for experiments/negative tests.
- Re-parses the output and verifies all bytes outside the target timing slice
  are unchanged.
- FIP/FWU_FIP certificate entries are reported with a signing warning; for
  secure-boot/signed images regenerate signatures/certificates through the
  signing flow. Replacing `fip.bin` does not update `fwu_fip.bin`.
- Pure Python standard library; no dependency on TF-A `fiptool` or its
  shared-library environment.

The Web GUI's **Load Binary / FIP / GPU Flash** accepts all input types via
browser upload and shows the source chain (`FIP -> scp-timing entry -> FWPK
table -> timing table`, or `GPU flash -> timing table @0x7000/0x12000`), with
a table selector when a container has multiple tables. **Replace Timing...**
uploads the input firmware and new timing table in the browser, downloads the
new firmware image through the same backend API, and shows warnings and the
changed-byte summary.

## Testing

```bash
# Run the full suite (struct layout, C/Python parity, golden refs, GUI checks)
python3 -m unittest discover -v tests

# Specific gates
./tests/test_struct_layout.sh
python3 -m unittest tests.test_c_python_parity -v
python3 -m unittest tests.test_golden_refs -v
python3 -m unittest tests.test_odt_mr_matrix tests.test_ui_js_behavior -v
python3 -m unittest tests.test_real_firmware_artifacts tests.test_firmware_odt_static -v
```

`test_ui_js_behavior` runs the real GUI JavaScript blocks in a Node DOM stub
(skips if Node is unavailable). `test_real_firmware_artifacts` and
`test_firmware_odt_static` cross-check real built SCP/GPU artifacts and firmware
trees when present; they skip cleanly when paths are absent (override with
`ARISE2_BUILD_BIN_DIRS`, `ARISE2_SCP_FIRMWARE`, `ARISE2_GPU_FIRMWARE`).

## JSON Configuration

Use `orbit_config_template.json` as a starting point for custom overrides:

```json
{
  "rank_interleaving": 1,
  "num_rank": 2,
  "dfs_lvl_t_ck": [938, 1631, 2500]
}
```

## File Structure

```
├── gen_timing_params              # Main unified UI
├── gui.py                         # Web-based GUI
├── templates/gui.html             # GUI HTML template
├── orbit_config.py                # Python orbit_config structures
├── ddr_config_init.py             # Python ddr_config_init
├── orbit_config_template.json     # JSON template
├── test_binary_match.py           # Compatibility test
├── gen_ddr_config                 # C wrapper
├── ddr_config_bin.c               # C binary generator
├── ddr_config.h.template          # C header template
└── reports/                       # Documentation
```

## Testing

```bash
# Test binary compatibility
python3 -m unittest tests.test_c_python_parity -v

# Test LPDDR4 / LPDDR5 pinned outputs
python3 -m unittest tests.test_timing_lpddr4 tests.test_timing_lpddr5 -v
```

## Recent Updates (2026-11-06)

### 4 KiB images and timing parser fixes

- Generated images now match the SCP build layout: 4096 bytes, timing table
  at 0x000, orbit_config prefix at 0x800 (388 B single / 436 B dual), zero
  padded. Runtime `prbs_result`/`train_result` data is not stored.
- GUI binary analysis identifies DRAM type and channel from the orbit prefix
  content, not file size (all per-DRAM images are 4 KiB).
- Fixed timing_param parsing offsets:
  - density arrays start at 0x88, with per-density stride (LP4 7x2 B,
    LP5 10x2 B) instead of a fixed 0x14 stride
  - each timing entry now exposes all nine density arrays
  - common/per-entry offsets derived from density count (0x106/0x110 LP4,
    0x13C/0x146 LP5)
  - entries are no longer dropped when ODT/DBI/Link-ECC flags are all zero
- Added `tools/compare_timing_parse.py` and
  `tests/test_timing_parse_compare.py`: an independent ctypes parser compares
  every `struct timing_param` field against the GUI parser.
- Added `tests/test_gui_matrix.py`: end-to-end GUI case matrix (LP4/LP5,
  single/dual, ranks, densities, byte/mixed, all frequency levels, 6000/6400,
  training toggles, thresholds, custom DFS, low power, timing-only images,
  original SCP 4 KiB artifacts).
- Added `tests/test_ui_roundtrip.py`: every form control is classified as
  exact-roundtrip, derived-roundtrip, or non-roundtrip (with reason); a
  completeness gate fails if a new control has no case.
- Added `tests/test_ui_param_coverage.py`: executes every UI parameter,
  every select option, every timing threshold, each period slot, and the
  ps/MT/s conversion list.
- Added `tests/test_gui_server.py`: HTTP-level tests for the real server
  endpoints (`/preview-cmd`, `/generate`, `/analyze`, `/save-json`,
  `/load-json-path`, `/browse`).
- Added `tests/test_ddr_config_init.py`: direct defaults/override/
  serialization tests.
- Added `tests/test_build_scp_parity.py`: parses the timing-table
  command/frequency tables directly from `arise2/build/scp.mk`, runs the
  build-style CLI and the GUI form path, and asserts byte-identical 4 KiB
  images for LP4/LP5, single/dual channel and all DDR_FREQ_LEVELs.
- Added `tests/test_original_toolchain_compare.py`: runs the original
  `arise2/toolchains/ddr_timingtable_gen_tool`, assembles the image exactly
  like scp.mk, and requires the GUI image to be byte-identical field-by-field.
  The same test loads the original image through `gui.analyze_binary_file()`
  and verifies DRAM type/channel/density/freq-level/entry count.
- `Load Binary` now derives `orbit-byte-mode`, `orbit-mixed`,
  `orbit-freq-level` back into the form,
  so a loaded image can be regenerated without changing those settings.
- Test suite: 138 tests, all passing.
- Coverage (`make coverage`): overall 92%, gui.py 88%,
  ddr_config_init.py 95%, orbit_config.py 100%.

### SCP-firmware layout/default sync

- Rebuilt `orbit_config.py` from the 2026-10-26 struct: per-PHY DQ/CA vref
  arrays, `phy_dq_vref_*`, `dcm_mr30`, `omc_channel`, `ca_vref_valid`,
  `dram_vref_valid`, `ca_vref_vwm_sum`, LP4/LP5 MR fields, `otd_ck/cs/ca`,
  `initial_training`, DRAM-vref caches and the relocated
  `timingtable_size`.
- Updated defaults to the 2026-11-05 `ddr_config.h`: `rclk_t_ck=20000`,
  `num_rank=1`, training on by default, `phy_odt=5`, OTD on,
  periodic training 50000us, dynamic power thresholds 2048,
  LP5 `link_err_cnt_th=2`, boot table 1332/1428/1672/2512 (max6000).
- Added `DDR_FREQ_LEVEL`, LP5 max6400 table selection, single-channel OMC
  selection, byte-mode/mixed and DQ width to both C and Python paths.
- Struct sizes are now 3144 B (single) / 5944 B (dual).
- GUI updated with boot-frequency/DFS controls and training/ODT options;
  binary analysis reads all fields through ctypes (no hand-maintained
  orbit offsets).
- Removed fields no longer present in the struct (`eye_scan_*`,
  `dfs_training`).
- All 92 tests pass; `test_c_python_parity` verifies byte identity across
  LP4/LP5, single/dual, densities 8/16/32, and frequency levels.

## Recent Updates (2026-04-09)

### LP5 Binary Parsing Fixes

Fixed several issues in `gui.py` for correct LPDDR5 binary parsing:

1. **Entry Size**: LP5 uses different entry size (0x15C/348 bytes) than LP4 (0x128/296 bytes)
2. **Orbit Config Offsets**: Fixed LP5-specific offsets for:
   - `dfs_lvl_t_ck`: 0x63→0x64, 0x65→0x66, 0x67→0x68
   - `density_code`: 0xA5→0x80
3. **LP5 Default Periods**: Updated to use t_wck values (314, 418, 556, 2500)

### Test Coverage

```bash
# Timing entry validation test (8 tests)
python3 test_timing_entry_validation.py

# Random value flow test (452 tests)
python3 test_random_value_flow.py
```

All tests pass:
- `test_timing_entry_validation.py`: 8/8 passed
- `test_random_value_flow.py`: 452/452 passed

## Density Code Mapping

| Density (Gb) | Density Code |
|--------------|--------------|
| 1 | 0 |
| 2 | 1 |
| 3 | 2 |
| 4 | 3 |
| 6 | 4 |
| 8 | 5 |
| 12 | 6 |
| 16 | 7 |
| 24 | 8 |
| 32 | 9 |

Use `--orbit-config-density` to set the orbit config density (defaults to first `--densities` value or 16).

## License

Proprietary - Glenfly Technology

---

**Version**: glenfly_chin_rel7_230725  
**Generated**: 2026-03-31  
**Integration Status**: Complete - Unified timing and orbit config generation
