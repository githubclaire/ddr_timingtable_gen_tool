---
name: ddr-timingtable-maintenance
description: Maintain and validate the DDR timing-table generator: 4 KiB SCP images, orbit_config prefix, LPDDR4/LPDDR5 timing parsing, GUI/static GitHub Pages round-trip, fixed-point frequency plan (MT/s/Gbps), firmware image replacement (SoC FIP/FWU_FIP/FWPK + GPU flash), build-vs-UI parity, DDR capacity/topology derivation and orbit region layout.
---

# DDR Timing Table Maintenance

Use this skill when changing `ddr_timingtable_gen_tool`, syncing it with
SCP-firmware headers, fixing binary parsing, or validating the web GUI against
the SCP build output.

## Repositories and source of truth

| Purpose | Path |
|---|---|
| Generator / GUI repo | `/home/se/git/ddr_timingtable_gen_tool` |
| Struct layout | `/home/se/git/arise2/SCP-firmware/product/arise2/module/arise2_omc/include/arise2_omc.h` |
| Defaults / boot tables | `/home/se/git/arise2/SCP-firmware/product/arise2/module/arise2_omc/include/ddr_config.h` |
| Build commands | `/home/se/git/arise2/build/scp.mk` |
| Original toolchain | `/home/se/git/arise2/toolchains/ddr_timingtable_gen_tool` |
| Build config headers | `/home/se/git/arise2/build/arise2/include/arise2_config.h` |
| Full-stack capacity / low-capacity chain | `/home/se/.config/opencode/skills/arise2-soc-ddr-layout/SKILL.md` |
| Timing-table controllable variables & examples | `docs/timing-table-variables-and-examples.md` |
| Runtime capacity/1ch OMC change history & rationale (incl. GPU mode) | `docs/runtime-ddr-config-changes.md` |
| Delivery/decision/validation doc | `docs/customer-customization-plan.md` |
| Customer frequency UI/constraints guide | `docs/customer-frequency-plan-guide.md` |
| Customer firmware detection/replacement guide | `docs/firmware-timing-replace-guide.md` |
| Training / ODT / MR constraints & definitions guide | `docs/training-odt-constraints.md` |
| FIP/FWU_FIP/FWPK/GPU flash parsing & replacement tool | `firmware_image.py`、`ddr_image_tool.py`、`docs/firmware-image-tool-plan.md` |
| Web deployment (GitHub Pages static + local public server) | `docs/web-deployment.md` |
| GUI / static web design | `docs/detailed-design-gui-and-analysis.md` |

The original toolchain output is the byte-level oracle. Do not "improve"
generation semantics without also updating the parity tests.

## Image contract

A per-DRAM image is exactly **4096 bytes**:

```text
0x000..0x7FF  timing table (max 6 LP4 / 5 LP5 entries)
0x800         orbit_config prefix
              single channel: 388 bytes (0x184, through ODT override tail)
              dual channel:   436 bytes (0x1b4)
0x968/0x998..0xFFF  zero padding
```

- Full ctypes struct: 3144 B single / 5944 B dual.
- The prefix through the append-only ODT override tail (28 B after `region_end`, before `prbs_result`) is serialized; default tail is all zero (`mr_config.h` defaults).
- `prbs_result` / `train_result` are runtime data and must not be written.
- File size cannot distinguish LP4/LP5 or 1/2 channel. Identify by scoring
  orbit fields (`bg_intr_size`, `phy/omc_freq_ratio`, `density`, `num_rank`,
  `ctrl_dq_width`, `dram_t_ck`, `timingtable_size`, `rclk_t_ck`).

## timing_param layout

Offsets inside one entry:

| Offset | Field |
|---|---|
| 0x000 | `freq`, `t_ck`, `timing_zqcal` (3 x u32) |
| 0x00C | `timing_param[21]` |
| 0x060 | `timing_param_derate[2]` |
| 0x068 | `dfi_timing_param[8]` |
| 0x088 | nine density arrays (9 x N x u16) |
| `0x088+18N` | `wck_ratio` .. `rpste` (10 x u8) |
| `+10` | `rl` .. `trddata_en` (22 x u8) |

- `N = 7` for LP4, `N = 10` for LP5.
- Entry size: LP4 `0x128` (296 B), LP5 `0x15C` (348 B).
- Density array stride is `2*N`; do not use a fixed `0x14` for LP4.
- Common/per-entry offsets are `0x106/0x110` (LP4) and `0x13C/0x146` (LP5).
- Parse every entry's own density arrays, not just the first entry's.
- Skip empty padding by validating `freq` and `t_ck`; do not require ODT/DBI
  flags to be set.

Use `tools/compare_timing_parse.py` as the independent ctypes reference.

## Generation invariants that must match the original toolchain

- **4 KiB + prefix-only** serialization as above.
- **DDR_FREQ_LEVEL** is 0-4 with per-level tables matching `build/scp.mk`
  (`TIMING_FREQS_*`) and `ddr_config.h`: LP5 0=6400 {1256,1672,2512,5000},
  1=6000 {1332,...}, 2=5500 {1456,...}, 3=4800 {1672,2512,5000},
  4=3200 {2512,5000}; LP4 0/1={471,938,1631,2500}, 2={938,1631,2500},
  3={1631,2500}, 4={2500}. `--orbit-lp5-freq-set` is deprecated/ignored.
