# DDR 参数关系、SCP-firmware 传递链路与约束分析

> 适用仓库：`ddr_timingtable_gen_tool`
> 同步基准：`SCP-firmware/product/arise2/module/arise2_omc/include/ddr_config.h`（2026-12-29）、`build/Arise2_soc.mk`、`build/scp.mk`、`orbit_init.c`、`mod_arise2_omc.c`
> 本文对应 GUI 的 **Memory Topology**、**Frequency Plan**、**Timing/Option** 等参数，说明它们之间的依赖关系、→ `SCP-firmware` 的参数传递路径，以及来自 spec 和代码的约束。
>
> 客户自定义颗粒的场景需求、容量/1ch 限制与改动计划见 [customer-customization-plan.md](customer-customization-plan.md)。
>
> **2026-12-30 运行时配置更新**：容量与 1ch OMC0/OMC1 已可通过 timing table 的 `orbit_config` 在运行时配置（同一固件内 1024..固件上限/geometry，且仍受 1024..32768MB 与固定低地址布局约束）；`TARGET_DDRSIZE` 变为固件支持上限/fallback，`DDR_DEFAULT_CH` 变为构建默认/fallback。本文描述的是参数关系与编译期/生成器基线，运行时规则与跨仓库改动见 [timing-table-variables-and-examples.md](timing-table-variables-and-examples.md) 和 [runtime-ddr-config-changes.md](runtime-ddr-config-changes.md)。

---

## 1. 总览：一份 4 KiB 镜像的组成

生成器的最终产物是每个 DRAM 类型一份 **4096 字节（4 KiB）** 镜像：

```text
0x000 ~ 0x7FF : timing table（LP4 最多 6 条 / LP5 最多 5 条）
0x800 ~       : orbit_config prefix（到 prbs_result 之前，含 ODT 覆盖尾部）
                单通道 388 B（0x184）
                双通道 436 B（0x1b4）
剩余部分      : 0 填充
```

`timing table` 里的每一条 `struct timing_param` 描述**一个频率点**；`orbit_config` 描述**主频/DFS 档位、拓扑、通道、训练、功耗和时序控制**。两者通过 `t_ck` 精确值关联。

```mermaid
flowchart LR
    subgraph GUI["GUI / CLI / JSON 参数"]
        TOPO["Memory Topology<br/>density / byte_mode / ranks / mixed<br/>two_channel / default_ch / freq_level"]
        FREQ["Frequency Plan<br/>Periods (tWCK / tCK)<br/>DFS levels"]
        OPT["Timing & Power 参数<br/>*-upto / wck 窗口 / 训练 / ZQ"]
    end

    subgraph TIMING["timing 生成链路"]
        CALC["GenTimingParam.calculate()<br/>逐 period 计算"]
        TBL["timing table<br/>0x000..0x7FF"]
    end

    subgraph ORBIT["orbit_config 生成链路"]
        INIT["ddr_config_init() / ddr_config.h<br/>t_ck_set + topology + defaults"]
        OCFG["orbit_config prefix<br/>0x800.."]
    end

    TOPO --> INIT
    OPT --> CALC
    FREQ -->|"periods"| CALC
    FREQ -->|"freq_level -> dram_t_ck / dfs_lvl_t_ck"| INIT
    CALC --> TBL
    INIT --> OCFG
    TBL --> IMG["ddr_timing_table.bin (4 KiB)"]
    OCFG --> IMG
```

### 1.1 两个入口、同一条数据链

本仓库内部支持 standalone 与 legacy 两套 CLI 契约，两条路径最终写入同一 `orbit_config` 布局：

```text
路径 A（GUI / 独立 CLI，standalone 契约）:
  GUI form / CLI args
    -> gen_timing_params [options] periods...（无前导位置参数）
       -> GenTimingParam.calculate()  -> timing table (0x000)
       -> ddr_config_init()（Python）或
          gen_ddr_config <macro_ddr_type> <macro_two_channel>（C，2 个位置参数）-> orbit prefix (0x800)
       -> 同时写 orbit_timing_params.c（默认）、orbit_init_gen.h、mr_config_gen.h
    -> ddr_timing_table.bin (4 KiB)

路径 B（SCP/GPU 原有构建流程，legacy 契约）:
  build/scp.mk / build/gpu.mk
    -> gen_timing_params <machine_mode> <use_release_timing> [options...]
       -> timing_table.bin + orbit_init_gen.h + mr_config_gen.h
          （use_release_timing=1 时读取 release/{dram_type}_timing_params.h，
            只输出 timing_table.bin，跳过 orbit 生成）
    -> gen_ddr_config <machine_mode> <use_release_config> <macro_ddr_type>
                      <macro_two_channel> <macro_freq_level> <macro_default_ch>
       -> ddr_config.bin（orbit prefix 字节，C 侧 DDR_CONFIG_LEGACY_BIN=1）
    -> dd 合成 4 KiB 文件（0x000 放 timing，0x800 放 orbit）
    -> ddr_timing_table_lpddr4.bin / _lpddr5.bin
```

- `gen_ddr_config` 支持 6 个位置参数（legacy，写 `ddr_config.bin`）或 2 个位置参数（standalone，原地写已有 `ddr_timing_table.bin` 的 `0x800` 并截断到 4096B；要求 timing 表已存在且 `<= 0x800` 字节）。
- legacy `gen_ddr_config` 只把生成的 `orbit_init_gen.h`/`mr_config_gen.h` 放进临时 include 目录并置于固件或 `include/`+`release/` 之前，避免仓库根 standalone 头文件遮蔽固件头；`use_release_config=1` 使用静态 `include/`/`release/` 头文件。
- `DDR_TYPE == 2` 选择 LPDDR4，其余值选择 LPDDR5，因此 legacy 的 `1`/`2` 与 standalone 的 `5`/`2` 都兼容。
- C orbit 路径会显式拒绝 `--orbit-config-json`（`--orbit-config-json requires --orbit-config-use-python; the C orbit path does not parse JSON overrides`）、自定义 `--orbit-odt-*`/`mrr`/lane 字段和非预设 `--dram-tck`；这些覆盖必须使用 `--orbit-config-use-python`。

两条路径必须产生**字节一致**的结果，仓库用 `tests/test_c_python_parity.py`、`tests/test_build_scp_parity.py` 和 `tests/test_original_toolchain_compare.py` 固化为回归门禁。

---

## 2. SCP-firmware → 生成器的参数传递关系

