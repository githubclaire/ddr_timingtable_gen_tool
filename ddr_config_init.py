#!/usr/bin/env python3
"""
Python implementation of ddr_config_init() and orbit_update_chips().

Reference: SCP-firmware/product/arise2/module/arise2_omc/include/ddr_config.h
(2026-12-29) and arise2_omc.h (2026-11-06).

The generated binary is byte-identical to the C path (ddr_config_bin.c +
ddr_config.h.template) for the same inputs; tests/test_c_python_parity.py
enforces this.
"""

import ctypes

from orbit_config import (
    orbit_config, chip_config, create_orbit_config,
    DRAM0_BASE, DRAM0_SIZE, DRAM1_BASE, DRAM1_SIZE,
    OMC_REGISTER_BASE0_0, OMC_REGISTER_BASE0_1,
    OMC_REGISTER_BASE1_0, OMC_REGISTER_BASE1_1,
    PHY_REGISTER_BASE0_0, PHY_REGISTER_BASE0_1,
    PHY_REGISTER_BASE1_0, PHY_REGISTER_BASE1_1,
    CH_256, BG_NOINT, PAGE_SIZE_16, BY_MC, MAXSIZEOF_TIMINGTAB,
    TIMING_TABLE_BIN_SIZE, EMMC_CM4_TIME_TB_SIZE, orbit_config_prefix_size,
)

# Per-level tCK sets from ddr_config.h (entry 0 is the main frequency, the
# rest are DFS tiers).  Keep in lockstep with build/scp.mk's TIMING_FREQS_*.
LP5_T_CK_SETS = {
    0: (1256, 1672, 2512, 5000),   # 6400 main + 4800/3200/800M
    1: (1332, 1672, 2512, 5000),   # 6000 main + 4800/3200/800M
    2: (1456, 1672, 2512, 5000),   # 5500 main + 4800/3200/800M
    3: (1672, 2512, 5000),         # 4800 main + 3200/800M
    4: (2512, 5000),               # 3200 main + 800M
}
LP4_T_CK_SETS = {
    0: (471, 938, 1631, 2500),
    1: (471, 938, 1631, 2500),
    2: (938, 1631, 2500),
    3: (1631, 2500),
    4: (2500,),
}

# Positional density-code tables used by the original SCP toolchain.
# LPDDR4 16 Gb is code 6 (not the canonical 7).
BUILD_DENSITIES = {
    'lpddr4': (2, 3, 4, 6, 8, 12, 16),
    'lpddr5': (1, 2, 3, 4, 6, 8, 12, 16, 24, 32),
}


def get_build_density_code(density, dram_type):
    try:
        return BUILD_DENSITIES[dram_type].index(density)
    except ValueError:
        return 0


def safe_setattr(cfg, name, value):
    """Set attribute if it exists, otherwise ignore (LP4/LP5 differences)."""
    if hasattr(cfg, name):
        setattr(cfg, name, value)


def calculate_target_ddr_size_mb(density, num_rank=1, mixed=0,
                                 dq_width=16, two_channel=False,
                                 ctrl_dq_width=16):
    """Derive total DDR capacity in MB from topology.

    Mirrors the ddr_config.h fallback formula:
      total = 128 * chip_size_gb * NUM_OF_OMC * rank_density_factor
    where chip_size_gb = density * ctrl_dq_width / dq_width,
    NUM_OF_OMC = 2 * channel_count and rank_density_factor is
    1 (rank1), 2 (rank2) or 3 (rank2 mixed: density + 2*density).
    """
    if int(num_rank) not in (1, 2):
        raise ValueError("num_rank must be 1 or 2")
    chip_size_gb = (int(density) * int(ctrl_dq_width)) // int(dq_width)
    if chip_size_gb <= 0:
        raise ValueError("invalid density/dq_width combination")
    if int(num_rank) == 2:
        rank_factor = 3 if mix_is_truthy(mixed) else 2
    else:
        rank_factor = 1
    channels = 2 if two_channel else 1
    num_of_omc = 2 * channels
    return 128 * chip_size_gb * num_of_omc * rank_factor


def mix_is_truthy(value):
    try:
        return int(value) == 1
    except (TypeError, ValueError):
        return bool(value)