- **SCP defaults (2026-12-24; UI/effective-value sync 2026-12-31)**: `zq_calibration_period=160000`,
  `temp_sensing_period=32000`, `periodic_training_period=164000` source literal
  (uint16 stores **32928**; UI/registry/`ddr_config_init.py`/`gen_timing_params`
  default is now the effective **32928**, range 1000..65535, >65535 rejected),
  `dynamic_self_refresh_threshold=32768`, `dynamic_power_down_threshold=65535`
  (both 16-bit TIMING_CONFIGURE fields, range 0..65535),
  `regional_clock_gating=0`, `dram_clock_gating=0`, LP5 `bg_intr_size=PAGE_SIZE_16`.
  All other UI defaults match `ddr_config.h` (including `t_refiab=3904000`,
  `t_refipb=488000`, `t_zqcal=1000000`); `test_ui_roundtrip` asserts sync.
- **WCK always-on** uses the original semantics:
  `0` means unbounded (`1e6`), effective enabled range is
  `[wck_always_on_upto, wck_always_on_from]`.
  The GUI labels/tooltips/validation use the same semantics.
- **Density code** is positional within the per-type density list:
  - LP4 list `[2,3,4,6,8,12,16]` → 16 Gb = code 6.
  - LP5 list `[1,2,3,4,6,8,12,16,24,32]` → 16 Gb = code 7.
- **Slow LPDDR5 points** outside the always-on range are allowed; the SCP
  build uses `from=0, upto=630` with a 2500 ps point. Do not reintroduce a
  hard failure for this.
- The C path copies `ddr_config.h.template` → `ddr_config.h`; both are
  gitignored/generated as appropriate.

## Capacity, topology and orbit regions (2026-12-29)

- `TARGET_DDRSIZE` (MB) is derived from topology:
  `DDR_CHIP_SIZE_GB = DDR_DENSITY_GB * 16 / DDR_DQ_WIDTH`;
  `TARGET_DDRSIZE = 128 * DDR_CHIP_SIZE_GB * (2 * (1 + DDR_TWO_CHANNEL)) * rank_factor`,
  where `rank_factor` is 3 for `DDR_NUM_RANK=2 && DDR_MIXED=1`, 2 for rank2
  non-mixed, 1 for rank1. Explicit `TARGET_DDRSIZE` overrides the topology.
- Keep **C (`ddr_config.h.template`) and Python (`ddr_config_init.py` /
  `gen_ddr_config`)** consistent:
  - `gen_ddr_config` accepts `--density`, `--num-rank`, `--mixed`,
    `--dq-width`, `--byte-mode`, `--two-channel`, `--default-ch`, and
    `--target-ddr-size` (and passes `--dq-width` into orbit config).
  - `ddr_config_bin.c` and `gen_ddr_config` must pass the exact same knobs
    into the original C generator so `test_original_toolchain_compare`
    stays byte-identical.
  - mixed rank2 updates `chip[i].size` from actual per-rank density.
- `orbit_config` region layout:
  - `total > 2 GiB`: region0 `0x80000000..0xFFFFFFFF` (2 GiB), region1
    `DRAM1_BASE .. DRAM1_BASE + (total-2GiB) - 1`, `num_of_region=2`.
  - `total <= 2 GiB`: only region0 `0x80000000 .. 0x80000000+total-1`,
    region1 zeroed, `num_of_region=1`.
  - 2ch path divides non-zero region start/end by 2 (same as SCP header);
    1ch does not.
  - Low-capacity full-stack memory layout (`TARGET_DDRSIZE <= 2048`, min
    `1024`) is described in the global `arise2-soc-ddr-layout` skill and
    `docs/customer-customization-plan.md` section 4.7/9.6.
- Parameterization knobs in `ddr_config.h.template` must include
  `ORBIT_DENSITY`, `ORBIT_BYTE_MODE`, `ORBIT_MIXED`, `ORBIT_DQ_WIDTH`,
  `ORBIT_NUM_RANK`, `DDR_TWO_CHANNEL`, `DDR_DEFAULT_CH`, `DDR_FREQ_LEVEL`.
- `omc_channel` in the image: for runtime-capable firmware, same DRAM type/channel
  tables may select 1ch OMC0/OMC1 (`omc_channel=0/1`) at runtime, while 2ch must be
  `2`; `DDR_DEFAULT_CH` is only the build default/fallback (and generator default
  when omitted). `test_build_scp_parity` parses the build args from `build/scp.mk`.
  Runtime capacity/OMC rules and valid ranges (1024..min(geometry, TARGET_DDRSIZE,
  32768) MB, MB-aligned; region layout checked against capacity/geometry) are in
  `docs/timing-table-variables-and-examples.md` and `docs/runtime-ddr-config-changes.md`.

## Fixed-point frequency plan and MT/s/Gbps UI (2026-12-31)