### 2.1 总链路图

```mermaid
flowchart TD
    MK["build/scp.mk"] --> FL["DDR_FREQ_LEVEL (0..4)"]
    MK --> TC["DDR_TWO_CHANNEL (0/1)"]
    MK --> DC["DDR_DEFAULT_CH (0/1)"]
    MK --> DT["DRAM_TYPE_LPDDR4=2 / LPDDR5=1"]
    MK --> OT["其它构建宏<br/>TARGET_MACHINE / SPHY_V9R8_EMUL / ..."]

    FL --> FQ["TIMING_FREQS_DDR4 / TIMING_FREQS_DDR5<br/>(tWCK 或 tCK 列表)"]
    DT --> AK["TIMING_TABLE_GEN_ARGS_DDR4/5<br/>timing 阈值与特性开关"]
    FQ --> G1["gen_timing_params ..."]
    AK --> G1
    G1 --> T1["timing_table.bin<br/>0x000..0x7FF"]

    DT --> G2["gen_ddr_config <machine> <release> <dram_type> <two_ch> <freq_level> <default_ch>"]
    TC --> G2
    FL --> G2
    DC --> G2
    G2 --> C1["编译 ddr_config_bin.c<br/>+ ddr_config.h.template"]
    C1 --> T2["ddr_config.bin<br/>orbit_config prefix"]
    T2 -->|"dd seek=0x800"| IMG["4 KiB ddr_timing_table_<dram>.bin"]
    T1 -->|"dd seek=0x000"| IMG
    IMG --> PK["pack_configs merge<br/>按 DRAM_TYPE 选择默认镜像"]
    PK --> SCP["SCP bl2 / OMC 固件"]
```

### 2.2 构建变量到生成器/固件字段的映射

| SCP-firmware 输入 | `scp.mk` 中的使用 | 生成器入口 | 写入 `orbit_config` / timing 的字段 | 固件侧消费者 |
|---|---|---|---|---|
| `DDR_FREQ_LEVEL`（0..4） | `ifeq` 选择 `TIMING_FREQS_DDR5/DDR4`；并作为 `gen_ddr_config` 第 5 个参数和 `-DDDR_FREQ_LEVEL` | `--orbit-freq-level` / `ddr_config_init(ddr_freq_level=...)` | `dram_t_ck`、`dfs_lvl_t_ck[]`、`timingtable_size` | `orbit_init()` 按精确 `t_ck` 查 timing 行；`mod_arise2_omc.c` 的 `ddr_t_ck_rate_map[]` |
| `DRAM_TYPE_LPDDR4=2` / `DRAM_TYPE_LPDDR5=1` | `-DDDR_TYPE=...` 编译 `arise2_omc.h`/`ddr_config.h`；选择 `gen_timing_params` 的 `--dram-type` | `--dram-type lpddr4/lpddr5`；`gen_ddr_config` macro 值 `2`→LP4、其他→LP5（standalone 用 `5`/`2`） | LP5 额外字段（`lp5_mr*`、`zq_bg_mode` 等）、`bg_intr_size`、`phy/omc_freq_ratio`、timing entry 布局 | 运行时按 `DRAM_TYPE_LPDDR4/5` 编译分支 |
| `DDR_TWO_CHANNEL`（0/1） | `gen_ddr_config` 第 4 个参数；`-DDDR_TWO_CHANNEL` 同时传给 SCP 固件 | `--two-channel` / `two_channel=True` | `region_start/end` 地址减半、`omc_channel=2`、`base_addr_id[0..3]`、结构体数组长度 `NUM_OF_OMC/PHY=4`、prefix 436 B | `mod_arise2_omc.c` 通道数、固件结构布局 |
| `DDR_DEFAULT_CH`（0/1） | `gen_ddr_config` 第 6 个参数（legacy）；standalone 用 `--default-ch` | `--orbit-default-ch` / `default_ch` | 单通道时 `omc_channel=0/1`、对应 `base_addr`/`phy_base_addr` 选择 OMC0 或 OMC1 地址；双通道时被忽略 | 单通道启动时使用哪个 OMC/PHY |
| `DRAM_TYPE` 选择结果（merge 默认） | `pack_configs ... --default timing_table_<DDR_TYPE>` | — | 选择 `lpddr4` 或 `lpddr5` 那一份 4 KiB 镜像 | SCP/芯片侧当前板卡 DDR 类型 |
| `SPHY_V9R8_EMUL` / `TARGET_MACHINE` | 特定机器追加 `--emulation` 等 | `--emulation` | 影响 PHY timing 参数（如 rd_pre_type 强制 0） | PHY 训练/寄存器配置 |
| `TARGET_DDRSIZE` | `Arise2_soc.mk` 由 `DDR_DENSITY_GB/DDR_NUM_RANK/DDR_MIXED/DDR_TWO_CHANNEL/DDR_DQ_WIDTH` 推导（可显式覆盖） | `--target-ddr-size` → `gen_ddr_config -DTARGET_DDRSIZE=...` | 决定 `orbit_config.region_start/region_end/num_of_region`（以及固件编译期容量/内存映射） | `mod_arise2_omc.c`、`system_mmap.h`、`orbit_init.c` |
| `DDR_DENSITY_GB` / `DDR_NUM_RANK` / `DDR_MIXED` / `DDR_DQ_WIDTH` / `DDR_BYTE_MODE` | `Arise2_soc.mk` 默认 16 / 1 / 0 / 16 / 0 | 传给 `gen_timing_params --dq-width` 和 `gen_ddr_config --density/--num-rank/--mixed/--dq-width/--byte-mode` | 决定 timing 几何输入、`orbit_config.chip[]`、`dq_width`、`mrr_byte_lane`、容量与 region | `orbit_config` 生成路径/SCP 运行期读取对应字段 |
| 无直接 SCP 变量 | `gen_timing_params` 的 timing 特性阈值 | `--write-odt-upto` 等 | 每条 timing entry 的 `write_odt`、`read_dbi`、`wck_ratio` 等字段 | PHY/OMC 训练与时序控制 |

### 2.3 SCP-firmware 中固定传入的 timing 参数

`build/scp.mk` 中 `TIMING_TABLE_GEN_ARGS_DDR5/4` 的当前基准（会随 SCP 更新）：