def orbit_update_chips(cfg, byte_mode, mixed, dram_type):
    """Update chip geometry (mirrors orbit_update_chips() in ddr_config.h)."""
    base_density = cfg.density
    for i in range(cfg.num_rank):
        density = base_density * 2 if (i == 1 and mix_is_truthy(mixed)) else base_density
        cfg.chip[i].num_col = 10
        cfg.chip[i].num_bg = 0
        cfg.chip[i].size = density * cfg.ctrl_dq_width // cfg.dq_width

        if dram_type == 'lpddr4':
            cfg.chip[i].num_bank = 3
            if density == 2:
                cfg.chip[i].num_row = 14 + (1 if byte_mode == 1 else 0)
            elif density in (3, 4):
                cfg.chip[i].num_row = 15 + (1 if byte_mode == 1 else 0)
            elif density in (6, 8):
                cfg.chip[i].num_row = 16 + (1 if byte_mode == 1 else 0)
            elif density in (12, 16):
                cfg.chip[i].num_row = 17 + (1 if byte_mode == 1 else 0)
        else:
            cfg.chip[i].num_bank = 4
            if density == 2:
                cfg.chip[i].num_row = 13 + (1 if byte_mode == 1 else 0)
            elif density in (3, 4):
                cfg.chip[i].num_row = 14 + (1 if byte_mode == 1 else 0)
            elif density in (6, 8):
                cfg.chip[i].num_row = 15 + (1 if byte_mode == 1 else 0)
            elif density in (12, 16):
                cfg.chip[i].num_row = 16 + (1 if byte_mode == 1 else 0)
            elif density in (24, 32):
                cfg.chip[i].num_row = 17 + (1 if byte_mode == 1 else 0)


def _t_ck_set(dram_type, ddr_freq_level, lp5_freq_set=None):
    # lp5_freq_set is a legacy no-op: DDR_FREQ_LEVEL now selects the LP5
    # boot set (0=6400, 1=6000, 2=5500, 3=4800, 4=3200).
    if lp5_freq_set is not None and str(lp5_freq_set) not in ('6000', '6400'):
        raise ValueError("lp5_freq_set must be '6000' or '6400', got %r" % lp5_freq_set)
    level = int(ddr_freq_level)
    if not 0 <= level <= 4:
        raise ValueError("ddr_freq_level must be in [0, 4]")
    sets = LP5_T_CK_SETS if dram_type == 'lpddr5' else LP4_T_CK_SETS
    return sets[level]


