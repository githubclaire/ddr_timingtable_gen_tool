# Timing Table 可控制变量与修改方式（含示例）

> 适用仓库：`/home/se/git/ddr_timingtable_gen_tool`（4 KiB timing table / orbit_config 生成与替换工具）
> 更新日期：2027-01-01
> 相关文档：[training-odt-constraints.md](training-odt-constraints.md)（Training/ODT/MR 约束与定义）、[runtime-ddr-config-changes.md](runtime-ddr-config-changes.md)（从仅替换 timing 参数到运行时容量/1ch OMC 配置的改动与原因）、[parameter-relationships.md](parameter-relationships.md)（参数关系与 SCP 传递链路）、[customer-customization-plan.md](customer-customization-plan.md)（整机适配与板测记录）、[firmware-image-tool-plan.md](firmware-image-tool-plan.md)（FIP/FWU_FIP/FWPK 解析与替换方案）。

## 1. 文件契约与可修改边界

每份 DDR timing table 是固定 **4096 字节（4 KiB）** 的镜像：

```text
偏移          内容                                                        大小
0x000..0x7FF  timing_param[]（每个频率一条；LP4 296B/条，LP5 348B/条）    0x800
0x800..      orbit_config prefix（到 prbs_result 之前，含 ODT 覆盖尾部）   1ch: 388B (0x184)
                                                                        2ch: 436B (0x1b4)
剩余         0 填充                                                       到 0x1000
```

- `timing_param` 区按**频率点**保存计算后的时序（`freq`/`t_ck`/`timing_zqcal`、21 个 timing cycles、derate、DFI 参数、各密度数组、wck/rl 等）；生成器最多写入 4 个频率点（`MAXSIZEOF_TIMINGTAB=4`，即 `timingtable_size=1..4`，`dfs_lvl_t_ck[3]`）；物理区域本身最多可容纳 5 条 LP5 / 6 条 LP4 记录。
- `orbit_config` 区保存主频/DFS 档位、拓扑/通道、容量 region 地址、训练/ODT/低功耗/刷新参数以及 `region_end` 之后的 MR ODT Codes 覆盖尾部；当前固件只序列化到 `prbs_result` 之前的前缀（含该尾部，默认全 0 = `mr_config.h` 默认值），运行期 `prbs_result`/`train_result` 不写入镜像。
- **文件大小不能区分 LP4/LP5 或 1ch/2ch**，必须通过 `ddr_image_tool.py parse` / `gui.py analyze` 的内容识别（或显式 `--dram-type`/`--two-channel`）判断。
- **仅靠替换 timing table 不能改变**已经编译进固件的属性：
  - DRAM 类型（LPDDR4 / LPDDR5；结构体布局、MR 字段、density 列表、timing entry 布局不同）；
  - channel 数量（1ch / 2ch；`orbit_config` prefix 388B vs 436B，`NUM_OF_OMC/PHY` 数组维度不同）；
  - 固件支持上限 `TARGET_DDRSIZE`（表容量必须 `<= TARGET_DDRSIZE`，且 `>= 1024MB`、`<= 颗粒 geometry`、MB 对齐）。
  这些属性变化必须重新构建整套固件；`firmware_image.py` 默认拒绝 `dram_type`/`two_channel` 不匹配的表。

在同一 DRAM 类型、同一 channel 数量的固件内，生成器/tool 现已支持通过 timing table 控制：

- 频率点与 DFS 档位（`--orbit-freq-level` + `periods`，对应 `dram_t_ck`/`dfs_lvl_t_ck`/`timingtable_size`）；
- 运行时总容量（`--target-ddr-size`，对应 `num_of_region/region_start/region_end`）；
- 1ch 固件的运行时 OMC 选择（`--orbit-default-ch 0/1`，对应 `omc_channel`）；
- 拓扑/训练/ODT/低功耗/刷新/时序阈值等其余 orbit_config 字段（见下表）。

## 2. 可控制变量总表

### 2.1 timing 半区（`gen_timing_params` 主要输入）