```text
DDR5:
  --dram-type lpddr5 --phy-name sphy-v9r8 --speed-bin 6400 --dq-width $(DDR_DQ_WIDTH)   # 默认 16
  --wire-length 10 --read-dbi-upto 10000 --write-dbi-upto 10000
  --write-lecc-upto 625 --read-lecc-upto 625 --write-odt-upto 10000
  --cpipe-depth 1 --dpipe-depth 1
  --omc-freq-ratio 1 --phy-freq-ratio 1
  --wck-1to4-upto 630 --wck-always-on-from 0 --wck-always-on-upto 630
  $(TIMING_FREQS_DDR5)

DDR4:
  --dram-type lpddr4 --phy-name sphy-v9r8 --speed-bin 4266 --dq-width $(DDR_DQ_WIDTH)   # 默认 16
  --wdqs-ctrl-mode 1 --wire-length 10 --read-dbi-upto 10000
  --write-dbi-upto 10000 --write-odt-upto 1250
  --cpipe-depth 1 --dpipe-depth 1
  --txsr-as-1st-ed --variable-trrd
  $(TIMING_FREQS_DDR4)
```

注意：LP4 的 `--write-odt-upto 1250` 会被 `gen_timing_params` 在解析阶段钳位为 **1249**（`write_odt_upto > 1249` 分支）。

默认值说明：SCP/GPU 构建与 GUI 使用 `--write-lecc-upto/--read-lecc-upto 625`、`--wck-1to4-upto 630`、`--write-odt-upto` 10000（LP5）/1249（LP4）；直接调用 CLI 时，argparse 为保持原始工具行为保留裸默认（`read/write-lecc-upto=0`、`wck-1to4-upto=625`、`write-odt-upto=0`）。legacy `gen_timing_params` 的 `--wck-always-on-from/upto` 默认为 `1000000/1000000`，standalone 为 `1/0`（退化窗口，默认关闭）；直接 CLI 调用时打印/复现构建参数应显式传入上述阈值。

### 2.4 SCP-firmware `DDR_FREQ_LEVEL` 与 `TIMING_FREQS_*`

| `DDR_FREQ_LEVEL` | `TIMING_FREQS_DDR5`（tWCK） | `TIMING_FREQS_DDR4`（tCK） |
|---:|---|---|
| 0 | `314 418 628 2500` | `471 938 1631 2500` |
| 1 | `333 418 628 2500` | `471 938 1631 2500` |
| 2 | `364 418 628 2500` | `938 1631 2500` |
| 3 | `418 628 2500` | `1631 2500` |
| 4 | `628 2500` | `2500` |

这些列表必须与 `ddr_config.h` 的 `t_ck_set` **保持 lockstep**：timing table 的行和 orbit_config 的 `dram_t_ck`/`dfs_lvl_t_ck` 按**精确 `t_ck` 值**匹配，不能只靠顺序。

---

## 3. Freq Level 与 `dram_t_ck` 的关系（重点）

### 3.1 定义与公式

- `Freq Level`（`DDR_FREQ_LEVEL`）是**构建选择器**，本身**不是** `orbit_config` 结构体字段。
- `dram_t_ck` 是 `orbit_config` 字段，表示**主频/启动频率的内部 `tCK`（ps）**。
- `dfs_lvl_t_ck[0..2]` 是主频以下的 DFS 档位，空槽为 `0`。
- `timingtable_size` 是该 level 对应频率集合的条目数（1..4）。

```text
Freq Level ──查 ddr_config.h 的 t_ck_set──►
    t_ck_set[0]       = dram_t_ck
    t_ck_set[1..N-1]  = dfs_lvl_t_ck[0..N-2]
    N                 = timingtable_size
```

### 3.2 精确映射表

| DRAM | Level | 主频产品名 | 内部 `dram_t_ck` | `dfs_lvl_t_ck` | `timingtable_size` |
|---|---:|---:|---:|---|---:|
| LPDDR5 | 0 | 6400 | 1256 | 1672, 2512, 5000 | 4 |
| LPDDR5 | 1 | 6000 | 1332 | 1672, 2512, 5000 | 4 |
| LPDDR5 | 2 | 5500 | 1456 | 1672, 2512, 5000 | 4 |
| LPDDR5 | 3 | 4800 | 1672 | 2512, 5000 | 3 |
| LPDDR5 | 4 | 3200 | 2512 | 5000 | 2 |
| LPDDR4 | 0 | 4246 | 471 | 938, 1631, 2500 | 4 |
| LPDDR4 | 1 | 4246 | 471 | 938, 1631, 2500 | 4 |
| LPDDR4 | 2 | 2133 | 938 | 1631, 2500 | 3 |
| LPDDR4 | 3 | 1226 | 1631 | 2500 | 2 |
| LPDDR4 | 4 | 800 | 2500 | 0, 0, 0 | 1 |

> 上表产品名按 `mod_arise2_omc.c` 的 `dram_t_ck` 映射：LP4 471→4246、938→2133、1631→1226、2500→800；LP5 1256→6400、1332→6000、1456→5500、1672→4800、2512→3200。产品名 6400/5500 对应 PLL 实际约 6368/5496 MHz（见 `ddr_config.h` 注释）。

### 3.3 LPDDR5 tWCK → tCK 换算

`GenTimingParam.calculate()`：

```python
if dram_type == 'lpddr5':
    wck_1to4 = (wck_1to4_upto >= tWCK)
    data_freq_ratio = 4 if wck_1to4 else 2
    t_ck = tWCK * data_freq_ratio
else:
    t_ck = tCK
```

因此：
- LP5 `period 314` + `wck_1to4_upto >= 314` → `tCK = 1256` → 对应 level 0 的 `dram_t_ck`。
- LP5 level 4 需要 tWCK 628 得到 2512；SCP/GPU 构建与 GUI 使用 `--wck-1to4-upto 630`（含 level 0 的 period 628），故 628 仍按 ×4；若把阈值降到 625（直接 CLI 的裸默认值），628 会按 ×2 得到 1256，**无法匹配** level 0/4 的 `2512`，因此直接 CLI 生成含 628→2512 的 level 0 预设时必须显式传 `--wck-1to4-upto 630`。
- LP5 慢点 `2500` 超过 1:4 上限，按 ×2 得到 5000（800M 档位）。

### 3.4 GUI / 生成器联动与二进制解析规则（2026-12-31 更新）