- `freq_plan.py` is the single source of truth for fixed supported points,
  `Freq Level` presets and cross-field validation shared by CLI, GUI and
  `web_browser_api.py`. Supported internal tCK points:
  - LP5: `1256(6400), 1332(6000), 1428(5600), 1456(5500), 1672(4800),
    2224(3600), 2512(3200), 5000(800)` (1256..2512 ratio 4; 5000 ratio 2)
  - LP4: `471(4246), 938(2133), 1631(1226), 2500(800)` (ratio 2)
  - Other frequencies are rejected unless SCP `pll_lookup_table` +
    `ddr_t_ck_rate_map` (+ `SwInfo` switch for main frequency) are extended or
    a validated PLL solver is supported. `ORBIT_PLL_SOLVER_EN` defaults to 0 and
    is compile-time only; GPU `arise2_gpu` currently has no solver.
- Validation requires active Main/DFS to be unique, ordered (main fastest),
  DFS contiguous from Level 0, total active <=4, each point exactly present in
  the first 4 Periods-derived entries, and supported by PLL/rate-map with matching
  ratio. `timingtable_size` is derived from active points; `min-dram-tck`
  constrains every period. Loaded JSON/binary with unsupported or mismatched
  values must keep originals, warn and require re-selection (never silently
  rewrite).
- Customer UI:
  - `Main Frequency` and `DFS Levels` are constrained `<select>` dropdowns
    displaying fixed points in **MT/s (Gbps)** with internal tCK/tWCK ps
    reference in option labels.
  - `Periods / Data Rates` is auto-derived/read-only, showing MT/s/Gbps plus
    LP5 `tWCK → tCK (ratio)` / LP4 `tCK` ps reference.
  - Timing Thresholds toggles `ps ↔ MT/s` with dual readout; conversion is
    `MT/s = 2,000,000 / period_ps`, `Gbps = MT/s / 1000` (period is LP5 tWCK or
    LP4 tCK; WCK ratio/internal tCK handled automatically). `*-upto` semantics
    remain period-based; JSON/API/generator payloads are canonical **ps**
    (`convertTimingParamsToPs`).
  - `Advanced / Debug Frequency Options` (collapsed) holds `min-dram-tck`,
    `wck-1to4-upto` and extra unused Period rows.
- Docs/customer guides: `docs/customer-frequency-plan-guide.md` (frequency plan +
  MT/s/Gbps conversion), `docs/firmware-timing-replace-guide.md` (SoC/GPU
  replacement), `docs/training-odt-constraints.md`. `docs_render.py` renders all
  three into standalone styled HTML (font sizes/colors, nav, TOC, tables, code)
  for `gui.py` (`/docs/*.html`, legacy `.md` also rendered HTML) and for
  `_site/docs/*.html`; raw `.md` files are retained. GUI links must point to
  `.html`; tests: `tests/test_docs_render.py`,
  `tests/test_gui_server.py`, `tests/test_web_browser_api.py`.

## Training / ODT / MR constraints (2026-12-31)

Full guide: `docs/training-odt-constraints.md`. Key invariants:

- **Training switches are stored in the orbit_config prefix** (all before
  `prbs_result`), so timing-table replacement can change them, but firmware
  gates them:
  - `initial_training=1` required for main `phy_training()`; `0` skips only
    main-frequency training (DFS loop still runs; cold-boot `train_result`
    zeroed) -> emulation (`SPHY_V9R8_EMUL=1`) only, not real silicon.
  - `command_bus_training` + `ca_vref_training`: firmware auto-clears both
    when main frequency fails gate: LP4 `dram_t_ck` 469..938ps; LP5
    `dram_t_ck / wck_ratio <= 363ps` (supported LP5 5500/364ps and slower
    fail). `ca_vref_training` also requires CBT; `command_bus_training`
    controls CBT/FSP path.
  - `phy_vref_trn_mode` gates PHY DQ/DQS vref train + DFS/reboot vref replay;
    `phy_duty_trn_mode` gates PHY RX offset/duty; `dram_vref_trn_mode` gates
    DRAM vref (MR14/15) + FFS/FSP updates; `dram_duty_trn_mode` LP5-only DRAM
    duty/MR30; `prbs_training` gates PRBS offset merge; `reboot_with_training`
    only affects `cfg->reboot=1` (S3/warm resume; cold boot always trains all).
    wck_on/800M tier temporarily forces `phy_duty_trn_mode`,
    `dram_vref_trn_mode`, `dram_duty_trn_mode`, `prbs_training` to 0 during
    all-level training.
  - `periodic_training` PHY path is frequency-gated by `sphy_v9r8_train_en`
    (LP5 tWCK<938/dvfs>=2; LP4 tCK<938/dvfs>=3); OMC/DFI path needs
    `use_dfi_train_if=1` (default 0, not in UI). `periodic_training_period` is
    uint16: default 164000 stores as 32928.
