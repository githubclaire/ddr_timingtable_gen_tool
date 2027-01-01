#!/usr/bin/env python3
"""
Phase 4 — single registry driving CLI flags, GUI form inputs, and JSON
override keys for the orbit_config struct.

Every user-visible orbit_config field is defined here exactly once; callers
iterate ``FIELDS`` to register argparse arguments, emit HTML form inputs, and
translate form/JSON values back into gen_timing_params's internal dict.

This replaces the scattered hand-maintained lists in gen_timing_params and
gui.py and is the hook point for:

- F2 JEDEC validator metadata (per-field min/max)
- F4 YAML schema generation
- P0-6 regression prevention ("GUI emits a flag the CLI doesn't know")
"""
from dataclasses import dataclass, field
from typing import Any, Callable, List, Optional, Tuple


# ODT partial override mask bits (must match C firmware helpers).
# bit0 dq_code, bit1 ca_code, bit2 soc_code, bit3 wck_code, bit4 wck_en,
# bit5 nt_dq_code, bit6 cs_code, bit7 cs_odt_op, bit8 x8_odtd_lower,
# bit9 x8_odtd_upper, bit10 lp4_odte_ck, bit11 lp4_odte_cs, bit12 lp4_odtd_ca
ODT_OVERRIDE_ALL = 0x1FFF
# Default mask is 0: tables without explicit overrides keep the firmware's
# compile-time mr_config.h values (SCP vs GPU tuned LP5 defaults stay intact;
# legacy tables with zero-filled appended tail have the same behavior).
ODT_DEFAULT_MASK = 0

ODT_FIELD_BITS = {
    'odt_dq_code': 0,
    'odt_ca_code': 1,
    'odt_soc_code': 2,
    'odt_wck_code': 3,
    'odt_wck_en': 4,
    'odt_nt_dq_code': 5,
    'odt_cs_code': 6,
    'odt_cs_odt_op': 7,
    'odt_x8_odtd_lower': 8,
    'odt_x8_odtd_upper': 9,
    'odt_lp4_odte_ck': 10,
    'odt_lp4_odte_cs': 11,
    'odt_lp4_odtd_ca': 12,
}

ODT_DEFAULTS = {
    'lpddr4': {
        'odt_override_mask': ODT_DEFAULT_MASK,
        'odt_dq_code': 3,
        'odt_ca_code': 2,
        'odt_soc_code': 4,
        'odt_wck_code': 0,
        'odt_wck_en': 0,
        'odt_nt_dq_code': 0,
        'odt_cs_code': 0,
        'odt_cs_odt_op': 0,
        'odt_x8_odtd_lower': 0,
        'odt_x8_odtd_upper': 0,
        'odt_lp4_odte_ck': 0,
        'odt_lp4_odte_cs': 0,
        'odt_lp4_odtd_ca': 0,
    },
    'lpddr5': {
        'odt_override_mask': ODT_DEFAULT_MASK,
        'odt_dq_code': 5,
        'odt_ca_code': 2,
        'odt_soc_code': 6,
        'odt_wck_code': 5,
        'odt_wck_en': 1,
        'odt_nt_dq_code': 3,
        'odt_cs_code': 0,
        'odt_cs_odt_op': 1,
        'odt_x8_odtd_lower': 0,
        'odt_x8_odtd_upper': 0,
        'odt_lp4_odte_ck': 0,
        'odt_lp4_odte_cs': 0,
        'odt_lp4_odtd_ca': 0,
    },
}


def default_odt_config(dram_type):
    """Effective defaults for the append-only ODT block.

    The returned values are the UI/display defaults (SCP mr_config.h values
    for the selected DRAM type), while odt_override_mask defaults to 0 so a
    generated table leaves the firmware's compile-time constants untouched.
    Explicit mask bits select which stored values override mr_config.h.
    """
    return dict(ODT_DEFAULTS['lpddr5' if dram_type == 'lpddr5' else 'lpddr4'])


@dataclass
class OrbitField:
    name: str                     # canonical orbit_config field name
    cli_flag: str                 # --orbit-... flag used by gen_timing_params
    gui_name: str                 # HTML form input name used by gui.py
    type: Callable[[str], Any] = int
    default: Any = 0
    choices: Optional[Tuple] = None
    help: str = ""
    group: str = "orbit"          # argparse group
    dram_types: Tuple[str, ...] = ("lpddr4", "lpddr5")
    # F2 hook points, populated gradually:
    jedec_min: Optional[int] = None
    jedec_max: Optional[int] = None
    jedec_ref: Optional[str] = None