def ddr_config_init(cfg, dram_type='lpddr5', two_channel=False, density=16,
                    byte_mode=0, mixed=0, default_ch=0, ddr_freq_level=0,
                    lp5_freq_set=None, target_ddr_size_mb=None, **kwargs):
    """Initialize an orbit_config struct with SCP-firmware defaults.

    Parameters mirror ddr_config.h.  Any keyword argument matching a scalar
    struct field overrides that field after the defaults are applied.
    """
    try:
        from orbit_field_registry import (
            validate_orbit_values, default_odt_config, ODT_FIELD_BITS,
            ODT_DEFAULT_MASK,
        )
        _orbit_errors = validate_orbit_values(kwargs)
        if _orbit_errors:
            raise ValueError('; '.join(_orbit_errors))
    except ImportError:
        validate_orbit_values = None
        default_odt_config = None
        ODT_FIELD_BITS = {}
        ODT_DEFAULT_MASK = 0

    # Byte mode is not an independent physical choice: the timing engine
    # derives x8 byte mode from dq_width==8, and orbit_update_chips() adds the
    # x8 row bit when byte_mode==1.  Reject mismatches instead of generating a
    # table whose timing geometry and chip geometry disagree.
    dq_width_val = int(kwargs.get('dq_width', 16))
    if dq_width_val not in (4, 8, 16, 32):
        raise ValueError('dq_width must be one of 4, 8, 16, 32 (got %r)' % dq_width_val)
    expected_byte_mode = 1 if dq_width_val == 8 else 0
    try:
        byte_mode_val = int(byte_mode)
    except (TypeError, ValueError):
        raise ValueError('byte_mode must be 0 or 1 (got %r)' % (byte_mode,))
    if byte_mode_val not in (0, 1):
        raise ValueError('byte_mode must be 0 or 1 (got %r)' % (byte_mode,))
    if byte_mode_val != expected_byte_mode:
        raise ValueError(
            'byte_mode=%d does not match dq_width=%d (byte_mode must be %d: '
            'x8 byte mode requires dq_width=8; all other DQ widths use '
            'byte_mode=0)' % (byte_mode_val, dq_width_val,
                              expected_byte_mode))

    # --- Clock / timingtable_size / DFS levels -----------------------------
    cfg.reboot = 0
    cfg.rclk_t_ck = 20000
    cfg.boot_t_ck = 20000
    cfg.boot_t_ck_low = 83333

    t_ck_set = _t_ck_set(dram_type, ddr_freq_level, lp5_freq_set)
    cfg.timingtable_size = len(t_ck_set)
    cfg.dram_t_ck = t_ck_set[0]
    # Optional explicit main-frequency override (GUI dram-tck / JSON
    # dram_t_ck).  Applied before derived fields such as lpddr4_rpre.
    if kwargs.get('dram_t_ck') is not None:
        cfg.dram_t_ck = int(kwargs['dram_t_ck'])
    # Remaining (slower) points go into dfs_lvl_t_ck; unused slots stay zero.
    for i in range(MAXSIZEOF_TIMINGTAB - 1):
        cfg.dfs_lvl_t_ck[i] = t_ck_set[i + 1] if i + 1 < len(t_ck_set) else 0

    # --- Density ------------------------------------------------------------
    cfg.density = int(density)
    if 'density_code' in kwargs:
        cfg.density_code = int(kwargs['density_code'])
    else:
        cfg.density_code = get_build_density_code(cfg.density, dram_type)

    # --- Training control (modified defaults in current firmware) ----------
    cfg.initial_training = kwargs.get('initial_training', 1)
    cfg.phy_vref_trn_mode = kwargs.get('phy_vref_trn_mode', 1)
    cfg.phy_duty_trn_mode = kwargs.get('phy_duty_trn_mode', 1)
    cfg.dram_vref_trn_mode = kwargs.get('dram_vref_trn_mode', 1)
    cfg.dram_duty_trn_mode = kwargs.get('dram_duty_trn_mode', 1)
    cfg.command_bus_training = kwargs.get('command_bus_training', 1)
    cfg.ca_vref_training = kwargs.get('ca_vref_training', 1)
    cfg.prbs_training = kwargs.get('prbs_training', 1)
    cfg.reboot_with_training = kwargs.get('reboot_with_training', 1)
    cfg.init_zq_calibration = kwargs.get('init_zq_calibration', 1)
    cfg.zq_calibration = kwargs.get('zq_calibration', 1)
    cfg.zq_calibration_period = kwargs.get('zq_calibration_period', 160000)

    # --- DRAM address configuration ----------------------------------------
    rank_count = int(kwargs.get('num_rank', 1))
    dq_width = int(kwargs.get('dq_width', 16))
    if target_ddr_size_mb is None:
        total_mb = calculate_target_ddr_size_mb(
            cfg.density, num_rank=rank_count, mixed=mixed,
            dq_width=dq_width, two_channel=two_channel)
    else:
        total_mb = int(target_ddr_size_mb)
        if total_mb <= 0:
            raise ValueError("target_ddr_size_mb must be positive")
    total_bytes = total_mb * 1024 * 1024
    dram0_bytes = DRAM0_SIZE
    high_bytes = total_bytes - dram0_bytes
    if total_bytes > dram0_bytes:
        cfg.num_of_region = 2
        cfg.region_start[0] = DRAM0_BASE
        cfg.region_end[0] = DRAM0_BASE + DRAM0_SIZE - 1
        cfg.region_start[1] = DRAM1_BASE
        cfg.region_end[1] = DRAM1_BASE + high_bytes - 1
    else:
        cfg.num_of_region = 1
        cfg.region_start[0] = DRAM0_BASE
        cfg.region_end[0] = DRAM0_BASE + total_bytes - 1
        cfg.region_start[1] = 0
        cfg.region_end[1] = 0
    cfg.num_of_ch[0] = 2
    cfg.num_of_ch[1] = 2

    if two_channel:
        cfg.region_start[0] //= 2
        cfg.region_end[0] //= 2
        cfg.region_start[1] //= 2
        cfg.region_end[1] //= 2

    # --- APB base addresses / active OMC channel ---------------------------
    if two_channel:
        cfg.omc_channel = 2
        cfg.base_addr = OMC_REGISTER_BASE0_0
        cfg.phy_base_addr = PHY_REGISTER_BASE0_0
        cfg.base_addr_id[0] = OMC_REGISTER_BASE0_0
        cfg.base_addr_id[1] = OMC_REGISTER_BASE0_1
        cfg.base_addr_id[2] = OMC_REGISTER_BASE1_0
        cfg.base_addr_id[3] = OMC_REGISTER_BASE1_1
        cfg.phy_base_addr_id[0] = PHY_REGISTER_BASE0_0
        cfg.phy_base_addr_id[1] = PHY_REGISTER_BASE0_1
        cfg.phy_base_addr_id[2] = PHY_REGISTER_BASE1_0
        cfg.phy_base_addr_id[3] = PHY_REGISTER_BASE1_1
    elif int(default_ch) == 1:
        cfg.omc_channel = 1
        cfg.base_addr = OMC_REGISTER_BASE1_0
        cfg.phy_base_addr = PHY_REGISTER_BASE1_0
        cfg.base_addr_id[0] = OMC_REGISTER_BASE1_0
        cfg.base_addr_id[1] = OMC_REGISTER_BASE1_1
        cfg.phy_base_addr_id[0] = PHY_REGISTER_BASE1_0
        cfg.phy_base_addr_id[1] = PHY_REGISTER_BASE1_1
    else:
        cfg.omc_channel = 0
        cfg.base_addr = OMC_REGISTER_BASE0_0
        cfg.phy_base_addr = PHY_REGISTER_BASE0_0
        cfg.base_addr_id[0] = OMC_REGISTER_BASE0_0
        cfg.base_addr_id[1] = OMC_REGISTER_BASE0_1
        cfg.phy_base_addr_id[0] = PHY_REGISTER_BASE0_0
        cfg.phy_base_addr_id[1] = PHY_REGISTER_BASE0_1

    # --- Customer request spec (fixed) -------------------------------------
    if dram_type == 'lpddr5':
        cfg.phy_freq_ratio = kwargs.get('phy_freq_ratio', 1)
        cfg.omc_freq_ratio = kwargs.get('omc_freq_ratio', 1)
    else:
        cfg.phy_freq_ratio = kwargs.get('phy_freq_ratio', 2)
        cfg.omc_freq_ratio = kwargs.get('omc_freq_ratio', 2)

    cfg.int_cpipe_depth = kwargs.get('int_cpipe_depth', 1)
    cfg.int_dpipe_depth = kwargs.get('int_dpipe_depth', 1)
    cfg.cpipe_depth = kwargs.get('cpipe_depth', cfg.int_cpipe_depth)
    cfg.dpipe_depth = kwargs.get('dpipe_depth', cfg.int_dpipe_depth)
    cfg.dram_boot = BY_MC
    cfg.reqq_depth = 40
    cfg.ctrl_dq_width = 16
    cfg.dq_width = dq_width_val
    cfg.ch_intr_size = CH_256

    dq_w = cfg.dq_width
    if dq_w == 32:
        default_lane = 0x11
    elif dq_w == 8:
        default_lane = 0xFF
    else:
        default_lane = 0x55

    def _mask_value(raw, default):
        if raw is None:
            return default
        if isinstance(raw, str):
            text = raw.strip()
            try:
                return int(text, 0)
            except ValueError:
                return int(text, 10)
        return int(raw)

    cfg.mrr_byte_lane = _mask_value(kwargs.get('mrr_byte_lane'), default_lane)
    cfg.byte_lane_inversion = _mask_value(
        kwargs.get('byte_lane_inversion'), 0)
    cfg.chip[0].size = cfg.density * cfg.ctrl_dq_width // cfg.dq_width
    cfg.chip[1].size = cfg.density * cfg.ctrl_dq_width // cfg.dq_width
    # N.B. orbit_update_chips() below updates each rank's size using the
    # effective rank density (rank1 doubles in mixed mode).
    cfg.fsp_op = 0
    cfg.fsp_wr = 0

    # --- Customer request spec (modifiable) --------------------------------
    cfg.rank_interleaving = kwargs.get('rank_interleaving', 1)
    cfg.num_rank = kwargs.get('num_rank', 1)
    cfg.reboot_with_mrw = kwargs.get('reboot_with_mrw', 1)

    # --- Memory features ----------------------------------------------------
    cfg.rfm_en = kwargs.get('rfm_en', 1)
    cfg.dsm_en = kwargs.get('dsm_en', 0)
    cfg.ca_odt = kwargs.get('ca_odt', 1)
    cfg.phy_odt = int(kwargs.get('phy_odt', 5))
    cfg.otd_ck = kwargs.get('otd_ck', 1)
    cfg.otd_cs = kwargs.get('otd_cs', 1)
    cfg.otd_ca = kwargs.get('otd_ca', 1)
    if dram_type == 'lpddr5':
        safe_setattr(cfg, 'zq_bg_mode', kwargs.get('zq_bg_mode', 1))
    else:
        safe_setattr(cfg, 'lpddr4_rpre',
                     kwargs.get('lpddr4_rpre', 1 if cfg.dram_t_ck > 937 else 0))

    # --- PHY feature --------------------------------------------------------
    cfg.phy_ind_mode_en = 0

    # --- Periodic training / power management ------------------------------
    cfg.periodic_training = kwargs.get('periodic_training', 1)
    cfg.periodic_training_period = kwargs.get('periodic_training_period', 32928)
    cfg.temp_sensing = kwargs.get('temp_sensing', 1)
    cfg.temp_sensing_period = kwargs.get('temp_sensing_period', 32000)
    cfg.dynamic_self_refresh = kwargs.get('dynamic_self_refresh', 1)
    cfg.dynamic_self_refresh_threshold = kwargs.get(
        'dynamic_self_refresh_threshold', 32768)
    cfg.dynamic_power_down = kwargs.get('dynamic_power_down', 1)
    cfg.dynamic_power_down_threshold = kwargs.get(
        'dynamic_power_down_threshold', 65535)
    cfg.regional_clock_gating = kwargs.get('regional_clock_gating', 0)
    cfg.dram_clock_gating = kwargs.get('dram_clock_gating', 0)
    cfg.phy_clock_gating = kwargs.get('phy_clock_gating', 0)
    cfg.phy_low_power = kwargs.get('phy_low_power', 0)
    cfg.phy_idle_cnt_th = kwargs.get('phy_idle_cnt_th', 128)

    if dram_type == 'lpddr5':
        cfg.bg_intr_size = PAGE_SIZE_16
    else:
        cfg.bg_intr_size = BG_NOINT

    # --- Timing parameters --------------------------------------------------
    cfg.t_refiab = kwargs.get('t_refiab', 3904000)
    cfg.t_refipb = kwargs.get('t_refipb', 488000)
    cfg.t_zqcal = kwargs.get('t_zqcal', 1000000)

    if dram_type == 'lpddr5':
        cfg.link_err_cnt_th = kwargs.get('link_err_cnt_th', 2)
    else:
        cfg.link_err_cnt_th = kwargs.get('link_err_cnt_th', 0)

    # --- Unsupported / fixed ------------------------------------------------
    cfg.tctrlupd_interval = 0
    cfg.lp_wakeup[0] = 4
    cfg.lp_wakeup[1] = 4
    cfg.lp_wakeup[2] = 4
    cfg.half_dq_en = 0

    # Partial mr_config.h ODT overrides (append-only tail).  Default mask is
    # 0: every field is stored as 0 and firmware falls back to compile-time
    # mr_config.h values (SCP defaults or GPU tuned LP5 defaults).  A mask bit
    # selects the corresponding stored field.  If the caller provides explicit
    # ODT code/enable fields without odt_override_mask, infer those bits so a
    # single CLI/API override works; an explicit mask (including 0) wins.
    if default_odt_config is not None:
        odt_defs = default_odt_config(dram_type)

        def _odt_int(raw):
            if isinstance(raw, str):
                text = raw.strip()
                try:
                    return int(text, 0)
                except ValueError:
                    return int(text, 10)
            return int(raw)

        mask_in = kwargs.get('odt_override_mask', None)
        if mask_in is None:
            odt_mask = ODT_DEFAULT_MASK
            for key, bit in ODT_FIELD_BITS.items():
                if kwargs.get(key) is not None:
                    odt_mask |= 1 << bit
        else:
            odt_mask = _odt_int(mask_in)
        cfg.odt_override_mask = odt_mask
        for key, bit in ODT_FIELD_BITS.items():
            if odt_mask & (1 << bit):
                value = kwargs.get(key)
                if value is None:
                    value = odt_defs[key]
                setattr(cfg, key, _odt_int(value))
            else:
                setattr(cfg, key, 0)

    # --- Chip geometry ------------------------------------------------------
    orbit_update_chips(cfg, byte_mode, mixed, dram_type)

    # --- DFS level override (GUI/JSON sends an explicit 3-entry list) ------
    # ``dfs_lvl_t_ck`` uses 0 for unused trailing slots; timingtable_size is
    # derived from the number of active nonzero DFS points plus the main.
    # gen_timing_params validates contiguity/order/exact timing-entry match.
    dfs_override = kwargs.get('dfs_lvl_t_ck')
    if dfs_override is not None:
        active_dfs = 0
        for i in range(MAXSIZEOF_TIMINGTAB - 1):
            value = int(dfs_override[i]) if i < len(dfs_override) else 0
            cfg.dfs_lvl_t_ck[i] = value
            if value != 0:
                active_dfs += 1
        cfg.timingtable_size = 1 + active_dfs

    # --- Additional scalar overrides (JSON / CLI) --------------------------
    # ctypes arrays/structures are skipped: assigning a scalar to them fails.
    field_types = dict(cfg._fields_)
    handled = {
        'density', 'density_code', 'phy_freq_ratio', 'omc_freq_ratio',
        'int_cpipe_depth', 'int_dpipe_depth', 'cpipe_depth', 'dpipe_depth',
        'dq_width', 'mrr_byte_lane', 'byte_lane_inversion',
        'rank_interleaving', 'num_rank', 'reboot_with_mrw', 'rfm_en',
        'dsm_en', 'ca_odt', 'phy_odt', 'otd_ck', 'otd_cs', 'otd_ca',
        'zq_bg_mode', 'lpddr4_rpre', 'periodic_training',
        'periodic_training_period', 'temp_sensing', 'temp_sensing_period',
        'dynamic_self_refresh', 'dynamic_self_refresh_threshold',
        'dynamic_power_down', 'dynamic_power_down_threshold',
        'regional_clock_gating', 'dram_clock_gating', 'phy_clock_gating',
        'phy_low_power', 'phy_idle_cnt_th', 't_refiab', 't_refipb',
        't_zqcal', 'link_err_cnt_th', 'initial_training',
        'phy_vref_trn_mode', 'phy_duty_trn_mode', 'dram_vref_trn_mode',
        'dram_duty_trn_mode', 'command_bus_training', 'ca_vref_training',
        'prbs_training', 'reboot_with_training', 'init_zq_calibration',
        'zq_calibration', 'zq_calibration_period',
        'odt_override_mask', 'odt_dq_code', 'odt_ca_code', 'odt_soc_code',
        'odt_wck_code', 'odt_wck_en', 'odt_nt_dq_code', 'odt_cs_code',
        'odt_cs_odt_op', 'odt_x8_odtd_lower', 'odt_x8_odtd_upper',
        'odt_lp4_odte_ck', 'odt_lp4_odte_cs', 'odt_lp4_odtd_ca',
    }
    for key, value in kwargs.items():
        if key in handled or key not in field_types:
            continue
        ftype = field_types[key]
        if issubclass(ftype, (ctypes.Array, ctypes.Structure)):
            continue
        setattr(cfg, key, int(value))