- **单一主频来源**：`dram_t_ck`（orbit 主频/启动频率）与 `dfs_lvl_t_ck[]`、
  `timingtable_size` 联动。`Freq Level` 预设决定 `dram_t_ck`、DFS 默认值和
  有效点数；GUI 修改 `Freq Level` 时会同时应用整套 Frequency Plan：
  `Main Frequency (dram-tck)`、`DFS Levels` 和 `Periods preset` 一起更新。
- **GUI 固定点下拉与 MT/s 显示（2026-12-31）**：`Main Frequency` 与
  `DFS Levels 0..2` 是只列出当前 DRAM 支持频点的 `<select>`（DFS 只允许 0 或
  严格慢于 Main/前一个 DFS 的支持点，选 0 自动清零/禁用后续槽）；界面以
  **MT/s** 为主显示，并在选项标签中附内部 tCK/tWCK ps 参考。
  `Periods / Data Rates` 由 Main+DFS 自动派生只读显示（MT/s 为主，小字显示
  LP5 tWCK / LP4 tCK ps 和 LP5 内部 tCK/ratio），不再手工填写。手工改变选择后状态
  标记为 `Custom (supported points)`。`min-dram-tck`、`wck-1to4-upto` 与额外未使用
  Period 调试行保留在折叠的 **Advanced / Debug Frequency Options**。加载旧 JSON/
  二进制含不支持值或 Periods 与派生不一致时会保留原值并警告，要求重新选择后才能
  生成（不静默改写）。客户操作与换算详见
  [customer-frequency-plan-guide.md](customer-frequency-plan-guide.md)。
- **单位换算**：界面 `Main Frequency`/`DFS`/`Periods` 的 MT/s 使用软件 rate-map
  标称值（或 `MT/s = 2,000,000 / period_ps` 近似）；Timing Thresholds 单位切换为
  `ps ↔ MT/s`，公式 `MT/s = 2,000,000 / period_ps`
  （period 对 LP5 是 tWCK、对 LP4 是 tCK；LP5 内部 tCK 与 WCK ratio 自动处理）。
  JSON/API/生成器参数始终以 **ps** 为规范单位；GUI 保存 JSON 或发送生成请求前
  会将 MT/s 显示值转回 ps。
- **GUI 的 `Main Frequency (dram-tck)`** 对应 orbit `dram_t_ck`（UI 提交内部 tCK ps）：
  GUI 通过 JSON override 的 `dram_t_ck`（以及 Python 路径的 `--dram-tck`）写入结构体；
  `--dram-tck` 与 `Freq Level` 预设主频不同时必须走 `--orbit-config-use-python`
  （C `gen_ddr_config` 只支持预设）。`--min-dram-tck` 约束每个输入 period
  （`period >= min-dram-tck`），不再是无效果的展示字段。
- **`timingtable_size` 由有效主频+DFS 点数推导**：GUI/JSON 的
  `dfs_lvl_t_ck[]` 以 0 表示未使用槽位；有效 DFS 必须从 Level 0 连续、
  主频+有效 DFS 总数 <=4，`timingtable_size = 1 + 有效 DFS 数`。
- **生成前强校验**（`freq_plan.py` + `gui.build_generate_cmd`）：
  1. Periods 按 LP5 WCK ratio / LP4 原值换算成内部 `t_ck`，必须包含
     `dram_t_ck` 和所有有效 `dfs_lvl_t_ck[]` 的精确值（且位于
     `timing_params[0..3]`，因为 `orbit_init()/orbit_dfs()` 只搜索前 4 行）；
  2. 主频必须最快（数值最小），DFS 必须严格递增（t_ck 越大频率越低）、
     主频/DFS 不得重复；有效 DFS 不得有空槽；未使用槽必须为 0；
  3. 每个有效主频/DFS 必须在当前 SCP 固件 `pll_lookup_table`（含匹配的
     WCK ratio）和 `ddr_t_ck_rate_map` 支持列表中；当前
     `ORBIT_PLL_SOLVER_EN=0`，不支持的频点即使写进 timing table 也无法
     在运行时切频：
     - LP5 支持内部 t_ck：`1256(6400), 1332(6000), 1428(5600),
       1456(5500), 1672(4800), 2224(3600), 2512(3200), 5000(800)`
       （1256..2512 使用 WCK ratio 4，5000 使用 ratio 2；5000 ratio 4 也在 PLL 表中）；
     - LP4 支持内部 t_ck：`471(4246), 938(2133), 1631(1226), 2500(800)`
       （ratio 2）。
  4. `periods` 内部 `t_ck` 不得重复；所有 period 必须 >= `--min-dram-tck`；
     memcfg 范围仍按 LP4/LP5 既有规则校验（`lpddr4_config.py` /
     `lpddr5_config.py`）。
  校验失败时 GUI/Web API 拒绝生成并显示原因；直接 CLI 在显式传
  `--orbit-freq-level`、`--dram-tck`、`--orbit-config-json` 或通过
  `--config` 提供对应键（`orbit_freq_level`/`dram_tck`/`orbit_config_json`）
  时同样拒绝（未显式传这些频率选择参数的旧版直调路径保留兼容，不做频率
  联动校验）。直接 CLI 的 `--orbit-config-json` 只能配合
  `--orbit-config-use-python`，C 路径会直接报错退出而不是忽略 JSON。
- 解析已有二进制时 `gui.py::_derive_freq_level()` 从 `dram_t_ck` 反查：
  - LP5: `{1256:0, 1332:1, 1456:2, 1672:3, 2512:4}`
  - LP4: `{471:0, 938:2, 1631:3, 2500:4}`（level 0/1 二进制完全相同，无法区分，通常报 0）
- `orbit_init()` / `orbit_dfs()` 用精确 `t_ck == cfg->dram_t_ck` / `t_ck == cfg->dfs_lvl_t_ck[i]` 查表；查不到返回 `ORBIT_ERR_NO_DRAM_FREQUENCY`。

#### 3.5 直接回答：谁能控制最高速率、Freq Level 影响什么、DVFS 能否自由选

- **最高速率（主频）**：由 orbit `dram_t_ck` 决定（值越小频率越高，所有 DFS 必须比它慢）。
  当前只有一个权威来源：`Freq Level` 预设（可被 `--dram-tck`/GUI `Main Frequency`
  显式覆盖，覆盖值必须仍在支持的 PLL/rate-map 点内）。`min-dram-tck` 只是上限约束（防止 Periods
  超过 max operating frequency），不直接写 orbit；它也不是独立主频开关。