- **PHY ODT (`orbit-phy-odt` / `phy_odt`)**: 3-bit code **0..7** (RZQ=240Ω;
  code N=RZQ/N, 0=off). Written to SPHY `zq_con6.ZQ_DS0/1_TERM` (bits 5:3 /
  13:11) and DVFS0/1 copies. UI 0..15 was tightened to min 0/max 7 and backend
  validates (`orbit_field_registry.validate_orbit_values`, `ddr_config_init`,
  `gen_timing_params`). **SoC chip board override** in
  `mod_arise2_omc.c::arise2_omc_start()` overwrites `phy_odt` and
  `otd_ck/cs/ca` for recognized boards: PMIC/21A/24A=5, 20A3=6, Laptop=7,
  HH_MINIPC=6; **unknown/else keeps timing-table values** (logs
  `keep timing-table phy_odt=...`, factory default table still 5/1/1/1).
  Older firmware without that change still forces 5/1/1/1 on unknown boards.
  GPU mode has no board override and uses table value (DDR6400 tuned default
  6; LP5 should match MR17 SOC_ODT=6).
- **ODT / MR mappings**:
  - `otd_ck/cs/ca` (0/1) -> LP5 MR17 OP[3]/[4]/[5] ODTD_CK/CS/CA; LP4 path
    uses compile-time `LPDDR4_ODTE_CK/CS`, `LPDDR4_ODTD_CA` constants
    (currently 0) and ignores the table fields.
  - `ca_odt` (0/1) -> MR11 OP[6:4] CA ODT code 2 (120Ω) when enabled
    (compile-time constant).
  - `write-odt-upto` threshold (LP4 0..1249ps / LP5 0..10000ps) sets per-period
    `write_odt`; MR11 DQ ODT code = LP4 3 (80Ω) / LP5 5 (48Ω).
  - `nt-odt-upto` (LP5 0..10000ps) -> `nt_odt`; MR11 OP[3] NT_ODT_EN + MR41
    OP[7:5]=3 (80Ω). `enhanced-nt-odt` -> LPDDR5_ENHANCED_NT_ODT/MR0 OP[0]
    (runtime MR0 check currently commented out).
  - DBI (`read/write-dbi-upto` 0..10000ps) -> MR3 OP[6]/[7]; LP5
    `read/write-lecc-upto` (strict >) -> MR22 OP[6]/[4]; LP4 rpste -> MR1
    OP[7]; `bg-mode-upto` -> MR3 OP[3]; WCK/RDQS/pst thresholds ->
    MR18/MR10 fields.
  - `orbit_config` `lp4_mr*` / `lp5_mr*` fields are runtime shadow caches
    written by `orbit_mrw_command()`, NOT initial configuration inputs. Do not
    expose/use them as raw MR override. Opening arbitrary MR overrides needs a
    versioned whitelist interface (mask/value + firmware apply in
    `orbit_timing_param_mrw_*` + tool validation/CRC); short term edit
    `mr_config.h` and rebuild firmware. Design details in
    `docs/training-odt-constraints.md` section 6.
- **UI behavior**: Training card shows an inline notice and dynamically
  enables/disables+clears CBT/CA Vref from main tCK gate (remembers intended
  selections and restores when eligible); `initial_training=0` warning;
  `orbit-phy-odt` error span with `Valid: 0-7 code`; all numeric inputs get
  field error spans (`ensureFieldErrorSpans`) and are validated even in
  collapsed cards; DQ Width auto-syncs Byte Mode (`validateDqByteMode`,
  `onDqWidthChange`) and swap hex fields use `validateSwapMaskField`; loaded
  mismatches never silently rewrite and block Generate. Defaults match
  `ddr_config_init.py`/SCP `ddr_config.h` effective values
  (`periodic_training_period` UI default 32928 = 164000 & 0xffff; temp sensing
  32000, zq calibration 160000, SR threshold 32768, PD threshold 65535,
  phy idle 128, t_refiab/t_refipb/t_zqcal unchanged).
- **Unknown-board `phy_odt/otd`**: SCP chip else branch now keeps timing-table
  `phy_odt` + `otd_ck/cs/ca` (logs `Get Power-Board Type Fail: keep
  timing-table ...`); factory default table is still 5/1/1/1 so default
  behavior is unchanged, while custom tables now take effect on unknown boards.
  Recognized boards still override (PMIC/21A/24A=5, 20A3=6, Laptop=7,
  HH_MINIPC=6). Old firmware without this change still forces 5/1/1/1.
- **DQ Width <-> Byte Mode linkage**: enforce `byte_mode == (1 if dq_width==8
  else 0)`. UI DQ Width change auto-syncs Byte Mode and default MRR lane;
  manual/loaded mismatches show field error and block Generate; backend
  `ddr_config_init` / `gui.build_generate_cmd` / `gen_timing_params` (omitted
  `--orbit-byte-mode` derives; explicit mismatch errors) / `gen_ddr_config`
  and C `ddr_config.h` `#error` all reject mismatches. Tests cover mismatch
  rejection and CTests parity.
- **Board swap / lane mapping**: `mrr_byte_lane` (0..0xFF, default 32→0x11,
  8→0xFF, else 0x55) and `byte_lane_inversion` (0..0xFF, default 0) are now
  visible UI/CLI/JSON fields with range validation (`--orbit-mrr-byte-lane`,
  `--orbit-byte-lane-inversion` require Python orbit path when overridden).
  They are hardware-routing dependent MRR lane selection / intra-byte bit
  inversion, not arbitrary DQ swap. SCP/GPU `DDR_BIT_SW=1` non-HH builds still
  hardcode `0x101/0x202` for `mrr_byte_lane` and PHY1/3 DCM opcode swap;
  `byte_lane_inversion` is always applied. `DDR_BIT_SW` itself remains
  compile-time and is not table-selectable yet (would need explicit field +
  firmware changes + board validation).

