# 客户自定义 DRAM 颗粒适配需求、改动方案与约束清单

> 适用仓库：`ddr_timingtable_gen_tool` + `SCP-firmware`
> 目标：用预编译的 SCP 固件 + `ddr_timing_gen_tool` 生成的 4 KiB timing table（含 `orbit_config`）适配客户不同的 DRAM 颗粒、容量和频率配置。
> 同步基准：2026-12-29 当前 `SCP-firmware` 代码。
> 实现状态（2026-12-30 更新）：在 2026-12-29 的容量派生/低容量布局基础上，**阶段 0/1 与阶段 2 的 1ch OMC 子集已实现并完成全量板测**（见第 11 节）：同一 1ch 固件仅替换 timing table 可运行时切换 OMC0/OMC1 与 1024/2048/4096 MB 容量；同一 2ch 固件仅替换 timing table 可运行时切换 2048/4096/8192 MB 容量；channel 数量（1ch/2ch）仍为编译期固件属性，错表被拒绝；负向表（512MB、超上限、非法 OMC/channel、region 损坏等）全部验证拒绝。**2026-12-30 续作已完成 32GB 上限守卫、非法表安全停机、错 channel 诊断、U-Boot 编译/DTS 板载启动（ACPI+DTS 双路径）以及真实 GNOME Shell 4K 截图验证/自动化矩阵脚本，见第 12 节；安全启动未验证。** 设计/实现明细、板测矩阵、分析、风险与最终板卡恢复见第 11/12 节。
> 历史说明（2026-12-29）：`TARGET_DDRSIZE` 推导、低容量布局、2ch 8GB/1ch OMC0/OMC1 4GB 与仅替换 timing table 均已验证，相关记录见第 4/9 节。
> 阅读提示：第 2-10 节保留原始需求/分析/规划原文，其中“容量/OMC 必须编译期固定、容量变化必须整套重编、U-Boot 未编译/未板测、非法表返回 FWK_E_DATA”等结论是当时的历史状态，**已被第 11/12 节及 `runtime-ddr-config-changes.md` 的最终实现取代**；请以最新实现状态和新增两份文档为准。
> **2026-12-31 频率联动校验更新**：生成器/GUI/Web API 已强制校验频率计划（`freq_plan.py`）：`Freq Level` 预设同时联动 orbit `dram_t_ck`、`dfs_lvl_t_ck[]`、`timingtable_size` 与 `Periods`；自定义主频/DFS 必须精确匹配 Periods 换算出的内部 `t_ck`（前 4 条）、严格递增/唯一/连续，并且只能选择当前 SCP 固件 `pll_lookup_table` + `ddr_t_ck_rate_map` 支持的点（默认 `ORBIT_PLL_SOLVER_EN=0`）。当前 LP5 支持 1256/1332/1428/1456/1672/2224/2512/5000，LP4 支持 471/938/1631/2500；其他自定义频率需同步扩展固件频率表或启用 PLL solver 并重新板测。
>
> **2026-12-31 客户 UI / 文档更新**：Main/DFS/Periods 界面改为 **MT/s / Gbps**（`MT/s = 2,000,000 / period_ps`，`Gbps = MT/s / 1000`，LP5 WCK ratio 自动处理），Timing Thresholds 支持 `ps ↔ MT/s` 切换与双向读数；JSON/API/生成器仍统一提交 ps；固件替换工具按内容自动识别 SoC FIP/FWU_FIP/FWPK 与 GPU 完整 flash（`0x7000`/`0x12000`），无需手工选择 SoC/GPU。客户文档见 [customer-frequency-plan-guide.md](customer-frequency-plan-guide.md) 与 [firmware-timing-replace-guide.md](firmware-timing-replace-guide.md)，参数关系见 `parameter-relationships.md` 第 3 节。

> 相关文档：[customer-frequency-plan-guide.md](customer-frequency-plan-guide.md)（客户频率修改参考：MT/s/Gbps UI、支持频点与约束）、[firmware-timing-replace-guide.md](firmware-timing-replace-guide.md)（客户固件类型识别与 timing table 替换说明）、[timing-table-variables-and-examples.md](timing-table-variables-and-examples.md)（timing table 可控制变量与修改示例）、[runtime-ddr-config-changes.md](runtime-ddr-config-changes.md)（从仅替换 timing 到运行时容量/1ch OMC 的改动、原因与 GPU mode 适配）、[parameter-relationships.md](parameter-relationships.md)（参数关系与 SCP 传递链路）、[firmware-image-tool-plan.md](firmware-image-tool-plan.md)（FIP/FWU_FIP/FWPK 解析与 timing 替换工具方案）

---

## 1. 应用场景与需求

### 1.1 场景

- 固件由我方预编译，客户不重新编译 SCP，只替换 `scp_timing` 分区中的 4 KiB `ddr_timing_table.bin`。
- 客户常见修改：
  1. **频率**：`tWCK` / `tCK`（Periods）、`dram_t_ck`、`dfs_lvl_t_ck`、Freq Level / DFS 档位。
  2. **容量/拓扑**：Density、Rank、Mixed、Byte Mode、DQ Width、单/双通道配置。
- 初期交付：提供 **1ch** 和 **2ch** 两种 SCP 固件，客户用工具生成对应 4 KiB 文件替换。

### 1.2 需求列表（用于后续开发/验收）

| 编号 | 需求 | 验收标准 |
|---|---|---|
| R1 | 固件与 timing table 版本/拓扑匹配 | 1ch 固件只接受单通道布局（388 B prefix），2ch 固件只接受双通道布局（436 B prefix）；不匹配时工具或固件应明确拒绝 |
| R2 | 客户可调整支持的频率点/DFS 配置 | 生成的 `dram_t_ck`、`dfs_lvl_t_ck[]`、Periods 全部能通过 PLL、rate map、memcfg 及 `orbit_init()` 精确查找 |
| R3 | 客户可按目标颗粒调整 density/rank/byte mode/mixed/dq_width | orbit_config 中 chip geometry、density_code、chip size 与 timing density array 一致 |
| R4 | 客户可调整总容量配置 | 生成/构建出的 `TARGET_DDRSIZE` 与 SCP/TF-A/U-Boot/EDK2 内存映射及 sw_info 报告一致 |
| R5 | 1ch 支持 OMC0/OMC1 选择 | 1ch 固件使用 OMC1 时 CMN600、hash/remap（含 `+0xC` 通道选择）、复位、PLL、PHY 路径与 4K 桌面全部验证通过 |
| R6 | 约束检查前移到工具 | 工具在生成前拦截非法密度/频点/组合，而不是等固件启动失败 |
| R7 | 可追溯/可验证 | 每个生成物有 manifest（DRAM 类型、通道、density、rank、频率集合、目标固件版本/宏），并有自动化测试和板级验证记录 |

---

## 2. 交付 1ch/2ch 固件 + 替换文件：当前能实现什么

### 2.1 当前可实现的客户操作

条件：SCP 固件按目标 **DRAM 类型（LP4/LP5）、通道数（1ch/2ch）、`TARGET_DDRSIZE` 容量档位** 预编译；客户拿到的 4 KiB 文件必须与该固件匹配。

| 客户操作 | 当前是否支持 | 说明 |
|---|---|---|
| 修改每条 timing 的阈值/特性（write ODT、DBI、LECC、RPSTE/WPSTE、NT-ODT、BG mode、WCK 1:4/HF/always-on/PST 等） | 支持（在约束内） | 修改的是 timing table `0x000..0x7FF` 中的每条 entry |
| 选择 Freq Level 0..4 切换内置频率集合 | 支持 | 决定 `dram_t_ck`、`dfs_lvl_t_ck`、`timingtable_size`；必须与 Periods 内部 tCK 对齐 |
| 自定义 DFS 档位（最多 3 个 DFS + 1 个主频 = 4 个有效点） | 支持，但约束严格 | `MAXSIZEOF_TIMINGTAB=4`；`dram_t_ck`/每个 DFS 必须精确匹配 timing table 某行 |
| 修改 Periods（tWCK/tCK 列表） | 支持，但必须在 memcfg/JEDEC 范围内 | LP5 最大 5 条存储、LP4 最大 6 条存储；有效 `timingtable_size` 仍 ≤4 |
| 修改 Density | 支持（限定列表内） | GUI/API 接受 LP4 2/3/4/6/8/12/16，LP5 2/3/4/6/8/12/16/24/32；需同步 `density_code` 与 density 数组 |
| 修改 Ranks（1/2） | 支持 | `num_rank` 仅 1 或 2；rank2 才可使用 rank interleaving / mixed |
| 修改 Byte Mode（x16/x8） | 支持（与 DQ Width 联动） | 影响 chip `num_row`；**强制要求 `byte_mode=1 ⇔ dq_width=8`**，其他 DQ 宽度为 0；UI 改 DQ Width 自动同步，不一致时拒绝生成 |
| 修改 Mixed Mode | 支持（rank2 下 rank1 密度 ×2） | `orbit_update_chips()` 已按每个 rank 的实际 density 计算 `chip[i].size`，rank1 mixed 为 2×；仍仅支持两 rank 与 2× 规则 |
| 修改 DQ Width（4/8/16/32） | 支持但需与板级一致 | 影响 `chip[i].size`、默认 `mrr_byte_lane`，以及 timing 生成中的 byte mode 计算；自动联动 Byte Mode（8→x8/1，其他→x16/0） |
| 修改板级 MRR byte lane / bit inversion | 支持（0..0xFF） | `mrr_byte_lane`（默认按 DQ width 派生）/ `byte_lane_inversion`（默认 0）；用于客户 PCB/封装 lane 扭转；SCP/GPU `DDR_BIT_SW=1` 非 HH 固件当前仍硬编码覆盖 `mrr_byte_lane`，`DDR_BIT_SW` 编译期开关尚未开放 |
| 修改 1ch 下的 Default OMC（OMC0/OMC1） | 支持（编译期二选一，OMC0/OMC1 均已实板验证，含 4K 桌面） | `DDR_DEFAULT_CH=0/1` 同时传入 SCP 编译与 `gen_ddr_config`；`config_cmn600.c` 将两个 HN-F 节点映射到对应 DMC；`VMM_HASH/VMEM_HASH +0xC` 按通道写 0/1（见第 3/9 节） |
| 从 1ch 切到 2ch（同一固件） | 不支持 | 结构体布局/编译期宏不同，必须换 2ch 固件 |
| 从 LP4 切到 LP5（同一固件） | 不支持 | `DRAM_TYPE` 编译宏决定 layout 和 timing entry 格式，必须换固件 |
| 修改总容量 `TARGET_DDRSIZE`（同一固件） | **不支持仅替换 timing table** | 影响 SCP/ATF/U-Boot/EDK2/OP-TEE/内存映射，必须按容量重新编译整套固件（见第 4 节；1GB/2GB/4GB/8GB 构建已验证） |
| 增加当前 PLL/rate map/memcfg 不支持的新频率 | 不支持仅替换 | 需扩展 SCP PLL table/rate map、generator memcfg/PHY 表或开启 PLL solver |
| 修改固定字段（如 `ctrl_dq_width`、`half_dq_en`、regions、clock map 等） | 需评估/改造 | 部分在当前工具中未暴露或硬件/固件假设固定 |

### 2.2 兼容矩阵

```text
                 ┌─ LPDDR4 固件（entry 0x128, max 6 rows）── 只能配 LP4 timing
固件编译维度 ────┼─ LPDDR5 固件（entry 0x15C, max 5 rows）── 只能配 LP5 timing
                 ├─ DDR_TWO_CHANNEL=0（单通道 388B prefix）── 只能配 1ch blob
                 ├─ DDR_TWO_CHANNEL=1（双通道 436B prefix）── 只能配 2ch blob
                 ├─ TARGET_DDRSIZE=... ── 必须与整机容量/内存映射一致（低容量最低 1024MB）
                 └─ DDR_DEFAULT_CH=0/1 ── 单通道默认 OMC（OMC0/OMC1 均支持）
```

> 工具必须根据目标固件的 `DRAM_TYPE`、`DDR_TWO_CHANNEL`、`TARGET_DDRSIZE` 做匹配校验，不能仅按文件名/大小判断（所有单类型固件/镜像都是 4 KiB）。

---

## 3. 1ch 下 OMC0/OMC1 选择的限制与改动

### 3.1 修复前现状（以下缺口已于 2026-12-29 修复，见 3.3）

**生成器侧支持：**

- GUI `Default OMC (1ch)`：`OMC0` / `OMC1`
- CLI/JSON：`--orbit-default-ch 0/1`、`default_ch`
- 生成字段：
  - `omc_channel = 0` 或 `1`
  - `base_addr` / `phy_base_addr` / `base_addr_id[0..1]` / `phy_base_addr_id[0..1]`
  - OMC1 情况下使用 `OMC_REGISTER_BASE1_0/1`、`PHY_REGISTER_BASE1_0/1`

**SCP 运行时侧已具备的部分：**

- `orbit_init.c`、`orbit_raw_functions.c`、`sphy_v9r8_soc_functions.c` 使用 `cfg->omc_channel` 及 `OMC0_IS_ACTIVE/OMC1_IS_ACTIVE` 控制：
  - `orbit_wait_pstatus(0/1)`
  - MEM PLL0/1（OMC0）与 PLL2/3（OMC1）
  - `MEM_SUB_RST_*` / `DDRPHY_DRAMCEN_MASK` 的 per-OMC 位
  - PHY `base_addr_id` 访问
- `DDR_DEFAULT_CH` 原先未传入 SCP 模块；修复后它除影响生成 `orbit_config` blob 外，也作为编译宏控制 CMN600 单通道 DMC 目标与 VMM/VMEM hash/remap 的 `+0xC` 通道选择。单通道 1ch 的 0/1 结构布局相同，因此切换 OMC0/OMC1 不需要改变 1ch 结构布局。

**当前缺口：**

1. **`config_cmn600.c` 单通道固定映射 DMC0**

   ```c
   static const unsigned int snf_table[] = {
       DMC0_ID,
   #if (DDR_TWO_CHANNEL)
       DMC1_ID,
   #else
       DMC0_ID,
   #endif
   };
   ```

   单通道无论 `DDR_DEFAULT_CH=0/1`，HN-F 逻辑节点都映射到 `DMC0_ID`。OMC1-only 时应根据硬件设计映射到 `DMC1_ID`，否则总线请求可能仍指向未使用的 OMC0。

2. **单通道 hash/remap/VMM 未区分 OMC0/OMC1**

   - `mod_arise2_omc.c::vmem_hash_remap_setup()`：单通道路径写固定值，不区分 OMC0/OMC1
   - `mod_arise2_misc_setting_ram.c`：单通道 VMM/hash 路径写固定值
   - `DDR_RM_TYPE` 单通道固定 `0xf`，未与 OMC 选择关联

3. **缺少板级验证**

   `orbit_init.h` 明确注释：

   ```c
   /* HW-VALIDATE the bit->DRAMC ordering against the SoC databook
    * before relying on single-channel OMC select. */
   ```

   per-OMC reset/clock/PLL bit 序需要按 SoC databook 和实板验证。

4. **构建配置默认固定为 OMC0**

   `Arise2_soc.mk`：

   ```makefile
   ifeq ($(strip $(DDR_TWO_CHANNEL)), 1)
       DDR_DEFAULT_CH := 2      # 仅双通道标记，ddr_config.h 先命中 DDR_TWO_CHANNEL
   else
       DDR_DEFAULT_CH := 0      # 0:omc0 1:omc1（当前默认）
   endif
   ```

   1ch OMC1 需要把 `DDR_DEFAULT_CH` 改为 1，并保证工具生成的 blob 也是 OMC1；不能只改工具 blob 而忽略 CMN/其他固件逻辑。

### 3.2 需要的改动

| 优先级 | 位置 | 改动 | 验收 |
|---|---|---|---|
| P0 | `SCP-firmware/product/arise2/scp_ramfw/config_cmn600.c` | 单通道根据 `DDR_DEFAULT_CH == 1`（编译期）或运行时 `omc_channel` 将 `snf_table` 指向 `DMC1_ID`/`DMC0_ID` | OMC1-only 内存访问通路可达 |
| P0 | 同上 / `mod_arise2_omc.c` | 若要求同一份 1ch 固件运行时自由切 OMC0/OMC1：将 `snf_table` 的动态选择与 OMC 初始化先后关系设计好，或先限制为构建期二选一固件 | 明确支持矩阵 |
| P1 | `vmem_hash_remap_setup()`、`mod_arise2_misc_setting_ram.c` | 按 OMC0/OMC1 确认/实现 hash/remap/VMM 寄存器配置；若硬件要求按通道区分则修改，否则文档记录同值原因 | 实板验证 |
| P1 | `Arise2_soc.mk` / 板级配置 | 将 `DDR_DEFAULT_CH` 暴露为可配置项（1ch 时 0/1），避免写死 0 | 构建产物可区分 |
| P1 | 硬件/板级 | 验证 `MEM_SUB_RST_*`、`DDRPHY_DRAMCEN_*`、PLL2/3、OMC1 PSTATUS、PMODE 位序 | OMC1-only 冷/热启动、DFS、suspend/resume |
| P2 | 工具 | 生成 manifest 中标记 `default_omc`；校验目标固件 1ch OMC0/OMC1 是否匹配 | 工具阻止错误组合 |

### 3.3 2026-12-29 修复与板测结论

- **根因**：`DDR_DEFAULT_CH` 只在 `Arise2_soc.mk`/`scp.mk`/`gen_ddr_config` 中传递，没有作为 SCP 编译宏传给 `arise2_omc`/`arise2_bl2`；`config_cmn600.c` 内默认 `DDR_DEFAULT_CH=0`，导致 OMC1-only 时 HN-F 仍映射 DMC0、OMC0 未初始化，SCP 首次访问 DDR（`ec_start` 写共享内存 memset）即总线故障，SDS RAM-ready 标志未写出，AP BL2 等待超时。
- **修复（本地提交 `1c962828`）**：
  - `product/arise2/scp_ramfw/CMakeLists.txt`、`product/arise2/module/arise2_omc/CMakeLists.txt` 增加 `-DDDR_DEFAULT_CH=${DDR_DEFAULT_CH}`；
  - `product/arise2/scp_ramfw/config_cmn600.c` 的单通道 `snf_table` 按编译期 `DDR_DEFAULT_CH` 将两个 HN-F 逻辑节点都指向 `DMC1_ID`（OMC1）或 `DMC0_ID`（OMC0）。
  - `build/Arise2_soc.mk` 对 1ch 的 `DDR_DEFAULT_CH` 做 0/1 合法性检查（提交 `fdcc82c`）。
- **hash/remap/VMM 结论（2026-12-29 更正）**：`vmem_hash_remap_setup()` 与 `mod_arise2_misc_setting_ram.c` 的单通道路径原先固定写 `+0x8=1 / +0xC=0`，`+0xC=0` 实际选择 OMC0；1ch OMC1-only 时这会把经 hash/remap 的流量发往未初始化的 OMC0，导致启动/内存测试可过但 4K 桌面黑屏（旧 OMC1 固件 GPU 循环 `hang detect`/`only reset 3d engine!`/`noc hang must reset all engine!`、DRM disabled）。修复（本地提交 `4bb35094`）：将 `DDR_DEFAULT_CH` 传入 `arise2_misc_setting_ram`；两个模块在 `DDR_DEFAULT_CH==1` 时写 `+0xC=1`（选 OMC1），OMC0/2ch 保持原值 0；`DDR_RM_TYPE` 仍只随 1ch/2ch 变化（1ch=`0xf`，2ch=2），不用于通道选择。旧调试固件 `test_omc1_hashc1` 开启路径错误导致 SCP 超时，已被正式修复构建取代。
- **4K 桌面验证**：修复后 1ch OMC1 4GB 6000MT/s 固件 `fip.bin` MD5 `3ad69562557e69c52fbaf6c102d08424` 在 4K 显示器下 PASS：HDMI `connected`、DRM `enabled`、主 plane `3840x2160` 由 `gnome-shell` 分配、Wayland 会话 active、`org.gnome.Shell` bus owner 为 true、`hang detect=0`/`only reset=0`/`noc hang=0`/reset timeout=0。修复前旧 OMC1 固件 `81a61f7d633b193226b1a40a4a3ecc68` 以及所有基于它的 1GB/2GB/4GB/derived/3200 构建在同一 4K 场景均 FAIL；OMC0 `fdf459...` 与 2ch 6369 基线 `56de...` PASS（矩阵见 9.8）。
- 限制：同一份 1ch 固件仍为编译期二选一（OMC0 或 OMC1），不支持运行时切换；生成 blob 的 `omc_channel` 必须与固件 `DDR_DEFAULT_CH` 一致。

---

## 4. 容量相关计算与限制（重点）

### 4.1 当前与容量有关的计算/传递点

| 层级 | 计算/字段 | 代码位置 | 说明/限制 |
|---|---|---|---|
| 工具-Density 输入 | `--orbit-config-density` / GUI `Density` | `gen_timing_params` / `gui.py` / `ddr_config_init.py` | LP4 支持 2,3,4,6,8,12,16；LP5 GUI 支持 2,3,4,6,8,12,16,24,32（完整 timing density 数组还含 1，但 chip geometry 对 LP5 density=1 无 case，当前不支持） |
| 工具-Density 编码 | `density_code` | `gen_timing_params` (`orbit_init_gen.h`) / `ddr_config_init.get_build_density_code` | **位置编码**不是通用编码：LP4 `[2,3,4,6,8,12,16]`（16→6）；LP5 `[1,2,3,4,6,8,12,16,24,32]`（16→7）。若 `--densities` 子集/顺序不同，code 会变；找不到时 C/Python 有 fallback 到 first 的行为，可能静默选错 density 数组 |
| Timing density 数组 | `t_rfcab/t_rfcpb/t_rfmab/t_rfmpb/t_refdpr/tx_pbr2pbr/t_xsr/t_xsdll/t_xs_fast` | `lpddr4_config.py` / `lpddr5_config.py` / `gen_timing_params` | 每条 timing entry 有 9 组 density 数组；`orbit_init()` 用 `cfg->density_code` 索引（lines 727-767）。组数 LP4=7、LP5=10；改密度必须保证对应索引有效 |
| Chip geometry | `num_col=10, num_bg=0, num_bank=3/4, num_row` | `ddr_config.h::orbit_update_chips` / `ddr_config_init.py::orbit_update_chips` | LP4 2→14, 3/4→15, 6/8→16, 12/16→17；LP5 2→13, 3/4→14, 6/8→15, 12/16→16, 24/32→17；`byte_mode=1` 时 row+1 |
| Chip size | `chip[i].size = density * ctrl_dq_width / dq_width` | `ddr_config.h` / `ddr_config_init.py` | 写入 `orbit_config`，`orbit_init()` 通过 `orbit_size_to_code(chip[r].size/(half_dq_en+1))` 写入 OMC rank size 寄存器（line 1015）。`ctrl_dq_width=16` 固定，`half_dq_en=0` 固定（GUI 未暴露）；`dq_width` 物理位宽会改变该值 |
| Mixed | rank1 的 `density *= 2`（几何与容量） | `orbit_update_chips` | 仅 `num_rank=2 && mixed=1` 生效；已修复为按每个 rank 的实际 density 同时更新 `num_row` 与 `chip[i].size`（rank1 = 2×），C/Python 一致 |
| Ranks | `num_rank` (1/2), `chip[2]`, `rank_interleaving` | `ddr_config.h` / `orbit_init.c` | 结构固定 2 个 chip 槽；`rank_en=orbit_num_to_list(num_rank)`；>2 rank 不支持；rank1 时 mixed/rank interleaving 无实际效果 |
| 总容量 | `TARGET_DDRSIZE`（MB） | `build/Arise2_soc.mk` / `scp.mk` | 已由 `DDR_DENSITY_GB/DDR_NUM_RANK/DDR_MIXED/DDR_TWO_CHANNEL/DDR_DQ_WIDTH` 推导（`TARGET_DDRSIZE ?= ...`，可按板级覆盖；haps 仍显式覆盖为 2048/4096）；并作为 `--target-ddr-size` 传给 `gen_ddr_config` |
| 容量上报 | `omc_get_channel()` / `omc_get_total_size()` | `mod_arise2_omc.c` | `channel_num = (DDR_TWO_CHANNEL==1)?2:1`；`channel_size = TARGET_DDRSIZE/channel_num`；`memory_size=TARGET_DDRSIZE`；经 `mod_sw_info.c` 写入 `sw_info.mem_info` |
| 容量字段位宽 | `sw_info.h` | `sw_info.h` / `mod_sw_info.c` | `channel_size:20`、`channel_num:6`、`total_mem_size:24`（MB 单位），`ddr_info = (freq<<24)|memory_size`；超大容量/新编码需检查位宽 |
| 内存映射 | `DRAM1_END` / `VIDEO_PROTECTED_BASE` / `GPU_RESVED_BASE` / TZC/reserved regions | `system_mmap.h`、`config_sw_info.c`、`mod_sw_info.c` | 依赖 `TARGET_DDRSIZE` 和 `arise2_config.h` 的固定 `DRAM0_SIZE/DRAM1_SIZE` 地址布局；容量变化需同步更新整机内存映射和保留区 |
| OMC region | `region_start/region_end/num_of_ch` | `ddr_config.h` / `ddr_config_init.py` | 已按实际 `TARGET_DDRSIZE` 计算：总容量 `>2GB` 时 region0 固定 2GB、region1 为实际高区 `TARGET_DDRSIZE-2GB`；`<=2GB` 时仅启用 region0、region1 置 0；2ch 时对启用值 `/=2`；`num_of_ch[0..1]=2` 仍固定 |
| 跨镜像容量 | TF-A / U-Boot / EDK2 / QEMU | `build/tfa.mk`、`build/uboot.mk`、`build/edk2.mk`、`build/qemu.mk` | `TARGET_DDRSIZE` 分别传给 TF-A、U-Boot DT、EDK2、QEMU；容量变更必须重新生成/打包这些镜像 |