| 类别 | 变量 / CLI | 对应字段或产物 | 说明与约束 |
|---|---|---|---|
| DRAM 类型 | `--dram-type {lpddr4,lpddr5}` | entry 布局、密度数组；orbit 以 `dram_type` 识别 | 必须与目标固件一致；工具替换时 `dram_type` 不一致直接拒绝 |
| 频率点 | `periods`（位置参数，单位 ps） | 每条 `timing_param.t_ck`（LP5 为 `tWCK * wck_ratio`） | 存储最多 LP4 6 / LP5 5 条，但 orbit 只搜索前 4 条（`MAXSIZEOF_TIMINGTAB=4`）；LP5 输入是 tWCK（如 314/418/628/2500），LP4 输入是 tCK；必须精确包含 orbit 主频/DFS 的 `t_ck` 且无重复内部 `t_ck`；每个 period >= `--min-dram-tck` |
| Boot/DFS 档位 | `--orbit-freq-level {0..4}`（构建变量 `DDR_FREQ_LEVEL`） | `dram_t_ck`、`dfs_lvl_t_ck[]`、`timingtable_size` | LP5：0=6400 `{1256,1672,2512,5000}`、1=6000 `{1332,...}`、2=5500 `{1456,...}`、3=4800 `{1672,2512,5000}`、4=3200 `{2512,5000}`；LP4：0/1=`{471,938,1631,2500}`、2=`{938,1631,2500}`、3=`{1631,2500}`、4=`{2500}`。修改 Freq Level 会联动主频/DFS/Periods preset；`--orbit-lp5-freq-set` 已废弃/忽略 |
| 颗粒密度 | `--densities`、`--orbit-config-density` / JSON `density` | timing 密度数组；orbit `density`、`density_code`、`chip[].size/num_row` | 位置编码：LP4 列表 `[2,3,4,6,8,12,16]`（16→code 6），LP5 `[1,2,3,4,6,8,12,16,24,32]`（16→code 7）；同时影响 timing 几何输入与 orbit geometry |
| DQ 宽度 | `--dq-width {4,8,16,32}` | timing 计算 + orbit `dq_width` / 默认 `mrr_byte_lane` | **与 `byte_mode` 强制联动**：`dq_width=8` ⇔ `byte_mode=1`（x8），其他 DQ 宽度必须 `byte_mode=0`（x16）；UI 改 DQ Width 自动同步 Byte Mode，CLI/JSON/后端和 C 模板均校验拒绝不一致；详见 `training-odt-constraints.md` 第 3.3 节 |
| 速率等级 | `--speed-bin` | timing 计算 | 例如 LP5 `6400`、LP4 `4266`，影响 memcfg/timing 周期 |
| PHY 名称 | `--phy-name` | PHY 调整表（如 `sphy-v9r8`） | 与固件 PHY 匹配 |
| 工程/输出 | `--project-name`、`-o/--output` | 输出头文件/产物 | `-l c` 默认 |
| 流水线深度 | `--cpipe-depth`、`--dpipe-depth` | timing 计算/DFI | 需与 PHY/控制器配置一致 |
| 走线长度 | `--wire-length`（默认 0，构建常用 10） | PHY timing 调整 | 单位 mm/板级参数 |
| 时钟比 | `--omc-freq-ratio`、`--phy-freq-ratio` | orbit 字段 `omc_freq_ratio`/`phy_freq_ratio` 及 timing | 1ch 默认 1；双通道/平台按构建配置 |
| 其他 timing 开关 | `--enable {lpddr4-byte-mode,additive-latency}`、`--meso-synchronizer`、`--pl-en`、`--min-dram-tck`、`--dram-tck` | timing 计算/校验 + orbit 主频 | `--dram-tck` 覆盖 orbit 主频 `dram_t_ck`（与 `Freq Level` 预设不同值时必须 `--orbit-config-use-python`，GUI 主频字段走同一路径）；`--min-dram-tck` 强制校验所有 period >= 该值（最大工作频率约束） |
| Feature 阈值 | `--write-odt-upto`、`--read-dbi-upto`、`--write-dbi-upto`、`--read-lecc-upto`、`--write-lecc-upto` | 每条 timing entry 的 `write_odt`/`read_dbi`/`write_dbi`/`read_lecc`/`write_lecc` 等 | 按当前 period 逐条判定（`>=` 或严格 `>` 注意 read/write_lecc 为严格 `>`；LP4 `write_odt` 上限 1249ps，LP5 上限 10000ps）。启用后写入 MR11/MR3/MR22 的 ODT/DBI/LECC 位（ODT code 默认来自 `mr_config.h`，可由 MR ODT Codes 白名单字段覆盖）；详见 `training-odt-constraints.md` |
| LP4 专有 | `--variable-trrd`、`--wdqs-ctrl-mode`、`--txsr-as-1st-ed`、`--rpste-upto`、`--wpste-upto`、`--geardown-upto` | LP4 timing entry 字段 | `rpste/wpste` 按 `up to` 判定；`--geardown-upto` 在当前 argparse 中定义为布尔开关（不是整数阈值），使用前确认代码路径 |
| LP5 专有 | `--nt-odt-upto`、`--enhanced-nt-odt`、`--bg-mode-upto`、`--wck-always-on-from/upto`、`--wck-1to4-upto`、`--wck-hf-upto`、`--wck-pst1/2-upto`、`--rdqs-pst1/2-upto` | LP5 timing entry 字段（`nt_odt`/`bg_mode`/`wck_on`/`wck_ratio`/`wck_fm`/`wck_pst`/`rdqs_pst`） | `wck_always_on` 有效窗口为 `[upto_eff, from_eff]`（0 映射 1e6，注意与名字相反）；`wck_pst2_upto <= wck_pst1_upto`、`rdqs_pst2_upto <= rdqs_pst1_upto`；SCP 构建用 `--wck-1to4-upto 630 --wck-always-on-from 0 --wck-always-on-upto 630` |
| 仿真/校验/报告 | `--emulation`、`--check-jedec`、`--emit-report`、`--emit-container` | 仿真 PHY timing / JEDEC 检查 / `.report.txt` / `.container` | `--check-jedec` 做保守 JEDEC 下限校验；板测仍以 `--emit-report` 和实板为准 |
| 计算字段 | `timing_param[21]`、`timing_param_derate[2]`、`dfi_timing_param[8]`、密度 arrays、`wck_ratio`/`rl` 等 | timing entry 二进制内容 | 由上述输入和 `lpddr4_config.py`/`lpddr5_config.py`/`sphy_v9r8_config.py` 计算；不建议手工改二进制，除非做底层调试并用工具重新解析验证 |

> 阈值默认值：GUI 与 SCP/GPU 构建使用 `--write-lecc-upto/--read-lecc-upto 625`、`--wck-1to4-upto 630`、`--write-odt-upto` 10000（LP5）/1249（LP4）；裸 CLI 为保持原始工具行为默认 `read/write-lecc-upto=0`、`wck-1to4-upto=625`、`write-odt-upto=0`，直接 CLI 复现构建参数时应显式传入。legacy `gen_timing_params` 的 `--wck-always-on-from/upto` 默认 `1000000/1000000`，standalone 默认 `1/0`（退化窗口，默认关闭）。直接 CLI 的频率联动校验仅在显式传 `--orbit-freq-level`、`--dram-tck`、`--orbit-config-json` 或 `--config` 对应键时触发；LP5 level 0 预设含 `628→2512`，因此必须带 `--wck-1to4-upto 630`（CLI 默认 625 会使 628 变成 1256 并被拒绝）。

### 2.2 orbit_config 半区（位于 `0x800`）

#### 拓扑、容量、频率与运行时字段