## Firmware image (FIP / FWU_FIP / FWPK / GPU flash) parsing and replacement

- `firmware_image.py` (pure Python stdlib) detects input by content, never by
  filename/extension:
  - `DDRT` container magic -> rejected (unsupported)
  - FIP magic `0xAA640001` -> SoC FIP / FWU_FIP, requiring exactly one
    `UUID_MEM_TIMING_BINARY` (`scp-timing`) entry:
    raw `33 9a bc 9c d9 b4 4a c3 a7 05 23 d7 1d 5f 29 ce`; payload may be FWPK
    or raw 4 KiB; FWU-specific UUIDs classify `fwu_fip`
  - FWPK container (`0x4657504B` / bytes `KPWF`, e.g. 8316B LP4+LP5)
  - GPU mode full flash: `_probe_gpu_flash()` tries `0x7000` (`gpu_ramfw`) then
    `0x12000` (`gpu_onestage`) 4 KiB slot; requires non-zero block, successful
    `gui.analyze_timing_data()`, `orbit_available=true` and >=1 timing entry;
    checks runtime parser markers for legacy warning
  - fallback raw timing table (analysis/new-table source only; raw is rejected as
    replacement input firmware)
- In current SoC images the nested shapes differ and must be detected dynamically:
  `fip.bin` `scp-timing` is an FWPK container (LP4+LP5 tables, default
  `timing_table_lpddr5`); `fwu_fip.bin` `scp-timing` is a raw 4096B table.
  Never assume filenames/sizes or hardcode offsets.
- `ddr_image_tool.py` commands:
  ```bash
  python3 ddr_image_tool.py parse fip.bin --json
  python3 ddr_image_tool.py parse fwu_fip.bin --table lpddr5 --json
  python3 ddr_image_tool.py extract fip.bin --table lpddr5 --output t.bin
  python3 ddr_image_tool.py replace --input fip.bin --timing new_lp5.bin \
      --table lpddr5 --output fip_new.bin --json --report-json report.json
  ```
  `replace` refuses in-place/overwrite without `--force`, supports `--dry-run`,
  same-size slot replacement only, full-file byte-diff verification. Current
  compatibility behavior (2026-12-30): hard-reject `dram_type`/`two_channel`
  mismatch and invalid new-table runtime topology (1ch omc not 0/1, 2ch omc≠2,
  bad rank/chip geometry, region/geometry/capacity mismatch, <1024MB/>32768MB/
  non-MB-aligned); allow same-type/same-channel runtime `omc_channel`,
  `num_of_region`, `region_start/end` and density/rank/dq/byte/frequency changes
  as `changes` + `warnings` (`board validation required`). `--allow-incompatible`
  is only for dangerous experiments/negative tests. Certificate/FWU/legacy GPU
  warnings are reported; signed images require external re-signing. GUI
  `Load / Analyze Image...`, `Replace Timing...`, CLI and static browser API call
  the same backend; report fields include `container_kind`, `timing_payload_kind`,
  `gpu.layout/timing_offset/has_runtime_parser`, `target.absolute_offset/size`,
  `output.verified_unchanged_outside_target` and changed ranges.
- Regression tests: `python3 -m unittest tests.test_firmware_image -v` (25 tests;
  synthetic FWPK/FIP/FWU/GPU flash builders + malformed TOC, detection,
  compatibility, runtime topology/32GB boundary, CLI/GUI endpoints). Existing
  pre-existing full-suite failures to distinguish from regressions:
  `test_gui_matrix.test_original_repo_4k_images_auto_identify` (environment
  artifacts) and `test_build_scp_parity`/`test_original_toolchain_compare` LP5
  cases when the test parser does not expand `build/scp.mk` variables such as
  `$(DDR5_READ_LECC_UPTO)`.