### 4.2 容量相关限制汇总

1. **总容量不是工具单独决定的**  
   仅修改 timing table 中的 `density`/`num_rank` 只能改变 `orbit_config` 描述，不会改变 SCP 编译期 `TARGET_DDRSIZE` 及其在 SCP/TF-A/U-Boot/EDK2 中的内存上报/保留区/内存映射。总容量变化必须重新编译或新增运行时容量配置机制。

2. **`TARGET_DDRSIZE` 已支持推导，但仍是编译期参数**  
   2026-12-29 起 `Arise2_soc.mk` 已按 `density × ctrl_dq_width/dq_width × NUM_OF_OMC × rank_factor` 自动推导（默认 2ch→8192 MB、1ch→4096 MB；rank2→2×，rank2 mixed→3×），并支持 `TARGET_DDRSIZE=...` 显式覆盖。客户换 density/rank/dq 后仍需使用同一套推导配置重新编译全套固件，不能只替换 timing table。

3. **Density 列表与编码有隐藏耦合**  
   - 若通过 `--densities` 只生成部分密度，timing table 的 9 个 density array 长度/顺序会变化；  
   - `density_code` 是按列表下标来的，不是固定幂次码；LP4 16→6、LP5 16→7；  
   - `gen_timing_params` 在找不到 density 映射时会 fallback 到第一个条目，C `get_density_code` 也有 fallback，存在静默错误风险；  
   - 必须让 timing 生成、`orbit_config` 生成、GUI 分析和 SCP 固件对 density 列表使用同一个**唯一数据源/顺序**。

4. **LP5 1Gb / 未知密度没有完整支持**  
   timing density 数组含 LP5 1Gb，但 `orbit_update_chips()` 的 LP5 switch 没有 `case 1`，`num_row` 会保持 0；GUI 下拉框也排除了 1。要支持新密度必须补 geometry 映射和 GUI 选项。

5. **Mixed Mode 仅支持 2 rank 下的 2× 规则（容量/几何已修复）**  
   只有 rank2 + mixed 支持 rank1 density×2；2026-12-29 已修复 `orbit_update_chips()`，按每个 rank 实际 density 计算 `chip[i].size`（rank1 为 2×），并同步 C/Python 与 parity 测试。仍不支持任意混合比例或 4 rank。

6. **Rank 上限 2，几何槽位固定 2 个**  
   `struct chip_config chip[2]`、orbit 训练/prbs/train 数组随 `NUM_OF_OMC`，不支持 4 rank 或每 rank 独立任意容量；Mixed 只支持 2× 规则，不支持任意混合比例。

7. **物理 DQ 宽度/Byte Mode 联动需显式约束**  
   - `orbit-byte-mode`（x8/x16）控制 `orbit_update_chips` 的 row+1；  
   - `dq-width` 控制 `chip[i].size = density * ctrl_dq_width / dq_width` 并影响 `timing` 的 byte mode/字节地址逻辑；  
   - 当前代码没有强制两者匹配，客户配错会生成几何错误的镜像。工具必须增加一致性校验（通常 x8 ↔ dq_width=8、x16 ↔ dq_width=16）。

8. **Region/Address Map 已按实际容量计算，但整机地址布局仍有固定部分**  
   `region_start/end` 在 `ddr_config.h`/`ddr_config_init.py` 已由 `TARGET_DDRSIZE` 计算（高区大小 = 总容量 - 2GB；`<=2GB` 单 region0；2ch 地址减半），`num_of_ch` 仍固定为 2。`arise2_config.h` 的地址窗口/保留区、TZC 和 TF-A/U-Boot/EDK2 内存描述在容量改变时仍需同步验证（尤其 `<2GB`）。

9. **固定不可变容量的假设**  
   - `half_dq_en` 固定 0，无 half DQ 支持；  
   - `num_model`/`chip` 只有 2 rank；  
   - `DDR_DEFAULT_CH`/`DDR_TWO_CHANNEL` 决定 OMC 数和容量上报，不是运行时自动探测；  
   - 构建期 `TARGET_DDRSIZE` 已可由拓扑推导并传入 SCP/生成器，但 `sw_info` 上报、TF-A/U-Boot/EDK2 内存描述和保留区仍是编译期配置，任何容量变化都要同步整套构建。

### 4.3 容量方案的推荐改造

1. **定义单一容量配置源**（例如 `customer_ddr_profile.json` 或 build 配置）：
   - `dram_type`、`channels`、`default_omc`、`density_gb`、`num_rank`、`mixed`、`byte_mode`、`dq_width`；
   - `target_ddr_size_mb`（或从拓扑推导的公式，需板级评审确认）；
   - `freq_level` / `periods_tWCK` / `dfs_lvl_t_ck` / timing feature thresholds。
2. **工具/构建共用推导逻辑**：
   - 生成 `orbit_config` 的 geometry、size、density_code、region 等；
   - 生成构建宏 `TARGET_DDRSIZE`、`DDR_TWO_CHANNEL`、`DDR_DEFAULT_CH`（或生成 C header / 传入 make）；
   - 生成 memory map/reserved region 校验参数；
   - 生成 manifest 校验固件与 blob 是否匹配。
3. **修复 Mixed `chip[1].size`**：在 `orbit_update_chips` 中按每个 rank 实际 density 计算 `chip[i].size = rank_density * ctrl_dq_width / dq_width`（C 模板与 Python 同步）。
4. **补齐新 density 的 geometry case**（如 LP5 1Gb 若产品需要；常见 8/12/16/24/32Gb）。
5. **构造时同步全栈镜像**：一旦 `TARGET_DDRSIZE` 变化，SCP、TF-A、U-Boot、EDK2、QEMU/测试镜像必须使用同一容量重新构建；将 `TARGET_DDRSIZE` 从 `Arise2_soc.mk` 固定分支改为可配置/可推导项。
6. **容量/地址映射验证**：
   - 核对 `arise2_config.h` 的 `DRAM0_BASE/SIZE`、`DRAM1_BASE/SIZE` 与 `region_start/end`；
   - 核对 `VIDEO_PROTECTED_BASE`、`GPU_RESVED_BASE`、TZC 保留区不越界；
   - 核对 `sw_info` 的 `channel_size/total_mem_size` 位宽及 AP/内核可见容量；
   - 增加 `TARGET_DDRSIZE` 自动一致性测试。

### 4.4 `TARGET_DDRSIZE` 由 density / rank / channel 自动推导方案

当前事实基准（默认 `density=16Gb`、`num_rank=1`、`mixed=0`、`ctrl_dq_width=16`、`dq_width=16`）：

- 1ch：`TARGET_DDRSIZE = 4096 MB`
- 2ch：`TARGET_DDRSIZE = 8192 MB`

按当前 SCP 结构体组织（`NUM_OF_OMC = 2 * channel_count`：1ch=2、2ch=4；`chip[i].size` 以 Gb 为单位）以及 `orbit_config` 的容量字段，可把总容量统一表达为：

```text
TARGET_DDRSIZE_MB
  = 128 * (ctrl_dq_width / dq_width)
    * NUM_OF_OMC
    * sum(rank_effective_density_Gb[r], r = 0..num_rank-1)

其中：
  NUM_OF_OMC = 2 * channel_count      (1ch -> 2, 2ch -> 4)
  rank_effective_density[0] = density_gb
  rank_effective_density[1] = density_gb * (2 if mixed else 1)
  1 Gb = 128 MB（128 MiB 口径，代码 `orbit_config` 与默认 TARGET_DDRSIZE 一致）
```

代入默认值校验：

| 场景 | density | rank | mixed | channel | 计算 | 结果 |
|---|---:|---:|---:|---:|---|---:|
| 当前 1ch | 16Gb | 1 | 0 | 1 | `16 * 128 * (16/16) * 2 * 1` | **4096 MB** |
| 当前 2ch | 16Gb | 1 | 0 | 2 | `16 * 128 * (16/16) * 4 * 1` | **8192 MB** |
| 2ch + rank2 | 16Gb | 2 | 0 | 2 | `16 * 128 * 1 * 4 * (1+1)` | **16384 MB** |
| 2ch + rank2 mixed | 8Gb | 2 | 1 | 2 | `8 * 128 * 1 * 4 * (1+2)` | **12288 MB** |
| 2ch + x8(dq=8) | 16Gb | 1 | 0 | 2 | `16 * 128 * (16/8) * 4 * 1` | **16384 MB** |

> 注意：`ctrl_dq_width / dq_width`、每 channel 2 个 OMC/PHY slice、`NUM_OF_OMC` 与物理 DRAM 器件数量的对应关系需要结合板级原理图确认；以上公式与当前 `TARGET_DDRSIZE=4096/8192` 默认值和 `orbit_config` 字段公式一致，作为统一推导基准。
> `mixed` 场景下已同步修复 `chip[1].size`（rank1 density×2），保证 orbit_config 内 rank size 与 `TARGET_DDRSIZE` 一致。

#### 2026-12-29 实现结果

- **公式实现位置**：
  - `build/Arise2_soc.mk`：新增 `DDR_DENSITY_GB`（默认 16）、`DDR_NUM_RANK`（1）、`DDR_MIXED`（0）、`DDR_DQ_WIDTH`（16）、`DDR_BYTE_MODE`（0）；先计算 `DDR_CHIP_SIZE_GB = floor(density × 16 / dq_width)`，再乘 `128 × NUM_OF_OMC × rank_factor` 得到 `TARGET_DDRSIZE ?= ...`，与 C/Python 逐位一致；对 channel/rank/mixed/dq/byte 枚举值做非法值报错。`TARGET_DDRSIZE=...` 仍可在命令行/板级覆盖（haps 保留 2048/4096 显式覆盖）。
  - `build/scp.mk`：将 `--density/--num-rank/--mixed/--dq-width/--byte-mode/--target-ddr-size` 传给 `gen_ddr_config`；`gen_timing_params` 的 `--dq-width` 改为 `$(DDR_DQ_WIDTH)`。
  - `toolchains/ddr_timingtable_gen_tool/gen_ddr_config`：新增对应命令行参数，并通过 `-DTARGET_DDRSIZE` / `-DORBIT_*` 传给 C 编译。
  - `SCP-firmware/.../ddr_config.h` 与生成器 `ddr_config.h.template`：一致实现 `TARGET_DDRSIZE` 回退推导、`region_start/end/num_of_region` 计算、mixed `chip[i].size`、`dq_width`/`mrr_byte_lane` 与 `ORBIT_NUM_RANK`。
  - `ddr_timingtable_gen_tool/ddr_config_init.py` + `gen_timing_params`：新增 `calculate_target_ddr_size_mb()`、`target_ddr_size_mb` 参数、`--target-ddr-size`；修复 Python 路径未把 `--dq-width` 传入 orbit_config 的问题（此前仅 GUI JSON 路径隐性覆盖）。
- **验证矩阵**：`make test` 146 项通过；C/Python parity 覆盖 12 组组合（含 1GiB/2GiB/4GiB/8GiB、2ch/1ch、LP4/LP5、rank2、mixed、dq8+byte_mode1、显式 target 覆盖）；构建侧实测 2ch/16Gb/rank1→8192MB、1ch/16Gb→4096MB、1ch/8Gb→2048MB、1ch/4Gb→1024MB、2ch/8Gb/rank2/mixed→12288MB、2ch/16Gb/dq8→16384MB。
- **SCP 编译验证**：`TARGET_DDRSIZE=4096` 的 1ch LP5 构建通过；`TARGET_DDRSIZE=1024` 的完整 SCP 构建当时在 `config_sw_info.c` 因低容量保留区/TZC 固定布局触发 `-Werror=overflow`（后续已在 4.7.1 完成低容量布局并验证通过，非 `orbit_config` 公式问题）。

#### 实现位置建议

1. **单一来源**：新增客户 profile（JSON/CSV/板级配置），至少包含：
   ```json
   {
     "dram_type": "lpddr5",
     "channels": 2,
     "density_gb": 16,
     "num_rank": 1,
     "mixed": 0,
     "byte_mode": 0,
     "dq_width": 16,
     "default_omc": 0
   }
   ```
   若支持 mixed 任意组合，建议直接支持 `rank_densities_gb: [8, 16]` 代替单一 `density_gb + mixed`。
2. **工具侧**：生成 `orbit_config` 时使用同一 profile 计算 `chip[r].size`/总容量，并把 `target_ddr_size_mb`、上述拓扑字段写入 manifest；同时校验 `target_ddr_size_mb` 与公式一致。
3. **构建侧**：在 `build/Arise2_soc.mk` / `scp.mk` 增加一组变量：
   ```makefile
   DDR_DENSITY_GB   ?= 16
   DDR_NUM_RANK     ?= 1
   DDR_MIXED        ?= 0
   DDR_DQ_WIDTH     ?= 16
   # channel 已由 DDR_TWO_CHANNEL 决定: 1 -> 2, 2 -> 4 OMC slice
   # 推荐由同一个 Python 脚本生成 make include / C header，避免 Make/Python 公式漂移
   TARGET_DDRSIZE   := $(shell python3 tools/ddr_capacity.py --profile ... --format mb)
   ```
   `TARGET_DDRSIZE` 仍作为 `EXTRA_CONFIG_ARGS=-DTARGET_DDRSIZE=$(TARGET_DDRSIZE)` 传给 SCP/TF-A/U-Boot/EDK2/QEMU，保证全栈一致。
4. **运行时侧（可选）**：
   - `mod_arise2_omc.c::omc_get_total_size()` / `omc_get_channel()` 可改为从 `omc_config`（`chip[r].size`、`num_rank`、`density`）计算并上报；但 `system_mmap.h`/TZC/视频/GPU 保留区/EDK2 等仍是编译期地址，**不能只改运行时上报**，必须同步构建期 `TARGET_DDRSIZE`。
   - 若客户需要在**同一固件**上替换不同容量 blob：需要把内存大小、保留区、TZC、TF-A/U-Boot/EDK2 全链路改成运行时/可配置，工作量远大于构建期推导；短期建议按容量档位提供预编译固件，或仅在总容量相同的情况下替换 blob。
5. **`sw_info` 字段检查**：`channel_size:20`（MB）、`total_mem_size:24`（MB）可表示当前 4/8/16GB 档位；若未来支持超大容量，需要同步修改位宽/协议和使用方。

### 4.5 `DDR_RM_TYPE` 与通道选择关系

#### 当前定义

`build/scp.mk`：

```makefile
ifeq ($(strip $(DDR_TWO_CHANNEL)), 1)
DDR_RM_TYPE = 2
else
DDR_RM_TYPE = 0xf
endif
```

`build/gpu.mk` 也是同样规则（2ch→2，1ch→0xf）。

#### 使用位置

| 位置 | 条件 | 行为 |
|---|---|---|
| `mod_arise2_omc.c::vmem_hash_remap_setup()` | `DDR_TWO_CHANNEL == 1` | 写 `VMEM_HASH_BASE+0x8=0`、`+0x14=DDR_RM_TYPE`（2） |
| `mod_arise2_omc.c::vmem_hash_remap_setup()` | 1ch | 写 `VMEM_HASH_BASE+0x8=1`、`+0xC=(DDR_DEFAULT_CH==1 ? 1 : 0)`；**不使用 `DDR_RM_TYPE`** |
| `mod_arise2_misc_setting_ram.c` | 2ch | 写 `FB_CHI_ID_CTRL=0x7`、`VMM_HASH_BASE+0x8=0`、`+0x14=DDR_RM_TYPE`（2） |
| `mod_arise2_misc_setting_ram.c` | 1ch | 写 `VMM_HASH_BASE+0x8=1`、`+0xC=(DDR_DEFAULT_CH==1 ? 1 : 0)`；**不使用 `DDR_RM_TYPE`** |
| `module/cmn600/src/mod_cmn600.c` | `#if DDR_TWO_CHANNEL` | `for (i=0; i<=DDR_RM_TYPE; i++) RNSAM_HASH_ADDR_MASK &= ~(1<<(5+i));`；1ch 分支不执行该循环 |

#### 结论

1. **`DDR_RM_TYPE` 当前只跟着 `DDR_TWO_CHANNEL`（1ch/2ch）走，不跟着 density、rank、mixed、OMC0/1 走**：
   - 2ch → `2`
   - 1ch → `0xf`（但当前 1ch 运行分支基本未实际使用该宏，只有 2ch 分支和 CMN600 2ch 分支消费它）。
2. **`DDR_RM_TYPE` 不随 OMC0/OMC1 改变**：1ch 走 `+0x8=1 / +0xC` 单通道 hash/remap 配置；`DDR_RM_TYPE` 只表示 1ch/2ch 的 remap 类型，不是 OMC0/1 的编码。
3. **1ch OMC1 必须同时满足三项通道配置**（均已实板验证）：
   - `config_cmn600.c::snf_table` 双 HN-F 按 `DDR_DEFAULT_CH==1` 映射到 `DMC1_ID`（修复提交 `1c962828`）；
   - `VMEM_HASH_BASE+0xC` 与 `VMM_HASH_BASE+0xC` 按 `DDR_DEFAULT_CH` 写 1/0（修复提交 `4bb35094`）；原先固定 0 会导致 OMC1 下 4K/GPU 负载出现 GPU hang 与黑屏；
   - `DDR_DEFAULT_CH` 必须与工具生成 blob 的 `omc_channel` 一致（`Arise2_soc.mk` 默认 1ch `DDR_DEFAULT_CH=0`，1ch OMC1 构建显式传 1，工具传 `--orbit-default-ch 1`）。
4. **当前仍为编译期二选一**：同一固件不支持运行时切换 OMC；单通道 `+0xC` 已直接复用 `DDR_DEFAULT_CH`，暂不需要额外 `DDR_HASH_OMC_SEL` 宏。

### 4.6 仅替换 timing table 能否改变 `TARGET_DDRSIZE`

#### 结论

**当前预编译固件架构下：不能通过只替换 `scp_timing` / 4 KiB timing table 来改变整机 `TARGET_DDRSIZE`。**

原因：

1. `TARGET_DDRSIZE` 是**编译期宏**，不是 timing table 中的字段：
   - `build/Arise2_soc.mk` 生成 `TARGET_DDRSIZE`
   - `build/scp.mk` 通过 `-DTARGET_DDRSIZE=$(TARGET_DDRSIZE)` 传给 SCP 固件
   - `build/tfa.mk`、`build/uboot.mk`、`build/edk2.mk`、`build/qemu.mk` 分别传给 TF-A、U-Boot、EDK2、QEMU
   - 这些镜像都已经按旧容量编译进内存映射、保留区地址和 sw_info 上报；`orbit_config` 里没有可直接覆盖整机容量的 `TARGET_DDRSIZE` 字段
2. 依赖它的代码遍布启动链：
   - SCP：`system_mmap.h` 的 `DRAM1_END`、`VIDEO_PROTECTED_BASE`、`GPU_RESVED_BASE`；`config_sw_info.c` 的 TZC/保留区；`mod_sw_info.c` 的 `fb_base_addr`；`mod_arise2_omc.c` 的 `omc_get_channel()/omc_get_total_size()`
   - TF-A：`trusted-firmware-a/plat/glenfly/common/arise_bl2_setup.c` 按 `TARGET_DDRSIZE` 映射额外 DRAM
   - U-Boot：`build/uboot.mk` 用 `-DTARGET_DDR_SIZE=$(TARGET_DDRSIZE)` 生成 DTS memory 节点/保留区
   - EDK2：`build/edk2.mk` 编译期传入 `TARGET_DDRSIZE`，影响 UEFI 内存描述和 ACPI/FDT 等
3. 仅让 `omc_get_total_size()` 从 blob 动态计算也不够：即使 SCP `sw_info` 上报变了，SCP 内存保留区、TF-A、U-Boot、EDK2 的静态内存描述/保留区仍是旧容量，系统会出现容量不一致或内存不可用/越界。

#### 当前可用的替代方案

1. **容量等价替换（不改变 `TARGET_DDRSIZE`）**  
   如果客户只改变 density/rank/mixed 组合但**总容量仍相同**，例如同一通道 `16Gb × 1 rank` 改为 `8Gb × 2 rank`（总容量仍相同），且目标固件支持新的 density/rank 组合、timing density arrays 和 geometry，则可以只替换 timing table / orbit_config。  
   注意：
   - `TARGET_DDRSIZE` 不变，内存映射和保留区不移动；
   - 必须确认 `num_rank=2` 的训练/几何路径可用；
   - `density_code` 和 timing density arrays 必须覆盖新 density；
   - Mixed 的 `chip[1].size` 已按 rank1 2× 修复（本条件已满足，但仍需板级验证 rank2/mixed 训练路径）。

2. **按容量档位提供不同预编译固件（当前推荐）**  
   为 1ch/2ch、目标容量分别构建 SCP + TF-A + U-Boot + EDK2（同一 `TARGET_DDRSIZE`），客户在对应容量固件下替换 timing table。容量变化时换整套固件包，而不是只换 timing table。

3. **改造成运行时容量感知（大改，非短期）**  
   若确实要求同一套固件通过只换 timing table 改变容量，需要：
   - SCP 从 `orbit_config`（`density/num_rank/chip[].size` 或新增容量字段）计算实际总容量；  
   - 把 `system_mmap.h`/`config_sw_info.c` 中依赖 `TARGET_DDRSIZE` 的保留区改为运行时计算（或基于实际检测容量动态放置）；  
   - TF-A、U-Boot、EDK2 改为从 SCP `sw_info`/运行时接口读取实际容量并动态生成内存节点、保留区和 ACPI/FDT 描述；  
   - 重新定义 SCP 到 TF-A/U-Boot/EDK2 的容量传递协议（例如在 `sw_info`/共享内存中传递 `total_size_mb`），并全链路验证启动流程。  
   这涉及 SCP、TF-A、U-Boot、EDK2 和保留区/TZC 安全布局，**不能仅靠修改 timing table 或只修改 SCP**。
4. **折中方案：把容量编码进 timing table 并让 SCP 只负责上报**  
   如果后续只关心 SCP 上报容量、启动链其余部分可固定最大内存/另行适配，可以在 4 KiB 镜像的保留/扩展区域或 `orbit_config` 未使用字段中存放 `TARGET_DDRSIZE`，由 SCP 读取并更新 `sw_info`；但这仍然**不能**自动改变 TF-A/U-Boot/EDK2 的编译期内存映射，除非同步完成第 3 条改造。

### 4.7 DRAM0/DRAM1 region 的实际容量计算与 `<2GB` 支持

#### 当前问题

`ddr_config.h` 当前写法：

```c
omc_config->num_of_region = 2;
omc_config->region_start[0] = DRAM0_BASE;
omc_config->region_end[0]   = DRAM0_BASE + DRAM0_SIZE - 1;
omc_config->region_start[1] = DRAM1_BASE;
omc_config->region_end[1]   = DRAM1_BASE + DRAM1_SIZE - 1;
```

其中 `DRAM0_BASE=0x80000000`、`DRAM0_SIZE=2GB`；而 `arise2_config.h` 里：

```c
#define DRAM1_BASE 0x0880000000ULL
#define DRAM1_SIZE (PCIE1_ECM_BASE - DRAM1_BASE)  /* 30GB 地址窗口，不是实际容量 */
```

所以 `region_end[1]` 目前把高地址窗口全部写进去（到 64GB 边界），而实际可用高区容量应当由总容量决定：