| 变量 / CLI | orbit 字段 / 产物 | 默认/取值 | 说明与约束 |
|---|---|---|---|
| `--two-channel` | `omc_channel=2`、4 组 base addr、region 地址 `/2`、prefix 436B | 关=1ch | **编译期固件属性**；替换表时必须与固件 1ch/2ch 一致；`firmware_image.py` 对 `two_channel` 不一致硬拒绝 |
| `--orbit-default-ch {0,1}` | 1ch `omc_channel=0/1`、`base_addr`/`phy_base_addr` 选择 OMC0/OMC1 | 0 | 1ch 固件同一 FIP 可在运行时切换 OMC0/OMC1；2ch 时忽略并固定 2 |
| `--orbit-config-density`（或 JSON `density`） | `density`、`density_code`、`chip[]` | 16（常用；未给时取 `--densities` 第一个或默认 16） | 影响 `chip[i].size` 与 geometry；`density/dq_width` 组合必须产生有效 `chip size` |
| `--dq-width` | `dq_width`、默认 `mrr_byte_lane`、`chip[].size` | 16 | 与 byte mode 强制联动（DQ8↔byte1，其他↔byte0）；共同决定每颗 die 容量/行地址；可选 `--orbit-mrr-byte-lane` 覆盖默认 MRR lane mask（需 Python orbit 路径） |
| `--orbit-num-rank {1,2}` | `num_rank`、`chip[0..rank-1]` | 1 | 只允许 1/2；rank=2 才能使用 mixed/interleaving |
| `--orbit-mixed {0,1}` | `mixed`、rank1 `density*2`、chip size | 0 | 仅 rank=2 生效；容量推导 rank_factor=3 |
| `--orbit-byte-mode {0,1}` | byte mode 行地址调整（x8 时 `num_row+1`） | 由 `--dq-width` 推导（8→1，其他→0） | 与 `--dq-width` 强制联动：显式不一致会报错；UI 中 DQ Width 变化自动同步 Byte Mode，加载 JSON/二进制不一致时阻止生成 |
| `--orbit-mrr-byte-lane 0..0xFF` | `mrr_byte_lane` | 由 `dq_width` 派生（32→0x11、8→0xFF、16/4→0x55） | 板级 MRR byte-lane 选择 mask（0..255）；可在 UI 十六进制输入/JSON/Python 路径覆盖；SCP/GPU `DDR_BIT_SW=1` 非 HH 固件当前运行时会硬编码覆盖 `0x101/0x202`，详见 `training-odt-constraints.md` 第 3.4 节 |
| `--orbit-byte-lane-inversion 0..0xFF` | `byte_lane_inversion` | 0x00 | 板级 byte-lane 内 bit 顺序反转 mask（0..255）；`orbit_init.c` 按表写入；UI 支持十进制或 `0x00..0xFF` 输入 |
| `--orbit-rank-interleaving {0,1}` | `rank_interleaving` | 1 | 仅 rank=2 有意义 |
| `--target-ddr-size MB` | `num_of_region`、`region_start[2]`、`region_end[2]` | 由拓扑推导；可显式覆盖 | 运行时总容量：`1024 <= MB <= min(颗粒 geometry, 32768)` 且 MB 对齐；`>2048MB` 生成两个 region（region0 `0x80000000..0xFFFFFFFF`，region1 `DRAM1_BASE..`），`<=2048MB` 只生成 region0；2ch 存储地址 `/2`；固件还会对照实际物理 geometry、编译容量上限 `TARGET_DDRSIZE` 校验 |
| `--orbit-freq-level {0..4}` | `dram_t_ck`、`dfs_lvl_t_ck[3]`、`timingtable_size`、LP4 `lpddr4_rpre` | 0 | 频率集合必须都在 timing 半区前 4 行按精确 `t_ck` 找到；JSON `dfs_lvl_t_ck` 可手工指定 DFS 列表（0 为空槽；有效项连续、严格递增、位于支持 PLL/rate-map 列表；`timingtable_size=1+有效 DFS 数`）；`--dram-tck`/JSON `dram_t_ck` 可覆盖主频；当前支持点：LP5 `1256/1332/1428/1456/1672/2224/2512/5000`（ratio 4；5000 用 ratio 2），LP4 `471/938/1631/2500`（ratio 2） |
| `--orbit-lp5-freq-set` | 兼容参数 | 6000 | 已废弃/忽略，用 `--orbit-freq-level` |
| `--orbit-reboot-with-mrw {0,1}` | `reboot_with_mrw` | 1 | 重启是否保留 MRW 设置 |
| `--orbit-rfm-en {0,1}` | `rfm_en` | 1 | LP4/LP5 Refresh Management |
| `--orbit-dsm-en {0,1}` | `dsm_en` | 0 | LP5 Deep Sleep Mode |
| `--orbit-ca-odt {0,1}` | `ca_odt` | 1 | CA ODT 使能（1=enable；MR11 OP[6:4]；code 默认 `mr_config.h` 的 2/RZQ/2=120Ω，可由 `odt_ca_code` mask bit1 覆盖，UI 与 CA ODT Code 开关合并联动） |
| `--orbit-phy-odt` | `phy_odt` | 5 | PHY ODT 3-bit code **0..7**（UI 下拉标注 0=Hi-Z/1..6=RZQ/N/7≈34Ω）；写入 PHY `zq_con6.DS0/1_TERM`；SoC chip 运行时按板型覆盖（20A3=6/Laptop=7/其他及未知=5），GPU 使用表值（默认 6）；与 SOC ODT 不同时 UI 仅警告；详见 `training-odt-constraints.md` |
| `--orbit-otd-ck/cs/ca {0,1}` | `otd_ck`/`otd_cs`/`otd_ca` | 1/1/1 | **0=enable, 1=disable**（默认 1/1/1 为 disabled）；LP5: MR17 OP[3]/[4]/[5]（ODTD CK/CS/CA）；LP4 忽略这三个表字段，使用 `odt_lp4_odte_ck/cs`/`odt_lp4_odtd_ca`（同样 0=enable/1=disable）覆盖值或 `LPDDR4_ODTE_CK/CS`、`LPDDR4_ODTD_CA` 常量；UI 开关 ON 提交 0；LP5 `otd_*` SoC 板级可能覆盖 |
| `--orbit-odt-override-mask` + `--orbit-odt-*` | `odt_override_mask` (0..0x1FFF) + `odt_dq_code`/`odt_ca_code`/`odt_soc_code`/`odt_wck_code`/`odt_wck_en`/`odt_nt_dq_code`/`odt_cs_code`/`odt_cs_odt_op`/`odt_x8_odtd_lower/upper`/`odt_lp4_odte_ck/cs`/`odt_lp4_odtd_ca` | mask=0；UI code 下拉显示 spec 阻抗与 SCP effective 默认（LP4 3/2/4/0...，LP5 5/2/6/5/1/3/0/1），CS code 0=RZQ/3(80Ω)/1=RZQ/2(120Ω)/2=RZQ/1(240Ω)/3=RFU | 仅 mask bit 置位才覆盖 `mr_config.h` 对应 ODT 宏；UI 编辑字段自动置位并与 write-odt/CA ODT/NT-ODT/WCK 联动；`X8 ODTD` 仅 x8/byte_mode=1 显示、x16 隐藏并清 bit8/9；默认表/旧表全 0 保持原行为；详见 `training-odt-constraints.md` 3.5 节 |
| `--orbit-zq-bg-mode {0,1}` | `zq_bg_mode` | 1 | LP5 ZQ background mode |
| `--orbit-lpddr4-rpre {-1,0,1}` | `lpddr4_rpre` | -1（自动） | 仅 LP4；-1 时按 `dram_t_ck` 自动推导 |