- Real smoke / board validation (2026-12-29):
  - Replacing the verified 4GiB FIP's LP5 table with the level4/3200MHz table
    reproduces previously board-tested `fip_l4.bin` byte-for-byte (MD5
    `c0352e195ee0903ecae0a7203c1b5245`). Board booted SCP 1ch 3200MHz / Linux
    (`MemTotal=3394088`, `DdrFreqIdx=0x7`, devfreq 3200000000);
    `highmem_probe 1024`, `soc_memstress 1536`, `stress-ng` PASS after stopping
    GDM. The GDM `hang detect` loop seen with that old image was later traced to
    the old 1ch OMC1 hash/remap bug (`DDR_DEFAULT_CH` not setting
    `VMM_HASH/VMEM_HASH +0xC=1`, SCP commit `4bb35094`), not the 3200MHz table:
    replacing the same 3200MHz table into the fixed OMC1 FIP (MD5
    `306f436043b12ba8bfb8835636cbc2bc`) passes the full 4K Wayland desktop check
    with zero GPU hang counters. Old OMC1 images still fail 4K (DRM disabled/GPU
    resets); use `arise2-soc-ddr-layout` skill scripts `board_4k_check.sh` and
    `run_4k_matrix.sh` for 4K regression.
  - `fwu_fip` raw-slot replacement board flow verified: 1-byte padding change in
    raw `scp-timing` (tool reported changed=1, zero outside target), full
    `fastboot flash fwu_fip` -> `NS_BL2U` -> `flash fip` -> reboot succeeded;
    SCP logged FWU `2ch/5500` then normal `1ch/6000`, board returned SSH and
    `boot0/1` MD5 restored to `81a61f...` (historical log). Logs in
    `/home/se/proj/arise2/soc_fw/tool_fwu_verify_20261229b/`.
  - Real (non-padding) legal timing change verified: regenerating the old 2ch
    LP5 5500 4KiB table with `gen_timing_params` (`--orbit-freq-level 2`,
    2ch/16Gb/dq16/rank1/`--target-ddr-size 32768`, periods `364 418 628 2500`)
    reproduces the existing `fwu_fip` raw table byte-for-byte (MD5
    `9509448b51255d13cc4fb571cf0aaa4d`). A full 4800 table
    (`--orbit-freq-level 3`, periods `418 628 2500`, MD5
    `50596df8b4882c40dac9125ce1d6947f`) replaced into `fwu_fip` (output MD5
    `3f33879a4ce6793ccf69b318499f8e85`, compatible, only 566 bytes changed in
    slot) completed FWU: SCP_BL2U logged `lp5 2ch!` / `DDR FREQ: 4800 MHz` /
    `Module initialization complete!`, then normal boot `lp5 1ch!` / `6000 MHz`;
    board returned SSH and final 4K desktop PASS. Logs in
    `/home/se/proj/arise2/soc_fw/fwu_legal_timing_20261229/run/`.
  - Counterexample: manually editing `fwu_fip` orbit fields to 4800/3 levels
    without rebuilding timing entries passed field-level compatibility but
    `SCP_BL2U` printed `[DMC] init fail: 1` and fastboot hung; recovered via
    J-Link magic + known-good fastboot. Field compatibility is not full SCP
    `orbit_init`/rate-map/JEDEC semantic validation; always regenerate full
    tables with the generator and validate on board.
- Board environment notes (2026-12-29): serial console `/dev/ttyACM0` login
  `glf`/`root` password `123` (sudo password `123`); if `NetworkManager` shows
  `connecting (getting IP configuration)` there may be no DHCP server on host:
  check `nmcli device status`, use `sudo ip addr add 192.168.1.123/24 dev
  enaglf13i0` or set `Wired connection 1` manual (currently static 192.168.1.123).
  Keep GDM stopped for 1GB low-memory tests; reboot restores it. 1GB cannot enter the GNOME desktop at 4K (373MB MemTotal) or 1080p (Wayland gnome-shell start times out and is SIGKILLed by systemd; X11 fallback also fails); 2GB/4GB/3200MHz fixed OMC1 images pass 4K/1080p desktop. Current final board firmware is `verify_hashfix_20261229/4gb_derived/fip.bin` MD5 `a4f2d1c086d8fe00b2d3d042d730de12` (1ch OMC1 4GB 6000, boot0/1 same, 4K PASS; temporary 1080p grub/monitors config reverted and 4K desktop re-verified).

## Runtime capacity / 1ch OMC support (implemented 2026-12-30)

Implemented in the SoC stack and synchronized in generator/tooling. Full details
and examples: `docs/timing-table-variables-and-examples.md` and
`docs/runtime-ddr-config-changes.md`.

- Compile-time still fixed: DRAM type (LP4/LP5), channel count (1ch/2ch),
  table struct layout; v1 table has no self-describing magic/header/CRC.
- Runtime-configurable from the timing table within a matching firmware:
  - capacity: `num_of_region/region_start/region_end`; valid MB-aligned range
    `[1024, min(geometry, TARGET_DDRSIZE, 32768)]` (region0 = DRAM0 fixed 2GB
    window, region1 = DRAM1 remainder for >2GB; <=2GB single region0; 2ch stored
    addresses /2);
  - 1ch OMC0/OMC1: `orbit_config.omc_channel` (0/1; 2ch must be 2);
  - frequency/DFS/timing/training/power/ODT/etc orbit fields (same channel/type).
- SCP `product/arise2/src/arise2_ddr_runtime.c` parses/validates table and feeds
  CMN600 SNF table, `VMEM_HASH/VMM_HASH +0xC` OMC selection, OMC channel/total
  size, SwInfo; invalid table on chip halts cleanly (`__DSB(); __WFI()`) instead
  of returning `FWK_E_DATA`/USAGE FAULT, AP BL2 times out 20s and J-Link recovers.
- SOC fixed low-address layout + runtime SwInfo ranges allows the same compiled
  firmware to run 1024/2048/4096MB (1ch) or 2048/4096/8192MB (2ch); 1GB desktop
  remains KNOWN_LIMIT due to fixed 512MB GPU window.
- `firmware_image.py` / `ddr_image_tool.py`: validate runtime topology on
  replacement (see above); final board matrix (42 cases, 14 positive PASS with
  real 4K screenshots + 4 x 1GB KNOWN_LIMIT + 24 negative PASS) is under
  `/home/se/proj/arise2/soc_fw/runtime_matrix_final_20261230_r2/`.