```text
total_bytes  = TARGET_DDRSIZE_MB * 1024 * 1024
DRAM0_SIZE   = 2GB (0x80000000)        // 低地址区固定 2GB
high_size    = total_bytes - DRAM0_SIZE // 仅当 total > 2GB
```

这与 `system_mmap.h` 已有公式一致：

```c
#define DRAM1_END ((DRAM1_BASE) + ((uint64_t)(TARGET_DDRSIZE)*0x100000) - (DRAM0_SIZE))
```

即（下表为 **1ch 未除半** 的值；2ch 时所有非零 `region_start/end` 还会执行 `/2`，因此 2ch 8GB 实际存储的 `region_end[1] = 0x4FFFFFFFF`）：

| 总容量 `TARGET_DDRSIZE` | `region_start[0]` | `region_end[0]` | `region_start[1]` | `region_end[1]`（1ch） |
|---:|---|---|---|---|
| 8192 MB (8GB) | `0x80000000` | `0xFFFFFFFF` | `0x880000000` | `0x9FFFFFFFF`（高区 6GB） |
| 4096 MB (4GB) | `0x80000000` | `0xFFFFFFFF` | `0x880000000` | `0x8FFFFFFFF`（高区 2GB） |
| 2048 MB (2GB) | `0x80000000` | `0xFFFFFFFF` | `0` | `0`（只用 region0） |
| 1024 MB (1GB) | `0x80000000` | `0xBFFFFFFF` | `0` | `0`（只用 region0） |
| 512 MB | `0x80000000` | `0x9FFFFFFF` | `0` | `0`（只用 region0） |

> 2ch 时仍沿用 `#if DDR_TWO_CHANNEL` 的 `/=2` 处理，但只对启用的 region 生效；region1 被禁用时保持 0（0/2 仍为 0）。2ch 8GB 的 6GB 高区检查：`region_start[1]=0x440000000`，`region_end[1]=0x4FFFFFFFF`（= raw `0x9FFFFFFFF` 的一半）。

#### 推荐计算公式与代码结构

定义统一的容量宏（建议在 `arise2_config.h` 或生成的 `ddr_capacity_gen.h` 中，确保 generator 与 SCP 使用同一份值）：

```c
#define DRAM_TOTAL_BYTES  ((uint64_t)(TARGET_DDRSIZE) * UINT64_C(0x100000))
#define DRAM0_REGION_SIZE ((uint64_t)DRAM0_SIZE)          /* 0x80000000 = 2GB */
#define DRAM_HIGH_SIZE    ((DRAM_TOTAL_BYTES > DRAM0_REGION_SIZE) ? \
                           (DRAM_TOTAL_BYTES - DRAM0_REGION_SIZE) : 0)
#define DRAM_TOP_END      ((DRAM_TOTAL_BYTES > DRAM0_REGION_SIZE) ? \
                           (DRAM1_BASE + DRAM_HIGH_SIZE) : \
                           (DRAM0_BASE + DRAM_TOTAL_BYTES))  /* exclusive top */
```

`ddr_config_init()` / C template:

```c
if (DRAM_TOTAL_BYTES > DRAM0_REGION_SIZE) {
  omc_config->num_of_region = 2;
  omc_config->region_start[0] = DRAM0_BASE;
  omc_config->region_end[0]   = DRAM0_BASE + DRAM0_REGION_SIZE - 1;
  omc_config->region_start[1] = DRAM1_BASE;
  omc_config->region_end[1]   = DRAM1_BASE + DRAM_HIGH_SIZE - 1;
} else {
  omc_config->num_of_region = 1;
  omc_config->region_start[0] = DRAM0_BASE;
  omc_config->region_end[0]   = DRAM0_BASE + DRAM_TOTAL_BYTES - 1;
  omc_config->region_start[1] = 0;
  omc_config->region_end[1]   = 0;
}
```

注意：

- `region_end` 需按 `orbit_init()` 的 `(end >> 8)` 编码保持 256B 对齐（MB 对齐容量天然满足，容量需为整数 MB 或向下对齐）；
- 不能在 generator 里继续把 `DRAM1_SIZE` 当作实际容量；应把上述公式在 Python `ddr_config_init.py`、C `ddr_config.h.template` 和 SCP `ddr_config.h` 同步实现；
- 需要把 `TARGET_DDRSIZE` 传给 `gen_ddr_config` / `ddr_config_bin.c` 的编译（**已完成**：原工具链 `gen_ddr_config` 现在接受 `--target-ddr-size` 并传 `-DTARGET_DDRSIZE`；C 模板同时保留由 `density/num_rank/channel/dq_width` 推导的回退路径）；
- 若在 `arise_config.h` 中直接重定义 `DRAM1_SIZE`，需区分“地址窗口上限”和“实际高区容量”，避免同时影响其他使用该窗口语义的代码；当前**未改 `DRAM1_SIZE` 语义**，而是在 `system_mmap.h` 新增 `DRAM_TOTAL_BYTES/DRAM_HIGH_SIZE/DRAM_TOP_END` 宏来推导现实顶部。

#### 2026-12-29 实现状态（`ddr_config` 与 `system_mmap`）

- `ddr_config.h.template` / `SCP-firmware/.../ddr_config.h` / `ddr_config_init.py` 已实现上述 `num_of_region=1|2`、`region_start/end` 计算，并在最后统一做 `#if DDR_TWO_CHANNEL` 的 `/2`；
- `system_mmap.h` 已改为 `DRAM_TOTAL_BYTES = TARGET_DDRSIZE * 1MB`、`DRAM0_REGION_SIZE = DRAM0_SIZE`、`DRAM_HIGH_SIZE = max(total-DRAM0,0)`、`DRAM_TOP_END = (high>0 ? DRAM1_BASE+high : DRAM0_BASE+total)`；`DRAM1_END` 保留别名，`VIDEO_PROTECTED_BASE`/`GPU_RESVED_BASE` 从 `DRAM_TOP_END` 向下计算；
- 构建生成矩阵实测（1ch 未除半 / 2ch 已除半）：
  - 1ch 16Gb → `region_end[0]=0xFFFFFFFF`, `region_end[1]=0x8FFFFFFFF`（4GB）
  - 1ch 8Gb → `num_of_region=1`, `region_end[0]=0xFFFFFFFF`（2GB）
  - 1ch 4Gb → `num_of_region=1`, `region_end[0]=0xBFFFFFFF`（1GB）
  - 2ch 16Gb → `region_start=[0x40000000,0x440000000]`, `region_end=[0x7FFFFFFF,0x4FFFFFFFF]`（8GB）
  - 2ch 8Gb → `region_end[1]=0x47FFFFFFF`（4GB）
  - 2ch 2Gb → `num_of_region=1`, `region_end[0]=0x5FFFFFFF`（1GB）
  - 2ch 8Gb rank2 mixed → `chip sizes [8,16]`, `region_end[1]=0x57FFFFFFF`（12GB）
  - 2ch 16Gb dq8+byte1 → `mrr_byte_lane=0xFF`, `region_end[1]=0x5FFFFFFFF`（16GB）
- **结论**：`orbit_config` 的 `<2GB` 单 region0 已实现并测试；完整低容量启动链 `<=2GB` 已按本章 4.7.1 实现并在 4GB 实板上以 1GB/2GB 目标配置验证通过。

#### 4.7.1 低容量（`TARGET_DDRSIZE <= 2048`）完整布局实现（2026-12-29）

**设计原则**：保持 `>=4GB` 原布局不变；`TARGET_DDRSIZE <= 2048`（含 2GB 边界，避免 2GB 时旧布局的 GPU/TZC 重叠）将 512MB GPU 保留区（内含顶部 152MB video protected）放在已安装 DRAM 顶部，TZC/OP-TEE/固件/日志/PSTORE 保留区移到 GPU 保留区下方；最低支持 1GB（512MB 档在构建阶段拒绝）。

固定布局常量（`build/arise2/include/arise2_config.h`）：

| 区域 | `>=4GB`（保持旧值） | 2048MB（2GB 边界） | 1024MB（1GB） |
|---|---:|---:|---:|
| `DRAM_TOP_END` | `DRAM1_BASE + (TARGET-2G)` | `0x100000000` | `0xC0000000` |
| `GPU_RESVED_BASE`（512MB） | 高区顶-512MB | `0xE0000000` | `0xA0000000` |
| `VIDEO_PROTECTED_BASE`（152MB） | 高区顶-152MB | `0xF6800000` | `0xB6800000` |
| `TZC_DRAM0_BASE`（32MB） | `0xFE000000` | `0xDE000000` | `0x9E000000` |
| `MEM_RESVED_REGION0_BASE`（~37.6MB） | `0xFDA5F000` | `0xDDA5F000` | `0x9DA5F000` |
| `PcdSystemMemoryBase/Size` | `0x83000000` / ~1.95GB | `0x83000000` / 1.39GB | `0x83000000` / 426MB |
| BL33/FD base (`NS_IMAGE_OFFSET`) | `0xA0000000` | `0x88000000` | `0x88000000` |
| `KERNEL_LOAD_ADDR` / `ROOTFS_RAMDISK_BASE` | `0x90000000` / `0xB0000000` | `0x92000000` / `0x8A000000` | `0x92000000` / `0x8A000000` |
| `PcdSystemMemory01Size`（高区） | `TARGET-2048MB` | `0` | `0` |

**跨组件改动**：

| 组件 | 改动 |
|---|---|
| `build/arise2/include/arise2_config.h` | 共享容量/顶部/GPU/video/TZC/AP 系统内存/DT memory 宏；`VENG_FB_BASE=GPU_RESVED_BASE`；`<=2048` 时 TZC 移到 `GPU_RESVED_BASE - TZC_DRAM0_SIZE`，`DRAM0_ACTUAL_SIZE`/`AP_SYSTEM_MEM_BASE/SIZE`/`DT_MEMORY_BASE/SIZE`；同时修复 legacy standalone `gen_ddr_config` 在 include 顺序下 `TARGET_DDRSIZE` 回退公式与 `ddr_config.h` 一致；避免 ULL 后缀进入 OP-TEE `kern.ld` |
| `build/Arise2_soc.mk` | 拒绝 `TARGET_DDRSIZE < 1024`；`<=2048` 时把 `KERNEL_LOAD_ADDR`/`ROOTFS_RAMDISK_BASE` 移入 AP 可用窗口；保留 `DDR_DEFAULT_CH` 校验 |
| `build/edk2.mk` / `generate_dsc_inc.pl` | 生成 DSC 时传入 `TARGET_DDRSIZE`；`FD_BASE_ADDR` 对 `<=2048` 用 `0x88000000`、否则 `0xA0000000`；`Arise2Diags` 同步传入 `TARGET_DDRSIZE` |
| `SCP-firmware` | `CMakeLists.txt` 全局 `add_compile_definitions(TARGET_DDRSIZE=...)`（修复此前 33 个模块/`arise2_ec` 用默认 4096 导致访问旧 ACPI 地址崩溃）；`system_mmap.h` 复用共享布局宏 |
| `trusted-firmware-a` | `NS_DRAM0_SIZE = ARISE2_TZC_DRAM0_BASE - NS_DRAM0_BASE`（低容量自动排除 GPU 保留区）；`<=2048` 时 `NS_IMAGE_OFFSET=DRAM0_BASE+128MB`，同步 `NS_IMAGE_MAX_SIZE` |
| `optee_os` + `build/optee.mk` | OP-TEE 编译传入 `TARGET_DDRSIZE`；`register_ddr(DRAM0_BASE, DRAM0_ACTUAL_SIZE)`；`TARGET_DDRSIZE<=2048` 不注册 DRAM1；`get_dram1_size_from_sw_info()` 对低容量返回 0 避免无符号下溢 |
| `u-boot` | `dram_init()` 使用 `AP_SYSTEM_MEM_BASE/SIZE`；`dram_init_banksize()` 保留高区扣 GPU；MMU map 低区用 `DRAM0_ACTUAL_SIZE`、高区按 `TARGET_DDRSIZE>2048` 条件映射 `DRAM_HIGH_SIZE`；reserved-memory 使用共享 `GPU_RESVED_BASE` |
| `edk2-platforms` | `Arise2.dsc.inc` 增加 `TARGET_DDRSIZE` 编译宏和 `PcdSystemMemory01Size=$(DRAM_HIGH_SIZE)`；`Arise2.fdf` FD/FV base 使用 `$(FD_BASE_ADDR)`；`RTSMMem.c` 在低容量下为 GPU 保留区建立可缓存映射并发布 SystemMemory resource HOB + `EfiReservedMemoryType` allocation HOB（UEFI GOP 可访问、Linux 识别为 reserved）；`AcpiPatchDxe`/`FirmwareDxe`/`NocCfgDxe`/`DtPatchDxe`/BootMaintenance UI 统一从高区顶或 `DRAM_TOP_END` 计算 GPU base，低容量下 GPU 保留大小限制在 152MB..512MB，低容量跳过 GCD carveout（区域本就不在 SystemMemory）；设备树模板 memory/local 节点改用共享宏 |

**低容量边界/限制**：

- 最低容量 1024MB（`DDR_DENSITY_GB=2`、1ch、dq16、rank1 推导出 512MB 时构建报错）；因为固定保留：DSP 32MB + NPU 16MB + TZC/固件/log ~37.6MB + GPU 512MB（含 video 152MB）约 597.6MB。
- 1GB 下 Linux `MemTotal` 约 364MB（373284kB），GDM 运行时可用内存约 63-65MB；重负载需停止桌面或使用更小工作集。
- 当前低容量板测使用 4GB 1ch 实板 + `TARGET_DDRSIZE=1024/2048` 覆盖限制 OMC region 完成（无物理 1GB/2GB 颗粒板）；ACPI/EDK2 启动路径已验证；DT/U-Boot 路径代码已适配但本环境 U-Boot 仓库缺少当前板 DTS 模板，未编译/未板测；ramdisk 启动（`BOOT_WITH_RAMDISK=1`）未板测（默认 eMMC 启动已验证）。
- `>=4GB` 构建与 4GB 派生拓扑构建均回归通过，原布局值不变。

#### 建议

- `>=2GB` 与 `<2GB`（最低 1GB）都按预编译容量档位交付；容量变化必须整套固件重编。
- `>=4GB` 保持现有高区布局；`2GB/1GB` 使用上述低容量布局（2GB 边界也不再使用旧重叠布局）。
- 后续如需支持 512MB 或运行时可调低容量，需要另行缩小 GPU/video 保留区或做运行时内存重布局，当前不在支持范围。

---

## 5. 频率相关的限制与改动（补充）

除 1ch/容量外，频率还有以下硬约束：

### 5.1 现有运行时频率路径的硬编码

1. **PLL 表只支持固定周期/ratio（默认无 solver）**

   `orbit_raw_functions.h`:

   ```c
   #ifndef ORBIT_PLL_SOLVER_EN
   #define ORBIT_PLL_SOLVER_EN 0
   #endif
   ```

   `orbit_raw_functions.c` 的 `pll_lookup_table`：

   - LP5: `{1256,ratio4}`, `{1332,4}`, `{1428,4}`, `{1456,4}`, `{1672,4}`, `{2224,4}`, `{2512,4}`, `{5000,ratio2}`, `{5000,ratio4}`, `{20000,4}`
   - LP4: `{471,2}`, `{938,2}`, `{1631,2}`, `{2500,2}`, `{20000,2}`
   - **表中未命中的 (t_ck, ratio) 在 table-only 模式下无法编程 PLL（resolve 失败直接返回）**。客户新增非标准频率必须扩展 `pll_lookup_table` 或开启并验证 `ORBIT_PLL_SOLVER_EN` 与硬件 PLL 约束。

2. **DDR rate map 只列出固定 t_ck**

   `mod_arise2_omc.c`:

   ```c
   ddr_t_ck_rate_map[] = {
       /* LP5 */ {1256,6400},{1332,6000},{1428,5600},{1456,5500},
                  {1672,4800},{2224,3600},{2512,3200},{5000,800},{10000,800}
       /* LP4 */ {471,4246},{938,2133},{1631,1226},{2500,800}
   };
   ```

   `omc_get_ddr_type_and_freq()` / `omc_get_ddr_freq_mhz()` 也是精确 switch。新增频率需同步：
   - `pll_lookup_table`
   - `ddr_t_ck_rate_map`
   - `omc_get_ddr_type_and_freq` / `omc_get_ddr_freq_mhz`
   - `MEM_FREQ_*` 枚举（`mod_sw_info.h`）
   - AP/ACPI/内核/UEFI 频率接口（若新增枚举/速率名）

3. **Memcfg 表与 PHY 表限制频率范围**

   - LP4 `lpddr4_config.py` 的 `memcfgs`：468..100000 ps（GUI 限制 468..5000）；越界 `search_memcfgs()` 抛 `invalid target clock period`；
   - LP5 三张 memcfg 表：LECC 938..2499、非 LECC ratio2 1250..9999、ratio4 938..19999，tWCK 范围按其换算；`read_lecc`/`write_lecc` 严格 `>`；
   - `sphy_v9r8_config.py` 的 DFS level 调整表固定 4/5 个元素（按 t_ck 区间分段），新增频率档位或改变分段需同步 PHY 表；
   - `lpddr4_config.py`/`lpddr5_config.py` 的 `densities` 数组必须覆盖客户密度；`--densities` 与 orbit density_code 必须一致（见第 4 节）。

4. **有效频率点上限为 4，且必须精确匹配**

   - `MAXSIZEOF_TIMINGTAB = 4`：`orbit_config.timingtable_size <= 4`；`dfs_lvl_t_ck[3]`；
   - `orbit_init()` 精确匹配 `timing_params[i].t_ck == cfg->dram_t_ck`，DFS 精确匹配 `dfs_lvl_t_ck[num]`；找不到返回 `ORBIT_ERR_NO_DRAM_FREQUENCY`；
   - `dram_t_ck` 与 DFS 应唯一、按主频最快/DFS 较慢排列；自定义 DFS 不能重复或与主频冲突；
   - timing table 存储容量为 LP5 5 行 / LP4 6 行，但超过 `timingtable_size` 的行不参与 boot/DFS 查找。

5. **`DDR_FREQ_LEVEL` 是构建/默认配置参数，不是运行时切换接口**

   - 在当前代码中 `DDR_FREQ_LEVEL` 主要参与 `ddr_config.h` 的 `t_ck_set` 选择，SCP 运行时读取 blob 的 `dram_t_ck/dfs_lvl_t_ck/timingtable_size`，并不直接用宏分支切频；
   - 但 `scp.mk` 的 `TIMING_FREQS_DDR5/DDR4` 与 `ddr_config.h` 的 level 表必须 lockstep；
   - 客户自定义频率后，最好不要只改 blob 而保留旧 `DDR_FREQ_LEVEL` 构建参数混淆；建议在 manifest 中记录频率集合，替换时校验。

### 5.2 频率相关改动清单

| 优先级 | 位置 | 改动 |
|---|---|---|
| P0 | 工具约束校验 | 生成前校验 Periods 的 memcfg bounds、WCK ratio、PLL `(t_ck, ratio)` 表/rate map、`timingtable_size<=4`、DFS 精确匹配、density_code 覆盖；错误直接拒绝 |
| P0 | `orbit_raw_functions.c` | 维护 `pll_lookup_table` 或启用并验证 `ORBIT_PLL_SOLVER_EN`；新增频率必须同时修改 `orbit_change_period` 可用路径及测试 |
| P0 | `mod_arise2_omc.c` / `mod_sw_info.h` | 新增频率需更新 `ddr_t_ck_rate_map`、`omc_get_ddr_type_and_freq`、`omc_get_ddr_freq_mhz`、`MEM_FREQ_*` 及对外 AP 接口 |
| P1 | `lpddr4_config.py` / `lpddr5_config.py` / `sphy_v9r8_config.py` | 新频率/新密度需扩展 memcfg、Timing 表、DFS PHY 表，并跑 JEDEC/逐字段比对 |
| P1 | 工具 GUI/CLI | 增加 `--custom-freq-profile` / JSON 导入、清晰范围提示、不能超出运行时支持表的提示；预览中标注每点 PLL/rate 支持情况 |
| P1 | 测试 | 增加所有支持档位 + 自定义档位的 C/Python、原始工具链、SCP build parity、解析 roundtrip 测试 |

---

## 6. 其他限制汇总

1. **结构布局是编译期决定的**
   - `DDR_TWO_CHANNEL` 决定 `NUM_OF_OMC/NUM_OF_PHY`、前缀 388 vs 436 B、`struct orbit_config` 完整大小 3144 vs 5944 B；1ch/2ch blob 不可混用。
   - `DRAM_TYPE` 决定 timing entry 大小（0x128 vs 0x15C）、密度数组长度（7 vs 10）、orbit_config 字段偏移（LP5 有 `lp5_mr*`/`zq_bg_mode` 等）；LP4/LP5 blob 不可混用。
   - `TARGET_DDRSIZE` 影响多个固件模块；仅替换 scp_timing 无法改变总容量。

2. **1ch Default OMC**
   - OMC0 当前完整；
   - OMC1 生成器与 SCP 均已修复并验证（`config_cmn600.c` 单通道路由、VMM/VMEM hash `+0xC` 通道选择、4K 桌面与内存压测）；仍为编译期二选一固件，客户 blob 的 `omc_channel` 必须匹配 `DDR_DEFAULT_CH`。

3. **Orbit 字段/硬件固定项**
   - `ctrl_dq_width=16`、`ch_intr_size=CH_256`、`reqq_depth=40`、`int_cpipe_depth=1`、`dram_boot=BY_MC` 等为当前默认/硬件假设；
   - `half_dq_en` 固定 0，不支持 half DQ；
   - `dq_width` 与 `byte_mode` 强制联动（`dq_width=8` ⇔ `byte_mode=1`，其他 DQ 宽度必须 `byte_mode=0`）；`byte_mode` 改变 chip `num_row` 且 timing 引擎按 `dq_width==8` 计算 byte-mode 时序；
   - `mrr_byte_lane` 默认按 `dq_width` 计算（32→0x11、8→0xFF、其他→0x55），`byte_lane_inversion` 默认 0；两者可在 UI/CLI/JSON 覆盖（0..0xFF），与物理板级 lane 映射/bit 顺序有关；SCP/GPU `DDR_BIT_SW=1` 非 HH 固件当前仍硬编码覆盖 `mrr_byte_lane`，HH mini-PC 运行时例外使用表值（默认 0x55）；
   - MR ODT Codes 局部覆盖（`odt_override_mask` + 13 个 ODT code/enable 字段）默认 mask=0 保持 `mr_config.h` 编译期默认（旧表/默认 golden 不变）；UI 编辑字段自动置 mask bit，并与 write-odt/CA ODT/NT-ODT/WCK enable 联动；覆盖 DQ/CA/SOC/WCK/NT-DQ/CS code、WCK enable、CS ODT OP、X8 选择位、LP4 ODTE/ODTD；详见 `training-odt-constraints.md` 3.5 节；
   - `phy_odt` 默认 5（3-bit 范围 0..7），SoC chip 已识别板型按板型覆盖（20A3=6/Laptop=7/PMIC/21A/24A=5），**未知/else 板型保留 timing table 值**（默认表仍为 5）；GPU 用表值；OTD/CA ODT/训练选项与 MR 映射详见 `training-odt-constraints.md`；
   - `periodic_training_period` 是 uint16；SCP 源码字面量 164000 us 写入二进制为 32928，当前 UI/registry/CLI 默认统一为有效值 32928，范围 1000..65535（>65535 报错）；
   - `dynamic_*_threshold` 硬件 16-bit 上限 65535；`zq_calibration_period` 硬件建议 <=160000 us；
   - `two_channel` 时 `region_start/end` 减半，`default_ch` 被忽略；`num_of_ch[r]=2` 固定。

4. **工具与固件版本匹配**
   - 工具生成的 `orbit_config` 依赖固件编译的 `DDR_TYPE`/`DDR_TWO_CHANNEL`/结构版本；
   - 需要 manifest 记录 `dram_type`、`channels`、`density`、`ranks`、`mixed`、`byte_mode`、`dq_width`、`freq_set`、`target_ddr_size_mb`、`generator_version`；
   - 替换前由工具或烧录工具校验，避免把 1ch blob 当 2ch 或把 LP5 blob 灌入 LP4 固件。