#### 训练、功耗、刷新与周期控制

| 变量 / CLI | orbit 字段 | 默认 | 说明 |
|---|---|---|---|
| `--orbit-initial-training` | `initial_training` | 1 | 主频 `phy_training()` 入口；0 仅用于 `SPHY_V9R8_EMUL=1` 仿真，实板保持 1（会跳过主频训练但 DFS loop 仍执行） |
| `--orbit-command-bus-training` | `command_bus_training` | 1 | CBT 开关；仅 `initial_training=1` 且主频满足门控（LP4 469..938ps；LP5 tWCK<=363ps）时生效，固件运行时会自动清零不满足条件的主频 |
| `--orbit-ca-vref-training` | `ca_vref_training` | 1 | CA Vref 扫描；依赖 `initial_training=1` + `command_bus_training=1` 及同一主频门控 |
| `--orbit-prbs-training` | `prbs_training` | 1 | PRBS offset 测量/合并；0 清 `prbs_result` 走 HW 校准；LP5 800M/wck_on 档全频点训练期间临时被固件置 0 |
| `--orbit-reboot-with-training` | `reboot_with_training` | 1 | 仅影响热启动/S3 resume：1 重训 DFS；0 有存储结果时回放；冷启动无影响 |
| `--orbit-phy-vref-trn-mode` / `--orbit-phy-duty-trn-mode` | `phy_vref_trn_mode` / `phy_duty_trn_mode` | 1 / 1 | PHY Vref（含 per-level/重启回放）/ PHY RX offset-duty 训练；wck_on 档临时屏蔽 PHY duty |
| `--orbit-dram-vref-trn-mode` / `--orbit-dram-duty-trn-mode` | `dram_vref_trn_mode` / `dram_duty_trn_mode` | 1 / 1 | DRAM Vref（MR14/15）/ DRAM duty（LP5 only，MR30）；wck_on 档临时屏蔽 |
| `--orbit-init-zq-calibration` / `--orbit-zq-calibration` | `init_zq_calibration` / `zq_calibration` | 1 / 1 | 初始化/周期 ZQ 校准 |
| `--orbit-zq-calibration-period` | `zq_calibration_period` | 160000 | 单位 us（uint32；硬件上限约 160000） |
| `--orbit-periodic-training` / `--orbit-periodic-training-period` | `periodic_training` / `periodic_training_period` | 1 / 32928 | 周期训练；PHY 侧受频率门控（LP5 tWCK<938/dvfs>=2、LP4 tCK<938/dvfs>=3），OMC/DFI 侧需 `use_dfi_train_if=1`（默认0/未暴露）；字段为 **uint16**：SCP 源码 164000 实际存为 32928，当前 UI/registry/CLI 默认即有效值 32928，范围 1000..65535（>65535 报错） |
| `--orbit-temp-sensing` / `--orbit-temp-sensing-period` | `temp_sensing` / `temp_sensing_period` | 1 / 32000 | 温度传感周期（us，1000..10000000） |
| `--orbit-dynamic-power-down` / `--orbit-dynamic-power-down-threshold` | `dynamic_power_down` / `dynamic_power_down_threshold` | 1 / 65535 | 动态掉电阈值（ACLK 周期；写入 TIMING_CONFIGURE 16-bit 字段，0..65535，>65535 报错） |
| `--orbit-dynamic-self-refresh` / `--orbit-dynamic-self-refresh-threshold` | `dynamic_self_refresh` / `dynamic_self_refresh_threshold` | 1 / 32768 | 动态自刷新阈值（ACLK 周期；写入 TIMING_CONFIGURE 16-bit 字段，0..65535，>65535 报错） |
| `--orbit-phy-idle-cnt-th` / `--orbit-phy-low-power` | `phy_idle_cnt_th` / `phy_low_power` | 128 / 0 | PHY 空闲阈值/低功耗 |
| `--orbit-regional-clock-gating` / `--orbit-dram-clock-gating` / `--orbit-phy-clock-gating` | `regional_clock_gating` / `dram_clock_gating` / `phy_clock_gating` | 0 / 0 / 0 | 时钟门控（当前默认禁用） |
| `--orbit-t-refiab` / `--orbit-t-refipb` / `--orbit-t-zqcal` | `t_refiab` / `t_refipb` / `t_zqcal` | 3904000 / 488000 / 1000000 | 刷新/ZQ 周期参数（ps 量级，按结构定义） |

