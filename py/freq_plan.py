"""Frequency-plan linkage and validation for orbit_config + timing table.

Design contract (see docs/parameter-relationships.md and
docs/customer-customization-plan.md):

* ``DDR_FREQ_LEVEL`` / ``--orbit-freq-level`` selects a built-in preset:
  ``dram_t_ck`` (main/boot, the fastest active point), ``dfs_lvl_t_ck[]``
  (slower DVFS points) and ``timingtable_size`` (1..MAXSIZEOF_TIMINGTAB).
* The timing table entries (``periods`` converted by the LP5 WCK ratio) must
  contain every active active point by exact internal tCK value; SCP
  ``orbit_init`` / ``orbit_dfs`` search ``timing_params[0..3]`` by equality
  and fail with ``ORBIT_ERR_NO_DRAM_FREQUENCY`` if a point is missing.
* Custom DFS/main values are allowed only if they are supported by the
  SCP firmware's table-only PLL lookup and ``ddr_t_ck_rate_map``.  With
  ``ORBIT_PLL_SOLVER_EN=0`` (current firmware default), any other tCK cannot
  be programmed at runtime even if a timing entry exists.
"""

MAX_SLOTS = 4
DFS_SLOTS = MAX_SLOTS - 1

# Keep in lockstep with SCP-firmware ddr_config.h t_ck_set tables.
LEVEL_TCK_SETS = {
    'lpddr5': {
        0: (1256, 1672, 2512, 5000),
        1: (1332, 1672, 2512, 5000),
        2: (1456, 1672, 2512, 5000),
        3: (1672, 2512, 5000),
        4: (2512, 5000),
    },
    'lpddr4': {
        0: (471, 938, 1631, 2500),
        1: (471, 938, 1631, 2500),
        2: (938, 1631, 2500),
        3: (1631, 2500),
        4: (2500,),
    },
}

# Canonical input periods matching each preset (LP5 tWCK, LP4 tCK).
# For LP5 these are the SCP build's TIMING_FREQS_DDR5 lists; multiplying by
# the 4:1/2:1 WCK ratio yields LEVEL_TCK_SETS[level].
LEVEL_PERIOD_PRESETS = {
    'lpddr5': {
        0: (314, 418, 628, 2500),
        1: (333, 418, 628, 2500),
        2: (364, 418, 628, 2500),
        3: (418, 628, 2500),
        4: (628, 2500),
    },
    'lpddr4': {
        0: (471, 938, 1631, 2500),
        1: (471, 938, 1631, 2500),
        2: (938, 1631, 2500),
        3: (1631, 2500),
        4: (2500,),
    },
}

# SCP-firmware orbit_raw_functions.c pll_lookup_table entries (period, ratio)
# excluding boot 20000.  Table-only mode is the firmware default.
PLL_TCK_RATIOS = {
    'lpddr5': frozenset({
        (1256, 4), (1332, 4), (1428, 4), (1456, 4), (1672, 4),
        (2224, 4), (2512, 4), (5000, 2), (5000, 4),
    }),
    'lpddr4': frozenset({
        (471, 2), (938, 2), (1631, 2), (2500, 2),
    }),
}

# SCP-firmware mod_arise2_omc.c ddr_t_ck_rate_map t_ck keys.
RATE_MAP_TCKS = {
    'lpddr5': frozenset({1256, 1332, 1428, 1456, 1672, 2224, 2512, 5000, 10000}),
    'lpddr4': frozenset({471, 938, 1631, 2500}),
}

# Externally selectable DFS/main internal tCK values: must be in both the
# PLL lookup table and the runtime rate map.
SUPPORTED_TCKS = {
    'lpddr5': (1256, 1332, 1428, 1456, 1672, 2224, 2512, 5000),
    'lpddr4': (471, 938, 1631, 2500),
}


def level_table(dram_type, level):
    try:
        level = int(level)
        return tuple(LEVEL_TCK_SETS[dram_type][level])
    except (KeyError, TypeError, ValueError):
        raise ValueError('invalid ddr_freq_level %r for %s' %
                         (level, dram_type))