- Current branch: `feature/ddr-runtime-config`.
- **GPU mode (separate repo `arise2_gpu`, no GPU card currently)**: core runtime
  parser/validator + OMC/capacity/hash-remap/SwInfo code has been ported into
  `arise2_gpu` `product/arise2` (commit `eb9b657`) and cross-compiles
  (`gpu_ramfw`, 2ch LP5 and 1ch LP4 configs); host parser tests pass; **not
  flashed/booted/tested on GPU card**. `build/gpu.mk` (commit `cc1fd46`) now
  passes `--density/--num-rank/--mixed/--dq-width/--byte-mode/--target-ddr-size/--clean`
  to `gen_ddr_config` and supports `GPU_DDR_TIMING_OVERRIDE` for 4096B runtime
  table replacement; 1ch LP4 1024 `GPU_DDR_DEFAULT_CH=0/1` selects default/fallback
  OMC. Generated LP5 2ch 8192MB and LP4 1ch 1024MB OMC1 tables parse/validate
  correctly. `gpu_onestagefw` link `mem0` overflow remains before onestage
  testing; see `docs/runtime-ddr-config-changes.md` section 6.

## Sync workflow

1. Update local headers from SCP:
   ```bash
   cp .../arise2_omc.h .
   cp .../ddr_config.h ddr_config.h.template   # then re-apply generator knobs
   cp .../build/arise2/include/arise2_config.h .
   ```
2. Update `orbit_config.py` field order/sizes and array dimensions.
3. Update `ddr_config_init.py` defaults and boot-frequency sets.
4. Update `gen_timing_params`, `ddr_config_bin.c`, `gen_ddr_config` and
   `ddr_config.h.template` together.
5. Update GUI (`templates/gui.html`, `gui.py`) for new fields/defaults and
   parser support.
6. Run the validation commands below; refresh goldens only after confirming
   the change is intentional.

Keep `ddr_config.h.template` parameterization over SCP's latest header:
`ORBIT_DENSITY`, `ORBIT_BYTE_MODE`, `ORBIT_MIXED`, `ORBIT_DQ_WIDTH`,
`ORBIT_NUM_RANK`, `ORBIT_LP5_FREQ_SET_6400`, `DDR_TWO_CHANNEL`,
`DDR_FREQ_LEVEL`, `DDR_DEFAULT_CH`.

**Critical include-order rule**: when copying `build/arise2/include/arise2_config.h`,
do not let it unconditionally define `TARGET_DDRSIZE 4096` before
`ddr_config.h` topology knobs are seen. The legacy `gen_ddr_config` path
includes `arise2_config.h` first, so fallback precedence must be:
explicit `TARGET_DDRSIZE` > `TARGET_DDR_SIZE` > derive from
`ORBIT_DENSITY/ORBIT_NUM_RANK/ORBIT_MIXED/ORBIT_DQ_WIDTH` + `DDR_TWO_CHANNEL`
> default 4096.

## Required validation

```bash
cd /home/se/git/ddr_timingtable_gen_tool

make test          # full suite (~171 test functions; see known pre-existing failures below)
make coverage      # optional (needs coverage.py)
./tests/test_struct_layout.sh

python3 -m unittest tests.test_frequency_plan -v
python3 -m unittest tests.test_c_python_parity -v
python3 -m unittest tests.test_build_scp_parity -v
python3 -m unittest tests.test_original_toolchain_compare -v
python3 -m unittest tests.test_timing_parse_compare -v
python3 -m unittest tests.test_ui_roundtrip tests.test_ui_param_coverage -v
python3 -m unittest tests.test_gui_validation tests.test_gui_matrix tests.test_gui_server -v
python3 -m unittest tests.test_web_browser_api -v
python3 -m unittest tests.test_firmware_image -v
```

- `test_build_scp_parity` parses `TIMING_TABLE_GEN_ARGS` / `TIMING_FREQS`
  directly from `scp.mk`, runs build-style CLI + GUI path, and requires
  byte-identical 4 KiB images.
- `test_original_toolchain_compare` runs the original toolchain, assembles
  the image exactly like `scp.mk`, and requires byte-identical output and
  successful GUI parsing.
- `test_ui_param_coverage` fails if a new HTML control has no executable case.
- `test_frequency_plan` validates supported points, presets, Periods conversion,
  PLL/rate-map/ratio constraints and `min-dram-tck`.
- `test_web_browser_api` validates static GitHub Pages build/API/docs copy;
  use headless Firefox/Pyodide smoke against built `_site/` for full UI flows
  (frequency dropdowns, ps/MT/s toggle, JSON load warnings, generate, analyze,
  replace download).
- `test_timing_parse_compare` compares every `timing_param` field against an
  independent ctypes parser.
- `test_c_python_parity` covers the topology/capacity matrix (1ch/2ch,
  density/rank/mixed/dq_width) and requires C/Python byte-identical orbit
  regions. If `test_original_toolchain_compare` fails with
  `region_end[1]=0x47FFFFFFF` vs `0x4FFFFFFFF` (diff around `0x993`), check
  the `arise2_config.h` fallback precedence above first.