#### 仅 JSON/GUI 额外可设置的字段

`gen_timing_params` 的 Python orbit 路径会把 `--orbit-config-json` 的键值按 `orbit_config` 字段覆盖（需同时加 `--orbit-config-use-python`）。C orbit 路径**不会解析** JSON 覆盖，且现在会显式报错退出（`--orbit-config-json requires --orbit-config-use-python; the C orbit path does not parse JSON overrides`），不会静默忽略；同样，自定义 `--orbit-odt-*`、`--orbit-mrr-byte-lane`、`--orbit-byte-lane-inversion` 以及非预设 `--dram-tck` 在 C 路径也被拒绝。除上述 CLI 对应字段外，还可覆盖例如：

- `dfs_lvl_t_ck`：3 项数组，覆盖 DFS 档位（必须严格慢于 `dram_t_ck`、从 Level 0 连续、严格递增、唯一且每个值都精确存在于 timing table 前 4 行；仅支持 SCP PLL/rate-map 点；未用槽位填 0，`timingtable_size` 按有效非零项数量推导）；`dram_t_ck` 可在 JSON 中显式覆盖主频（同样必须满足精确匹配与支持频点约束）；
- `link_err_cnt_th`、`mrr_byte_lane`、`byte_lane_inversion` 以及 `odt_override_mask`/`odt_*` 等 registry 中暴露的标量字段（均已在 UI/CLI 暴露；`mrr_byte_lane`/`byte_lane_inversion` 范围 0..255，ODT mask 0..0x1FFF、code 0..7/CS 0..3）；
- 数组/结构体字段（如 `chip[]`、`region_start/end`）建议不要直接在 JSON 手写：`ddr_config_init` 会跳过大部分数组类型，容量/geometry 请通过 `--target-ddr-size`/`--orbit-config-density`/`--orbit-num-rank` 等标准参数生成，保证 region 与 geometry 自洽；
- GUI（`python3 gui.py`）提供对应控件、Load/Save JSON、Load Binary、Analyze 和 Replace Timing。

## 3. 修改方式与工具链

### 3.1 一次性生成（推荐）

在 `/home/se/git/ddr_timingtable_gen_tool` 下使用 `gen_timing_params`（**standalone 契约**：无前导 `0/1` 位置参数）：它先生成 `0x000..0x7FF` timing entries，再生成 `0x800` orbit_config，写出 4 KiB `ddr_timing_table.bin`，并总是写出 `orbit_timing_params.c`（默认 `-o`）、`orbit_init_gen.h`、`mr_config_gen.h`。默认用 C 参考路径（调用 `gen_ddr_config` 的 2 位置参数形式），加 `--orbit-config-use-python` 使用 Python 实现（两条路径在相同参数下应逐字节一致）。若前两个位置参数恰好是 `0`/`1`，则按 legacy 契约解析 `<machine_mode> <use_release_timing>`（见 3.3 节）。

```bash
cd /home/se/git/ddr_timingtable_gen_tool
./gen_timing_params \
  --dram-type lpddr5 --phy-name sphy-v9r8 --speed-bin 6400 --dq-width 16 \
  --wire-length 10 --read-dbi-upto 10000 --write-dbi-upto 10000 \
  --write-lecc-upto 625 --read-lecc-upto 625 --write-odt-upto 10000 \
  --cpipe-depth 1 --dpipe-depth 1 --omc-freq-ratio 1 --phy-freq-ratio 1 \
  --wck-1to4-upto 630 --wck-always-on-from 0 --wck-always-on-upto 630 \
  --orbit-config-density 16 --orbit-num-rank 1 --orbit-default-ch 1 \
  --target-ddr-size 4096 --orbit-freq-level 1 \
  --orbit-config-use-python \
  333 418 628 2500
```

### 3.2 JSON 覆盖（字段级微调）

```bash
cat > /tmp/custom_orbit.json <<'EOF'
{
  "dynamic_power_down_threshold": 60000,
  "periodic_training_period": 60000
}
EOF

./gen_timing_params \
  --dram-type lpddr5 --phy-name sphy-v9r8 --speed-bin 6400 --dq-width 16 \
  --wire-length 10 --read-dbi-upto 10000 --write-dbi-upto 10000 \
  --write-lecc-upto 625 --read-lecc-upto 625 --write-odt-upto 10000 \
  --cpipe-depth 1 --dpipe-depth 1 --omc-freq-ratio 1 --phy-freq-ratio 1 \
  --wck-1to4-upto 630 --wck-always-on-from 0 --wck-always-on-upto 630 \
  --orbit-config-density 16 --orbit-num-rank 1 --orbit-default-ch 1 \
  --target-ddr-size 4096 --orbit-freq-level 1 \
  --orbit-config-use-python --orbit-config-json /tmp/custom_orbit.json \
  333 418 628 2500
```

注意：`periodic_training_period` 结构体字段为 uint16（有效范围 1000..65535）；当前工具对 >65535 的值会报错拒绝，不再静默截断。SCP `ddr_config.h` 的源码字面量 `164000` 赋给 uint16 时实际存储为 `32928`，因此 UI/registry/CLI 默认使用有效值 `32928`。`dynamic_self_refresh_threshold` / `dynamic_power_down_threshold` 写入 TIMING_CONFIGURE 的 16-bit 字段，同样限制 0..65535。

### 3.3 SCP/GPU 构建路径与生成器双契约（复现固件内默认表）

生成器同时支持 **legacy 构建契约** 与 **standalone 契约**：

**Legacy 构建契约**（`build/scp.mk` / `build/gpu.mk` 调用 `toolchains/ddr_timingtable_gen_tool`）：