def generate_orbit_config_binary(dram_type='lpddr5', two_channel=False, density=16,
                                 byte_mode=0, mixed=0, output_file='ddr_timing_table.bin',
                                 offset=0x800, **kwargs):
    """Generate the orbit_config prefix and write it at ``offset``.

    Mirrors the SCP build:
      * timing table occupies 0x000..0x7FF (max 6 LP4 / 5 LP5 entries),
      * orbit_config prefix starts at 0x800,
      * the per-DRAM image is padded to 4 KiB.
    Only the prefix through ``prbs_result`` is written; the runtime training
    result arrays are intentionally excluded.
    """
    if offset != EMMC_CM4_TIME_TB_SIZE:
        raise ValueError("orbit_config must be written at 0x%x" %
                         EMMC_CM4_TIME_TB_SIZE)

    cfg = create_orbit_config(dram_type, two_channel)
    ddr_config_init(cfg, dram_type=dram_type, two_channel=two_channel,
                    density=density, byte_mode=byte_mode, mixed=mixed, **kwargs)

    prefix_len = orbit_config_prefix_size(dram_type, two_channel)
    if offset + prefix_len > TIMING_TABLE_BIN_SIZE:
        raise ValueError("orbit_config prefix does not fit in the 4 KiB image")

    with open(output_file, 'r+b') as f:
        f.seek(0, 2)
        if f.tell() > offset:
            raise ValueError(
                "timing table is %d bytes but the orbit_config area starts at 0x%x; "
                "reduce the number of periods" % (f.tell(), offset))
        f.seek(offset)
        struct_data = ctypes.string_at(ctypes.addressof(cfg), prefix_len)
        f.write(struct_data)
        # Match the SCP build's ``dd bs=1 count=4k`` padding.
        f.truncate(TIMING_TABLE_BIN_SIZE)

    print("Written orbit_config prefix (%d bytes) to %s at offset 0x%x"
          % (prefix_len, output_file, offset))


if __name__ == '__main__':
    generate_orbit_config_binary()