5. **工具当前不校验的约束**
   - `density` 与 timing table 的 `--densities` 是否一致；
   - PLL table/rate map 是否支持自定义 `dram_t_ck`/DFS；
   - 1ch OMC1 的 CMN600 路由；
   - 显式 `--target-ddr-size` 与 density/rank/channel 推导值不一致时的校验/告警（当前允许板级/整机覆盖，例如 haps）；
   - `orbit_config` 版本/布局与固件编译宏匹配。
   - 已修复/已覆盖：mixed rank1 的 `chip[1].size` 已由 `orbit_update_chips()` 计算并由 parity 覆盖；`TARGET_DDRSIZE` 已由构建变量推导并传入生成器，构建侧对枚举值做合法性检查。

6. **物理/板级约束**
   - DRAM 颗粒最大速率（`speed-bin`）与 PCB DQ/DQS 拓扑/线长/ODT 需匹配；工具只能生成寄存器配置，不能保证信号完整性；
   - LPDDR4/LPDDR5 的 6400/5500 产品名对应实际 PLL 频率约 6368/5496 MHz（见 `ddr_config.h`），客户需确认颗粒 speed grade；
   - 多颗/多 rank 的地址映射、`TARGET_DDRSIZE`、保留区、TZC、GPU/Video 保留区需整机验证。

---

## 7. 建议的改动实施计划

### Phase 0：冻结支持矩阵与接口（必须先做）

- 明确客户可选范围：
  - DRAM 类型：LP4/LP5 分别固件；
  - 通道：1ch（OMC0/OMC1 均已支持，客户 blob 的 `omc_channel` 必须匹配固件 `DDR_DEFAULT_CH`）/2ch；
  - 容量组合：列出各 density × rank × byte_mode/dq_width × channel 对应的 `TARGET_DDRSIZE`；
  - 频率组合：列出受支持的 `(dram_t_ck, dfs_lvl_t_ck, tWCK periods)` 与 PLL/rate map 对应关系；
  - Mixed 是否必须支持（若不支持，工具禁用/拒绝）。
- 定义 manifest/JSON 格式、工具校验规则、错误码和版本兼容规则。

### Phase 1：生成器与工具修复/增强

- `gen_timing_params` / `ddr_config_init.py` / `ddr_config.h.template`：
  - 统一 density 列表与 `density_code` 数据源，禁止静默 fallback；
  - 修复 mixed rank1 `chip[1].size`；
  - 补齐新 density 的 `orbit_update_chips` geometry（如 LP5 1Gb）；
  - 增加 `TARGET_DDRSIZE` / 容量推导（与板级公式确认）和 manifest 输出；
  - 校验 `byte_mode` 与 `dq_width`、`density` 与 timing arrays；
  - 校验 `dram_t_ck/dfs` 是否在 PLL/rate map 支持列表、DFS/Periods 精确匹配、`timingtable_size<=4`；
  - 支持客户频率/容量 profile JSON，并在 GUI 显示支持/不支持原因。
- 同步 `gen_timing_params`、C 参考路径、GUI 解析/roundtrip、golden/parity 测试。

### Phase 2：SCP 固件改动

- 1ch OMC0/OMC1：
  - 修复 `config_cmn600.c::snf_table`（编译期 `DDR_DEFAULT_CH` 或运行时 `omc_channel` 方案二选一）；
  - 核对 `vmem_hash_remap_setup()`、`mod_arise2_misc_setting_ram.c`、`DDR_RM_TYPE`、per-OMC reset/PLL/status；
  - 实板验证后开放 OMC1。
- 容量：
  - `TARGET_DDRSIZE` 改为由板级/客户配置计算或生成；同步 SCP、TF-A、U-Boot、EDK2、QEMU、`system_mmap.h`、`config_sw_info.c`、`mod_sw_info.c`；
  - 核对 sw_info 位宽及内存保留区（VIDEO/GPU/TZC/OP-TEE）；
  - 核对 `region_start/end`/`num_of_ch` 与地址映射。
- 频率：
  - 扩展/维护 `pll_lookup_table`（或开启/验证 solver）；
  - 更新 `ddr_t_ck_rate_map`、`omc_get_ddr*`、`MEM_FREQ_*`、AP 接口；
  - 更新 `sphy_v9r8_config.py` memcfg/DFS 表及 JEDEC 校验；
  - 固件启动增加 blob 兼容性/合法性校验（至少：结构尺寸/通道布局对应、density/num_rank 范围、timingtable_size、t_ck 可支持、关键字段 sanity check）。

### Phase 3：构建、交付与测试

- 提供 1ch/2ch × LP4/LP5 × 容量档的固件发布矩阵，发布说明写明每个固件支持的 `TARGET_DDRSIZE` 和 timing profile；
- 生成 `scp_timing` 镜像时附带 manifest/signature；工具生成时校验目标固件；
- 测试补充：
  - 1ch/2ch layout 交叉替换拒绝测试；
  - OMC0/OMC1 1ch 实板/仿真测试；
  - Mixed rank2 容量/行地址/size 编码测试；
  - 全 density 合法/非法配置测试；
  - 自定义频率（PLL lookup、rate map、DFS、memcfg）测试；
  - `TARGET_DDRSIZE` 与内存映射/sw_info/TF-A/U-Boot/EDK2 一致性测试；
  - 板级启动、训练、DFS、suspend/resume、压力测试。

---

## 8. 交付前最小可行建议（短期）

如果当前阶段暂不改 SCP 架构，建议先采用**受限交付**：

1. 明确只提供预编译固件对应支持的 `DRAM_TYPE`/`1ch|2ch`/`OMC0`/`TARGET_DDRSIZE` 组合；
2. 1ch **OMC0/OMC1** 均作为独立编译期固件发布（已分别实板验证，含 OMC1 4K 桌面）；客户 blob 的 `omc_channel` 必须与固件 `DDR_DEFAULT_CH` 一致；
3. 容量只在预先编译的 `TARGET_DDRSIZE` 档位内调整 density/rank 组合（总容量变化必须换固件；低容量最低 1024MB）；
4. 频率限定在内置 `DDR_FREQ_LEVEL` 集合及 PLL/rate map 已支持的 t_ck 范围内；
5. 工具先增加 manifest 与支持矩阵校验，拒绝不匹配的 density/freq/通道/DRAM 类型组合；
6. 后续按 Phase 1~3 完成 OMC1、容量推导、自定义频率和固件校验后，再开放完整客户自定义能力。

---

## 9. 本轮实现、测试与板级验证记录（2026-12-29）

### 9.1 本地代码改动（均在新分支 `feature/ddr-capacity-region`，本地提交，未 push）

| 仓库 | 文件 | 改动 |
|---|---|---|
| `SCP-firmware` | `product/arise2/module/arise2_omc/include/ddr_config.h` | `TARGET_DDRSIZE` 回退推导（density/rank/dq/channel）；`region_start/end/num_of_region` 按实际容量计算（`<=2GB` 单 region0，region1 清零）；mixed 按 rank 实际 density 更新 `chip[i].size`；`dq_width`/`mrr_byte_lane`/`num_rank` 可配置并默认保持 16/0x55/1；`ORBIT_*`/`DDR_TWO_CHANNEL` 默认宏 |
| `SCP-firmware` | `product/arise2/include/system_mmap.h` | 新增 `DRAM_TOTAL_BYTES/DRAM0_REGION_SIZE/DRAM_HIGH_SIZE/DRAM_TOP_END`；`DRAM1_END/VIDEO_PROTECTED_BASE/GPU_RESVED_BASE` 以实际顶部计算（`>=2GB` 等价旧值） |
| `build` | `Arise2_soc.mk` | 新增 `DDR_DENSITY_GB/DDR_NUM_RANK/DDR_MIXED/DDR_DQ_WIDTH/DDR_BYTE_MODE` 及合法性检查；按 `128*chip_size_Gb*NUM_OF_OMC*rank_factor` 推导 `TARGET_DDRSIZE ?=`；保留 haps 显式覆盖 |
| `build` | `scp.mk` | `SOC_DDRCFG_COMMON_ARGS` 传 density/rank/mixed/dq/byte/target；timing `--dq-width` 改用 `$(DDR_DQ_WIDTH)` |
| `toolchains` | `ddr_timingtable_gen_tool/gen_ddr_config` | 新增 `--density/--num-rank/--mixed/--dq-width/--byte-mode/--target-ddr-size` 并传 `-D` 给 C 编译 |
| `ddr_timingtable_gen_tool` | `ddr_config.h.template`、`ddr_config_init.py`、`gen_ddr_config`、`gen_timing_params`、GUI/测试/golden/docs | 与 SCP 同步；`calculate_target_ddr_size_mb()`；`--target-ddr-size`；修复 Python 路径 `--dq-width` 未传 orbit_config；增加容量/region/mixed parity 测试；更新文档 |
| `SCP-firmware` | `product/arise2/scp_ramfw/config_cmn600.c`、`scp_ramfw/CMakeLists.txt`、`module/arise2_omc/CMakeLists.txt` | 修复 1ch OMC1：传递 `DDR_DEFAULT_CH` 编译定义，单通道 HN-F 映射 DMC0/DMC1（提交 `1c962828`） |
| `SCP-firmware` | `module/arise2_omc/src/mod_arise2_omc.c`、`module/arise2_misc_setting_ram/{CMakeLists.txt,src/mod_arise2_misc_setting_ram.c}` | 修复 1ch OMC1 4K GPU hang：`DDR_DEFAULT_CH` 传入 `arise2_misc_setting_ram`，单通道 VMM/VMEM hash `+0xC` 按 `DDR_DEFAULT_CH` 写 0/1（提交 `4bb35094`） |
| `SCP-firmware` | `CMakeLists.txt`、`product/arise2/include/system_mmap.h` | 全局传递 `TARGET_DDRSIZE` 到所有 SCP 模块；复用 `arise2_config.h` 的共享容量/顶部布局宏 |
| `build` | `arise2/include/arise2_config.h` | 共享 DRAM 容量/顶部/GPU/video/TZC/AP 系统内存/DT memory 宏；`<=2048` 低容量布局（TZC 下移到 GPU 下、FD 基址变化）；修复 legacy generator include 顺序回退公式与 ld 脚本兼容 |
| `build` | `edk2.mk`、`generate_dsc_inc.pl`、`optee.mk`、`Arise2_soc.mk` | EDK2 生成/编译传入 `TARGET_DDRSIZE` 与可配置 `FD_BASE_ADDR`；OP-TEE 传入 `TARGET_DDRSIZE`；低容量最低 1024MB 检查与内核/ramdisk 地址调整 |
| `trusted-firmware-a` | `plat/glenfly/arise2/include/platform_def.h` | 低容量 `NS_DRAM0_SIZE` 截止 TZC 基址（排除 GPU 保留区）；`<=2048` 时 `NS_IMAGE_OFFSET=0x88000000` |
| `optee_os` | `plat-arise2/main.c`、`platform_config.h`、`sw_info/sw_info.c`、`kernel/boot.c` | 低容量按 `DRAM0_ACTUAL_SIZE` 注册 DDR、不注册 DRAM1、避免 sw_info DRAM1 无符号下溢 |
| `u-boot` | `arch/arm/mach-glenfly/board.c`、`arise2/arise2.c`、`board/glenfly/arise2/arise2.c` | 使用共享 AP 系统内存/GPU base 宏；低容量 MMU map 实际容量，高区条件映射；reserved memory 使用共享 GPU base（本环境无对应 DTS 模板，仅源码适配） |
| `edk2-platforms` | `Arise2.dsc.inc`、`Arise2.fdf`、`RTSMMem.c`、`AcpiPatchDxe/DtPatchDxe/FirmwareDxe/NocCfgDxe`、`BootMaintenanceManagerCustomizedUiSupport.c`、`Arise2-base-template.dtsi` | 低容量 PCD/编译宏/FD 基址、GPU 保留区映射与 EfiReserved HOB、各驱动 GPU base/大小计算、统一设备树 memory/local 布局 |

### 9.2 自动化测试结果

- 生成器仓库：`make test` → **146 tests OK**（含 `test_c_python_parity` 12 组新矩阵、golden refs、UI roundtrip/param coverage、SCP parity、original toolchain compare；需保证 `out/Arise2-chip/bin` 中 timing table 为 2ch 默认产物以覆盖 `test_original_repo_4k_images_auto_identify`）。
- 构建推导测试（2026-12-29 最终复测）：1ch 16Gb/dq16/rank1 → `TARGET_DDRSIZE=4096`（FD `0xA0000000`，KERNEL `0x90000000`）；1ch 8Gb → `2048`（FD `0x88000000`，KERNEL `0x92000000`，ramdisk `0x8A000000`）；1ch 4Gb → `1024`；2ch 16Gb → `8192`；2ch 8Gb rank2 mixed → `12288`；1ch 2Gb → `512` 被构建守卫拒绝。
- 低容量代码修复后最终 `make test` **146 tests OK**（修复 `arise2_config.h` 在 legacy `gen_ddr_config` include 顺序下不能抢先定义 `TARGET_DDRSIZE=4096` 的问题）。
- 构建生成矩阵实测（上述 4.7 结果）全部符合预期；最终 2ch 8GB 默认拓扑构建通过（`GPU_RESVED_BASE=0x9E0000000`、`DRAM_HIGH_SIZE=0x180000000`、`PcdSystemMemory01Size=0` 仅出现在低容量配置）。
- 低容量全栈构建：1GB（`TARGET_DDRSIZE=1024`）、2GB（`2048`）、4GB 派生拓扑（4096）均 `arm-tf-fwu` 构建通过；1GB 配置确认 100 个 SCP compile_commands 条目全部含 `-DTARGET_DDRSIZE=1024`；orbit_config 分别为 `num_of_region=1, region_end[0]=0xBFFFFFFF/0xFFFFFFFF`，region1=0；FD base/PcdSystemMemory 均符合 4.7.1。
- 1ch 4GB 全栈构建（容器 `buildenv-se_1000`，清理旧 `tf-a-build/tf-a-fwu-build/edk2_out/Build/scp_rom_build` 以确保所有依赖 `TARGET_DDRSIZE`/`DDR_TWO_CHANNEL` 的组件重编）：
  - 命令：`make arm-tf-fwu DDR_TWO_CHANNEL=0 DDR_DENSITY_GB=16 DDR_DQ_WIDTH=16 DDR_NUM_RANK=1 DDR_FREQ_LEVEL=1 SUPPORTED_BOARDS='Arise2-20A3'` → `build_rc=0`
  - EDK2 编译参数确认：`-D DDR_TWO_CHANNEL=0 -D TARGET_DDRSIZE=4096`；`PcdSystemMemory01Size` 随之为 2GB 高区。
  - 新 `ddr_timing_table_lpddr5.bin`（1ch prefix 360B）：`num_of_region=2`，`region_start=[0x80000000,0x880000000]`，`region_end=[0xFFFFFFFF,0x8FFFFFFFF]`，`omc_channel=0`，density/code/rank/dq/mrr = 16/7/1/16/0x55，chip size=16。

### 9.3 板级验证（8GB 2ch LPDDR5 Arise2 板）

- 板卡当前 Linux：`root@192.168.1.123`（DHCP；此前也出现过 `192.168.1.50`，脚本需同时检查两个 IP）；验证用 SSH key：`/home/se/.ssh/arise2-display-key`。
- 刷机前备份原运行 FIP（为 `soc_6369_gpu` hybrid，MD5 `56de62012488fe202a5328b4cf765954`）：
  - `/home/se/proj/arise2/soc_fw/backup_20261229/fip_prev_boot0.bin`
  - `/home/se/proj/arise2/soc_fw/backup_20261229/fip_prev_boot1.bin`
- 构建（容器 `buildenv-se_1000`）：
  - `make arm-tf-fwu DDR_FREQ_LEVEL=1 SUPPORTED_BOARDS='Arise2-20A3' BL33_DEPS= PACK_DEPS= PACK_CONFIGS_DEP=`
  - 产物：`arise2-bl2_lpddr5.bin` MD5 `201385fea81464f5570e86029308f7e4`；`ddr_timing_table_lpddr5.bin` MD5 `b7ca0c95a560a959a6d3a488da34738f`；hybrid 目录 `/home/se/proj/arise2/soc_fw/hybrid/ddr_capacity_20261229/`，其中 `fip.bin` MD5 `84aca5425ee2eea0cdd3289eeaaa23cd`，`fwu_fip.bin` 保持原始 `7dc2a0d2d838c0e3b0d163b388cdbf6a`（只替换 `scp-fw/scp-fw-cert/scp-timing`，保留原 BL2/BL31/TEE/BL33）。
  - 生成 `orbit_config` 字段：`num_of_region=2`，`region_start=[0x40000000,0x440000000]`，`region_end=[0x7FFFFFFF,0x4FFFFFFFF]`（2ch 8GB，高区 6GB，符合 `0x9FFFFFFFF/2`）；density=16/code=7/rank=1/dq=16/mrr=0x55/chip size=16。
- 刷写：`SSH_OPTS="-i ... -o IdentitiesOnly=yes -o StrictHostKeyChecking=no -o ConnectTimeout=5" flash_fip_auto.sh -m optee -p .../hybrid/ddr_capacity_20261229 -H root@192.168.1.123` → `fwu_fip`/`fip` 写入成功、fastboot reboot 成功、板卡返回 SSH。
- 启动验证（重启后重新验证，`uptime` 从 0 开始）：
  - `dmesg`：`SwInfo.MemInfo.ChannelInfo.ChannelSize: 0x1000`（4096MB）、`ChannelNum: 0x2`、`DdrInfo.TotalMemSize: 0x2000`（8192MB）、`DdrFreqIdx: 0xf`（6000MT/s 档）；`mem_start_addr:0x9e0000000`、`mem_end_addr:0x9ffffffff`（8GB 高区 6GB 的实际顶部，与 `GPU_RESVED_BASE` 一致）。
  - 设备频率：`/sys/class/devfreq/GLF0005:00/cur_freq=6000000000`，available `800M 3200M 4800M 6000M`，governor `userspace`。
  - `/proc/meminfo MemTotal=6461980 kB`。
  - GDM：`systemctl is-active gdm3` = `active`、`gdm` = `active`，`gnome-shell`/`Xorg` 进程正常。
  - 内存压测：`soc_memstress 4096 1 5`（4GiB×1 round×5 patterns）全部 `bad1=0 bad2=0`，`RESULT total_bad=0 ... PASS`（平均 3461.7 MB/s）；`stress-ng --vm 4 --vm-bytes 768M --vm-method all --timeout 15s` 成功完成（exit 0）。
  - 回读刷写后的 `/dev/mmcblk0boot0` 与 `boot1` MD5 均为 `84aca5425ee2eea0cdd3289eeaaa23cd`，与 hybrid `fip.bin` 一致。

### 9.4 1ch 4GB 板级验证（2026-12-29，OMC0）

- 刷机前备份当时运行的 2ch 8GB `ddr_capacity_20261229` hybrid 启动分区：
  - `/home/se/proj/arise2/soc_fw/backup_20261229/fip_2ch_capacity_boot0.bin`
  - `/home/se/proj/arise2/soc_fw/backup_20261229/fip_2ch_capacity_boot1.bin`
  - 两者 MD5 均为 `84aca5425ee2eea0cdd3289eeaaa23cd`（与 2ch hybrid `fip.bin` 一致）。
- 全栈 1ch 4GB 固件产物目录：`/home/se/proj/arise2/soc_fw/fw_1ch_4gb_20261229/`
  - `fip.bin` MD5 `fdf459c99b8f2cc8d0cd873586fd31d4`（包含新编 1ch SCP、TF-A、EDK2、OP-TEE、packed config/certs；非 hybrid）
  - `arise2-bl2_lpddr5.bin` MD5 `7ac87da403b8831196ecaf2ce2d7dd3b`
  - `ddr_timing_table_lpddr5.bin` MD5 `2d745cbb638310176ae1255e841bd60c`
  - `fwu_fip.bin` 保持原始 `7dc2a0d2d838c0e3b0d163b388cdbf6a`（仅用于刷写载体）
- 刷写：`SSH_OPTS="-i ... -o IdentitiesOnly=yes -o StrictHostKeyChecking=no -o ConnectTimeout=5" flash_fip_auto.sh -m optee -p .../fw_1ch_4gb_20261229 -H root@192.168.1.123` → fwu/fip 写入成功、重启返回 SSH。
- 启动与内存布局验证（`root@192.168.1.123`，重启前后各验证一次）：
  - `SwInfo`：`ChannelSize=0x1000`（4096MB）、`ChannelNum=0x1`、`TotalMemSize=0x1000`（4096MB）、`DdrFreqIdx=0xf`（6000MT/s）；`mem_start_addr=0x8e0000000`、`mem_end_addr=0x8ffffffff`（1ch 4GB 高区 2GB 顶部，GPU 512MB 保留区 0x8e0000000..0x8ffffffff）。
  - `dmesg`：`Memory: 3278700K/4106620K available`（物理 4GB）；`/proc/iomem`：高区 `880000000-8dfffffff : System RAM`（1.5GB 可用，低区另有约 1.9GB System RAM）；`/proc/meminfo MemTotal=3394088 kB`。
  - 设备频率：`/sys/class/devfreq/GLF0005:00/cur_freq=6000000000`，available `800M 3200M 4800M 6000M`。
  - GDM：`gdm3`/`gdm` active，`gnome-shell`/`Xorg` 正常运行。
  - 高/低物理区访问确认（`highmem_probe`，读取 `/proc/self/pagemap`）：
    - `highmem_probe 1024`：present=262144 pages，`low_dram0=195072`，`high_dram1=67072`，max_phys=`0x8dafff000`（确认落到高区 `0x880000000..0x8dfffffff`，而非只使用低区）。
    - `highmem_probe 1536`：present=393216，`low_dram0=326144`，`high_dram1=67072`。
  - 内存压测：`soc_memstress 1536 1 5` 5 种 pattern 全部 `bad1=0 bad2=0`，`RESULT total_bad=0 elapsed_s=6.97 avg_MBps=3464.3 PASS`；`stress-ng --vm 4 --vm-bytes 512M --vm-method all --timeout 15s` 成功完成（exit 0）。
  - 回读 `/dev/mmcblk0boot0` 与 `boot1` MD5 均为 `fdf459c99b8f2cc8d0cd873586fd31d4`，与完整 1ch 4GB `fip.bin` 一致。
- 结论：**1ch OMC0 / 4GB 配置已在实板完成全栈构建、刷写、启动、SwInfo 容量/通道上报、低/高物理地址访问和内存压力验证**。

### 9.5 1ch OMC1 与仅替换 timing table 板测记录（2026-12-29）

- **1ch OMC1 4GB（6000MT/s，旧构建）**：见 3.3；产物目录 `fw_1ch_4gb_omc1_verified/`，`fip.bin` MD5 `81a61f7d633b193226b1a40a4a3ecc68`，`arise2-bl2_lpddr5.bin` MD5 `9b3053e909810b5bd553f880a6da4871`（125784B），`ddr_timing_table_lpddr5.bin` MD5 `9bb7b6196c254d719465d9b876cdf9c5`；SCP `BUILD OPTIONS: lp5 1ch!` / `[DMC] DDR FREQ: 6000 MHz` / `[FWK] Module initialization complete!`；AP 到 Linux，`SwInfo` 1024MB 通道1/16 总 4096MB/6000 档，`MemTotal=3394088 kB`；`highmem_probe` 低/高物理区使用且 `other=0`；`soc_memstress 1536 1 5` PASS；`stress-ng --vm 4 --vm-bytes 256M --timeout 15s` PASS；重启复测 PASS；`/dev/mmcblk0boot0/1` 回读 MD5 一致。
  - **2026-12-29 4K 复测更正**：旧固件 `81a61...`（含未修复的 `DDR_DEFAULT_CH` hash/remap `+0xC=0`）在 4K 桌面场景 FAIL（DRM disabled、黑屏、GPU 循环 hang/reset）。这不是内存/引导问题；修复提交 `4bb35094` 后重编的 1ch OMC1 4GB 固件 `3ad69562557e69c52fbaf6c102d08424`（显式 TARGET_DDRSIZE=4096）与 `a4f2d1c086d8fe00b2d3d042d730de12`（4GB 派生拓扑）均通过 4K Wayland 桌面检查；旧 `81a61...` 仅保留作历史非 4K 验证记录，不再作为推荐回退固件。