```bash
cd /home/se/git/arise2/toolchains/ddr_timingtable_gen_tool

# 1) timing 表 + 辅助头（前两个 0/1 为 machine_mode / use_release_timing）
./gen_timing_params 1 0 <timing 选项...> 333 418 628 2500
#    输出 timing_table.bin、orbit_init_gen.h、mr_config_gen.h（默认 -o orbit_timing_params.h）
#    use_release_timing=1 时读取 release/{dram_type}_timing_params.h，只写 timing_table.bin，跳过 orbit 生成；
#    legacy 未指定 --orbit-config-density 时 orbit_config 默认密度固定为 16 Gb。

# 2) orbit_config prefix（6 个位置参数为 legacy 形态）
./gen_ddr_config 1 0 1 0 1 1 \
  --density 16 --num-rank 1 --mixed 0 --dq-width 16 --byte-mode 0 \
  --target-ddr-size 4096 --clean
# 位置参数依次为：machine_mode=1(SoC), use_release=0, ddr_type=1(LP5),
#               two_channel=0(1ch), freq_level=1(6000), default_ch=1(OMC1)
# 输出 ddr_config.bin（orbit_config prefix），构建脚本再与 timing_table.bin 合成 4 KiB 表
```

- legacy `gen_ddr_config` 仅把生成的 `orbit_init_gen.h`/`mr_config_gen.h` 放进临时 include 目录，并置于固件 include 或 `include/`+`release/` 之前；`use_release=0` 使用 SCP/GPU 固件头（`../../SCP-firmware/...` 或 `../../arise2_gpu/...` + `../../build/arise2/include`），`use_release=1` 使用静态 `include/` 和 `release/` 头文件。`toolchains` 中的旧 `include/`/`release/` 头保持不动以兼容旧 release 路径。
- `gen_ddr_config` 通过 `DDR_TYPE == 2` 判断 LPDDR4，其余值全部按 LPDDR5 编译，所以 legacy 的 `1`（LP5）/`2`（LP4）与 standalone 的 `5`（LP5）/`2`（LP4）宏参数都兼容。
- legacy C 编译带 `-DDDR_CONFIG_LEGACY_BIN=1`，`ddr_config_bin.c` 把 prefix 字节写到 `ddr_config.bin`；`use_release_timing=1`/`use_release=1` 的行为与原始工具链一致。
- 注意 legacy `gen_ddr_config` 通过相对路径查找固件/构建头，需在仓库目录结构（toolchains 或等价目录树）下运行。

**Standalone 契约**（独立仓库单独调试，也拥有根目录 `arise2_omc.h`/`arise2_config.h` 支持头）：

```bash
cd /home/se/git/ddr_timingtable_gen_tool
./gen_timing_params [选项...] 333 418 628 2500
#   写出 ddr_timing_table.bin（4 KiB）、orbit_timing_params.c（默认）、orbit_init_gen.h、mr_config_gen.h
./gen_ddr_config 5 0 --density 16 --freq-level 1 --default-ch 1 --clean
#   2 个位置参数为 macro_ddr_type macro_two_channel，原地写已有 ddr_timing_table.bin 的 0x800 并截断到 4096B；
#   直接运行时要求 timing 表已存在且 <= 0x800 字节；默认密度取 --density，否则 orbit_init_gen.h 的 DEFAULT_DENSITY，否则 16。
```

- standalone `gen_timing_params` 默认密度为 16（未给 `--orbit-config-density` 时，若给 `--densities` 则取第一个值）；它自动调用 2 位置参数 `gen_ddr_config`，两者最终写入同一 `orbit_config` 布局。
- **C 路径限制**：`--orbit-config-json`、自定义 `--orbit-odt-*`/`--orbit-mrr-byte-lane`/`--orbit-byte-lane-inversion` 与非预设 `--dram-tck` 都必须使用 `--orbit-config-use-python`；C 路径会显式报错，不会静默忽略。
- `gen_timing_params.write()` 在 standalone 与 legacy 都会写 `orbit_init_gen.h` 和 `mr_config_gen.h`；`mr_config_gen.h` 包含 `LPDDR4_WDQS_CTRL_MODE` 和 `LPDDR5_ENHANCED_NT_ODT`（当前固件未主动引用前者、后者的 MR0 检查仍为注释状态，但 SCP/GPU 头文件均 include 该头）。
- 改动时需保持 C/Python、standalone/legacy 与原始工具链字节一致，并运行 `tests/test_build_scp_parity.py`、`tests/test_c_python_parity.py`、`tests/test_original_toolchain_compare.py`（冻结 legacy oracle）与 `tests/test_odt_mr_matrix.py`。

### 3.4 替换到 FIP/FWU_FIP/FWPK

```bash
python3 ddr_image_tool.py parse <fip.bin> --table lpddr5 --json
python3 ddr_image_tool.py extract <fip.bin> --table lpddr5 --output /tmp/orig_lp5.bin
python3 ddr_image_tool.py replace \
  --input <fip.bin> --timing /tmp/new_lp5.bin --table lpddr5 \
  --output /tmp/fip_new.bin --json --report-json /tmp/replace_report.json
```

- 替换只允许同尺寸槽位（通常 4096B）、只改目标 timing payload 字节，工具会重解析输出并验证目标范围外字节不变。
- 默认拒绝 `input == output`（禁止原地覆盖）和覆盖已存在输出（除非 `--force`）；`--dry-run` 只校验并输出报告；no-op 默认不写输出。
- 兼容性规则（`firmware_image.py::validate_timing_compatibility` / `_validate_runtime_topology`）：
  - 硬拒绝：`dram_type` 不一致、`two_channel` 不一致、新表自身拓扑/容量不合法（`omc_channel` 1ch 只能 0/1、2ch 必须 2；`num_rank` 1/2；`chip size>0`；region 数与区间必须与容量/geometry 完全匹配；容量必须 MB 对齐且 `[1024, 32768]` 且不超过 geometry）；
  - 允许的运行时变化（记入 `changes` 与 `warnings`，要求上板验证）：同一 channel 下的 `omc_channel`、`num_of_region`、`region_start/end` 以及 `density/num_rank/mixed/byte_mode/dq_width`；`periods`/`dram_t_ck`/`dfs_lvl_t_ck`/`timingtable_size` 变化也会列入 changes；
  - `--allow-incompatible` 仅用于实验/负向测试，可将硬错误降级为警告并写入（仍不能绕过解析失败等 fatal error）；生产不要使用；
  - FIP/FWU_FIP 含证书条目时工具会警告：直接替换不会更新签名/证书，安全启动镜像需走签名流程重新生成；`fip.bin` 替换不会自动更新 `fwu_fip.bin`。