- **Freq Level 对 Frequency Plan 的影响**：预设会同时决定主频、DFS 默认档位、有效档位数
  （`timingtable_size`）以及对应的 `Periods` 输入（LP5 换算为 tWCK）；更改后必须让
  Periods 转换出的内部 `t_ck` 与 orbit 主频/DFS 精确一致，否则生成被拒绝。
- **DVFS 是否可自由选择**：不是任意频率都能选。最多 4 个有效点（1 主频 + 最多 3 DFS）；
  每档必须满足上述严格递增/唯一/精确 timing 匹配，并且只能选 SCP 当前 table-only PLL 与
  rate map 支持的频点（LP5 8 个、LP4 4 个）。要支持其他自定义频率，必须同时扩展
  `SCP-firmware` 的 `pll_lookup_table`/`ddr_t_ck_rate_map`（或启用并验证 PLL solver）、
  生成器 memcfg/PHY 检查，并重新板测。
- **`ORBIT_PLL_SOLVER_EN` 与 SwInfo 约束**：`ORBIT_PLL_SOLVER_EN` 是
  `orbit_raw_functions.h` 中的编译期宏（默认 0，当前 `build/scp.mk`/`gpu.mk` 未暴露
  make 开关；仅能改固件构建/源码后重编，不是运行期或 timing table 选项）。SoC SCP 中
  solver 仅在 `pll_lookup_table` 命中失败时 fallback，且源码注释已提示其 `f_actual`
  自检公式（`/32768` vs `k/65536`）存在问题、未实板验证；GPU `arise2_gpu` 当前为固定
  `switch(period)` 的 divider 实现，没有该宏/solver。即使开启 solver，也还必须同步：
  `mod_arise2_omc.c` 的 `ddr_t_ck_rate_map[]`（决定 AP 可见 rate 列表与 `set_ddr_rate`
  可用档位），以及 `mod_arise2_sw_info`/`omc_get_ddr_type_and_freq()`/
  `omc_get_ddr_freq_mhz()` 对主频 `dram_t_ck` 的 `switch`（映射到 `enum mem_freq`
  索引写入 `SwInfo.DdrFreqIdx`；未识别主频会静默落到 `MEM_FREQ_800=0`；SwInfo 只记录
  启动主频，不记录 DFS 列表）。

---

## 4. GUI 各参数之间的关系

### 4.1 Memory Topology

| GUI 参数 | 对应 CLI / JSON 字段 | `orbit_config` 字段/影响 | 依赖/约束 |
|---|---|---|---|
| Density (Gb) | `--orbit-config-density` / `density` | `density`、`density_code`、`chip[i].size/num_row` | LP4 GUI 可选 2/3/4/6/8/12/16；LP5 可选 2/3/4/6/8/12/16/24/32（完整密度数组 LP5 还含 1）。位置码：LP4 16→6，LP5 16→7 |
| Byte Mode | `--orbit-byte-mode` / `byte_mode` | 影响 `orbit_update_chips()`：x8 时 `chip[i].num_row + 1` | **已与 `dq_width` 强制联动**：`dq_width=8` ⇔ `byte_mode=1`，其余 DQ 宽度必须 `byte_mode=0`；UI 修改 DQ Width 自动同步，加载不一致 JSON/二进制时显示错误并拒绝 Generate；CLI/JSON/后端/C 模板均拒绝不一致 |
| MRR Byte Lane / Byte Lane Inversion | `--orbit-mrr-byte-lane` / `--orbit-byte-lane-inversion`（GUI/JSON） | `mrr_byte_lane` / `byte_lane_inversion`（0..0xFF mask） | 板级硬件布线相关；`mrr_byte_lane` 默认随 DQ width 派生（32→0x11、8→0xFF、其他→0x55），`byte_lane_inversion` 默认 0；SCP/GPU `DDR_BIT_SW=1` 非 HH 固件当前运行时仍硬编码覆盖 `mrr_byte_lane`，HH mini-PC 运行时例外使用表值（默认 0x55），`DDR_BIT_SW` 编译期宏暂未开放到 timing table；详见 `training-odt-constraints.md` 第 3.4 节 |
| MR ODT Codes | `--orbit-odt-override-mask` / `--orbit-odt-*` / GUI `odt-*` | `odt_override_mask`（0..0x1FFF，默认 0）+ 13 个 ODT code/enable 字段 | 部分覆盖 `mr_config.h` ODT 宏（DQ/CA/SOC/WCK/NT-DQ/CS code、WCK enable、CS ODT OP、X8 选择位、LP4 ODTE/ODTD）；mask bit clear 时回退编译期默认，旧表/默认表全 0；UI 与 write-odt/CA ODT/NT-ODT/WCK 联动；详见 `training-odt-constraints.md` 第 3.5 节 |
| Ranks | `--orbit-num-rank` / `num_rank` | `num_rank`、循环填充 `chip[0..num_rank-1]` | 仅 1 或 2；只有 rank=2 时 rank interleaving / mixed 才有实际意义 |
| Default OMC (1ch) | `--orbit-default-ch` / `default_ch` | 单通道时 `omc_channel=0/1`、`base_addr`、`phy_base_addr` 选择 OMC0/OMC1 | **Dual Channel 打开时被覆盖/忽略** |
| Freq Level | `--orbit-freq-level` / `ddr_freq_level` | `dram_t_ck`、`dfs_lvl_t_ck[]`、`timingtable_size`；LP4 还影响 `lpddr4_rpre`（`dram_t_ck > 937` 时 1） | 0..4；必须与 Periods 的 tCK 匹配 |
| Dual Channel | `--two-channel` / `two_channel` | `omc_channel=2`、4 组 base addr、region `/=2`、结构数组长度翻倍、prefix 388→436 B | 与 Ranks 独立；打开时 Default OMC 不生效；`region /=2` 只对启用的 region 生效（region1 禁用时保持 0） |
| Mixed Mode | `--orbit-mixed` / `mixed` | 仅 num_rank=2 时：rank1 的 `density *= 2` 后计算 `num_row` 和 `chip[1].size`；容量推导 rank_factor=3 | Ranks=1 时无效果；不改变 timing/频率表；仍只支持 2× 规则 |

#### `orbit_update_chips()` 几何约束