- **仅替换 timing table**：保持已编译 SCP/TF-A/U-Boot/EDK2/OP-TEE 不变，只生成并替换 `scp_timing` 的 LP5 4KiB blob（level4，3200MHz；density16/DQ16/rank1/1ch/target4096）：
  - LP5 blob MD5 `dc41896858477eb9a2c4a13d0e938c0d`；与 level1 blob 仅 timing/ddr_config 内容不同；
  - 重打包 `scp_timing_l4.bin` MD5 `bd471432f0880df908b5ad413b8e5ceb`（header/TOC/LP4 与原 pack 相同，仅 LP5 payload 替换）；
  - `fiptool update --align 512 --scp-timing` 得到 `fip_l4.bin` MD5 `c0352e195ee0903ecae0a7203c1b5245`（补零到 4MB；与已验证 OMC1 FIP 仅 617 字节不同，全部位于 `scp-timing` 区域 `[0x5627c,0x56b41]`，其它组件一致）；
  - 板测（旧 OMC1 固件 `81a61...` 基线）：AP BL2 仍搬运 4096B timing 与 125784B scp-bl2；SCP 日志 `Get Power-Board Type: 20A3` 后 `[DMC] DDR FREQ: 3200 MHz`；Linux 启动，`MemTotal=3394088 kB`，`highmem_probe 1024`，`soc_memstress 1536 1 5` PASS，`stress-ng --vm 4 --vm-bytes 256M --timeout 15s` PASS；4K 桌面 FAIL（同旧 OMC1 hash bug）。修复后以同一 3200MHz 表构建的 `306f436043b12ba8bfb8835636cbc2bc` 4K 桌面 PASS（见 9.8）。
  - 产物/日志目录 `/home/se/proj/arise2/soc_fw/timing_only_l4_20261229/`。
  - 约束：仅支持同一 `TARGET_DDRSIZE`/通道/DRAM 类型的 timing/频率替换；改变总容量仍需重编全套固件。
- **工具化实现（2026-12-29）**：新增 `firmware_image.py` + `ddr_image_tool.py`，支持 raw 4KiB timing table、FWPK 容器、`fip.bin`、`fwu_fip.bin` 解析与同尺寸替换；GUI 增加 FIP/FWU_FIP Load 和 Replace Timing 向导。工具生成的 3200MHz FIP 已上板验证（SCP 1ch/3200MHz、Linux/SwInfo、停 GDM 后内存遍历/压测 PASS）；当时 3200MHz 下 GDM/GPU 持续 hang detect 后经 4K 诊断确认是旧 OMC1 hash/remap `+0xC=0` 导致，修复后 3200MHz 4K 桌面 PASS；工具替换后的 `fwu_fip.bin` 也已完成实板 fastboot FWU 流程验证（已知良好 `fwu_fip` 的 raw timing slot 1 字节替换，FWU 2ch/5500 阶段 + 正常 1ch/6000 启动均通过）。设计/覆盖范围/corner cases 与完整日志路径见 [firmware-image-tool-plan.md](firmware-image-tool-plan.md) 第 6/8/9 节。

### 9.6 低容量布局板级验证（1GB / 2GB，2026-12-29）

> 验证方式：当前板为 1ch 4GB 物理颗粒；构建时保持 lpbddr5/16Gb/dq16/rank1 物理 timing，显式设置 `TARGET_DDRSIZE=1024` 或 `2048` 限制 OMC region 与整机内存映射；SCP/TF-A/EDK2/OP-TEE 全栈均按该容量重编（非仅替换 timing）。

#### 9.6.1 1GB（`TARGET_DDRSIZE=1024`）最终构建与板测

- 最终产物：`/home/se/proj/arise2/soc_fw/fw_1ch_1gb_layout_20261229/`
  - `fip.bin` MD5 `fcc3d9bccd5bd6f09899d8ac0e578e83`
  - `arise2-bl2_lpddr5.bin` MD5 `c36888f7602c47c0bacd80f50a26fbb7`
  - `ddr_timing_table_lpddr5.bin` MD5 `ebbb02081fad21a78c8a9874bd832c6c`（orbit_config：`num_of_region=1`, `region_start=[0x80000000,0]`, `region_end=[0xBFFFFFFF,0]`, `omc_channel=1`）
  - 生成配置：`DRAM_HIGH_SIZE=0`、`GPU_RESVED_BASE=0xA0000000`、`VIDEO_PROTECTED_BASE=0xB6800000`、`TZC_DRAM0_BASE=0x9E000000`、`MEM_RESVED_REGION0_BASE=0x9DA5F000`、FD/FV base `0x88000000`、`PcdSystemMemoryBase=0x83000000`、`PcdSystemMemorySize=447082496`（426MB）、`PcdSystemMemory01Size=0`。
- 过程中发现并修复两个低容量问题：
  1. SCP 部分模块（`arise2_ec` 等 33 个编译单元）未收到 `TARGET_DDRSIZE`，使用回退 4096 访问旧布局 ACPI 地址 `0xFDB7F108` 导致 bus fault；改为 SCP 顶层全局 `add_compile_definitions(TARGET_DDRSIZE=...)` 后 100/100 编译单元均带 `-DTARGET_DDRSIZE=1024`，SCP 正常初始化。
  2. 低容量下 GPU 保留区位于 UEFI SystemMemory 之外，UEFI MMU 未映射且无 reserved HOB，GFGop 访问 `0xA0000000` 触发 translation fault；在 `RTSMMem.c` 为低容量 GPU 保留区建立 cacheable 映射 + `EFI_RESOURCE_SYSTEM_MEMORY`/`EfiReservedMemoryType` HOB 后修复；Linux `/proc/iomem` 显示 `a0000000-bfffffff : reserved`。
- 板测结果（日志目录中 `ap_boot3.log`/`scp_boot3.log`/`board_1gb_info.log`/`board_1gb_memtest.log`）：
  - SCP：`BUILD OPTIONS: lp5 1ch!`，`[DMC] DDR FREQ: 6000 MHz`，`[FWK] Module initialization complete!`。
  - BL2/EDK2：SCP/OP-TEE/TF-A 启动正常；FV 起始地址 `0x88000000`；`PeiInstallPeiMemory MemoryBegin 0x95A5F000, MemoryLength 0x8000000`；GFGop/GraphicsConsoleDxe/GDM 正常，无异常。
  - Linux：`Memory: 258216K/960892K available`（UEFI 暴露物理有效内存 938MB = AP 426MB + GPU reserved 512MB）；`MemTotal=373284 kB`；`/proc/iomem` System RAM `0x83000000..0x9DA5EFFF`，reserved `0xA0000000..0xBFFFFFFF`；`DDR devfreq ready: 6000 MT/s`；`SwInfo.MemInfo.ChannelInfo.ChannelSize=0x400`(1024MB)、`ChannelNum=0x1`、`TotalMemSize=0x400`(1024MB)、`DdrFreqIdx=0xf`、`UmaMode=0x1`；GDM `active`。
  - 内存验证：`highmem_probe 128` → `present=32768 low_dram0=32768 high_dram1=0 other=0 min_phys=0x834b4000 max_phys=0x9d96b000`；`soc_memstress 128 1 5` 5 patterns 全 `bad1=0 bad2=0` `RESULT total_bad=0 ... PASS`；`stress-ng --vm 1 --vm-bytes 96M --vm-method all --timeout 15s --metrics` exit 0；重启后 SSH 返回且 `MemTotal=373284 kB`、iomem 范围一致。
  - 备注：1GB 下 GDM 空闲时 `MemAvailable` 约 64MB，重负载测试前停止了 Xorg/会话进程以释放内存；桌面正常工作但可用内存紧张。

#### 9.6.2 2GB 边界（`TARGET_DDRSIZE=2048`）构建与板测

- 产物：`/home/se/proj/arise2/soc_fw/fw_1ch_2gb_layout_20261229/`，`fip.bin` MD5 `644f849e600b506ad3f1c3858db30212`，`arise2-bl2_lpddr5.bin` MD5 `00532d8e81f1336ae8bc5092bbf91b8a`；orbit_config `num_of_region=1`, `region_start=[0x80000000,0]`, `region_end=[0xFFFFFFFF,0]`, `omc_channel=1`。
- 配置：`DRAM_HIGH_SIZE=0`、`GPU_RESVED_BASE=0xE0000000`、`VIDEO_PROTECTED_BASE=0xF6800000`、`TZC_DRAM0_BASE=0xDE000000`、`MEM_RESVED_REGION0_BASE=0xDDA5F000`、`FD base=0x88000000`、`PcdSystemMemorySize=1520824320`（0x5AA5F000 ≈1.39GB）、`PcdSystemMemory01Size=0`。
- 板测（`ap_boot.log`/`scp_boot.log`/`board_2gb_test.log`）：
  - SCP `lp5 1ch!`/`6000 MHz`/模块初始化完成；EDK2 FV `0x88000000`，PEI memory `0xD5A5F000`；GDM active。
  - Linux `Memory: 1285648K/2009468K available`、`MemTotal=1401116 kB`；`/proc/iomem` System RAM 至 `0xDDA5EFFF`，GPU reserved `0xE0000000..0xFFFFFFFF`；SwInfo `ChannelSize=0x800`(2048MB)、`ChannelNum=0x1`、`TotalMemSize=0x800`、`DdrFreqIdx=0xf`；devfreq 6000。
  - `highmem_probe 256` → `present=65536 low_dram0=65536 high_dram1=0 other=0 min_phys=0xa1000000 max_phys=0xb0fff000`；`soc_memstress 256 1 5` PASS `total_bad=0`；`stress-ng --vm 2 --vm-bytes 128M --vm-method all --timeout 15s` exit 0。

#### 9.6.3 `>=4GB` 回归与最终板卡恢复

- 4GB 派生拓扑全栈构建（不显式传 `TARGET_DDRSIZE`，1ch/16Gb/dq16/rank1 自动推导 4096）：产物 `/home/se/proj/arise2/soc_fw/fw_1ch_4gb_derived_20261229/`，`fip.bin` MD5 `07bd25f2167bf8704ccf8959ab85ed7e`；配置 `GPU_RESVED_BASE=0x8E0000000`、`TZC_DRAM0_BASE=0xFE000000`、`MEM_RESVED_REGION0_BASE=0xFDA5F000`、`FD base=0xA0000000`、`PcdSystemMemorySize=2057695232`（0x7AA5F000）、`PcdSystemMemory01Size=0x80000000`（2GB）；timing table MD5 与已验证 OMC1 一致 `9bb7b6196c254d719465d9b876cdf9c5`。板测：SCP 1ch 6000 完成；EDK2 FV `0xA0000000`；Linux `Memory: 3278700K/4106620K available`、`MemTotal=3394088 kB`；GPU reserved `0x8E0000000..0x8FFFFFFF`；devfreq 6000；GDM active。证明 `>=4GB` 行为未回归。
- 当时阶段（4K 问题发现前）已将板卡恢复为 1ch OMC1 6000MT/s 固件 `81a61...`；后续 4K 矩阵发现该旧固件 FAIL，最终板卡已恢复为修复后 4GB 固件（见 9.8）。
- 最终 2ch 8GB 默认拓扑全栈构建也通过（`out/Arise2-chip/bin/fip.bin` MD5 `23cce865ebe05615295eb7b01f01fd13`，未上板因当前板为 4GB；`GPU_RESVED_BASE=0x9E0000000`）。生成器 `make test` 146 tests OK。

#### 9.6.4 最终提交后干净重编复测（2026-12-29）

在所有仓库本地提交完成后，重新清理 `out/Arise2-chip` 目标目录，以 1ch OMC1 LP5 6000 重新构建并逐案上板复测（日志/固件均在 `/home/se/proj/arise2/soc_fw/verify_20261229/`）：

- **1GB** (`TARGET_DDRSIZE=1024`): `fip.bin` MD5 `44f24a9a62f25b6a24c0b90995f33481`；100/100 SCP 编译单元带 `-DTARGET_DDRSIZE=1024`；orbit `num_of_region=1`、`0x80000000..0xBFFFFFFF`、`omc_channel=1`；FV `0x88000000`、PEI `0x95A5F000`、SwInfo `0x400`/1ch/6000、`MemTotal=373284 kB`、GPU reserved `0xA0000000..0xBFFFFFFF`；`highmem_probe 128` 全低区 `other=0`（`min=0x834CE000 max=0x9D96C000`）；`soc_memstress 128` PASS；`stress-ng` PASS；重启后 `MemTotal`/iomem/SwInfo 启动日志保持一致。
- **2GB** (`TARGET_DDRSIZE=2048`): `fip.bin` MD5 `bc1764ca6879b849ebbcc38f12fb9723`；orbit `num_of_region=1`、`0x80000000..0xFFFFFFFF`；FV `0x88000000`、PEI `0xD5A5F000`、SwInfo `0x800`/6000、`MemTotal=1401116 kB`、GPU reserved `0xE0000000..0xFFFFFFFF`；`highmem_probe 256` 全低区 `other=0`（`min=0x9FE00000 max=0xAFDFF000`）；`soc_memstress 256` PASS；`stress-ng` PASS；重启复测一致。
- **4GB 派生拓扑**（不传 `TARGET_DDRSIZE`，1ch/16Gb/dq16/rank1 推导 4096）: `fip.bin` MD5 `3258a99ad8e4da3510d38545e710714b`；配置原高区布局不变；orbit `num_of_region=2`、`0x80000000..0xFFFFFFFF` + `0x880000000..0x8FFFFFFFF`、`omc_channel=1`；FV `0xA0000000`、PEI `0xF5A5F000`、SwInfo `0x1000`/6000、`MemTotal=3394088 kB`；`highmem_probe 1024` → `low_dram0=27136 high_dram1=235008 other=0 min=0x83000000 max=0x8dafff000`；`soc_memstress 1024` PASS；`stress-ng` PASS；重启复测一致。
- **恢复**：当时刷回旧 1ch OMC1 4GB 固件 `81a61f7d633b193226b1a40a4a3ecc68`，回读 `boot0/1` MD5 一致，`MemTotal=3394088 kB`、6000MT/s、GDM active，板端测试工具已清理；4K 诊断后的最终恢复见 9.8。
- 相关流程与踩坑已整理到全局 skill `arise2-soc-ddr-layout`，生成器仓库内 `ddr-timingtable-maintenance` skill 同步更新容量/region/测试说明。

### 9.7 当前边界与未覆盖项

- 低容量全栈最低支持 **1024MB**；512MB 拓扑会被 `Arise2_soc.mk` 拒绝（512MB GPU + video 152MB + DSP/NPU/TZC 固定保留无法容纳）。
- 物理验证使用 4GB 1ch 实板通过 `TARGET_DDRSIZE` 覆盖验证 1GB/2GB 布局；尚无真实 1GB/2GB 颗粒板验证；对应 1GB/2GB 的 timing/density 拓扑构建与工具推导测试已通过。
- U-Boot DT 启动路径：当前 U-Boot 仓库快照缺少当前板型 DTS 模板，未完成 U-Boot 编译/板测；代码已同步使用共享 `AP_SYSTEM_MEM_*`/`GPU_RESVED_BASE`/`DRAM0_ACTUAL_SIZE`/`DRAM_HIGH_SIZE` 宏。EDK2/ACPI 路径已完整板测。
- 低容量下 `BOOT_WITH_RAMDISK=1` 未板测（地址已调整到 AP 窗口内，默认 eMMC 启动已板测）。
- 1ch OMC0/OMC1 仍为编译期二选一，客户 blob 的 `omc_channel` 必须匹配固件 `DDR_DEFAULT_CH`；不支持同一固件运行时切换 OMC。
- 仅替换 timing table 仅支持同一 `TARGET_DDRSIZE`/通道/LP4-LP5 类型下的 timing/频率/DFS 调整；容量变化必须重编整套固件。
- 低容量 GDM 桌面空闲可用内存约 63MB（1GB）／约 1GB（2GB），重负载需按内存预算评估；**1GB 无法进入 GNOME 桌面（4K 下内存不足；2026-12-30 强制 1080p 复测仍失败，见 9.8.5），桌面要求 >=2GB（1080p/4K 均 PASS）**。
- 1ch OMC1 4K 依赖 SCP-firmware 本地提交 `4bb35094`（`DDR_DEFAULT_CH` 控制 `VMM_HASH/VMEM_HASH +0xC`）；旧 OMC1 固件不可用于 4K 桌面。
- 安全启动/签名镜像（`EDKSECURE_BOOT=1`）仍缺签名镜像/密钥，未做实板验签验证（见 9.8.4）。

### 9.8 4K 桌面补测、OMC1 hash/remap 缺陷修复与最终板卡状态（2026-12-29）

#### 9.8.1 4K 桌面测试用例与历史 bin 矩阵

- 正式测试脚本已放入全局 skill `arise2-soc-ddr-layout`：
  - `scripts/board_4k_check.sh <out_log>`：判定 `HDMI connected`、`DRM enabled`、DRM debugfs 主 plane（`IGA1-PS`：`PRIMARY_CRTC=IGA1`/`PRIMARY_ALLOC=gnome-shell`/`PRIMARY_SIZE=3840x2160`）、用户会话 `SESSION_STATE=active`、`org.gnome.Shell` session dbus owner=true，以及 kernel 日志 `hang detect`/`only reset 3d engine`/`noc hang must reset all engine`/`Reset engine wait time out` 计数全 0；全部满足才 PASS。
  - `scripts/run_4k_matrix.sh [case_id ...]` + `scripts/4k_cases.tsv`：逐 bin 复制固件与已知良好 `fwu_fip.bin`，抓 AP/SCP 串口，支持 `-m optee` 与 `FLASH_METHOD=jlink` 刷写，运行 `board_4k_check.sh` 并增量更新 `summary.tsv`。
  - 矩阵日志/结果：`/home/se/proj/arise2/soc_fw/4k_matrix_20261229/summary.tsv`。
- 历史 OMC1 结论更正：旧 OMC1 固件（`81a61f...` 及 1GB/2GB/4GB derived/`verify_20261229`/3200MHz timing-only 等所有旧构建）在 4K 场景**全部 FAIL**，原因字段一致：`DRM_ENABLED=disabled;PRIMARY_CRTC=(null);PRIMARY_SIZE=;PRIMARY_ALLOC=;SHELL_BUS_OWNER=false;HANG_DETECT=4;ONLY_RESET=1;NOC_HANG=3;RESET_TIMEOUT=8`。此前只验证了 SSH/Linux/GDM active/内存压测，未覆盖 4K GPU 渲染与显示扫描出。
- **根因与修复（本地提交 `4bb35094`）**：
  - 1ch OMC1 单通道模式写 `VMEM_HASH_BASE+0x8=1`、`VMEM_HASH_BASE+0xC=0` 以及 `VMM_HASH_BASE+0x8=1`、`VMM_HASH_BASE+0xC=0`；`+0xC` 是 hash/remap 的目标通道选择，固定 0 选到 OMC0，而 OMC1-only 时 OMC0 未初始化；低负载/内存压测可过，高带宽 4K 桌面/GPU 渲染触发 GPU hang/reset 与 DRM disabled。
  - 修复：`DDR_DEFAULT_CH` 编译宏传入 `arise2_misc_setting_ram`；`mod_arise2_omc.c::vmem_hash_remap_setup()` 与 `mod_arise2_misc_setting_ram.c` 在 `DDR_DEFAULT_CH==1` 时写 `+0xC=1`，OMC0/2ch 保持 0；`DDR_RM_TYPE` 仍只按 1ch/2ch 变化（1ch=0xf，2ch=2）。旧调试 `test_omc1_hashc1`（错误开启路径导致 SCP 超时）已废弃。
- 修复后重编并测试的固件（`/home/se/proj/arise2/soc_fw/verify_hashfix_20261229/`）：
  - 1GB：`fip.bin` MD5 `8d37e8a5b832a73f363ea1f40252cf50`；4K 检查 FAIL，但原因变为会话未启动（`SESSION_STATE=;SHELL_BUS_OWNER=no_session`）：`MemTotal=373284 kB`，DRM enabled、fbcon 3840x2160 正常、GPU hang 计数 0；低内存无法维持 GNOME 4K 桌面，非 hash 缺陷。
  - 2GB：`fip.bin` MD5 `31c9c99b334601c6bbb1b692a17e2919`；4K PASS（Wayland、gnome-shell 3840x2160、hang=0）。
  - 4GB 派生拓扑：`fip.bin` MD5 `a4f2d1c086d8fe00b2d3d042d730de12`；4K PASS。
  - 显式 4GB：`fip.bin` MD5 `3ad69562557e69c52fbaf6c102d08424`（目录 `fw_1ch_4gb_omc1_hashc1_20261229/`）；4K PASS。
  - 3200MHz timing-only（用工具替换同一 3200MHz LP5 表到修复后的 OMC1 FIP 得到）：`fip.bin` MD5 `306f436043b12ba8bfb8835636cbc2bc`；SCP `lp5 1ch!`/`DDR FREQ: 3200 MHz`、`MemTotal=3394088 kB`、devfreq `3200000000`；4K PASS、hang 计数 0。此前 3200MHz GDM hang 结论被证明是旧 OMC1 hash 缺陷混淆所致，并非 3200MHz 档位本体问题。
  - 2ch 8GB 容量派生 hybrid：`fip.bin` MD5 `84aca5425ee2eea0cdd3289eeaaa23cd`；4K PASS（`MemTotal=6461980 kB`、6000MT/s）。
  - 老 2ch 6369 基线：`fip.bin` MD5 `56de62012488fe202a5328b4cf765954`；4K PASS；1ch OMC0 4GB：`fip.bin` MD5 `fdf459c99b8f2cc8d0cd873586fd31d4`；4K PASS。

#### 9.8.2 `fwu_fip.bin` 合法实际 timing 修改（非 padding）FWU 板测

- 生成器重建了旧 `fwu_fip` 原始 2ch LP5 5500 4KiB timing 表：`gen_timing_params --dram-type lpddr5 --speed-bin 6400 --dq-width 16 --wire-length 10 ... --orbit-config-density 16 --orbit-num-rank 1 --orbit-default-ch 0 --orbit-freq-level 2 --two-channel --target-ddr-size 32768 --orbit-config-use-python ... 364 418 628 2500` 输出与 `fwu_fip` 原始表 **逐字节一致**（MD5 `9509448b51255d13cc4fb571cf0aaa4d`）。
- 用同一参数、`--orbit-freq-level 3`、periods `418 628 2500` 生成完整合法的 2ch LP5 4800 timing 表（MD5 `50596df8b4882c40dac9125ce1d6947f`，orbit `timingtable_size=3`、`dram_t_ck=1672`、`dfs=[2512,5000,0]`、`periods=[418,628,2500]`），用 `ddr_image_tool.py replace` 替换到已知良好 `fwu_fip.bin` 得到 `fwu_fip.bin` MD5 `3f33879a4ce6793ccf69b318499f8e85`（`compatible=true`，仅修改 `scp-timing` 目标 4KiB 槽内 566 字节，目标范围外 0 字节变化；报告 `fwu_legal_timing_20261229/replace_4800.json`）。
- 实板完整流程（`fwu_legal_timing_20261229/run/`）：J-Link 进入 fastboot → `fastboot flash fwu_fip`（新 4800 表）→ `NS_BL2U` → `fastboot flash fip`（最终修复 4GB 固件 `a4f2...`）→ 重启。串口日志：FWU 阶段 SCP_BL2U `BUILD OPTIONS: lp5 2ch!` / `[DMC] DDR FREQ: 4800 MHz` / `[FWK] Module initialization complete!`，随后正常启动 `BUILD OPTIONS: lp5 1ch!` / `[DMC] DDR FREQ: 6000 MHz`，板卡回 SSH，`boot0/1` MD5 为 `a4f2d1c086d8fe00b2d3d042d730de12`，4K 检查 PASS。
- 与 16:47 失败反例（`fwu_timing_4800.bin`，手动只改 orbit 字段而 timing entries 未重建，`dram_t_ck=1672` 但 entry0 仍是 `1456`，`SCP_BL2U` `[DMC] init fail: 1`）对比：使用生成器按目标档位完整重建 4800 timing 表后 FWU 板测通过。说明字段级兼容检查仍不能替代完整 timing 语义检查，后续应在工具侧补充 rate-map/JEDEC/entries 一致性校验；不要把“字段兼容”当成 FWU 合法性的充分条件。

#### 9.8.3 最终板卡状态与回归

- 最终板卡运行 `/home/se/proj/arise2/soc_fw/verify_hashfix_20261229/4gb_derived/fip.bin`（MD5 `a4f2d1c086d8fe00b2d3d042d730de12`，1ch OMC1 4GB 6000MT/s，含 `4bb35094`）。
- 回读 `/dev/mmcblk0boot0`/`boot1` MD5 均为 `a4f2d1c086d8fe00b2d3d042d730de12`；`MemTotal=3394088 kB`；devfreq `6000000000`；4K 检查 PASS（Wayland、gnome-shell 3840x2160 primary plane、hang/reset 计数全 0）。
- 最终固件内存回归：`highmem_probe 1024` → `present=262144 low_dram0=233984 high_dram1=28160 other=0 min=0x83000000 max=0x8dafff000`；`soc_memstress 1024 1` 5 patterns 全 `bad1=0 bad2=0`，`RESULT total_bad=0 ... PASS`。
- 板端测试工具 `/root/verify_tools` 与 `/tmp` 临时文件已清理。