### 3.5 直接修改二进制字段（仅限调试，不推荐）

若必须直接 patch 4 KiB 表：结构定义在 `arise2_omc.h`（`struct timing_param`/`struct orbit_config`），Python 侧在 `orbit_config.py`；`orbit_config` 从 0x800 开始，字段偏移随 DRAM 类型和 1ch/2ch 变化（1ch prefix 388B vs 2ch 436B，尾部为 ODT 覆盖块）。直接修改容易破坏：
- `chip[]` geometry 与 `region_start/end`/`capacity` 的一致性；
- `dram_t_ck`/`dfs_lvl_t_ck` 与 timing entries 的精确 `t_ck` 匹配；
- 字段位宽（例如 uint16 截断）；
- 没有 CRC/签名保护的 v1 表格式下，错误表可能导致 SCP 拒绝启动（当前 chip 平台安全停机并等待 BL2 20s 超时，可用 J-Link fastboot 恢复）。
修改后必须用 `ddr_image_tool.py parse`、`firmware_image.py` 校验，并优先在目标板验证；不要手工修改 FIP 的证书/其他 entry。

## 4. 示例与预期结果（均已在本机工具上执行验证）

以下命令均可在 `/home/se/git/ddr_timingtable_gen_tool` 根目录执行；`ddr_timing_table.bin` 是工具输出文件（gitignored）。

### 示例 1：1ch LP5 4GB OMC1（6000MT/s 档，4 个频率点）

命令同 3.1。预期 `ddr_image_tool.py parse ddr_timing_table.bin` 输出：

```text
file_size: 4096
container_kind: timing_table
dram_type: lpddr5  two_channel: False  orbit_available: True
periods: 333 418 628 2500  timing_entries: 4
orbit: omc_channel=1 density=16 num_rank=1 dq_width=16 num_of_region=2
       region_start=[2147483648, 36507222016]
       region_end=[4294967295, 38654705663]
```

解释：`periods 333/418/628/2500` 是 LP5 tWCK；`--orbit-freq-level 1` 对应 `dram_t_ck=1332`（6000 档）与 DFS `[1672,2512,5000]`；`--target-ddr-size 4096` → 两个 region：低区 `0x80000000..0xFFFFFFFF`（2GB）+ 高区 `0x880000000..0x8FFFFFFFF`（2GB）；`--orbit-default-ch 1` → `omc_channel=1`（OMC1）。

### 示例 2：仅修改容量/OMC（同一 1ch 固件）

把示例 1 的参数只改为 `--orbit-default-ch 0 --target-ddr-size 2048`（其余参数完全相同）：

```bash
./gen_timing_params \
  --dram-type lpddr5 --phy-name sphy-v9r8 --speed-bin 6400 --dq-width 16 \
  --wire-length 10 --read-dbi-upto 10000 --write-dbi-upto 10000 \
  --write-lecc-upto 625 --read-lecc-upto 625 --write-odt-upto 10000 \
  --cpipe-depth 1 --dpipe-depth 1 --omc-freq-ratio 1 --phy-freq-ratio 1 \
  --wck-1to4-upto 630 --wck-always-on-from 0 --wck-always-on-upto 630 \
  --orbit-config-density 16 --orbit-num-rank 1 --orbit-default-ch 0 \
  --target-ddr-size 2048 --orbit-freq-level 1 --orbit-config-use-python \
  333 418 628 2500
python3 ddr_image_tool.py parse ddr_timing_table.bin
```

预期输出中的 orbit 行为：

```text
orbit: omc_channel=0 density=16 num_rank=1 dq_width=16 num_of_region=1
       region_start=[2147483648, 0] region_end=[4294967295, 0]
```

说明：容量从 4GB 降到 2GB 时由 `num_of_region=2` 变为 1，高区清零；`omc_channel` 从 1 变为 0；timing 半区保持同一组 6000MT/s 时序。该表可直接替换进支持运行时容量/OMC 的 1ch FIP（替换报告产生 `runtime topology change ...; board validation required` 警告，但无 compatibility error）；1GB 表同理可生成，但固定 512MB GPU 窗口导致 4K 桌面不可用是已知限制（见 `runtime-ddr-config-changes.md`）。

### 示例 3：修改频率档位/DFS（3200MT/s 低速档）

```bash
./gen_timing_params \
  --dram-type lpddr5 --phy-name sphy-v9r8 --speed-bin 6400 --dq-width 16 \
  --wire-length 10 --read-dbi-upto 10000 --write-dbi-upto 10000 \
  --write-lecc-upto 625 --read-lecc-upto 625 --write-odt-upto 10000 \
  --cpipe-depth 1 --dpipe-depth 1 --omc-freq-ratio 1 --phy-freq-ratio 1 \
  --wck-1to4-upto 630 --wck-always-on-from 0 --wck-always-on-upto 630 \
  --orbit-config-density 16 --orbit-num-rank 1 --orbit-default-ch 1 \
  --target-ddr-size 4096 --orbit-freq-level 4 --orbit-config-use-python \
  628 2500
python3 ddr_image_tool.py parse ddr_timing_table.bin --json
```

预期关键字段：

```json
{
  "periods": "628 2500",
  "orbit": {
    "dram_t_ck": 2512,
    "dfs_lvl_t_ck": [5000, 0, 0],
    "timingtable_size": 2
  }
}
```