- `chip[i].num_col = 10`、`chip[i].num_bg = 0`
- LP4：`num_bank = 3`；`density` 2→row14，3/4→15，6/8→16，12/16→17（x8 再加 1）
- LP5：`num_bank = 4`；`density` 2→13，3/4→14，6/8→15，12/16→16，24/32→17（x8 再加 1）
- `chip[i].size = rank_effective_density * ctrl_dq_width / dq_width`（`ctrl_dq_width=16`；rank1 在 mixed 模式下 `rank_effective_density = 2 × density`）
- **Dual Channel ≠ Ranks**：前者是 OMC 通道数，后者是每个通道的 rank 数；两者互不替代，也不改变 timing table 条数。
- **Region/容量**：`TARGET_DDRSIZE = 128 × chip[i].size基础 × NUM_OF_OMC × rank_factor`（MB）；`region0` 固定 2GiB（总容量 `<=2GiB` 时取总容量并只启用 `region0`）；总容量 `>2GiB` 时 `region1` 大小 = `TARGET_DDRSIZE - 2GiB`；2ch 时对启用的 region 地址 `/=2`。

### 4.2 Frequency Plan

> Training / ODT / MR 约束（主频门控、PHY ODT 0..7、OTD/MR 映射与板级覆盖、未知板型调试、MR 开放设计）见 [training-odt-constraints.md](training-odt-constraints.md)。当前 GUI 已对 `orbit-phy-odt` 等 ODT/MR 相关数值字段做范围校验（超范围报错），CBT/CA Vref 会随主频门控自动禁用/清零。

| GUI 参数 | CLI / JSON | 影响 | 约束 |
|---|---|---|---|
| Main Frequency（界面 MT/s；内部 tCK `dram-tck`） | CLI `--dram-tck`（ps）/ JSON `dram_t_ck`（ps） | orbit `dram_t_ck` | 与 Freq Level 预设主频联动；自定义必须为支持 PLL/rate-map 点且与 Periods 精确匹配、比所有 DFS 快 |
| Periods / Data Rates（界面 MT/s；内部 tCK/tWCK） | 位置参数 `periods`（ps；GUI 自动派生只读；Advanced 可加调试用额外行） | 逐条生成 timing entry；数量决定 timing table 行数 | LP4 最大 6 条，LP5 最大 5 条（0x800 区域 / entry 大小）；有效主频/DFS 必须在前 4 行精确出现；每个 period >= `min-dram-tck` |
| DFS Levels 0..2（界面 MT/s；内部 tCK） | JSON `dfs_lvl_t_ck[]`（ps） | orbit `dfs_lvl_t_ck[0..2]`、`timingtable_size` | 必须从 Level 0 连续、严格慢于主频、严格递增且每个值存在于 timing table 的 `t_ck` 中；仅支持 SCP PLL/rate-map 点；未使用槽位为 0；主频+有效 DFS <=4 |

#### Periods 与 Feature 阈值的关系（逐 period 判定）

代码在 `GenTimingParam.calculate()` 中对每个 period（LP5 转换前是 tWCK）判定：

| 条件 | 结果字段 | 判定式（`t` = 当前 period，LP5 为 tWCK） | 备注 |
|---|---|---|---|
| `write-odt-upto` | `write_odt` | `write_odt_upto >= t` | LP4 上限钳位 1249（SCP 传 1250 被改为 1249） |
| `read-dbi-upto` | `read_dbi` | `read_dbi_upto >= t` | LP5 若 `read_lecc` 同时为真，`update()` 会把 `read_dbi=0` |
| `write-dbi-upto` | `write_dbi` | `write_dbi_upto >= t` | |
| `read-lecc-upto` | `read_lecc` / `read_link_parity` | `read_lecc_upto > t`（严格 >） | LP5 only；同时选择 `memcfgs_map[0]` |
| `write-lecc-upto` | `write_lecc` / `write_link_parity` | `write_lecc_upto > t`（严格 >） | LP5 only |
| `rpste-upto` / `wpste-upto` | `rpste` / `wpste` | `rpste_upto >= t` / `wpste_upto >= t` | 写 post-amble |
| `nt-odt-upto` | `nt_odt` | `nt_odt_upto >= t` | LP5 only |
| `bg-mode-upto` | `bg_mode` | `bg_mode_upto >= t` | LP5 bank-group mode |
| `wck-1to4-upto` | `wck_ratio` / `data_freq_ratio` | `wck_1to4_upto >= t` → ratio=4，否则=2 | LP5 only；决定 `tCK=tWCK*ratio` |
| `wck-hf-upto` | `wck_fm`（`wck_fm`） | `wck_hf_upto >= t` | LP5 high-frequency mode |
| `wck-always-on-from/upto` | `wck_on` | `from_eff >= t` 且 `upto_eff <= t`；`0` 映射为 `1e6` | 语义为 `[wck_always_on_upto, wck_always_on_from]`；与字段名直觉相反 |
| `wck-pst1/2-upto` | `wck_pst` | `pst2_upto >= t` → 2；否则 `pst1_upto >= t` → 1；否则 0 | 约束 `pst2_upto <= pst1_upto`，否则会从 0 直接跳到 2 |
| `rdqs-pst1/2-upto` | `rdqs_pst` | 同上（RDQS） | 约束 `rdqs_pst2_upto <= rdqs_pst1_upto` |
| `geardown-upto` | `geardown_mode` | `geardown_upto >= t` | 通用 |

> `wck_pst` 的优先级：代码先判断 `wck_pst2_upto >= t`，再判断 `wck_pst1_upto >= t`；因此必须保证 `wck_pst2_upto <= wck_pst1_upto`。

---

## 5. Spec/Code 约束关系

### 5.1 Timing table 容量与布局

| 项目 | LPDDR4 | LPDDR5 | 来源 |
|---|---:|---:|---|
| `struct timing_param` 大小 | 0x128 (296 B) | 0x15C (348 B) | `arise2_omc.h` / `orbit_config.py` |
| timing 区 0x000..0x7FF 最大条目 | 6 | 5 | `0x800 / entry_size` |
| 密度数组个数 | 7 | 10 | LP4 `[2,3,4,6,8,12,16]`；LP5 `[1,2,3,4,6,8,12,16,24,32]` |
| 每行开头字段 | `freq`, `t_ck`, `timing_zqcal` | 同左 | `timing_param` 定义 |
| tCK 与输入 period | `t_ck = period` | `t_ck = period * wck_ratio` | `GenTimingParam.calculate()` |

### 5.2 LPDDR4 周期约束（spec / memcfg 表）