def level_period_preset(dram_type, level):
    try:
        level = int(level)
        return list(LEVEL_PERIOD_PRESETS[dram_type][level])
    except (KeyError, TypeError, ValueError):
        raise ValueError('invalid ddr_freq_level %r for %s' %
                         (level, dram_type))


def derive_plan_from_level(dram_type, level):
    table = level_table(dram_type, level)
    dfs = list(table[1:]) + [0] * (DFS_SLOTS - (len(table) - 1))
    return table[0], dfs, len(table)


def apply_plan_overrides(dram_type, level, dfs_override=None,
                         dram_t_ck_override=None):
    """Resolve effective (dram_t_ck, dfs[3], timingtable_size).

    ``dfs_override`` follows the GUI/JSON convention: up to 3 entries; zero
    marks an unused slot.  Active slots must be contiguous from index 0;
    ``timingtable_size`` is derived from the number of active DFS slots plus
    the main frequency (1..4).
    """
    main, dfs, size = derive_plan_from_level(dram_type, level)
    if dram_t_ck_override is not None and str(dram_t_ck_override) != '':
        main = int(dram_t_ck_override)
    if dfs_override is not None:
        vals = []
        for i in range(DFS_SLOTS):
            vals.append(int(dfs_override[i]) if i < len(dfs_override)
                        and dfs_override[i] is not None
                        and str(dfs_override[i]) != '' else 0)
        dfs = vals
        size = 1 + sum(1 for v in vals if v != 0)
    return main, dfs, size


def convert_periods(dram_type, periods, wck_1to4_upto=None):
    """Return [{input, ratio, t_ck}] using the generator's conversion rule."""
    out = []
    for raw in periods:
        val = int(raw)
        if dram_type == 'lpddr5':
            ratio = 4 if int(wck_1to4_upto or 0) >= val else 2
            t_ck = val * ratio
        else:
            ratio = 2
            t_ck = val
        out.append({'input': val, 'ratio': ratio, 't_ck': t_ck})
    return out


def effective_plan_from_generator_args(args, json_overrides=None):
    """Resolve effective frequency plan from parsed gen_timing_params args.

    Mirrors gen_timing_params.generate_orbit_config_bin(): CLI --dram-tck
    overrides the level main, then orbit_config_override.json keys override
    both dram_t_ck and dfs_lvl_t_ck (Python path only).
    """
    main = None
    if getattr(args, 'dram_tck', None) is not None:
        main = int(args.dram_tck)
    dfs_override = None
    if getattr(args, 'orbit_config_use_python', False) and json_overrides:
        if json_overrides.get('dram_t_ck') is not None:
            main = int(json_overrides['dram_t_ck'])
        if 'dfs_lvl_t_ck' in json_overrides:
            dfs_override = json_overrides.get('dfs_lvl_t_ck')
    return apply_plan_overrides(
        args.dram_type, args.orbit_freq_level,
        dfs_override=dfs_override, dram_t_ck_override=main)