#### 9.8.4 历史 bin 覆盖与未覆盖项

- 4K 矩阵覆盖所有唯一历史验证/发布候选 bin：OMC0 4GB、老 2ch 6369 基线、2ch 8GB 容量派生 hybrid、旧 OMC1 4GB/1GB/2GB/derived、旧 `verify_20261229` 1GB/2GB/4GB derived、旧 3200MHz `fip_l4`、修复后显式 4GB/1GB/2GB/4GB derived/3200MHz；初始 OMC1 构建 `fw_1ch_4gb_omc1_20261229/fip.bin`（MD5 `7761abab3ce4fe401c5367727e86f0a3`）记录为 `FLASH_FAIL`：AP 串口 `Timeout of 20000 ms expired waiting for SCP RAM Ready flag`（预-CMN 路由修复构建，未到 4K）。重复 MD5 的目录（`restore_omc1_verified`、`flash_omc1_final`、`tool_fwu_verify*`、`flash_timing_l4`、`tool_fip_l4_verify` 等）按其相同 MD5 结果覆盖，不重复刷写。
- 历史调试中间产物（`debug_1ch_omc1*`、`test_omc1_hashc1`、`test_omc1_cmakefix`、`4k_diag_20261229/omc1_hashc1`）是 OMC1 启动问题排查阶段构建，其中 `test_omc1_hashc1` 已知 SCP 超时；不作为 4K 发布候选，不重复执行破坏性刷写。
- **仍未验证**：安全启动/签名镜像（`EDKSECURE_BOOT=1`）缺签名镜像与密钥，无法实板验签；当前所有板测使用 `EDKSECURE_BOOT=0` 调试固件，工具仅验证签名警告且不修改证书条目。
- **硬件限制**：1GB 低容量（物理为 4GB 颗粒 + `TARGET_DDRSIZE=1024`）可启动 Linux/内存压测，但 373MB `MemTotal` 无法稳定运行 4K GNOME 桌面；4K 桌面最低 2GB 档位。


#### 9.8.5 1GB 1080p 桌面复测（2026-12-30）

- 目标：强制屏幕分辨率 1080p，验证 1GB 低容量能否进入桌面。
- 方法：
  - 屏幕固定 1080p：GRUB kernel cmdline 增加 `video=HDMI-A-1:1920x1080@60`（原配置备份 `/boot/grub/grub.cfg.bak_20261230`），并写入 `/home/glf/.config/monitors.xml`（1920x1080@60.000）；先在 4GB 最终固件 `a4f2d1...` 上重启验证 primary plane 1920x1080、Wayland active、hang 计数 0，PASS。
  - 刷入 1GB 修复后固件 `verify_hashfix_20261229/1gb/fip.bin`（MD5 `8d37e8a5b832a73f363ea1f40252cf50`），测试结果目录 `/home/se/proj/arise2/soc_fw/4k_matrix_20261229/low_1gb_omc1_hashfix_1080p/`。
- 结果：**FAIL，1GB 在 1080p 下仍无法进入桌面**。
  - 启动后 DRM `connected/enabled`、fbcon/primary plane 为 `1920x1080`、`MemTotal=373284 kB`、`hang detect` 等计数为 0（无 GPU hang）。
  - 串口/持久化 journal（`journalctl -b -1`）显示：`org.gnome.Shell@wayland.service` 启动时 gnome-shell 长时间卡在服务激活/启动阶段，10:01:34 启动，10:03:04 systemd 报 `start operation timed out. Terminating.`，10:03:09 以 SIGKILL 杀死 `gnome-shell`，`Failed to start org.gnome.Shell@wayland.service`；随后 GDM 回退 X11（`gdm-x-session[983]`，1920x1080），但 `org.gnome.Shell@x11.service` 同样在 10:04:50 timeout 被 SIGKILL，系统随后处于高负载/SSH banner 超时、串口命令无输出状态。
  - 4K 下 1GB 同样是内存压力导致 Wayland/X11 shell 无法完成启动；1080p 减少 framebuffer 内存后仍无法满足 GNOME 默认服务（tracker/evolution/vfs/goa 等）启动内存与超时要求。结论：1GB 低容量默认 GNOME 桌面对 1080p/4K 均不可用，桌面配置最低要求 2GB。
- 测试结束后已将屏幕恢复为 **4K** 并恢复最终 4GB OMC1 固件 `a4f2d1c086d8fe00b2d3d042d730de12`：从 `/boot/grub/grub.cfg.bak_20261230` 还原 `grub.cfg`（移除 `video=HDMI-A-1:1920x1080@60`）、删除 `/home/glf/.config/monitors.xml` 后重启，并清理临时备份；回读 `boot0/1` MD5 一致，4K 桌面检查 PASS（Wayland active、primary plane 3840x2160 `gnome-shell`、hang=0）。


---

## 10. 容量与 Channel 运行时配置改造方案（2026-12-30 已按阶段 0/1 + 阶段 2 的 1ch OMC 子集实现，见第 11 节）

> 目标：同一板型/同一 DRAM 类型固件通过替换 timing table 运行时配置容量与 channel，不再为每个 `TARGET_DDRSIZE`/`DDR_TWO_CHANNEL`/`DDR_DEFAULT_CH` 组合预编译固件。
> 当前状态（2026-12-30）：已实现并板测：**channel 数量仍按固件编译期固定**（1ch/2ch 独立固件），同一固件运行时容量与 1ch OMC0/OMC1 切换已通过；LP4/LP5 同固件（阶段 3）未实现。本节保留原始设计与范围分析，**实际实现、验证结果与风险见第 11 节**。

### 10.1 现状与主要阻塞点

1. **timing table / `orbit_config` 不是自描述格式**
   - `orbit_config` 前缀从 `0x800` 开始，大小随 `DDR_TWO_CHANNEL` 变化：1ch 前缀 388 B（`NUM_OF_OMC/NUM_OF_PHY=2`），2ch 前缀 436 B（=4）；完整 C 结构 1ch 3144 B / 2ch 5944 B（含 `prbs_result/train_result` 尾段，镜像只存前缀含 28B ODT 覆盖尾部）。
   - LP4/LP5 的 timing entry 格式、`orbit_config` 字段也不同（LP5 多 MR/LP5 专属字段；`ORBIT_ECC` 也会改变偏移）。
   - 当前没有统一的 magic/version/header_size/payload_size/CRC，也没有显式的 `channels`/`active_omc_mask`/`total_size_mb` 字段；`two_channel` 只是编译期结构布局开关，不是 blob 内字段。
2. **SCP 大量编译期分支**
   - `scp_ramfw/config_cmn600.c` 静态 `snf_table`、`module/cmn600/src/mod_cmn600.c` 的 `#if DDR_TWO_CHANNEL`/`DDR_RM_TYPE` hash mask。
   - `arise2_omc`/`arise2_phy_v9r8` 的 `NUM_OF_OMC/NUM_OF_PHY`、数组/循环、`sphy_v9r8_functions.c` 中 `#if DDR_TWO_CHANNEL`。
   - `mod_arise2_omc.c::vmem_hash_remap_setup()` 与 `mod_arise2_misc_setting_ram.c` 中 VMM/VMEM hash `+0x8/+0xC`、`FB_CHI_ID_CTRL`、`DDR_RM_TYPE` 仍受 `DDR_TWO_CHANNEL/DDR_DEFAULT_CH` 编译期控制。
   - `omc_get_channel()/omc_get_total_size()` 直接返回 `DDR_TWO_CHANNEL/TARGET_DDRSIZE` 宏值；`mod_sw_info.c` 的 `fb_base_addr/fb_size`、protected region 表仍用编译期 `GPU_RESVED_BASE/GPU_RESVED_SIZE`。
3. **容量影响 AP 整机内存布局**
   - `build/arise2/include/arise2_config.h` 由 `TARGET_DDRSIZE` 计算 `DRAM_TOP_END/GPU_RESVED_BASE/VIDEO_PROTECTED_BASE/TZC_DRAM0_BASE/AP_SYSTEM_MEM_*` 等，被 TF-A、OP-TEE、EDK2、U-Boot 共同使用。
   - TF-A: `plat/glenfly/arise2/include/platform_def.h`（`TARGET_DDRSIZE <= 2048`、`NS_IMAGE_OFFSET`/`NS_DRAM0_SIZE`/BL32 地址）、`arise_bl2_setup.c`（DRAM dynamic mmap）、`haps_env_setup.c`（FDT memory）。
   - OP-TEE: `plat-arise2/platform_config.h`、`main.c`（`register_ddr`）、`sw_info/sw_info.c`、`kernel/boot.c`。
   - EDK2: `Arise2.dsc.inc`/`Arise2.fdf`、`generate_dsc_inc.pl`、`RTSMMem.c`、`AcpiPatchDxe/DtPatchDxe/FirmwareDxe/NocCfgDxe`、`BootMaintenanceManagerCustomizedUiSupport.c`、`Arise2-base-template.dtsi`。
   - U-Boot: `arch/arm/mach-glenfly/arise2/arise2.c`、`board/glenfly/arise2/arise2.c`、MMU/reserved-memory。
   - GPU/video reserved、framebuffer 基址及 GFGop/GPU driver 若引用 `GPU_RESVED_BASE` 等宏，也需要改为运行时值。

### 10.2 需要修改的内容

#### A. Timing table v2 / 生成器与工具

涉及：`ddr_timingtable_gen_tool`（`orbit_config.py`、`ddr_config_init.py`、`gen_timing_params`、`gen_ddr_config`、`ddr_config.h.template`、`gui.py`、`ddr_image_tool.py`、`firmware_image.py`、tests/docs）以及 `toolchains/ddr_timingtable_gen_tool/gen_ddr_config`、`build/scp.mk`/`Arise2_soc.mk`。

- 增加自描述表头：`magic/version/header_size/payload_size/CRC`、`dram_type`、`channels(1/2)`、`active_omc_mask`/`omc_channel`、`total_size_mb`、`region_start[]/region_end[]`、`density/num_rank/mixed/dq_width/byte_mode`、每个 rank 的 chip geometry、channel/OMC/PHY 槽位映射。
- 二选一解决结构布局：
  1. **固定最大布局（建议先做）**：始终使用 2ch/4 PHY 最大布局（统一 436 B 前缀 / 固定 offset），1ch 时把未用槽位清零并用 active mask/count 表示；同一份 SCP 固件可解析同一 ABI。
  2. **版本化/TLV 格式**：保留多种 layout（1ch/2ch、LP4/LP5、ECC），由 header/version 选择解析；扩展性好但实现量更大。
- 生成器侧把容量/channel/topology 作为正式输入并在生成前强校验：
  - `total_size_mb` 与 `density × rank × channel × dq_width/mixed` 一致；
  - `region_start/end` 与总容量、channel、2GB 边界/高区规则一致；
  - `channel mode/active OMC` 与地址槽位、`omc_channel`、PHY/OMC base 一致；
  - `dram_t_ck/dfs_lvl_t_ck/timingtable_size` 与 timing entries、rate-map/JEDEC 约束一致。
- `firmware_image.py`/`ddr_image_tool.py` 兼容性检查升级：从“拒绝 `two_channel/omc_channel/regions` 变化”改为校验新 header/CRC/拓扑一致性；允许目标固件声明的运行时拓扑变化，同时拒绝越界/不支持组合。旧表兼容策略需明确。
- 文档/skill/测试（golden/parity/GUI/CLI）同步更新，保留旧格式解析兼容或提供迁移说明。

#### B. SCP 运行时拓扑解析与 OMC/PHY/CMN

涉及 `SCP-firmware`：

- 新增早期 topology 解析模块/公共结构（在 CMN/OMC/misc 初始化之前），从 `EMMC_CM4_DDR_CONG_BASE` 读取表头/orbit config，校验 magic/version/CRC/topology，派生：
  `total_mb/channels/active_omc_mask/num_omc/num_phy/num_region/region_start/end/chip geometry`。
  需确认 AP BL2 在启动 SCP RAM 前已把 timing table relocate 到共享 SRAM（必要时调整 FIP/BL2 顺序或由更早阶段读取）。
- `scp_ramfw/config_cmn600.c`、`module/cmn600/src/mod_cmn600.c`：
  - 静态 `snf_table` 改为运行时生成：2ch→DMC0/DMC1；1ch OMC0→DMC0/DMC0；1ch OMC1→DMC1/DMC1；
  - `RNSAM_HASH_ADDR_MASK`、`DDR_RM_TYPE` 由运行时 channel 推导，去掉 `#if DDR_TWO_CHANNEL` 配置。
- `module/arise2_omc`：
  - `arise2_omc.h`/`ddr_config.h`：`NUM_OF_OMC/NUM_OF_PHY` 改为最大常量 + 运行时 active count；统一槽位约定；
  - `mod_arise2_omc.c`：`vmem_hash_remap_setup()` 按运行时 channel/OMC 写 `VMEM_HASH +0x8/+0xC`、`DDR_RM_TYPE`；`omc_get_channel()/omc_get_total_size()` 由 orbit/topology 计算；rank/chip/channel 信息从 config 读取；
  - `orbit_init.c`/`orbit_raw_functions.c`：去掉 `#if DDR_TWO_CHANNEL` 及固定 `NUM_OF_OMC/NUM_OF_PHY` 循环，按 active mask/count 操作 OMC0/OMC1；
  - `mod_arise2_misc_setting_ram.c`：`FB_CHI_ID_CTRL`、`VMM_HASH +0x8/+0xC`、`DDR_RM_TYPE` 改为运行时；并保证在 topology 解析之后执行；
  - `arise2_phy_v9r8/src/sphy_v9r8_functions.c`（及 PHY module）：`[NUM_OF_PHY]` 静态数组改最大 4，所有 PHY 循环/CBT/skew/CA training 按运行时 active PHY count/槽位；
  - `arise2_sw_info/src/mod_sw_info.c`：返回实际 channel_size/channel_num/total_mem_size；`fb_base_addr/fb_size`、protected region 按实际 DRAM top 计算；扩展/确认数据位宽（>4GB/高区地址）；向 AP 输出统一的运行时内存布局描述符（见 10.4）。
- `system_mmap.h`/`arise2_config.h` 中 SCP 自身固定的 SRAM/log/PSTORE/TZC/shared 区域改为与容量无关的安全低地址公共布局或运行时计算。

#### C. AP 启动链运行时内存图与 handoff

核心：**SCP DDR 初始化完成后写入固定 SRAM/SDS 的版本化运行时布局描述符（magic/version/CRC、channel/OMC mask、total_mb、region[]、实际 top、GPU/video/TZC/secure carveout 等）；TF-A/OP-TEE/EDK2/U-Boot 读取同一份描述符，不再各自用 `TARGET_DDRSIZE` 宏推算。**

- TF-A：
  - `plat_arise_bl2_handle_scp_bl2()` 已在 `arise_scp_boot_ready()` 后做 `mmap_add_dynamic_region(NS_DRAM0_BASE, ...)`，在此接入描述符解析并动态映射 DRAM0/DRAM1；
  - `platform_def.h` 移除 `TARGET_DDRSIZE <= 2048` 分支，`NS_IMAGE_OFFSET`/BL32 secure 区改为所有容量可用的固定低地址或运行时选择；
  - `arise_bl2_setup.c` 的 `#if TARGET_DDRSIZE > ...`、`haps_env_setup.c` FDT `/memory` 改运行时；
  - `platform.mk` 不再用 `TARGET_DDRSIZE` 决定布局。
- OP-TEE：
  - `platform_config.h`/`main.c`：`register_ddr()` 按描述符注册实际 DRAM0/DRAM1，去掉 `TARGET_DDRSIZE > 2048` 分支；
  - `sw_info/sw_info.c`、`kernel/boot.c`：容量/channel/region 运行时；空区域跳过；secure RAM/TZC 区间按运行时 top。
- EDK2：
  - `build/edk2.mk`/`generate_dsc_inc.pl`/`Arise2.dsc.inc`/`Arise2.fdf`：移除 per-capacity `TARGET_DDRSIZE`/`DDR_TWO_CHANNEL` PCD/编译宏；FD/FV base 固定到 1GB 也存在且空闲的公共低地址（如 `0x88000000` 窗口）；
  - `RTSMMem.c`：SystemMemory、GPU reserved（可能位于 SystemMemory 外）、resource HOB 按描述符动态生成；
  - `AcpiPatchDxe/DtPatchDxe/FirmwareDxe/NocCfgDxe`、`BootMaintenanceManagerCustomizedUiSupport.c`、`Arise2-base-template.dtsi`：memory/reserved-memory/GPU/video/TZC/NOC 地址运行时 patch；`PcdSystemMemory*` 运行时设置；GFGop framebuffer 从运行时 `GPU_RESVED_BASE` 获取。
- U-Boot：
  - `arch/arm/mach-glenfly/arise2/arise2.c`、`board/glenfly/arise2/arise2.c`、`arch/arm/mach-glenfly/board.c`：删除 `#if TARGET_DDRSIZE > 2048` 与编译期 `TARGET_DDR_SIZE`；MMU/memory/reserved-memory 从描述符/DT 动态生成，GPU/video reserved 动态 patch。
- GPU/显示/OS：
  - 运行时 GPU/video reserved 基址随容量移动；DT/ACPI/EFI memory map 必须正确暴露实际容量和 reserved 区间；
  - GFGop、`arise2_gpu`/`gfx_drv`、GPU firmware/驱动如硬编码 `GPU_RESVED_BASE`/size 或 `VENG_FB_BASE`，需改为从 DT/ACPI/SwInfo 读取；
  - 固定启动/安全/共享区放在所有支持容量都存在的公共低地址窗口，容量相关 GPU/video/TZC 从运行时 DRAM top 动态切出。

#### D. 构建系统

- `build/Arise2_soc.mk`/`Arise2_soc.mk`、`build/arise2/include/arise2_config.h`、`scp.mk`/`edk2.mk`/`optee.mk`/`uboot.mk`：
  - 不再为“每个容量 × 每个 channel”编一套固件；编译期只保留 `DRAM_TYPE`（LP4/LP5 可先二选一固件）、板型、SoC 固定地址/最大能力上限、最低公共安全布局；
  - `TARGET_DDRSIZE`/`DDR_TWO_CHANNEL`/`DDR_DEFAULT_CH` 不再传播为整机布局宏；默认 timing 生成仍可用拓扑参数作默认/校验；
  - 保留最低 1024MB 校验（512MB 拒绝）和固件声明的支持能力矩阵。

### 10.3 分阶段实施建议

- **阶段 0：冻结 timing table v2 与运行时描述符契约**
  - header/version/CRC/字段与 bit 宽、固定最大布局或 TLV 方案、1ch/2ch/LP4/LP5/ECC 兼容策略；
  - 生成器/GUI/工具校验/文档同步；定义 SCP→AP 描述符格式与位置。
- **阶段 1：运行时容量（channel 可先编译期固定）**
  - SCP 解析表并计算实际容量/region，写运行时描述符/SwInfo；
  - TF-A/OP-TEE/EDK2/U-Boot 按描述符建立动态内存图；固定启动/安全布局使用公共低地址；
  - 支持同一 channel 固件内不同容量（含 1GB/2GB 的低区-only 与 4GB+ 的低+高区拓扑），板测启动、内存压测、4K/1080p、重启/S3/DFS。
- **阶段 2：同一固件支持运行时 channel（1ch OMC0/1ch OMC1/2ch）**
  - 统一 1ch/2ch orbit/table layout；
  - SCP CMN600/OMC/PHY/hash/VMM/PHY training/SwInfo 全部运行时化；
  - 重点验证 OMC0/OMC1 路由、hash remap 复位恢复、PHY 数量、GPU 4K、冷/热启动/S3、4K 无 hang。
- **阶段 3（可选）：同一固件支持 LP4/LP5（及 ECC）**
  - 表头携带 dram_type/entry_format/version，固件同时包含两套 timing entry/orbit 解析与 PHY/memcfg 参数；改动最大，按需再做。

### 10.4 如果只需要灵活修改容量，是否完成阶段 1 即可

**是，但前提是阶段 0 也要完成（阶段 0 是阶段 1 的表格式/契约基础，不能跳过）。**

仅容量灵活配置（channel 仍按固件固定）的目标边界：

- 仍然允许多个固件版本，但每个版本固定一种 channel/OMC 模式与 DRAM 类型（如 `1ch OMC1 LP5` 固件、`2ch LP5` 固件），同一固件内通过替换 timing table 配置不同容量（例如 1GB/2GB/4GB，或 2ch 的对应容量档，支持范围由固件能力矩阵声明）。
- 阶段 1 可保留当前 1ch/2ch 各自的 orbit 结构布局，不必先做阶段 2 的统一最大布局；但 timing table 仍需 v2 头/版本/CRC、容量/region/chip geometry 元数据，并强制校验 `channels/omc_channel` 与当前固件编译期 channel 模式一致（不匹配拒绝）。
- 必须完成：
  1. 工具/生成器容量与 region 元数据及校验（10.2A，按固定 channel layout 简化版）；
  2. SCP 运行时容量/region/SwInfo/内存布局描述符输出（10.2B 中容量相关部分；channel 可继续固定，CMN 静态路由/OMC 数量不用改成运行时）；
  3. AP 整链动态内存图：TF-A + OP-TEE + EDK2 + U-Boot 读取描述符，GPU/video/TZC/DT/ACPI/EFI 按实际容量 top 动态生成（10.2C）；固定 FD/FV/BL32/共享区放公共低地址窗口（10.2D）；
  4. 至少覆盖跨 `<=2GB` 与 `>2GB` 的容量边界（单低区 vs 低区+高区）测试，以及 1GB（floor）、2GB、4GB/8GB 及错误表拒绝测试。
- **阶段 1 不够的情况**：
  - 想在同一固件运行 `1ch OMC0/OMC1/2ch` 互相切换 → 需要阶段 2（表布局统一 + SCP CMN/OMC/PHY/hash 运行时化）；
  - 想同一固件同时支持 LP4/LP5/ECC → 需要阶段 3；
  - 想支持超出固件能力上限/硬件寻址/板级拓扑的容量 → 不能仅靠表配置，需重新编译或改板；
  - 固定启动/安全区若仍依赖旧 `>=4GB` 高地址或 1GB 不存在的地址，阶段 1 也不可用，必须先改成公共低地址+动态 top。
- 已知限制不变：最低支持 1024MB；512MB 构建/配置拒绝；1GB 在 4K/1080p 下默认 GNOME 桌面不可用（373MB `MemTotal` 内存限制，与运行时配置机制无关），4K 桌面仍需 >=2GB。

### 10.5 风险与验证重点

- **表 ABI/布局漂移**：`DDR_TWO_CHANNEL`、`DRAM_TYPE`、`ORBIT_ECC` 都会改变字段偏移；必须用 header/version/固定最大布局或 TLV，并加 magic/CRC 防止误解析。
- **AP/SCP 描述符一致性**：所有组件必须读同一份描述符；验证 `SwInfo`/DT/ACPI/EFI/`/proc/iomem`/TZC/GPU reserved 无重叠、无越界；检查 `SwInfo` 字段位宽是否足够 >4GB 地址/容量。
- **启动时序**：确认 timing table 在 SCP 启动前已 relocate 到共享 SRAM；TF-A BL2 等 `arise_scp_boot_ready()` 后再映射动态 DRAM；避免 BL2/OP-TEE/FV 加载到 1GB 不可用地址。
- **S3/warm reboot/DFS**：`vmem_hash_remap_setup()` 等复位后 re-assert 逻辑必须使用同一运行时 topology；验证冷/热启动、S3 resume、DFS 与 GPU 4K/1080p（无 hang）。
- **工具语义校验**：字段兼容仍不等于完整语义合法；需校验 timing entries 与 `dram_t_ck/dfs_lvl_t_ck/timingtable_size`、rate-map/JEDEC、region/chip 一致性，并保留当前离线 FWU 实板测试流程。
- **验证矩阵**：同一固件 × 容量（1G/2G/4G/8G）× channel（阶段1固定/阶段2 1ch OMC0/OMC1/2ch）× 正向/错误表（CRC/版本/容量不一致/通道不匹配/region 越界）→ 启动、SwInfo、内存压力、4K/1080p、S3、重启；保存日志与固件 MD5。

---

## 11. 运行时容量 / 1ch OMC 切换实现与全量板测报告（2026-12-30）

### 11.1 实现范围与设计结论

本轮完成 **阶段 0/1 + 阶段 2 的 1ch OMC 子集**：