- `periods` 必须落在 memcfg 支持范围内；GUI 保守范围 **468–5000 ps**。
- `lpddr4_config.py` 的 `memcfgs` 分界（从慢到快边界）：
  - `Boundary` 上限覆盖 100000/3750/1875/1250/938/750/625/535/468 ps。
  - `search_memcfgs(t_ck)` 使用 `lower.t_ck > t_ck >= upper.t_ck`，超出范围抛 `invalid target clock period`。
- `write-odt-upto` 超过 **1249 ps** 会被后端强制改为 **1249**（源码打印提示为 1250，但实际赋值 1249）。
- `speed-bin`：`lpddr4_config.py` 中 `<4266` 时 `tRRD=10ns/FAW=40ns`，否则 `7.5ns/30ns`；`--variable-trrd` 在 `t_ck >= 535` 时切回 10/40。

### 5.3 LPDDR5 周期约束（memcfg + WCK 规则）

`lpddr5_config.py` 有 3 张 memcfg 表，由 `read_lecc` 和 `data_freq_ratio` 选择：

| 条件 | memcfg 表 | 内部 tCK 有效范围 | 对应 tWCK 范围（GUI 计算） |
|---|---|---:|---:|
| `read_lecc=1`, ratio=4 | `memcfgs_map[0]` | 938..2499 ps | 235..624 ps |
| `read_lecc=1`, ratio=2 | `memcfgs_map[0]` | 938..2499 ps | 469..1249 ps |
| `read_lecc=0`, ratio=2 | `memcfgs_map[1]` | 1250..9999 ps | 625..4999 ps |
| `read_lecc=0`, ratio=4 | `memcfgs_map[2]` | 938..19999 ps | 235..4999 ps |

对应 GUI `lp5PeriodBounds()` 的实现：

```text
wck_1to4  = (wck_1to4_upto >= tWCK)
ratio     = wck_1to4 ? 4 : 2
read_lecc = (read_lecc_upto > tWCK)   # 严格大于
bounds:
  read_lecc=1 -> [ceil(938/ratio), floor(2499/ratio)]
  read_lecc=0 && ratio=2 -> [625, 4999]
  read_lecc=0 && ratio=4 -> [235, 4999]
```

其他 LP5 约束：
- `wck_1to4_upto` 决定 ratio；SCP 当前使用 630，因此 628 ps 仍按 4:1，2500 ps 按 2:1。
- `wck-always-on` 在代码中是有效区间 `[upto_eff, from_eff]`，0 表示无界 `1e6`；SCP 传 `from=0, upto=630`，因此实际覆盖 `tWCK >= 630`（慢点 2500 会启用 always-on）。
- SPHY-V9R8 GUI 侧额外检查：当 `t >= 1250`（WCK 1:4）或 `t >= 1836`（WCK 1:2）时必须处于 always-on 窗口内；不满足会阻止生成。
- `write_lecc` / `read_lecc` 使用严格大于 `>`；SCP 的 `--write-lecc-upto 625 --read-lecc-upto 625` 使 628 ps 不启用 LECC。
- `wck_pst`、`rdqs_pst` 必须满足 `pst2_upto <= pst1_upto`，否则区间会出现 0→2 的跳变。

### 5.4 `orbit_config` 默认值与位宽约束（2026-12-24 同步）

| 字段 | 默认值 | 来源/约束 |
|---|---:|---|
| `zq_calibration_period` | 160000 us | 固件注释：硬件计数上限约 160000 us（虽结构为 uint32） |
| `periodic_training_period` | 32928 us（有效值） | **结构为 uint16**；SCP 源码字面量 `164000` 写入二进制实际为 `164000 & 0xffff = 32928`，当前 UI/registry/CLI 默认统一为有效值 32928，范围 1000..65535（>65535 报错） |
| `temp_sensing_period` | 32000 us | uint32；范围 1000..10000000（UI 与 SCP 默认一致） |
| `dynamic_self_refresh_threshold` | 32768 | 写入 TIMING_CONFIGURE 的 16-bit 硬件阈值，最大 65535；进入 SR 的 ACLK 周期阈值 |
| `dynamic_power_down_threshold` | 65535 | 写入 TIMING_CONFIGURE 的 16-bit 硬件阈值，最大 65535；`>= self_refresh_threshold` 时强制组合模式（PD from SR） |
| `regional_clock_gating` / `dram_clock_gating` / `phy_clock_gating` | 0 / 0 / 0 | 新默认均为禁用 |
| LP5 `bg_intr_size` | `PAGE_SIZE_16` (2) | LP4 为 `BG_NOINT` (0) |
| `default_ch` vs `two_channel` | 单通道时生效 | 双通道分支优先，忽略 default_ch |
| `density` / `density_code` | 16 → LP4 code 6 / LP5 code 7 | 位置编码表，不是通用幂次编码 |
| `odt_override_mask` / MR ODT Codes | 0 / 显示 SCP effective 默认 | 默认 mask=0、字段全 0，固件回退 `mr_config.h` 编译期默认（SCP LP4 3/2/4；LP5 5/2/6/5/1/3/0/1；GPU LP5 调优 4/1/0）；显式编辑置 bit 后覆盖对应 ODT code/enable；详见 `training-odt-constraints.md` 第 3.5 节 |
| `dq_width` / `mrr_byte_lane` / `byte_lane_inversion` | 16 / 0x55 / 0x00 | `dq_width` 32→默认 `mrr_byte_lane` 0x11，8→0xFF，否则 0x55；`byte_mode` 与 `dq_width` 强制联动（8⇔1，其他⇔0）；`mrr_byte_lane`/`byte_lane_inversion` 可显式覆盖（0..0xFF），板级布线相关；详见 `training-odt-constraints.md` 第 3.3/3.4 节 |
| 结构/镜像尺寸 | 单通道 388 B prefix，双通道 436 B prefix | 完整 ctypes 结构 single 3144 B / dual 5944 B；镜像序列化到 `prbs_result` 前（含默认全 0 的 ODT 覆盖尾部），并补齐到 4 KiB |
| `num_of_region` / `region_start/end` | 2ch 8GB：`num_of_region=2`、`region_end=[0x7FFFFFFF,0x4FFFFFFFF]`（存储值，已 `/2`） | `>2GB` 两 region（region0=2GB，region1=总容量-2GB）；`<=2GB` 单 region0、region1 清零；2ch 地址 `/2`；`TARGET_DDRSIZE` 可由 `--target-ddr-size` 指定，否则按 density/rank/channel/dq_width 推导 |