def validate_frequency_plan(dram_type, periods, wck_1to4_upto,
                            dram_t_ck, dfs_lvl_t_ck, timingtable_size,
                            min_dram_tck=None):
    """Validate the orbit frequency plan against timing entries/firmware.

    Returns a list of human-readable error strings (empty means valid).
    """
    errors = []
    if dram_type not in LEVEL_TCK_SETS:
        return ['unsupported dram_type %r' % (dram_type,)]
    if not periods:
        return ['periods must not be empty']
    try:
        period_ints = [int(p) for p in periods]
    except (TypeError, ValueError):
        return ['periods must be positive integers']
    if any(p <= 0 for p in period_ints):
        return ['periods must be positive integers']

    if min_dram_tck is not None:
        min_tck = int(min_dram_tck)
        for item in convert_periods(dram_type, period_ints, wck_1to4_upto):
            if item['input'] < min_tck:
                errors.append(
                    'period %d ps is below min-dram-tck %d ps '
                    '(exceeds max operating frequency)' %
                    (item['input'], min_tck))

    entries = convert_periods(dram_type, period_ints, wck_1to4_upto)
    entry_tcks = [e['t_ck'] for e in entries]
    if len(set(entry_tcks)) != len(entry_tcks):
        dupes = sorted({x for x in entry_tcks if entry_tcks.count(x) > 1})
        errors.append('duplicate internal t_ck in periods: %s' % dupes)

    try:
        size = int(timingtable_size)
    except (TypeError, ValueError):
        errors.append('invalid timingtable_size %r' % (timingtable_size,))
        return errors
    if not 1 <= size <= MAX_SLOTS:
        errors.append('timingtable_size %d out of range 1..%d' %
                      (size, MAX_SLOTS))
        return errors

    try:
        main = int(dram_t_ck)
    except (TypeError, ValueError):
        errors.append('invalid dram_t_ck %r' % (dram_t_ck,))
        return errors
    if main <= 0:
        errors.append('dram_t_ck must be positive')

    raw_dfs = list(dfs_lvl_t_ck or [])
    if len(raw_dfs) < DFS_SLOTS:
        raw_dfs += [0] * (DFS_SLOTS - len(raw_dfs))
    try:
        dfs = [int(v or 0) for v in raw_dfs[:DFS_SLOTS]]
    except (TypeError, ValueError):
        errors.append('dfs_lvl_t_ck must contain integers')
        return errors

    active_dfs = dfs[:size - 1]
    unused_dfs = dfs[size - 1:]
    if any(v != 0 for v in active_dfs):
        if any(v == 0 for v in active_dfs):
            errors.append(
                'DFS slots must be contiguous from Level 0; '
                'got %s for timingtable_size=%d' % (dfs, size))
    elif size > 1:
        errors.append(
            'timingtable_size=%d requires %d active DFS t_ck values; got %s' %
            (size, size - 1, dfs))
    if any(v != 0 for v in unused_dfs):
        errors.append(
            'unused DFS slots beyond timingtable_size=%d must be 0; got %s' %
            (size, dfs))
    for i, val in enumerate(active_dfs):
        if val <= 0:
            errors.append('DFS slot %d t_ck must be positive (got %r)' %
                          (i, val))

    active_points = [main] + [v for v in active_dfs if v > 0]
    if len(set(active_points)) != len(active_points):
        errors.append('main/DFS t_ck values must be unique: %s' % active_points)
    if len(active_points) > 1:
        for i in range(len(active_points) - 1):
            if active_points[i] >= active_points[i + 1]:
                errors.append(
                    'main/DFS t_ck must be strictly increasing (main fastest; '
                    'slower t_ck for lower DFS): got %s' % active_points)
                break

    # orbit_init/orbit_dfs only search timing_params[0..MAXSLOTS-1].
    searchable = entry_tcks[:MAX_SLOTS]
    for label, val in [('dram_t_ck', main)] + [
            ('dfs_lvl_t_ck[%d]' % i, v) for i, v in enumerate(active_dfs)
            if v > 0]:
        if val not in entry_tcks:
            errors.append(
                '%s=%d is not present in converted timing entries %s '
                '(periods internal t_ck; LP5 includes WCK ratio)' %
                (label, val, entry_tcks))
        elif val not in searchable:
            errors.append(
                '%s=%d is outside timing_params[0..%d] searched by orbit_init '
                '(internal entry list %s)' %
                (label, val, MAX_SLOTS - 1, entry_tcks))

    # Check supported PLL/rate-map points for every active orbit frequency.
    entry_by_tck = {}
    for e in entries[:MAX_SLOTS]:
        entry_by_tck.setdefault(e['t_ck'], e['ratio'])
    for label, val in [('dram_t_ck', main)] + [
            ('dfs_lvl_t_ck[%d]' % i, v) for i, v in enumerate(active_dfs)
            if v > 0]:
        if val not in RATE_MAP_TCKS[dram_type]:
            errors.append(
                '%s=%d is not in SCP ddr_t_ck_rate_map; supported t_ck=%s' %
                (label, val, list(SUPPORTED_TCKS[dram_type])))
            continue
        ratio = entry_by_tck.get(val)
        if ratio is None:
            continue
        if (val, ratio) not in PLL_TCK_RATIOS[dram_type]:
            errors.append(
                '%s=%d (ratio=%d) is not in SCP PLL lookup table; supported '
                '(t_ck,ratio)=%s' %
                (label, val, ratio,
                 sorted(PLL_TCK_RATIOS[dram_type])))
    return errors