- **编译期固定**：channel 数量（`DDR_TWO_CHANNEL=0/1`，1ch/2ch 独立固件）、DRAM 类型（LP5/LP4）；`TARGET_DDRSIZE` 作为固件支持容量能力上限（默认拓扑推导）；1ch 的 `DDR_DEFAULT_CH` 仅作为默认生成 timing table 与 fallback 的默认 OMC。
- **运行时配置**：
  - 1ch 固件内由 timing table 的 `orbit_config.omc_channel` 运行时选择 OMC0/OMC1；
  - 由 timing table 的 `num_of_region/region_start[]/region_end[]` 运行时决定实际容量（最低 1024MB，最高 `min(芯片 geometry, TARGET_DDRSIZE)`）；
  - 2ch 固件的 timing table 地址按 /2 编码（`omc_channel` 必须为 2），容量由 region 长度 ×2 计算；
  - 无效表（容量 <1024MB、超过 geometry/上限、OMC/channel 非法、region 不对齐/不匹配、chip geometry 非法等）在 SCP `arise2_omc_init` 返回 `FWK_E_DATA` 拒绝启动；非 Chip 平台（HAPS/QT/QEMU）保留编译期 fallback。
- **固定公共低地址布局（所有容量 >=1GB 统一）**：
  - GPU 保留窗口 `0xA0000000..0xC0000000`（512MB；video protected `0xB6800000..0xC0000000` 152MB；配置 GPU reserved 大小 152..512MB 时基址在窗口内 top-anchored `0xA0000000 + 512MB - GpuReservedSize`）；
  - TZC `0x9E000000..0xA0000000`；BL33/FD `0x88000000`；kernel `0x92000000`；ramdisk `0x8A000000`；
  - Range A：`0x83000000..0x9DA5F000`（始终存在）；
  - Range B：`0xC0000000..` 向上 `min(total-1024, 1024) MB`（total=2/4/8GB 为 1GB；1GB 无）；
  - Range C：`0x880000000..` 向上 `max(total-2048, 0) MB`（4GB 为 2GB，8GB 为 6GB；<=2GB 无）。
- **跨组件实现**：
  - **SCP-firmware**：新增 `product/arise2/include/arise2_ddr_runtime.h` 与 `product/arise2/src/arise2_ddr_runtime.c`，从 `EMMC_CM4_DDR_CONG_BASE` 读取 orbit 配置并校验，派生 `total_mb/geometry_mb/omc_channel/num_region`；运行时更新 `arise2_cmn_snf_table`（1ch OMC0→DMC0/DMC0，OMC1→DMC1/DMC1，2ch→DMC0/DMC1）；`mod_arise2_omc.c` 的 hash/remap/VMM、`omc_get_channel/total_size` 与启动日志改用运行时值；`mod_arise2_misc_setting_ram.c` 的 `VMM_HASH+0xC` 按运行时 OMC 选择；SwInfo 通过既有 `omc_get_*` 输出实际容量与 channel size。
  - **build**：`arise2_config.h` 改为通用固定布局宏（`ARISE2_LOW_DDR_LAYOUT=1`、`ARISE2_RUNTIME_DDR_LAYOUT=1`、`ARISE2_DRAM_RANGE_MID_BASE=0xC0000000`、固定 GPU/TZC/DT memory fallback），去除按容量切换 FD/kernel/ramdisk 地址；`Arise2_soc.mk`/`edk2.mk` 固定 kernel/ramdisk/FD 地址并保留最低 1024MB 守卫。
  - **TF-A**：`platform_def.h` 固定 `NS_IMAGE_OFFSET=0x88000000`；`arise_bl2_setup.c` 读取 SwInfo total_mb 并动态 mmap Range B/C（固定映射 Range A `NS_DRAM0`），日志输出 `BL2: SCP_BL2 transferred to SCP (DDR <N> MB)`。
  - **OP-TEE**：`main.c` 注册固定 Range A 与 B/C 占位；`boot.c` 按 SwInfo `total_mb` 重写 B/C 大小并丢弃 0 项；`sw_info.c/h` 增加 magic 校验与 `get_total_memory_mb()`；`platform_config.h` 的 `DRAM0_TOP` 改为固定 `AP_TZC_DRAM_BASE-1`。
  - **EDK2**：新增 `Silicon/Glenfly/Arise2/Include/Platform/Arise2DdrInfo.h`（读 SwInfo、计算 Range B/C 与 GPU top-anchored base）；`RTSMMem.c` 按运行时发布 Range B/C 映射/资源 HOB，并固定 GPU 窗口映射+reserved HOB；`AcpiPatchDxe/DtPatchDxe`（新增 `/memory` 节点按 Range A/B/C patch）/`FirmwareDxe/NocCfgDxe/SmbiosPlatformDxe/BootMaintenanceManagerCustomizedUiSupport` 全部改为固定窗口/runtime 范围；`AcpiPatchDxe.inf`/`SmbiosPlatformDxe.inf` 补 IoLib。
  - **U-Boot**：已做源码适配（`include/arise2_ddr_info.h`、动态 `dram_init_banksize`/MMU mem_map/DT reserved-memory、5 个 defconfig 改 `CONFIG_NR_DRAM_BANKS=3`/固定 TEXT_BASE/SP/loadaddr；`include/configs/arise2.h` 同步固定 init RAM/loadaddr）。**因仓库缺少 `Arise2-base-template.dtsi`，本轮未能编译/板测**，列为风险项。
  - **ddr_timingtable_gen_tool**：`firmware_image.py` 兼容性策略改为允许同 channel 下 `omc_channel/num_of_region/region_start/region_end`/density 等运行时变化并校验新表自身 topology（MB 对齐、>=1024、region 与 total/geometry 一致、1ch OMC0/1、2ch OMC=2）；`two_channel/dram_type` mismatch 仍拒绝；`tests/test_firmware_image.py` 更新并新增 1ch/2ch 运行时容量、OMC 非法、512MB 拒绝、channel mismatch 测试（18/18 通过）。
  - **生成器校验**：`toolchains/ddr_timingtable_gen_tool/gen_ddr_config` 增加 `validate_target_ddr_size()`，生成前校验 `target_mb` 必须在 `[1024, 拓扑 geometry]`，超范围报错退出。

### 11.2 构建产物与刷写前提

- 刷写用 `fwu_fip.bin` 全程使用已知良好版本：
  `/home/se/proj/arise2/soc_fw/fw_1ch_4gb_20261229/fwu_fip.bin`，MD5 `7dc2a0d2d838c0e3b0d163b388cdbf6a`。
- 全量板测（构建 A）固件基线：
  - 1ch 4GB 固件：`DDR_TWO_CHANNEL=0 DDR_DEFAULT_CH=1 TARGET_DDRSIZE=4096`，`fip.bin` MD5 `e4fbd80f05db0e7e4582fefa76c7a9c6`，内建 4GB OMC1 timing table MD5 `9bb7b6196c254d719465d9b876cdf9c5`（日志 `4gb_o1_base/build.log`）。
  - 2ch 8GB 固件：`DDR_TWO_CHANNEL=1 DDR_DEFAULT_CH=2 TARGET_DDRSIZE=8192`，`fip.bin` MD5 `b8b746191231a57dd38c2360907c53d8`，内建 8GB 2ch timing table MD5 `b7ca0c95a560a959a6d3a488da34738f`（日志 `2ch_8gb_default/build.log`）。
  - 所有 runtime 替换 FIP 仅修改 timing table 4KiB 槽内字节，`ddr_image_tool.py replace` 报告 `changed_bytes` 8..17 字节，工具确认未改动 timing slot 之外字节。
- 最终源码重编（构建 B，含非 Chip fallback 修复）：
  - 1ch `fip.bin` MD5 `a9102c74252bf9962155ed5107847bd0`；
  - 2ch `fip.bin` MD5 `3efef40dcd1d849c5188c124c077bb29`；
  - timing table 内容与构建 A 字节一致；FIP MD5 变化来自 SCP/TF-A 构建时间戳与仅非 Chip 分支代码变化。最终构建 B 的 smoke 结果见 11.4。
- 构建环境备注（非产品代码）：本机以原生 host 构建，需 `python3-pyelftools`、重建匹配 glibc 2.31/OpenSSL 1.1 的 BaseTools/ACPICA/efuse/boot_config，`trusted-firmware-a/tools/cert_create/src/key.c` 临时 OpenSSL 1.1 keygen 兼容补丁；`make -C build arm-tf arm-tf-fwu BL33_DEPS= PACK_DEPS=` 跳过需 sudo mount 的 ramdisk target，EDK2 目标先单独 `make edk2` 并用 mtools 手工生成 8MB `ramdisk.img`、复制 `ARISE2.fd` 为 `bl33.bin`。

### 11.3 板载测试方法

- 板卡：Arise2-20A3 chip 平台，物理 1ch 4GB LPDDR5（2ch 固件访问两通道可识别 8GB），6000MT/s，4K 显示器。
- 地址：`root@192.168.1.123`，SSH key `/home/se/.ssh/arise2-display-key`；串口 `/dev/ttyACM0`(AP)、`/dev/ttyACM1`(SCP)。
- 每个正向 case 使用 `scripts/flash_case.sh <case> <dir>` 刷写并抓 AP/SCP 串口日志；验证 SCP `[DDR_RT] table accepted`、`[DMC] runtime`、AP BL2 `(DDR N MB)`、Linux `MemTotal`、`/proc/iomem`、`boot0/1` MD5、devfreq；用 `board_4k_check.sh` 判定 4K Wayland/DRM/主 plane/GPU hang 计数；用 `run_board_memtest.sh` 运行 `highmem_probe`、`soc_memstress`、`stress-ng`（所有 memtest case 均 `HIGHMEM_RC=0`、`MEMSTRESS_RC=0`、`STRESSNG_RC=0`）；关键 case 做 `sync; reboot` 重启持久性验证。
- 负向 case 用 `ddr_image_tool.py replace --allow-incompatible` 注入非法表（工具报告记录 validator 错误），刷写后观察 SCP 拒绝日志与 AP BL2 超时；随后用 J-Link magic（`scripts`/skill 中命令）恢复 fastboot 再刷下一 case。全部负向测试后已恢复板卡。

### 11.4 正向板测结果（构建 A 全量矩阵）

所有行 `boot0=1=最终 FIP MD5`（已回读确认），SCP 日志均含 `[DDR_RT] table accepted` 与 `[DMC] runtime`，AP 日志均含对应 `BL2: SCP_BL2 transferred to SCP (DDR N MB)`。日志路径均在 `/home/se/proj/arise2/soc_fw/runtime_rt_20261230/<case>/`。

| case | 模式/容量 | 替换 timing table MD5 | 最终 FIP MD5 | SCP runtime（total / geometry） | BL2 DDR | Linux MemTotal | 4K 桌面 | 内存测试/重启 | 结果 |
|---|---|---|---|---|---|---|---|---|---|
| `4gb_o1_base` | 1ch OMC1 4096MB | 9bb7b6196c254d719465d9b876cdf9c5（内建） | e4fbd80f05db0e7e4582fefa76c7a9c6 | 1ch OMC1 4096/4096 | 4096 | 3394088 kB | PASS（Wayland，gnome-shell 3840x2160，hang=0） | probe 1024MB: low 53760/high 208384/other 0；memstress 1024 PASS；stress-ng PASS；reboot PASS | PASS |
| `4gb_o0` | 1ch OMC0 4096MB | 5c5e52f6517d12a91d03a5140c443166 | bedaa77f4bd326c49afc905a1dcbd488 | 1ch OMC0 4096/4096 | 4096 | 3394088 kB | PASS（Wayland 3840x2160，hang=0） | boot0/1 一致 | PASS |
| `2gb_o1` | 1ch OMC1 2048MB | b0c73cfd760b836ef545a9d61897a717 | 7510cdd4e718e32a71e138e28bd02e17 | 1ch OMC1 2048/4096 | 2048 | 1401120 kB | PASS（Wayland 3840x2160，hang=0） | probe 512MB: low 131072/other 0；memstress 256 PASS；stress-ng PASS；reboot PASS | PASS |
| `2gb_o0` | 1ch OMC0 2048MB | 1e12c303c019f1a42c09d9c0693a9548 | 032f5641bda7b044bcb036f4a65be335 | 1ch OMC0 2048/4096 | 2048 | 1401120 kB | PASS（Wayland 3840x2160，hang=0） | boot0/1 一致 | PASS |
| `1gb_o1` | 1ch OMC1 1024MB | 9c0b547cb1376f0a909615b71129cc2a | 90af2d054466107e4c2a35c3fba0744e | 1ch OMC1 1024/4096 | 1024 | 373284 kB | FAIL（预期：Wayland OOM 重启循环；后续 X11 fallback 曾出 3840x2160 但 shell owner 超时；hang 计数全 0） | probe 128MB: low 32768/other 0；memstress 128 PASS；stress-ng PASS | FAIL（资源限制，非配置错误） |
| `1gb_o0` | 1ch OMC0 1024MB | c0429a2849832fd105546c086c43ae1c | 2bc9b962c62ae739bccb57f9335201b4 | 1ch OMC0 1024/4096 | 1024 | 373284 kB | FAIL（预期：DRM disabled/OOM 同上；hang 计数 0） | probe 128MB: low 32768/other 0；memstress 128 PASS；stress-ng PASS | FAIL（资源限制，非配置错误） |
| `2ch_8gb_default` | 2ch OMC2 8192MB | b7ca0c95a560a959a6d3a488da34738f（内建） | b8b746191231a57dd38c2360907c53d8 | 2ch OMC2 8192/8192 | 8192 | 7508504 kB | PASS（Wayland 3840x2160，hang=0） | probe 4096MB: low 0/high 1048576/other 0（phys 0x895c00000..0x9e23ff000）；memstress 2048 PASS；stress-ng 2×512M PASS；reboot PASS | PASS |
| `2ch_4gb` | 2ch OMC2 4096MB | f452bfa7b930865d5b4c7d035b8f918f | 74e5411b8a47cb981e0821a6a8c7b8cb | 2ch OMC2 4096/8192 | 4096 | 3394088 kB | PASS（Wayland 3840x2160，hang=0） | probe 2048MB: low 316928/high 207360/other 0（0x83000000..0x8fafff000）；memstress 1024 PASS；stress-ng PASS | PASS |
| `2ch_2gb` | 2ch OMC2 2048MB | ed9f53669d2652f442475c5c80f69e28 | e9e50224fa181a7530da1835ac8c0a50 | 2ch OMC2 2048/8192 | 2048 | 1401120 kB | PASS（Wayland 3840x2160，hang=0） | probe 512MB: low 131072/other 0（0x87c00000..0xffd0b000）；memstress 256 PASS；stress-ng PASS；reboot PASS | PASS |

**最终源码构建 B 的 smoke 验证**（日志在 `final_build_check/`）：

| case | FIP MD5 | 结果 |
|---|---|---|
| `1ch_default` | a9102c74252bf9962155ed5107847bd0 | SCP `1ch OMC1 total=4096 geometry=4096`；BL2 4096；MemTotal 3394088；4K PASS；Range A+B+C 正确；boot0/1 一致 |
| `1ch_2gb_o0` | de95f0129914a2b9f4187e2506f6304e | 对构建 B 基线替换 2GB OMC0 表：SCP `1ch OMC0 total=2048 geometry=4096`；BL2 2048；MemTotal 1401120；4K PASS；boot0/1 一致 |
| `1ch_neg512` | c88d55aa0ac28ae96a6f6c8115eb1100 | 注入 512MB 非法表：validator `capacity too small: 512 MB`；SCP `[DDR_RT] invalid timing table (region/geometry mismatch), reject`；AP BL2 20s 超时 |
| `2ch_default` | 3efef40dcd1d849c5188c124c077bb29 | SCP `2ch OMC2 total=8192 geometry=8192`；BL2 8192；MemTotal 7508504；4K PASS；Range A+B+C 正确；boot0/1 一致 |
| `2ch_2gb` | 0834b7edebc544f4ab501fe83c04f10e | 对构建 B 基线替换 2GB 2ch 表：SCP `2ch OMC2 total=2048 geometry=8192`；BL2 2048；MemTotal 1401120；4K PASS；boot0/1 一致 |

### 11.5 负向/错误表板测结果（构建 A，12/12 全部拒绝）

SCP 对非法表的通用行为：先输出 `SCP-firmware 08.20.01.01-qt1-9-g4bb35094-dirty ...` 与 `[DDR_RT] invalid timing table (<reason>), reject`，随后 SCP 触发 `USAGE FAULT occured at 0x4217664/0x4217894` / `Undefined instruction`，AP BL2 输出 `ERROR: Timeout of 20000 ms expired waiting for SCP RAM Ready flag`，Linux 无法启动，板卡需 J-Link 恢复。负向日志在 `negatives_1ch/`、`negatives_2ch/`。

| 组/用例 | 注入内容/validator 错误 | FIP MD5 | SCP reject reason | AP 结果 |
|---|---|---|---|---|
| 1ch `neg_1ch_region_bad` | high region end -1 字节；`region capacity is not MB-aligned: 4294967295 bytes` | afde6dbbefd40160fadf538420b97a1a | region/geometry mismatch | BL2 20s timeout |
| 1ch `neg_1ch_512mb` | 1 region 512MB；`capacity too small: 512 MB (minimum supported is 1024 MB)` | c057c1dc7c283ef12c54ab20a4a8a04b | region/geometry mismatch | BL2 20s timeout |
| 1ch `neg_1ch_8gb` | 8GB regions on 4GB firmware；`capacity 8192 MB exceeds chip geometry 4096 MB` | f634900abac1c471fea8da86cb236970 | capacity out of supported range | BL2 20s timeout |
| 1ch `neg_1ch_omc2` | `omc_channel=2`；`invalid 1-channel omc_channel: 2 (expected 0 or 1)` | 7d6d36f430724993c1423e862b17efe3 | channel mode mismatch | BL2 20s timeout |
| 1ch `neg_1ch_chip_geom` | `chip[0].size` 16→8；`capacity 4096 MB exceeds chip geometry 2048 MB` | b7722c634c03b9a1867d31be7d4977bd | capacity out of supported range | BL2 20s timeout |
| 1ch `neg_1ch_2ch_table` | 注入 2ch 4GB 表；`two_channel mismatch: old=False new=True` | 4253cb1a86397f58986d53790851809c | invalid rank count（1ch/2ch orbit 布局不同导致 rank 字段先不合法；仍拒绝） | BL2 20s timeout |
| 2ch `neg_2ch_512mb` | 2ch 512MB regions；`capacity too small: 512 MB (minimum supported is 1024 MB)` | 3e0ba93aaf87ae762a840537a20473be | region/geometry mismatch | BL2 20s timeout |
| 2ch `neg_2ch_16gb` | 2ch 16GB regions；`capacity 16384 MB exceeds chip geometry 8192 MB` | 2a09c1dd6e557f95d489ebe350589558 | capacity out of supported range | BL2 20s timeout |
| 2ch `neg_2ch_omc0` | `omc_channel=0`；`invalid 2-channel omc_channel: 0 (expected 2)` | bcd1c8d0add83ad2cd3f7efe31e65ec7 | channel mode mismatch | BL2 20s timeout |
| 2ch `neg_2ch_region_bad` | high region end -1；`region capacity is not MB-aligned: 8589934590 bytes` | da3235ccb38b45ba96cd488ee8ed5a5d | region/geometry mismatch | BL2 20s timeout |
| 2ch `neg_2ch_chip_geom` | chip size 16→8；`capacity 8192 MB exceeds chip geometry 4096 MB` | 984769c91f6ed45e27182d9229afd4ac | capacity out of supported range | BL2 20s timeout |
| 2ch `neg_2ch_1ch_table` | 注入 1ch 表；`two_channel mismatch: old=True new=False` | ffb07574b5a91bd5bb1f21766e8ab81f | channel mode mismatch | BL2 20s timeout |

### 11.6 SwInfo 与内存布局观测

- SwInfo（`0x583E0000`，`Magic=0x41524459`，`Version=0x1010005`）实测：
  - 1ch 1GB：`ChannelNum=0x1`、`ChannelSize=0x400`、`TotalMemSize=0x400`（1024MB）；
  - 1ch 2GB：`ChannelNum=0x1`、`ChannelSize=0x800`、`TotalMemSize=0x800`（2048MB）；
  - 1ch 4GB：`ChannelNum=0x1`、`ChannelSize=0x1000`、`TotalMemSize=0x1000`（4096MB）；
  - 2ch 8GB：`ChannelNum=0x2`、`ChannelSize=0x1000`、`TotalMemSize=0x2000`（8192MB）；
  - 所有正向 case `DdrTypeIdx=0x4`、`DdrFreqIdx=0xf`、`UmaMode=0x1`、devfreq `6000000000`。
- `/proc/iomem` System RAM/保留区实测：
  - 1GB：Range A `0x83000000..0x9da5efff`（含 reserved 空洞）；GPU 窗口 `0xa0000000..0xbfffffff : GLF3D05:00` 且子项 `reserved`；无 Range B/C；
  - 2GB：Range A + Range B `0xc0000000..0xffffffff`；无 Range C；
  - 4GB：Range A + Range B + Range C `0x880000000..0x8ffffffff`；
  - 8GB：Range A + Range B + Range C `0x880000000..0x9ffffffff`；
  - 1ch 4GB 下 `highmem_probe 1024MB` 命中 low/high 两区（low 53760 页、high 208384 页、other=0）；2ch 4GB 下 `probe 2048MB` 命中 low 316928 页 + high 207360 页、other=0；2ch 8GB 下 `probe 4096MB` 全部位于 high 区（0x895c00000..0x9e23ff000）、other=0，证明 Range B/C 及高区可访问且无越界。
- 1GB 限制分析：默认固定 512MB GPU 保留窗口 + TZC/安全固件等保留后 Linux 仅见 `MemTotal=373284 kB`（约 364MB）。GNOME Wayland 4K 桌面启动因内存不足/OOM 超时失败，但 DRM 检测到 connected、X11 fallback 曾建立 3840x2160 CRTC、无 GPU hang/reset（hang/only_reset/noc_hang/reset_timeout 全 0），内存压力测试通过；这是 1GB 固定布局的容量限制，不是运行时配置/固件错误。2GB 及以上 4K Wayland 桌面 PASS。

### 11.7 分析与回归结论

1. **同一固件运行时切 OMC/容量已验证**：1ch 基线 `e4fbd80f...` 仅替换 timing table 即可在 OMC1/OMC0 × 4096/2048/1024MB 六种组合启动并输出正确 SCP/BL2/SwInfo/内存布局，工具报告仅 timing slot 内 8..17 字节变化；2ch 基线 `b8b74619...` 在 8192/4096/2048MB 三种容量均 PASS，证明固定低地址布局 + 动态 Range B/C 在所有支持容量下工作。
2. **内存覆盖完整**：1GB/2GB/4GB/8GB 都完成物理地址分类探测与内存 pattern 压测（`other=0`、`bad1=bad2=0`、stress-ng 成功）；1ch 4GB、2ch 4GB 同时验证低区 Range A/B 与高区 Range C；2ch 8GB 验证 6GB 高区；所有关键 case 重启后 `MemTotal`、boot0/1 MD5、4K/wayland 状态保持一致。
3. **工具/生成器一致性**：`python3 -m unittest tests.test_firmware_image -v` 18 项全通过；`tests/` 全量 164 项中 163 通过，唯一失败 `test_gui_matrix.test_original_repo_4k_images_auto_identify` 是环境依赖（`/home/se/git/arise2/out/Arise2-chip/bin` 仍为旧 1ch 4GB 产物，测试断言其 two_channel=True）；生成器 target-size 校验实测：1ch 4096/2ch 8192/2ch 2048 接受，1ch 512、1ch 8192、2ch 16384 拒绝。
4. **最终源码构建 B 与全量构建 A 关系**：构建 B 修复了非 Chip 平台 fallback（原实现误将所有平台 `valid=false`，会导致非 chip 平台拒绝编译期 fallback；Chip 平台代码路径不变），且 SCP/TF-A 构建时间戳变化导致 FIP MD5 变化；已用构建 B 完成 1ch/2ch 默认与 runtime 容量、单负向表 smoke，全部通过。

### 11.8 风险、限制与后续建议