### 5.5 Timing 计算的 JEDEC/几何约束

`--check-jedec` 会调用 `jedec_limits.py::check_config()`，当前只校验表中列出的关键 `Timing(min_ns, min_nck,...)`：
- LP4：`t_rppb`, `t_rpab`, `t_rcd`, `t_ras`, `t_rtp`, `t_cke`, `t_xp`, `t_mrw`, `t_mod`, `t_zqcl`
- LP5：`t_rppb`, `t_rpab`, `t_rcd`, `t_ras`, `t_xp`（保守基线）
- 判定规则：配置的 `min_ns < JEDEC min_ns` 或 `min_nck < JEDEC min_nck` → error（过松违规）；比 JEDEC 更严格 → warn。
- Timing 计算公式：`calc_ceil((min_ns*1000 + t_ck*add_tck)/t_ck)` 且不低于 `min_nck`，再由 PHY 相关 adjustment（`sphy_v9r8_config.py`，按 DFS level 查表）修正最终 cycles；因此 `period`、`speed-bin`、`dq-width`、`byte_mode`、ratio 和特性阈值都会影响最终 pipeline timing 字段。

---

## 6. 参数联动检查清单（生成前自检）

1. **Freq Level 与 Periods 对齐（已强制校验）**：`Periods` 转换后的内部 `t_ck` 必须包含 `dram_t_ck` 及 `dfs_lvl_t_ck[]` 中所有非零值（且位于 timing table 前 4 行，`orbit_init()` 只搜索 4 行）；`timingtable_size = 1 + 有效 DFS 数` 且不超过 4；主频/DFS 必须严格递增、唯一，有效频点必须在 `pll_lookup_table` + `ddr_t_ck_rate_map` 支持列表内；每个 period >= `min-dram-tck`。
2. **LP5 ratio 对齐**：`wck_1to4_upto` 必须覆盖期望按 4:1 转换的 period（如 SCP 的 628 ps 需要 `>=628`，当前 SCP 用 630）；否则 period*2 会得到错误的 `t_ck`。
3. **memcfg 边界**：LP5 每个 period 按 `lp5PeriodBounds()` 校验；LP4 用 468..5000 ps；越界会在 `search_memcfgs()` 抛异常或造成无法启动。
4. **PST 层级**：`wck_pst2_upto <= wck_pst1_upto`，`rdqs_pst2_upto <= rdqs_pst1_upto`。
5. **WCK always-on**：LP5 周期在阈值以上时检查窗口 `[upto, from]` 覆盖该 period（注意 0=1e6 的 unbounded 语义）。
6. **拓扑一致性**：`Ranks=1` 时 Mixed 无效；Dual Channel 打开时 Default OMC 选择被忽略；`orbit-byte-mode` 与 `dq-width` 已强制联动（`dq_width=8` ⇔ `byte_mode=1`，其他 DQ 宽度必须 `byte_mode=0`）；`TARGET_DDRSIZE` 默认由 topology 推导并经 `--target-ddr-size` 与 `gen_ddr_config -DTARGET_DDRSIZE` 传入，需与整机内存布局一致。
7. **容量/Region**：`>2GB` 为双 region（高区=`TARGET_DDRSIZE-2GB`），`<=2GB` 为单 region0（region1=0）；2ch 时启用 region 地址 `/2`。完整 `<2GB` 启动链需额外低容量内存布局改造，当前只完成生成侧/`system_mmap.h` 适配。
8. **镜像拼接**：standalone `gen_ddr_config` 原地写入已有 `ddr_timing_table.bin` 的 orbit prefix（位于 `0x800`，长度 388/436 B，截断到 4096B，要求 timing 表已存在且 `<= 0x800` 字节）；legacy `gen_ddr_config` 输出 prefix 字节为 `ddr_config.bin` 由构建脚本合成。timing 表超过 `0x800` 会被拒绝（最多 6 LP4/5 LP5 条）。
9. **字段宽度**：`periodic_training_period` 存 uint16，SCP 源码字面量 164000 在二进制中实际为 32928；当前 UI/工具默认直接显示有效值 32928，并拒绝 >65535 的输入。`dynamic_*_threshold` 写入硬件 16-bit 字段，同样限制 0..65535。

---

## 7. 快速参考：文件与函数对应

| 内容 | 文件/函数 |
|---|---|
| CLI 参数定义、orbit 默认值与 CLI→JSON 映射 | `gen_timing_params::parse_args()` / `generate_orbit_config_bin()` |
| Timing 逐 period 计算与阈值判定 | `gen_timing_params::GenTimingParam.calculate()` |
| LPDDR4/LPDDR5 memcfg 表与 timing 公式 | `lpddr4_config.py` / `lpddr5_config.py` / `dram_config.py` / `timing.py` |
| PHY 调整表 | `sphy_v9r8_config.py` |
| Orbit 结构与 density 编码 | `orbit_config.py` / `orbit_tables.py` |
| Orbit 默认值/freq level 表/容量推导 | `ddr_config_init.py`（`calculate_target_ddr_size_mb()` / `target_ddr_size_mb`） |
| C 侧参考实现/模板 | `ddr_config.h.template` / `ddr_config_bin.c` / `gen_ddr_config`（支持 legacy 6 位置参数与 standalone 2 位置参数，以及 `--density/--num-rank/--mixed/--dq-width/--byte-mode/--target-ddr-size`，支持 `--clean`） |
| GUI 参数收集、预览、解析 | `gui.py` / `templates/gui.html` |
| 与 SCP 参数/原始工具链一致性测试 | `tests/test_build_scp_parity.py` / `tests/test_original_toolchain_compare.py` |
| ODT/MR 矩阵与 GUI JS 行为测试 | `tests/test_odt_mr_matrix.py` / `tests/test_ui_js_behavior.py` + `tests/js/odt_ui_harness.js` |
| 真实固件产物与固件消费静态检查 | `tests/test_real_firmware_artifacts.py` / `tests/test_firmware_odt_static.py` |
| C/Python 字节一致性、布局、解析 | `tests/test_c_python_parity.py` / `tests/test_struct_layout.sh` / `tests/test_timing_parse_compare.py` |
| SCP-firmware 源头 | `SCP-firmware/product/arise2/module/arise2_omc/include/ddr_config.h`、`build/scp.mk`、`orbit_init.c`、`mod_arise2_omc.c` |