# Order preserved so argparse --help output is stable.
FIELDS: List[OrbitField] = [
    OrbitField("byte_mode", "--orbit-byte-mode", "orbit-byte-mode",
               default=0, choices=(0, 1),
               help="Byte mode (0=x16, 1=x8); must match dq_width: "
                    "byte_mode=1 iff dq_width==8",
               dram_types=("lpddr4",)),
    OrbitField("mrr_byte_lane", "--orbit-mrr-byte-lane", "mrr-byte-lane",
               default=0x55,
               help="MRR byte-lane select mask (0..0xFF; board/package lane "
                    "swap dependent; default from dq_width: 32->0x11, "
                    "8->0xFF, else 0x55)",
               jedec_min=0, jedec_max=0xFF,
               jedec_ref="8-bit MRR byte-lane mask; board byte-lane swap; "
                         "SCP/GPU DDR_BIT_SW=1 may override at runtime"),
    OrbitField("byte_lane_inversion", "--orbit-byte-lane-inversion",
               "byte-lane-inversion", default=0,
               help="MRR byte-lane bit-inversion mask (0..0xFF; board routing "
                    "where bit order inside a byte lane is reversed)",
               jedec_min=0, jedec_max=0xFF,
               jedec_ref="8-bit byte-lane inversion mask; board bit order"),
    OrbitField("mixed", "--orbit-mixed", "orbit-mixed",
               default=0, choices=(0, 1),
               help="Mixed rank density flag"),
    OrbitField("rank_interleaving", "--orbit-rank-interleaving",
               "orbit-rank-interleaving",
               default=1, choices=(0, 1),
               help="Rank interleaving enable"),
    OrbitField("num_rank", "--orbit-num-rank", "orbit-num-rank",
               default=1, choices=(1, 2),
               help="Number of ranks (max 2)"),
    OrbitField("reboot_with_mrw", "--orbit-reboot-with-mrw",
               "orbit-reboot-with-mrw",
               default=1, choices=(0, 1),
               help="Reboot with MRW"),
    OrbitField("rfm_en", "--orbit-rfm-en", "orbit-rfm-en",
               default=1, choices=(0, 1),
               help="RFM enable (LPDDR4/LPDDR5)"),
    OrbitField("dsm_en", "--orbit-dsm-en", "orbit-dsm-en",
               default=0, choices=(0, 1),
               help="DSM enable (LPDDR5 Deep Sleep Mode)",
               dram_types=("lpddr5",)),
    OrbitField("ca_odt", "--orbit-ca-odt", "orbit-ca-odt",
               default=1, choices=(0, 1),
               help="CA ODT enable"),
    OrbitField("phy_odt", "--orbit-phy-odt", "orbit-phy-odt",
               default=5,
               help="PHY ODT 3-bit code (0..7; SPHY ZQ_CON6 DS0/DS1_TERM; RZQ/N)",
               jedec_min=0, jedec_max=7,
               jedec_ref="SPHY-V9R8 ZQ_CON6.DS0/DS1_TERM 3-bit (0..7); "
                         "register code N = RZQ/N (RZQ=240 ohm); "
                         "SoC chip board override may replace table value"),
    OrbitField("otd_ck", "--orbit-otd-ck", "orbit-otd-ck",
               default=1, choices=(0, 1),
               help="LP5 MR17 ODTD_CK: 0=enable, 1=disable (UI ON maps to 0)"),
    OrbitField("otd_cs", "--orbit-otd-cs", "orbit-otd-cs",
               default=1, choices=(0, 1),
               help="LP5 MR17 ODTD_CS: 0=enable, 1=disable (UI ON maps to 0)"),
    OrbitField("otd_ca", "--orbit-otd-ca", "orbit-otd-ca",
               default=1, choices=(0, 1),
               help="LP5 MR17 ODTD_CA: 0=enable, 1=disable (UI ON maps to 0)"),
    OrbitField("zq_bg_mode", "--orbit-zq-bg-mode", "orbit-zq-bg-mode",
               default=1, choices=(0, 1),
               help="LPDDR5 ZQ background mode",
               dram_types=("lpddr5",)),
    OrbitField("dynamic_power_down", "--orbit-dynamic-power-down",
               "dynamic-power-down",
               default=1, choices=(0, 1),
               help="Dynamic power down enable"),
    OrbitField("dynamic_power_down_threshold",
               "--orbit-dynamic-power-down-threshold",
               "dynamic-power-down-threshold",
               default=65535,
               help="Dynamic power down threshold (ACLK cycles; 16-bit max 65535, OMC UG TIMING_CONFIGURE 0x660)",
               jedec_min=0, jedec_max=65535,
               jedec_ref="OMC UG Table 9.133 TIMING_CONFIGURE 0x660, 16-bit"),
    OrbitField("dynamic_self_refresh", "--orbit-dynamic-self-refresh",
               "dynamic-self-refresh",
               default=1, choices=(0, 1),
               help="Dynamic self refresh enable"),
    OrbitField("dynamic_self_refresh_threshold",
               "--orbit-dynamic-self-refresh-threshold",
               "dynamic-self-refresh-threshold",
               default=32768,
               help="Dynamic self refresh threshold (ACLK cycles; 16-bit max 65535, OMC UG TIMING_CONFIGURE 0x660)",
               jedec_min=0, jedec_max=65535,
               jedec_ref="OMC UG Table 9.133 TIMING_CONFIGURE 0x660, 16-bit"),
    OrbitField("phy_idle_cnt_th", "--orbit-phy-idle-cnt-th",
               "phy-idle-cnt-th", default=128,
               help="PHY idle counter threshold (0..65535, uint16)",
               jedec_min=0, jedec_max=65535,
               jedec_ref="uint16 PHY idle counter threshold"),
    OrbitField("phy_low_power", "--orbit-phy-low-power",
               "phy-low-power", default=0, choices=(0, 1),
               help="PHY low power enable"),
    OrbitField("periodic_training", "--orbit-periodic-training",
               "periodic-training", default=1, choices=(0, 1),
               help="Periodic training enable"),
    OrbitField("periodic_training_period",
               "--orbit-periodic-training-period",
               "periodic-training-period", default=32928,
               help="Periodic training period (us; uint16 effective value; source literal 164000 truncates to 32928)",
               jedec_min=1000, jedec_max=65535,
               jedec_ref="uint16 field; source default 164000 wraps to 32928"),
    OrbitField("temp_sensing", "--orbit-temp-sensing", "temp-sensing",
               default=1, choices=(0, 1),
               help="Temperature sensing enable"),
    OrbitField("temp_sensing_period", "--orbit-temp-sensing-period",
               "temp-sensing-period", default=32000,
               help="Temperature sensing period (us)",
               jedec_min=1000, jedec_max=10_000_000),
    OrbitField("zq_calibration_period", "--orbit-zq-calibration-period",
               "zq-calibration-period", default=160000,
               help="ZQ calibration period (us)",
               jedec_min=1000, jedec_max=10_000_000),
    # Training control (new in the 2026-10 firmware)
    OrbitField("initial_training", "--orbit-initial-training",
               "orbit-initial-training", default=1, choices=(0, 1),
               help="Initial training enable"),
    OrbitField("phy_vref_trn_mode", "--orbit-phy-vref-trn-mode",
               "phy-vref-trn-mode", default=1, choices=(0, 1),
               help="PHY Vref training mode"),
    OrbitField("phy_duty_trn_mode", "--orbit-phy-duty-trn-mode",
               "phy-duty-trn-mode", default=1, choices=(0, 1),
               help="PHY duty training mode"),
    OrbitField("dram_vref_trn_mode", "--orbit-dram-vref-trn-mode",
               "dram-vref-trn-mode", default=1, choices=(0, 1),
               help="DRAM Vref training mode"),
    OrbitField("dram_duty_trn_mode", "--orbit-dram-duty-trn-mode",
               "dram-duty-trn-mode", default=1, choices=(0, 1),
               help="DRAM duty training mode"),
    OrbitField("command_bus_training", "--orbit-command-bus-training",
               "command-bus-training", default=1, choices=(0, 1),
               help="Command bus training enable"),
    OrbitField("ca_vref_training", "--orbit-ca-vref-training",
               "ca-vref-training", default=1, choices=(0, 1),
               help="CA Vref training enable"),
    OrbitField("prbs_training", "--orbit-prbs-training",
               "prbs-training", default=1, choices=(0, 1),
               help="PRBS training enable"),
    OrbitField("reboot_with_training", "--orbit-reboot-with-training",
               "reboot-with-training", default=1, choices=(0, 1),
               help="Reboot with training"),
    OrbitField("init_zq_calibration", "--orbit-init-zq-calibration",
               "init-zq-calibration", default=1, choices=(0, 1),
               help="Initial ZQ calibration enable"),
    OrbitField("zq_calibration", "--orbit-zq-calibration",
               "zq-calibration", default=1, choices=(0, 1),
               help="Periodic ZQ calibration enable"),
    OrbitField("t_refiab", "--orbit-t-refiab", "t-refiab",
               default=3904000, help="tREFI AB (in ps)",
               jedec_min=100_000, jedec_max=10_000_000),
    OrbitField("t_refipb", "--orbit-t-refipb", "t-refipb",
               default=488000, help="tREFI PB (in ps)",
               jedec_min=50_000, jedec_max=10_000_000),
    OrbitField("t_zqcal", "--orbit-t-zqcal", "t-zqcal",
               default=1000000, help="tZQCAL (in ps)",
               jedec_min=100_000, jedec_max=10_000_000),
    # Partial mr_config.h ODT code overrides (appended tail; mask=0 keeps
    # firmware compile-time mr_config.h defaults; explicit --orbit-odt-* code
    # flags without a mask infer their own bit so a single override works).
    OrbitField("odt_override_mask", "--orbit-odt-override-mask",
               "odt-override-mask", default=ODT_DEFAULT_MASK,
               help="ODT override bitmask (0=firmware mr_config.h defaults; "
                    "bit0 DQ,1 CA,2 SOC,3 WCK,4 WCK_EN,5 NT_DQ,6 CS,7 CS_ODT_OP,"
                    "8 X8_LO,9 X8_HI,10 LP4_ODTE_CK,11 LP4_ODTE_CS,12 LP4_ODTD_CA)",
               jedec_min=0, jedec_max=ODT_OVERRIDE_ALL,
               jedec_ref="bitmask of valid ODT code/enable overrides"),
    OrbitField("odt_dq_code", "--orbit-odt-dq-code", "odt-dq-code",
               default=5, help="MR11 OP[2:0] DQ ODT code 0..7 "
                               "(0=disable, 1..6=RZQ/N 240/120/80/60/48/40 ohm, "
                               "7=RFU; LP4 default 3, LP5 default 5; active "
                               "when write_odt timing flag=1)",
               jedec_min=0, jedec_max=7,
               jedec_ref="MR11 OP[2:0] DQ_ODT, 3-bit code (RZQ/N)"),
    OrbitField("odt_ca_code", "--orbit-odt-ca-code", "odt-ca-code",
               default=2, help="MR11 OP[6:4] CA ODT code 0..7 (default 2; "
                               "active when ca_odt enable=1)",
               jedec_min=0, jedec_max=7,
               jedec_ref="MR11 OP[6:4] CA_ODT, 3-bit code (RZQ/N)"),
    OrbitField("odt_soc_code", "--orbit-odt-soc-code", "odt-soc-code",
               default=6, help="LP4 MR22 OP[2:0] / LP5 MR17 OP[2:0] SOC ODT "
                               "code 0..7 (LP4 default 4, LP5 default 6)",
               jedec_min=0, jedec_max=7,
               jedec_ref="SOC_ODT 3-bit code (RZQ/N)"),
    OrbitField("odt_wck_code", "--orbit-odt-wck-code", "odt-wck-code",
               default=5, help="LP5 MR18 OP[2:0] WCK ODT code 0..7 (default 5)",
               jedec_min=0, jedec_max=7,
               jedec_ref="MR18 OP[2:0] WCK_ODT, 3-bit code (RZQ/N)"),
    OrbitField("odt_wck_en", "--orbit-odt-wck-en", "odt-wck-en",
               default=1, choices=(0, 1),
               help="LP5 WCK ODT enable (1=write code, 0=force 0/disabled)"),
    OrbitField("odt_nt_dq_code", "--orbit-odt-nt-dq-code", "odt-nt-dq-code",
               default=3, help="LP5 MR41 OP[7:5] NT DQ ODT code 0..7 "
                               "(default 3; active when nt_odt=1)",
               jedec_min=0, jedec_max=7,
               jedec_ref="MR41 OP[7:5] NT_DQ_ODT, 3-bit code (RZQ/N)"),
    OrbitField("odt_cs_code", "--orbit-odt-cs-code", "odt-cs-code",
               default=0, help="LP5 MR19 OP[7:6] CS ODT code: 0=RZQ/3 (80 ohm), "
                               "1=RZQ/2 (120 ohm), 2=RZQ/1 (240 ohm), 3=RFU",
               jedec_min=0, jedec_max=3,
               jedec_ref="MR19 OP[7:6] CS_ODT, 2-bit value"),
    OrbitField("odt_cs_odt_op", "--orbit-odt-cs-odt-op", "odt-cs-odt-op",
               default=1, choices=(0, 1),
               help="LP5 MR11 OP[7] CS ODT behavior option (default 1)"),
    OrbitField("odt_x8_odtd_lower", "--orbit-odt-x8-odtd-lower",
               "odt-x8-odtd-lower", default=0, choices=(0, 1),
               help="x8/byte-mode only: lower byte ODTD: 0=follow, 1=disable"),
    OrbitField("odt_x8_odtd_upper", "--orbit-odt-x8-odtd-upper",
               "odt-x8-odtd-upper", default=0, choices=(0, 1),
               help="x8/byte-mode only: upper byte ODTD: 0=follow, 1=disable"),
    OrbitField("odt_lp4_odte_ck", "--orbit-odt-lp4-odte-ck",
               "odt-lp4-odte-ck", default=0, choices=(0, 1),
               help="LP4 MR22 OP[3] ODTE_CK: 0=enable, 1=disable"),
    OrbitField("odt_lp4_odte_cs", "--orbit-odt-lp4-odte-cs",
               "odt-lp4-odte-cs", default=0, choices=(0, 1),
               help="LP4 MR22 OP[4] ODTE_CS: 0=enable, 1=disable"),
    OrbitField("odt_lp4_odtd_ca", "--orbit-odt-lp4-odtd-ca",
               "odt-lp4-odtd-ca", default=0, choices=(0, 1),
               help="LP4 MR22 OP[5] ODTD_CA: 0=enable, 1=disable"),
]