注意 `628` tWCK 在 `wck_1to4_upto=630` 下按 4:1 转为内部 `tCK=2512`；`2500` 按 2:1 转为 5000。修改频率时务必同时调整 `periods` 与 `--orbit-freq-level`，保证 orbit 的 `dram_t_ck`/`dfs_lvl_t_ck` 能在 timing 半区找到精确匹配项。

### 示例 4：修改特定时序阈值/LP5 特征（例如关闭 link ECC）

将示例 3（或 6000 档）中的 `--read-lecc-upto 625 --write-lecc-upto 625` 改为 `0`（即所有 period 都不启用 link ECC/LECC）：

```bash
./gen_timing_params \
  --dram-type lpddr5 --phy-name sphy-v9r8 --speed-bin 6400 --dq-width 16 \
  --wire-length 10 --read-dbi-upto 10000 --write-dbi-upto 10000 \
  --read-lecc-upto 0 --write-lecc-upto 0 --write-odt-upto 10000 \
  --cpipe-depth 1 --dpipe-depth 1 --omc-freq-ratio 1 --phy-freq-ratio 1 \
  --wck-1to4-upto 630 --wck-always-on-from 0 --wck-always-on-upto 630 \
  --orbit-config-density 16 --orbit-num-rank 1 --orbit-default-ch 1 \
  --target-ddr-size 4096 --orbit-freq-level 1 --orbit-config-use-python \
  333 418 628 2500
python3 ddr_image_tool.py parse ddr_timing_table.bin --json
```

解析 JSON 中 LP5 timing entry 的 `read_link_parity`/`write_link_parity` 为 `0`（默认 `625` 下为 `1`），`read_dbi`/`write_dbi` 按规则重算；也可用 `--emit-report` 查看 `timing_report` 中的 `read_lecc`/`write_lecc`。阈值/特性开关会改变 training/时序语义，必须通过 `--check-jedec`、工具自测和实板启动验证。

### 示例 5：JSON 覆盖字段（含字段位宽验证）

按 3.2 生成后，解析 JSON 中可看到：

```text
dynamic_power_down_threshold: 60000
periodic_training_period: 60000   # uint16 有效值（>65535 会被工具拒绝）
```

若只需修改 CLI 已暴露的字段，可直接加参数，例如 `--orbit-phy-odt 4 --orbit-rfm-en 0`，不必写 JSON。

### 示例 6：替换进 FIP 并查看兼容性报告

以 ACPI/EDK2 1ch 4GB FIP（`/tmp/opencode/arise_rt_out/bin/fip.bin`，MD5 `12d0cc4db2be0edb3752b66ed5c2f04b`，`scp-timing` 是包含 LP4/LP5 表的 FWPK）为例，先重跑示例 2 生成 1ch 2GB OMC0 的 `ddr_timing_table.bin`（或使用已保存的同类表），再替换 LP5 表：

```bash
python3 ddr_image_tool.py replace \
  --input /tmp/opencode/arise_rt_out/bin/fip.bin \
  --timing ddr_timing_table.bin --table lpddr5 \
  --output /tmp/fip_1ch_2gb_omc0.bin \
  --dry-run --json --report-json /tmp/fip_1ch_2gb_omc0_report.json
```

预期报告关键内容：

```text
compatibility.errors = []
compatibility.warnings = [
  "runtime topology change omc_channel: 1 -> 0; board validation required",
  "runtime topology change num_of_region: 2 -> 1; board validation required",
  "runtime topology change region_start: ...; board validation required",
  "runtime topology change region_end: ...; board validation required"
]
output.verified_unchanged_outside_target = true
warnings = [ ...FIP certificate 未重签提示... ]
```

该报告说明：工具已校验新表自身 topology/capacity 合法、类型/channel 未变、目标槽位其余字节未动；运行时容量/OMC 变化是**允许但必须上板验证**的改动，不能只凭替换成功就认为所有固件/内存布局已适配。替换真实文件时去掉 `--dry-run`（目标文件不能与输入相同，已存在目标需 `--force`），然后按目标平台刷写流程验证启动、SCP/AP 日志与内存压测；安全启动镜像还需重新签名证书。

## 5. 修改前自检清单

1. **类型/channel**：新表 `dram_type` 与 `two_channel` 必须与目标固件一致；跨类型/跨 channel 需重编整包固件，不是改表能解决的。
2. **容量**：`1024 <= target_MB <= min(geometry_MB, 32768, 固件 TARGET_DDRSIZE)`；必须 MB 对齐；`region` 必须由生成器按规则生成，不要手写不一致的 region。
3. **频率**：`periods` 转换后的 `t_ck` 必须精确包含 `dram_t_ck` 与所有非零 `dfs_lvl_t_ck`；`timingtable_size` 1..4；LP5 wck 1:4/2:1 与 `wck_1to4_upto` 对齐。
4. **1ch OMC**：1ch 允许 `omc_channel=0/1`，2ch 必须 `2`；1ch OMC1 运行时还必须依赖固件支持运行时 OMC 路由（CMN/hash/remap/OMC reset 等，见 `runtime-ddr-config-changes.md`）。
5. **工具校验**：替换前 `ddr_image_tool.py replace --dry-run --json`，确认 `success=true`、无 `compatibility.errors`、`output.verified_unchanged_outside_target=true`；新表先用 `parse` 检查 orbit/timing entries。
6. **固件与板测**：替换后检查 SCP `[DDR_RT] table accepted: ...` / 非法表拒绝安全停机；AP/内核 MemTotal、`/proc/iomem`、boot0/1 MD5；1GB 4K 桌面不可用属于已知限制，≥2GB 需真实桌面截图/挂起检查（见 `arise2-soc-ddr-layout` skill 的矩阵脚本）。
7. **签名**：含安全启动证书的 FIP/FWU_FIP 直接替换不会更新签名/证书，必须走签名流程。