1. **timing table 仍非自描述 ABI**：`orbit_config` 偏移随 `DDR_TWO_CHANNEL`/`DRAM_TYPE`/`ORBIT_ECC` 变化，没有独立 magic/version/header_size/CRC；1ch 固件插入 2ch 表虽被拒绝，但错误原因是 `invalid rank count`（字段错位巧合拒绝），而非明确 `channel mismatch`。后续若扩展 LP4/LP5 同固件、ECC 或统一 1ch/2ch，应增加固定最大布局或版本化 TLV + magic/CRC/显式 channel 字段。
2. **非法表处理不够优雅**：SCP 已明确打印 reject 并阻止启动，但当前因 framework init 失败触发 `USAGE FAULT`（Undefined instruction），AP 端等待 SCP Ready 20s 超时，且无法自动回退/恢复。建议将非法表路径改为 graceful halt/错误码并经 BL2 显式报错，或保留最后一次有效表/进入 recovery；当前恢复需 J-Link 写 fastboot magic。
3. **1GB 默认布局不适合 4K GNOME 桌面**：512MB GPU 固定窗口使 1GB 仅余 373MB MemTotal，Wayland 桌面 OOM；若产品需要 1GB 桌面，需要降低默认 GPU reserved（如 152MB）并同步验证 SwInfo/GOP/内核 GPU 驱动/DT reserved，或明确 1GB 仅支持 headless/console/X11 轻量场景；4K 桌面最低 2GB。
4. **U-Boot 未编译/板测**：仓库缺少现用 `Arise2-base-template.dtsi`，本轮所有实板验证走 EDK2/ACPI 路径；U-Boot 侧动态 banks/MMU/reserved-memory 源码需在模板补齐后重新编译并跑 1GB/2GB/4GB/8GB 启动、内存与 4K 验收。
5. **安全启动/FIP 替换签名**：本轮在 `Bypass Auth` 调试板直接替换 FIP timing table（`fwu_fip.bin` 用已知良好版本），未验证 `EDKSECURE_BOOT=1` 下的签名/证书链与 FWU 验签流程；量产需使用正式签名 FIP/FWU 流程。
6. **GPU reserved 可调大小未全面板测**：本轮仅验证默认 512MB 窗口；EDK2 支持 152..512MB top-anchored base 并同步 ACPI/DT/FirmwareDxe/NocCfg，但 UI 修改 GpuReservedSize 后 GOP/SwInfo/内核 fb 地址一致性未做板测；`mod_sw_info.c` 的 `fb_base_addr/fb_size` 仍是固定 `GPU_RESVED_BASE/GPU_RESVED_SIZE` 宏，需要后续确认。
7. **未覆盖场景**：S3 休眠/唤醒、热复位/DFS 全频率切换下的运行时布局回归、LP4/LP5 同固件、ECC 表、生产签名启动、以及真实 1GB/2GB 物理 DRAM 硬件（当前用 4GB 物理板 + 运行时 region cut 验证）。
8. **构建环境**：OpenSSL 1.1 兼容补丁仅用于本机 `cert_create` 构建；Host 工具链/缓存清理等工作不在产品提交内，构建前需确保本地工具可用。

### 11.9 测试证据与最终板卡状态

- 全部板测产物/日志：`/home/se/proj/arise2/soc_fw/runtime_rt_20261230/`
  - 1ch timing tables：`tables/`（`1gb_o0/o1`、`2gb_o0/o1`、`4gb_o0/o1` 及 `fip_*.bin/json`）；
  - 2ch timing tables：`tables_2ch/`（`2ch_2gb/4gb/8gb.bin` 与 `fip_2ch_*.bin/json`）；
  - 正向 case：`4gb_o1_base/`、`4gb_o0/`、`2gb_o1/`、`2gb_o0/`、`1gb_o1/`、`1gb_o0/`、`2ch_8gb_default/`、`2ch_4gb/`、`2ch_2gb/`（含 `ap_boot.log`/`scp_boot.log`/`4k_check*.log`/`board_info.txt`/`board_memtest.log`/`ap_reboot.log`/`scp_reboot.log`/`replace_report.json`/`build.log`）；
  - 负向 case：`negatives_1ch/`、`negatives_2ch/`（每项含 `fip.bin`、`timing_table.bin`、`report.json`、串口日志）；
  - 最终源码构建 B 验证：`final_build_check/`；
  - 最终恢复板卡日志：`final_restore/`。
- 最终已恢复板卡到稳定 4GB OMC1 固件：
  - `/home/se/proj/arise2/soc_fw/verify_hashfix_20261229/4gb_derived/fip.bin`，MD5 `a4f2d1c086d8fe00b2d3d042d730de12`；
  - `boot0`/`boot1` 回读均为 `a4f2d1c086d8fe00b2d3d042d730de12`；
  - Linux `MemTotal=3394088 kB`、devfreq `6000000000`、Wayland active、gnome-shell 3840x2160、`HANG_DETECT=0`、`NOC_HANG=0`、4K check `RESULT=PASS`；
  - 已清理板端 `/root/verify_tools` 测试工具。

---

## 12. 风险修复续作与 ACPI/DTS 双路径、实际 4K 桌面验证（2026-12-30）

### 12.1 本轮风险修复

1. **显式 32GB 地址空间上限（DRAM0 2GB + DRAM1 30GB = 32768MB）**
   - `build/arise2/include/arise2_config.h` 新增 `ARISE2_DDR0_MAX_MB=2048`、`ARISE2_DDR1_MAX_MB=30720`、`ARISE2_DDR_MAX_MB=32768`；
   - `SCP-firmware` 运行时 `arise2_ddr_runtime.c` 拒绝 `total_bytes > 32768MB`（以及低于 1GB、超过 geometry/`TARGET_DDRSIZE`）；
   - `build/Arise2_soc.mk` 对 `TARGET_DDRSIZE > 32768` 直接 make 报错（实测 `33792` 报错）；
   - `gen_ddr_config` 拒绝 `--target-ddr-size > 32768`（实测 32768MB/48GB geometry 接受，33792MB 拒绝）；
   - `firmware_image.py` 顶层增加 `MAX_RUNTIME_DDR_MB=32768` 并校验（`tests/test_firmware_image.py` 19 项全通过，含 32GB 边界接受、33GB 拒绝）；
   - TF-A `arise_bl2_setup.c`、OP-TEE `sw_info.c`、EDK2 `Arise2DdrInfo.h`、U-Boot `arise2_ddr_info.h` 的 SwInfo 容量读取均增加 `<= ARISE2_DDR_MAX_MB` 校验，非法值回退编译期值/0。
2. **非法表优雅停机（消除 SCP `USAGE FAULT`）**
   - `mod_arise2_omc.c` 在 Chip 平台检测到 `arise2_ddr_runtime_valid()==false` 时不再从 init 返回 `FWK_E_DATA`（framework 的 `fwk_trap()` 会生成 `USAGE FAULT/Undefined instruction`），而是打印 `[DMC] invalid DDR timing table, halting SCP boot` 后 `__DSB()` + `__WFI()` 循环安全停机；
   - AP BL2 仍在 20s 后输出 `ERROR: Timeout of 20000 ms expired waiting for SCP RAM Ready flag`；板卡恢复方式仍为 J-Link fastboot magic；
   - 非 Chip 平台（HAPS/QT/QEMU）仍保留编译期 fallback（`runtime_use_fallback` 在非 chip 分支置 `valid=true`）。
3. **错 channel 表诊断修复**
   - `arise2_ddr_runtime.c` 新增相反 channel 布局探测（基于 `NUM_OF_PHY/NUM_OF_OMC` 导致的固定字段偏移差，且对 LP4/LP5 一致）：1ch 固件收到 2ch 表报 `channel mismatch 2ch>1ch`，2ch 固件收到 1ch 表报 `channel mismatch 1ch>2ch`；不再误报 `invalid rank count`；
   - 同时把原因字符串缩短（如 `capacity out of range`、`channel mismatch 2ch>1ch`），确保 SCP 80 字节日志行完整输出 `, reject` 与后续 halting 日志；
   - 注意仍未引入自描述 header/CRC，布局漂移的根本风险仍在，正式统一 1ch/2ch 或引入 LP4/LP5/ECC 时应升级为固定最大布局/versioned header。
4. **U-Boot 从“仅源码适配”推进到可编译 + DTS 实板启动**
   - U-Boot 仓库补齐缺失的 DTS 与 GOP 资源：`arch/arm/dts/Arise2-20A3.dts`、`Arise2-base-template.dtsi`、`Arise2-pinctrl.dtsi`（同步自 EDK2）及 `board/glenfly/arise2/gop.efi`（`CONFIG_EMBED_GOP_EFI` 需要的预编译 GFGGop.efi）；
   - `build/uboot.mk` 动态探测本机 dtc 支持的 `-Wno-*` 警告参数，兼容 Ubuntu 20.04 的 dtc 1.5.0（不支持 `dma_ranges_format`/`interrupt_provider`）；
   - U-Boot `board/glenfly/arise2/arise2.c` 的 `ft_board_setup()` 新增 `arise2_update_memory_node()`：按 SwInfo 实际容量 patch `/memory` 节点的 Range A/B/C `reg`（与 EDK2 `DtPatchDxe` 对齐），此前 U-Boot DTS 路径只会暴露编译期 Range A；
   - U-Boot `include/configs/arise2.h` 新增 SATA 启动路径 `sataboot`/`sataargs`，`autoboot` 先 `scsi scan` 并尝试 `load scsi 0:1 /EFI/BOOT/BOOTAA64.EFI`（该板 Ubuntu 实际在 SATA `sda1` ESP + `sda2` root；eMMC 分区内是 Windows bootmgfw，不能启动 Linux），失败再回落 eMMC/Android 路径；
   - DTS 启动时网络接口名为 `end1`（ACPI 为 `enaglf13i0`），已在板端 rootfs 新增 NetworkManager profile `Wired connection end1`（静态 `192.168.1.123/24`），使 ACPI 与 DTS 两条路径均可通过 SSH 管理；
   - DTS 同步修复固定低地址布局遗留地址：`Arise2-20A3.dts` 的 EC 共享区由旧布局 `0xFDB7F000/0xFDB7F100` 改为 `0x9DB7F000/0x9DB7F100`（与 `ACPI_CHANNEL_BUFF_BASE` 和运行时 `EC_BUFF_EVENT_BASE` 一致）。原地址是固定布局前的历史值，2GB/4GB/8GB 下恰好落在 DRAM 内而未崩溃（但 EC 事件实际读写错误物理地址），1GB 下在 `ec_events_probe` 触发 SError panic；修复后 DTS 1GB 正常启动到系统（`MemTotal=379420 kB`，桌面仍受 1GB 已知限制），≥2GB 也使用正确的 EC 共享地址；
   - 编译产物：U-Boot 1ch `65ac36a937884e70722262a1b211042a`、2ch `7496dc2671956868d7907701f3a60c0e`；U-Boot/DTS FIP 1ch `8423200b6309328c557523a69972f16f`、2ch `288392df20e17e66acd72d08e64b6157`（U-Boot 提交 `36609cd0b3`，EDK2 DTS 同步提交 `b6dce361`）。
5. **实际 4K 桌面内容验证（解决“脚本 PASS 但黑屏/hang”）**
   - `board_4k_check.sh` 升级：等待 primary plane 达到期望分辨率、增加稳定等待、记录 `FIRMWARE_KIND`（`ACPI` 或 `DEVICE_TREE`）、`OOM_KILL`、宽化的 hang 计数；
   - 新增 `shell_screenshot.py`：GNOME Shell 的 `org.gnome.Shell.Screenshot` 仅允许 allowlist 中的 well-known bus name 调用；helper 在用户 session bus 临时持有 `org.gnome.Screenshot` 名称，等待 Shell allowlist 更新后调用 `Screenshot` D-Bus 方法抓取真实 3840x2160 PNG（此前直接调用返回 `AccessDenied: Screenshot is not allowed`）；
   - 新增 `check_desktop_png.py`（主机 Pillow）：检查截图尺寸、非黑像素比例、去重颜色数、平均亮度、暗像素比例；要求 `SCREENSHOT_RESULT=PASS` 才判桌面 PASS，截图保存在 `4k_check.png` 供人工复核；
   - 自动矩阵脚本 `run_runtime_matrix.sh` + `runtime_matrix_tables.py`：自动生成 1ch OMC0/OMC1 × 1/2/4GB 与 2ch × 2/4/8GB 正向表、12 个负向表，按 ACPI/DTS 模式逐项刷写、检查 SCP/BL2/MD5/固件类型/实际截图/hang/OOM，支持 `--reboot`、`--memtest`、`--only`、`--no-prepare`、`--restore-fip`，结果写入 `summary.tsv`。

### 12.2 之前验证路径结论

- 此前所有实板 case **均为 EDK2 BL33 + ACPI 固件路径**：`build/Arise2_soc.mk` 默认 `DT_SUPPORT=FALSE`、EDK2 `DtPatchDxe` 只在 DT 启用时使用；实板确认存在 `/sys/firmware/acpi/tables`、无 `/proc/device-tree`，`FIRMWARE_KIND=ACPI`。
- 本轮已补测 U-Boot BL33 + DTS 路径：确认 `/proc/device-tree` 存在、`/sys/firmware/acpi/tables` 不存在，`FIRMWARE_KIND=DEVICE_TREE`；`/proc/device-tree/memory@80000000/reg` 为 3 个运行时 Range（A/B/C），U-Boot 日志打印 `updated /memory with 3 runtime range(s), total 4096 MB`；第一次手工 1ch 4GB DTS 启动实际截图 `SCREENSHOT_NONBLACK_RATIO=1.0000`、`SCREENSHOT_COLORS=126`、`RESULT=PASS`。
- 首轮 DTS 1GB 正例暴露 `ec_events_probe` SError panic，定位为 DTS 中 EC 共享区仍使用旧布局地址 `0xFDB7F000`；修复为 `0x9DB7F000` 后 1ch OMC0/OMC1 1GB 均正常启动并到达系统（无 SError、无 hang，`MemTotal=379420 kB`），仅因固定 512MB GPU 窗口导致桌面无法启动，按已知限制记 `KNOWN_LIMIT`。

### 12.3 全量矩阵结果

测试脚本（后续每次固件改动可按此执行）：

```bash
# 正向 + 负向、ACPI + DTS 全矩阵（默认每个正向 case 均做真实 4K 桌面截图验证）
scripts/run_runtime_matrix.sh --workdir <workdir> \
  --acpi-1ch <edk2-1ch-fip> --acpi-2ch <edk2-2ch-fip> \
  --dts-1ch <uboot-1ch-fip> --dts-2ch <uboot-2ch-fip> \
  --modes acpi,dts --cases positive,negative \
  [--reboot] [--memtest] [--only REGEX] \
  [--restore-fip <stable-fip>]
# 已 prepare 过同一 workdir 时，可加 --no-prepare 单独重跑 positive 或 negative
```

执行结果（2026-12-30，全量 42 项，`MATRIX_EXIT=0`，汇总表与证据目录：`/home/se/proj/arise2/soc_fw/runtime_matrix_final_20261230_r2/`）：

- **汇总**：`summary.tsv` 共 42 个 case 行。正向 18 项（ACPI 9 + DTS 9）= 14 项 `PASS` + 4 项 1GB `KNOWN_LIMIT`；负向 24 项（ACPI 12 + DTS 12）全部 `PASS`。结束时自动恢复稳定固件 `RESTORE_RESULT=PASS`（`restore_1798622602/4k_check.log`：`FW_MD5_BOOT0=FW_MD5_BOOT1=a4f2d1c086d8fe00b2d3d042d730de12`、`MEM_TOTAL_KB=3394088`、`DEVFREQ=6000000000`、`FIRMWARE_KIND=ACPI`、`SCREENSHOT_RESULT=PASS`）。
- **真实 4K 桌面验证**：所有 `expected=PASS` 的正向 case（14/14）均完成 GNOME Shell 实际截图和像素检查：`PRIMARY_SIZE=3840x2160`、`SCREENSHOT_SIZE=3840x2160`、`SCREENSHOT_NONBLACK_RATIO=1.0000`、`SCREENSHOT_COLORS=126`、`SCREENSHOT_RESULT=PASS`、`RESULT=PASS`、`HANG_DETECT=0`、`ONLY_RESET=0`、`NOC_HANG=0`、`RESET_TIMEOUT=0`、`OOM_KILL=0`；截图保存于每个 case 目录的 `4k_check.png`（如 `acpi/positive/1ch_o0_4096/4k_check.png`、`dts/positive/2ch_8192/4k_check.png`）。每个正向 case 同时校验 SCP `[DDR_RT] table accepted: ... total=... MB geometry=... MB`、BL2 传输、`boot0/boot1` MD5 与运行时 FIP 一致，以及 `FIRMWARE_KIND=ACPI`（EDK2）或 `DEVICE_TREE`（U-Boot）。
- **正向矩阵**（每格为 `结果 / MemTotal_kB / 截图`；`KNOWN_LIMIT` 表示 1GB 固定 512MB GPU 窗口导致 4K 桌面无法启动的已知限制）：

| case | 通道/OMC | 容量 MB | ACPI (EDK2) | DTS (U-Boot) |
|---|---|---|---|---|
| `1ch_o0_1024` | 1ch / OMC0 | 1024 | KNOWN_LIMIT / 373284 / FAIL（缺 PNG） | KNOWN_LIMIT / 379420 / FAIL（缺 PNG） |
| `1ch_o0_2048` | 1ch / OMC0 | 2048 | PASS / 1401120 / PASS（126 色） | PASS / 1407256 / PASS（126 色） |
| `1ch_o0_4096` | 1ch / OMC0 | 4096 | PASS / 3394088 / PASS（126 色） | PASS / 3400224 / PASS（126 色） |
| `1ch_o1_1024` | 1ch / OMC1 | 1024 | KNOWN_LIMIT / 373284 / FAIL（缺 PNG） | KNOWN_LIMIT / 379420 / FAIL（缺 PNG） |
| `1ch_o1_2048` | 1ch / OMC1 | 2048 | PASS / 1401120 / PASS（126 色） | PASS / 1407256 / PASS（126 色） |
| `1ch_o1_4096` | 1ch / OMC1 | 4096 | PASS / 3394088 / PASS（126 色） | PASS / 3400224 / PASS（126 色） |
| `2ch_2048` | 2ch / OMC2 | 2048 | PASS / 1401120 / PASS（126 色） | PASS / 1407256 / PASS（126 色） |
| `2ch_4096` | 2ch / OMC2 | 4096 | PASS / 3394088 / PASS（126 色） | PASS / 3400224 / PASS（126 色） |
| `2ch_8192` | 2ch / OMC2 | 8192 | PASS / 7508504 / PASS（126 色） | PASS / 7514644 / PASS（126 色） |

- **1GB 已知限制实测**：ACPI 1GB 两 case 均 `flash_rc=0`、`scp_ok=1`、`bl2_ok=1`、`FIRMWARE_KIND=ACPI`、SSH 可达（MemTotal 373284 kB），但 GNOME 桌面因内存不足/DRM disabled 无法截图，记为 `KNOWN_LIMIT`；DTS 1GB 两 case 同样 `flash_rc=0`、`scp_ok=1`、`bl2_ok=1`、`FIRMWARE_KIND=DEVICE_TREE`、MemTotal 379420 kB，修复 EC 地址后日志无 SError/Kernel panic，桌面同样无法启动，记为 `KNOWN_LIMIT`。因此两条启动路径对 ≥2GB 均实测 4K 桌面 PASS，1GB 仅保留系统启动/内存范围验证，不宣称 4K 桌面可用。
- **负向矩阵**（12 个负向表 × ACPI/DTS 两种启动路径，共 24 项全部 `PASS`；每个 case 验证 `scp_ok=1`、`bl2_ok=1`、SCP 明确输出拒绝原因、`[DMC] invalid DDR timing table, halting SCP boot`、无 `USAGE FAULT`/`Undefined instruction`、AP 输出 `Timeout of 20000 ms expired waiting for SCP RAM Ready flag`、`flash_rc=1` 后经 JTAG fastboot 恢复；逐项日志位于 `<mode>/negative/<case>/`）：

| 负向 case | 通道 | 预期拒绝原因 | ACPI | DTS |
|---|---|---|---|---|
| `1ch_region_bad` | 1ch | region/geometry mismatch | PASS | PASS |
| `1ch_512mb` | 1ch | region/geometry mismatch | PASS | PASS |
| `1ch_8gb` | 1ch | capacity out of range | PASS | PASS |
| `1ch_omc2` | 1ch | channel mode mismatch | PASS | PASS |
| `1ch_chip_geom` | 1ch | capacity out of range | PASS | PASS |
| `1ch_2ch_table` | 1ch | channel mismatch 2ch>1ch | PASS | PASS |
| `2ch_512mb` | 2ch | region/geometry mismatch | PASS | PASS |
| `2ch_16gb` | 2ch | capacity out of range | PASS | PASS |
| `2ch_omc0` | 2ch | channel mode mismatch | PASS | PASS |
| `2ch_region_bad` | 2ch | region/geometry mismatch | PASS | PASS |
| `2ch_chip_geom` | 2ch | capacity out of range | PASS | PASS |
| `2ch_1ch_table` | 2ch | channel mismatch 1ch>2ch | PASS | PASS |

- **复现方式**：上一条命令在 `<workdir>` 生成 `summary.tsv`、每个 `positive/<case>/4k_check.png` 与 `negative/<case>/{scp_boot,ap_boot,matrix_flash}.log`，并在结束时自动执行稳定固件恢复；本轮实际执行时使用 `DESKTOP_WAIT_TIMEOUT=50 STABILITY_SEC=8`。

### 12.4 覆盖范围与残余风险

- **已覆盖**：
  - 正向容量/OMC/channel 矩阵：1ch OMC0/OMC1 × 1024/2048/4096MB（6 项）、2ch OMC2 × 2048/4096/8192MB（3 项）；
  - 双启动栈：ACPI（EDK2 BL33，`FIRMWARE_KIND=ACPI`）与 DTS（U-Boot BL33，`FIRMWARE_KIND=DEVICE_TREE`）均做 SCP/BL2/SwInfo/内存范围 + 实际 4K 截图验证；
  - 负向表：1ch/2ch 各 6 项（512MB、8GB/16GB 超上限、非法 OMC、region 非对齐、chip geometry 减半、双向错 channel 表），校验 SCP 明确 reject、无 `USAGE FAULT`、安全停机、AP 20s 超时并 JTAG 恢复；
  - 1GB 固定 512MB GPU 窗口导致的 4K 桌面不可用作为已知限制记录（`KNOWN_LIMIT`），2GB/4GB/8GB 正向必须实际截图 PASS；
  - 边界值在单元/工具/构建层额外覆盖：32GB 接受、33GB 拒绝（`firmware_image.py` 19 项单测）、`gen_ddr_config` 32768MB 接受/33792MB 拒绝、`make TARGET_DDRSIZE=33792` 报错；
  - 脚本支持 `--reboot`（重启后重复 SCP/4K/截图检查）和 `--memtest`（`highmem_probe/soc_memstress/stress-ng`）；本轮之前已板测 1GB/2GB/4GB/8GB 物理地址探测与内存 pattern 压测，本轮风险修复不改有效内存路径；
  - 自动化测试：`tests.test_firmware_image` 19/19 通过；全量 `tests/` 165 项中 164 通过，唯一失败 `test_gui_matrix.test_original_repo_4k_images_auto_identify` 为本机环境依赖（断言 `/home/se/git/arise2/out/Arise2-chip/bin` 仍是 2ch 默认产物，实际该目录是旧 1ch 4GB root-owned 产物；与本轮改动无关）。
  - 本轮全量矩阵实际完成 42/42：正向 18 项中 14 项 PASS + 4 项 1GB KNOWN_LIMIT（ACPI/DTS 各 7 PASS + 2 KNOWN_LIMIT），负向 24/24 PASS（ACPI/DTS 各 12/12）；14 个 ≥2GB 正例均有实际 3840x2160 截图与像素检查 PASS，未把已知 1GB 限制或负向拒绝误计为桌面通过。
- **未覆盖/阻塞项（不宣称已全部覆盖）**：
  - 真实 >8GB 物理 DRAM 板卡（当前板仅 8GB，32GB 上限仅代码/工具/构建校验，无法实板压测）；
  - S3 休眠/唤醒、热复位、DFS 各频率切换组合；本轮仅做冷启动与部分 page-level 重启；
  - 安全启动 `EDKSECURE_BOOT=1` / 正式签名 FIP/FWU 更新流程（无生产密钥与签名镜像）；
  - LP4/LP5 同固件、ECC timing table、GPU reserved 大小 UI 调整（152..512MB）后的 GOP/SwInfo/内核驱动一致性；
  - 长时间（>10 分钟）GPU/桌面浸泡与连续反复重启；1GB 桌面因固定布局无法通过（若需要 1GB 桌面需实质性缩小/重构固定 GPU 窗口，不是本次运行时配置修复范围）。