def register_argparse(parser, group=None):
    """Add every FIELDS entry as a ``--orbit-*`` argument on ``parser``.

    Skips fields whose CLI flag has already been registered (idempotent —
    the existing gen_timing_params code still hand-adds these, so this
    function's job is to *cover the gap*).
    """
    target = group if group is not None else parser
    existing = set()
    for act in getattr(parser, "_actions", []):
        for opt in getattr(act, "option_strings", []):
            existing.add(opt)
    for f in FIELDS:
        if f.cli_flag in existing:
            continue
        kwargs = dict(type=f.type, default=f.default, help=f.help)
        if f.choices is not None:
            kwargs["choices"] = list(f.choices)
        target.add_argument(f.cli_flag, **kwargs)


def validate_orbit_values(values):
    """Validate scalar orbit_config values against registry choices/ranges.

    ``values`` maps canonical orbit_config field names to values (int/str).
    Returns a list of human-readable error strings (empty when valid).
    Used by ddr_config_init / gen_timing_params so CLI, JSON and Web API
    reject out-of-range values instead of silently truncating them.
    """
    errors = []
    by_name = {f.name: f for f in FIELDS}
    for name, raw in (values or {}).items():
        f = by_name.get(name)
        if f is None or raw is None:
            continue
        try:
            if isinstance(raw, str):
                s = raw.strip()
                try:
                    val = int(s, 0)
                except ValueError:
                    val = int(s, 10)
            else:
                val = int(raw)
        except (TypeError, ValueError):
            errors.append("%s=%r is not an integer" % (name, raw))
            continue
        if f.choices is not None and val not in f.choices:
            errors.append("%s=%d not in allowed values %r" % (name, val, tuple(f.choices)))
            continue
        if f.jedec_min is not None and val < f.jedec_min:
            errors.append("%s=%d below minimum %d%s" % (
                name, val, f.jedec_min,
                (" (%s)" % f.jedec_ref) if f.jedec_ref else ""))
        if f.jedec_max is not None and val > f.jedec_max:
            errors.append("%s=%d above maximum %d%s" % (
                name, val, f.jedec_max,
                (" (%s)" % f.jedec_ref) if f.jedec_ref else ""))
    return errors


def json_override_from_params(params, is_checked=None, to_int=None):
    """Build a JSON override dict from an arbitrary GUI form dict.

    The GUI's form inputs use hyphen-delimited names (``orbit-dsm-en``).
    Returns a dict keyed by canonical struct field name.
    """
    if is_checked is None:
        def is_checked(v): return v in ("1", "true", True)
    if to_int is None:
        def to_int(v):
            if v in (None, ""):
                return None
            try:
                return int(float(v))
            except (TypeError, ValueError):
                return None

    out = {}
    for f in FIELDS:
        raw = params.get(f.gui_name)
        if raw is None:
            continue
        if f.choices == (0, 1):
            out[f.name] = 1 if is_checked(raw) else 0
        else:
            v = to_int(raw)
            if v is not None:
                out[f.name] = v
    return out


def flag_names():
    return [f.cli_flag for f in FIELDS]


def gui_names():
    return [f.gui_name for f in FIELDS]