- `test_gui_matrix.test_original_repo_4k_images_auto_identify` reads the
  current build output at `/home/se/git/arise2/out/Arise2-chip/bin/` and
  expects default **2ch** `ddr_timing_table_lpddr{4,5}.bin`. If you last built
  1ch/low-capacity firmware, rebuild the default 2ch build (or clean/restore
  that output) before running `make test`; do not modify the test to accept a
  1ch image silently.

### Golden references

Only after an intentional numerical/layout change:

```bash
python3 tools/refresh_golden_refs.py
# update LP4/LP5 EXPECTED_SHA256 in:
#   tests/test_timing_lpddr4.py
#   tests/test_timing_lpddr5.py
```

## GUI behavior contract

- `Load Binary` must restore: DRAM type, channel, density, byte mode, mixed,
  rank/interleaving, freq level, DFS, orbit controls, and timing entries.
- Analyzer output must include `orbit.available`, `byte_mode`, `mixed`,
  `freq_level`, `lp5_freq_set`, `chip`, and full per-entry density arrays.
- Timing-only 4 KiB images (zero config area) must parse entries and report
  `orbit.available = false` instead of failing.
- Customer UI must show fixed MT/s/Gbps dropdowns/derived Periods and keep
  internal/JSON/API values canonical ps (`ensureTimingUnitPs()` resets the unit
  display to ps before loading JSON/analyzed binaries); unsupported loaded
  values must warn and require re-selection, not silently rewrite.
- `Load / Analyze Image...` and `Replace Timing...` must auto-detect SoC FIP/
  FWU_FIP/FWPK vs GPU flash by content; report GPU layout/offset and verify
  bytes outside target are unchanged.
- Regenerate via `python3 gui.py` on port 5010; static site via
  `python3 deploy/build_pages.py --output _site`; force-refresh the browser after
  template changes. Public deployment details: `docs/web-deployment.md`.

## Common failure modes

- Using file size to identify LP4/LP5 or 1/2 channel → always 4096.
- Reading the full struct when the image only has the 388/436-byte prefix.
- Fixed density-array stride `0x14` → corrupt LP4 `t_rfcpb`/`t_xsr`/...
- Using canonical density codes instead of original positional codes.
- Using `[from, upto]` WCK window instead of original `[upto, from]`.
- Hard-failing slow LPDDR5 points outside always-on.
- Forgetting `ddr_config.h` is generated from `ddr_config.h.template`.
- Updating generator but not parser or `fillGuiFromAnalysis` derived fields.
- Defining `TARGET_DDRSIZE` fallback in `arise2_config.h` before topology
  knobs are visible (breaks legacy `gen_ddr_config` region_end parity).
- Forgetting to pass `--target-ddr-size` / topology knobs through BOTH
  `gen_ddr_config` and `ddr_config_bin.c`, or forgetting `--dq-width` in the
  Python orbit path.
- Running `make test` after a 1ch/low-capacity `out/` build without
  regenerating default 2ch timing images (`test_gui_matrix` false failure).
- Changing capacity/regional layout in generator only; the SCP/TF-A/OP-TEE/
  EDK2/U-Boot layout must be updated and board-tested as a full stack (see
  `arise2-soc-ddr-layout`).
- Committing `.coverage`, generated `ddr_config.h`, or override JSON
  (they are gitignored).
- Adding a supported frequency only to `freq_plan.py`/GUI without updating SCP
  PLL/rate-map/SwInfo (or vice versa); keep all support lists synchronized.
- Saving MT/s threshold values into JSON/API/generator payloads (must convert
  back to ps).
- Using filename/fixed offset to decide SoC vs GPU; detection must be
  content-based and raw timing input must never be accepted for replacement.
- Forgetting to copy new customer docs into static Pages build (`_site/docs/`).
- Setting `phy_odt` outside 0..7 (3-bit PHY field masks wrap) or assuming it
  takes effect on recognized SoC boards (board-type override still forces
  their values); unknown/else now keeps table values in new SCP firmware,
  old firmware still forces 5. Also note `mrr_byte_lane` is still overridden
  on `DDR_BIT_SW=1` non-HH firmware; `DDR_BIT_SW` is compile-time only.
- Assuming `otd_ck/cs/ca` affect LP4 (LP4 uses compile-time constants), or
  trying to configure arbitrary MR registers through the runtime `lp4_mr*`/
  `lp5_mr*` shadow fields.
- Treating training checkboxes as unconditional switches: check main-tCK
  gate (CBT/CA Vref), `initial_training`, cold/reboot path and wck_on/800M
  temporary overrides.
- Forgetting to update UI defaults/ranges when code defaults or hardware field
  widths change (keep `orbit_field_registry.py`, `ddr_config_init.py`,
  `templates/gui.html`, docs and tests in sync).

## Commit / push

```bash
git status -sb
git add -A
git commit -m "…"
```

Report the commit hash and test results. Push to GitHub only when the user
requests synchronization (sync `feature/ddr-runtime-config` to the repository's
GitHub remote; do not force-push; keep generated files out of the commit).
Current work branch is `feature/ddr-runtime-config`.
