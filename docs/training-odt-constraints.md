# Training / ODT / MR 寄存器约束与字段定义

> 适用范围：`ddr_timingtable_gen_tool` Web GUI / GitHub Pages 静态页面 / CLI / JSON / API，以及 SCP-firmware / arise2_gpu 固件行为说明。
>
> 基准版本：2026-12-31。相关实现：`templates/gui.html`、`orbit_field_registry.py`、`ddr_config_init.py`、`gen_timing_params`、`firmware_image.py`；固件侧 `SCP-firmware/product/arise2/module/arise2_omc/src/{orbit_init.c,mod_arise2_omc.c}`、`arise2_omc/include/{mr_config.h,arise2_omc.h}`、`arise2_phy_v9r8/src/sphy_v9r8_functions.c`。

## 1. 先看结论

1. **Training 选项写入 timing table，但不是所有位都能自由控制训练行为**：存在频率门控、前置条件、冷/热启动差异和 wck_on 档临时屏蔽。
2. **`PHY ODT` 是 3-bit 编码，合法范围 0..7**（不是 0..15）；由 PHY `zq_con6.ZQ_DS0/DS1_TERM` 及 DVFS0/1 副本使用。UI 将 ODT code 都做成带 spec 阻抗值说明的下拉框（0=Disabled/Hi-Z，1..6=RZQ/1..6 = 240/120/80/60/48/40Ω；DRAM MR code 7=RFU，PHY code 7≈34Ω）。`PHY ODT` 与 `SOC ODT Code` 按 spec 应使用相同阻抗码；UI 对此只做非阻断警告（不强制联动，因为 SoC 板型固件可能在运行时覆盖 PHY ODT）。
3. **SoC chip 固件会在运行时按板型覆盖 `phy_odt`（以及 `otd_ck/cs/ca`）**；已识别板型会覆盖表值，未知/识别失败板型当前保留 timing table 中的 `phy_odt`/`otd_*`（默认表仍是 5/1/1/1）。GPU mode 没有该板级覆盖，使用 timing table 中的值。
4. **`otd_ck/cs/ca` 三个表字段主要写 LP5 MR17 OP[3]/[4]/[5]**；硬件定义为 **0=enable，1=disable**。LP4 路径忽略这三个表字段，改用 MR22 OP[3]/[4]/[5] 的 `LPDDR4_ODTE_CK/CS`、`LPDDR4_ODTD_CA` 或新增的 MR ODT Codes 覆盖字段 `odt_lp4_odte_ck/cs`、`odt_lp4_odtd_ca`（同样 0=enable，1=disable）。UI 开关 ON 即 enable，提交字段值 0；OFF 提交 1；旁边显示 `Enabled (0)` / `Disabled (1)` 状态徽标。
5. **新增 MR ODT Codes（`mr_config.h` 局部覆盖）**：UI/CLI/JSON/timing table 可覆盖 DQ/CA/SOC/WCK/NT-DQ/CS ODT code、WCK ODT enable、CS ODT OP、X8 ODTD 选择位以及 LP4 ODTE/ODTD 位；默认 `odt_override_mask=0` 时不覆盖，固件继续使用 `mr_config.h` 编译期默认值（SCP LP5 为 5/2/6，GPU DDR6400 调优为 4/1/0），旧表和现有 golden 默认输出字节不变。UI 编辑某字段会自动置对应 mask bit，且与 `write-odt-upto`/`CA ODT`/`nt-odt-upto`/WCK enable 联动；`CA ODT`、`WCK ODT` 的开关和 code 分别合并在 MR ODT Codes 的同一字段（单独整行显示）；`CS ODT Code` 与 `CS ODT OP` 放在 MR Options 同一组；`X8 ODTD` 仅 x8/byte-mode 显示，x16 时隐藏（交互切到 x16 会清除 mask bit8/9）（详见 3.5 节）。
6. **UI/CLI/JSON 对 ODT/MR 相关参数做范围/枚举校验，超过范围报错**（前端字段级/Generate 校验 + 后端 `orbit_field_registry.validate_orbit_values` / `ddr_config_init` / `gen_timing_params`）。
7. **主频变化会动态门控 CBT / CA Vref Training**：UI 根据当前 Main Frequency 自动禁用/清零不满足条件的 `command_bus_training` 和 `ca_vref_training`，并显示提示；切回合法主频时恢复之前的选择。
8. **当前仍不能直接把任意 MR 寄存器作为 timing table 配置项开放**：`orbit_config` 中已有的 `lp4_mr*` / `lp5_mr*` 是运行时影子缓存，不是初始化输入；本次仅开放了带白名单 mask 的 ODT 相关局部覆盖（尾部追加结构，不改变既有字段偏移），任意 MR override（Vref/DFE/驱动等）仍需版本化接口与板测（见第 6 节）。

---

## 2. Training Options 实际控制内容

所有 training 选项均为 `orbit_config` 前缀中的 `uint16` 字段（0/1），会被写进 4 KiB timing table；替换 timing table 可以修改它们，但实板效果受以下约束。

| UI 选项 | orbit 字段 | 实际控制点 | 约束 / 说明 |
|---|---|---|---|
| Initial Training | `initial_training` | `orbit_init()` 是否调用主频 `phy_training()`（`sphy_v9r8_training()`） | `0` **不是**“关闭全部训练”：只跳过主频 `phy_training()`，后续 DFS 全频点循环/back-to-original 仍执行；冷启动 `train_result` 被清零，主频可能未完成有效训练。当前仅供 `SPHY_V9R8_EMUL=1` 仿真；实板保持 `1` |
| Command Bus Training | `command_bus_training` | CBT 流程、FSP/MR16（LP5）/MR12（LP4）路径、DFI 初始化路径 | **频率门控**（固件运行时会把字段改成 0）：LP4 要求主频 `dram_t_ck` 在 `469..938 ps`；LP5 要求 `dram_t_ck / wck_ratio <= 363 ps`。当前支持点中 LP5 仅 1256/1332/1428（6400/6000/5600）满足；1456（5500，tWCK 364ps）及更慢点会被清零；LP4 471/938 满足，1631/2500 不满足。仅在 `initial_training=1` 的主频训练路径执行 |
| CA Vref Training | `ca_vref_training` | CBT 内的 CA Vref 扫描及后续 CA Vref FSP/MR12 更新 | 依赖 `initial_training=1` 且 `command_bus_training=1`；与 CBT 共用上面的主频门控，门控失败时固件同时把两者清零 |
| PRBS Training | `prbs_training` | PRBS RD/WR 测量及把 PRBS offset 合并进训练结果 | `0` 时清零 `prbs_result`，只保留 HW 训练结果（源码注释为 rock-stable 路径）；`1` 时还受 `SPHY_V9R8_PRBS_OFFSET_OK` 保护。LP5 800M/wck_on 档在全频点训练期间会被固件**临时置 0**，结束后恢复 |
| Reboot with Training | `reboot_with_training` | 仅 `cfg->reboot=1` 的热启动/S3 resume（`orbit_power_on()`）路径 | **冷启动无影响**（冷启动总会训练所有 DFS）。热启动 `=1` 重新训练 DFS；`=0` 若保留内存有 `train_result` 则回放存储结果（主频仍重训），SRAM 丢失或表变化时回退训练 |
| PHY Vref Training | `phy_vref_trn_mode` | `sphy_v9r8_phy_vref_training()`（PHY DQ/DQS Vref 扫描）；DFS 每档 Vref 恢复与热启动 Vref 回放 | `=0` 同时跳过训练/恢复/回放；不推荐实板关闭 |
| PHY Duty Training | `phy_duty_trn_mode` | `sphy_v9r8_phyrx_offset_training()`（PHY RX offset/duty 训练） | LP5 800M/wck_on 档全频点训练期间被临时置 0 |
| DRAM Vref Training | `dram_vref_trn_mode` | `sphy_v9r8_dram_vref_training()` + 训练结果写回 MR14/15 | `=0` 时 DFS 每次切换写静态 MR14/15；`=1` 时非 wck_on 档位跳过 MR14/15 队列更新，依赖训练后写入值。LP5 wck_on 档始终使用静态 MR14/15 |
| DRAM Duty Training | `dram_duty_trn_mode` | `sphy_v9r8_dcm_training()`（DRAM DCM duty / MR30） | **仅 LP5 有效**；LP4 忽略该路径。LP5 800M/wck_on 档全频点训练期间被临时置 0 |
| Periodic Training / Period | `periodic_training` / `periodic_training_period` | PHY scheduler 周期训练使能/间隔 | PHY 侧受 `sphy_v9r8_train_en()` 频率门控：LP5 要求 `dvfs_level>=2 && tWCK<938ps`，LP4 要求 `dvfs_level>=3 && tCK<938ps`（例如 LP5 800M/wck_on、LP4 938/1631/2500 不生效）。OMC/DFI 侧周期路径还需 `use_dfi_train_if=1`，但该字段默认 0 且 UI 未暴露。`periodic_training_period` 是 **uint16**：SCP 源码字面量 `164000` 写入二进制为 `164000 & 0xFFFF = 32928`；当前 UI/registry 默认直接使用有效值 **32928**，范围 **1000..65535**，超过 65535 前后端均报错拒绝 |

### 2.1 其他通用约束

- 800M/wck_on 档（`tp->wck_on=1`）在全频点训练期间固件会临时把 `phy_duty_trn_mode`、`dram_vref_trn_mode`、`dram_duty_trn_mode`、`prbs_training` 设为 0，结束后恢复；这些位在 wck_on 档不能按用户配置的 1 理解。
- 普通读/写 DQ 校准、DFS per-level 训练循环等不是由上述开关单独控制，不能把 `initial_training` 当成总开关。
- 工具当前不拒绝“主频不满足 CBT 门控但 CBT/CA Vref 字段为 1”的 Python/CLI 构造；但 Web UI 已自动禁用/清零并提示，作为客户默认路径应与固件运行时行为一致。

---

## 3. ODT / MR 定义、取值范围与校验

RZQ 典型值为 240Ω，ODT code 与阻抗映射（按 JEDEC LPDDR5/5X MR 定义，UI 下拉直接显示）：

- 3-bit DRAM ODT code（DQ/CA/SOC/WCK/NT-DQ）：`0=Disable/Hi-Z`，`1=RZQ/1 (240Ω)`，`2=RZQ/2 (120Ω)`，`3=RZQ/3 (80Ω)`，`4=RZQ/4 (60Ω)`，`5=RZQ/5 (48Ω)`，`6=RZQ/6 (40Ω)`，`7=RFU`（保留；旧版文档提到的 ≈34Ω 按 DRAM MR 规范属于 RFU，工具保留 0..7 兼容值但标注 RFU）。
- `PHY ODT`（SPHY 3-bit）：`0=Disabled/Hi-Z`，`1..6` 同上，`7=RZQ/7 (≈34Ω)`（PHY 侧）。
- `CS ODT Code`（LP5 MR19 OP[7:6]，2-bit）：`00=RZQ/3 (80Ω, default)`，`01=RZQ/2 (120Ω)`，`10=RZQ/1 (240Ω)`，`11=RFU`；LPDDR5 固定为 RZQ/3，LPDDR5X 由该字段选择。

| UI 字段 / 字段名 | 类型与范围 | 最终位置 / MR 定义 | 当前代码 / 约束 |
|---|---|---|---|
| `PHY ODT` / `orbit-phy-odt` / `phy_odt` | 下拉 **0..7**（3-bit） | SPHY-V9R8 `zq_con6.ZQ_DS0_TERM`（bits[5:3]）、`ZQ_DS1_TERM`（bits[13:11]），以及 DVFS0/1 bank 的 `ZQ_DS0/1_TERM`（bits[18:16]/[26:24]） | 下拉选项显示 spec 阻抗：0=Disabled/Hi-Z，1=240Ω，2=120Ω，3=80Ω，4=60Ω，5=48Ω，6=40Ω，7≈34Ω。**SoC chip 覆盖表**：PMIC/21A/24A=5，20A3=6，Laptop=7（同时覆盖 `otd_ck/cs/ca`）；unknown/else 保留表值（默认表为 5/1/1/1）。GPU 无覆盖，使用表值（DDR6400 调优默认 6，LP5 应与 MR17 SOC_ODT=6 匹配）。按 spec PHY ODT 应与 SOC ODT 相同；UI 在两者不同时显示非阻断警告（不自动联动，因为板级 PHY 覆盖独立于表） |
| `OTD CK Enable` / `orbit-otd-ck` / `otd_ck` | 0/1（**0=enable，1=disable**） | LP5：MR17 OP[3] `ODTD_CK`（CK ODT termination disable）；LP4：MR22 OP[3] 使用 `odt_lp4_odte_ck` 覆盖值或编译期 `LPDDR4_ODTE_CK`（默认 0） | LP5 由 `cfg->otd_ck` 写入；LP4 路径不使用 `cfg->otd_ck`，使用的 `odt_lp4_odte_ck` 位于 MR ODT Codes 块。UI 开关 ON=enable 提交字段 0，OFF=disable 提交 1，并显示状态徽标；LP5 `otd_*` 可由 SoC 板型运行时覆盖 |
| `OTD CS Enable` / `orbit-otd-cs` / `otd_cs` | 0/1（**0=enable，1=disable**） | LP5：MR17 OP[4] `ODTD_CS`；LP4：MR22 OP[4] 使用 `odt_lp4_odte_cs` 覆盖值或编译期 `LPDDR4_ODTE_CS`（默认 0） | 同上；LP4 不使用 `cfg->otd_cs`；不是 CS ODT Code/OP 的使能 |
| `OTD CA Enable` / `orbit-otd-ca` / `otd_ca` | 0/1（**0=enable，1=disable**） | LP5：MR17 OP[5] `ODTD_CA`（非目标 rank CA ODT disable）；LP4：MR22 OP[5] 使用 `odt_lp4_odtd_ca` 覆盖值或编译期 `LPDDR4_ODTD_CA`（默认 0） | 同上；LP4 不使用 `cfg->otd_ca`。它与 `ca_odt`（目标 rank MR11 CA receiver ODT 使能，1=enable）不是同一个功能 |
| `CA ODT Enable / Code` / `orbit-ca-odt` / `ca_odt` + `odt-ca-code` | 0/1；code 下拉 0..7 | 使能时写 MR11 OP[6:4] CA ODT 码：使用 `odt_ca_code` 覆盖值或编译期 `LPDDR4/5_CA_ODT=2`（120Ω）；0 关闭（不写 CA_ODT code）。下拉显示 0=Disabled、1=240Ω、2=120Ω(default)、3=80Ω、4=60Ω、5=48Ω、6=40Ω、7=RFU | ODT code 默认来自 `mr_config.h`，可通过 MR ODT Codes 的 `odt_ca_code` 单独覆盖（mask bit1）；`CA ODT` 开关与 code 合并在 MR ODT Codes 同一字段，关闭时 code 只读 |
| `MRR Byte Lane` / `orbit-mrr-byte-lane` / `mrr_byte_lane` | **0..0xFF**（8-bit mask） | `ORBIT_MRR_BYTE_LANE` 寄存器 `0x120`：field0 (SW) 与 field1 都写入 masked 后的 mask；用于板级/封装 byte lane 扭转时选择 MRR 返回数据的 byte lane | 默认随 `dq_width` 派生：32→`0x11`、8→`0xFF`、16/4→`0x55`；可手工覆盖用于客户自定义板级布线。**SCP/GPU 编译 `DDR_BIT_SW=1` 的非 HH 板当前在 `orbit_init.c` 中硬编码 0x101/0x202 并覆盖此字段**；`DDR_BIT_SW=0` 或 HH mini-PC 路径使用表值。`DDR_BIT_SW` 本身仍是编译期宏，不在 timing table 中 |
| `Byte Lane Inversion` / `orbit-byte-lane-inversion` / `byte_lane_inversion` | **0..0xFF**（8-bit mask） | `ORBIT_BYTE_LANE_INVERSION` 寄存器 `0x124`；标记哪些 byte lane 的 8 bit 引脚顺序在板级/封装上被反转（1st↔8th, ...） | 默认 `0x00`；`orbit_init.c` 无条件按表写入（所有板型/DRAM 类型）；硬件布线相关，错误设置会导致 MRR/训练读回错误 |
| `Write ODT` / `write-odt-upto` | LP4 **0..1249 ps**（默认 1249）；LP5 **0..10000 ps**（默认 10000） | 逐 period 阈值 `write_odt = (threshold >= period)`；启用时写 MR11 OP[2:0] DQ_ODT：使用 dropdown `odt_dq_code` 覆盖值或 LP4 `LPDDR4_DQ_ODT=3`（80Ω）、LP5 `LPDDR5_DQ_ODT=5`（48Ω） | 这是阈值不是阻抗码；LP4 后端旧行为会把 >1249 钳位到 1249，Web UI/新校验应报范围错误；支持 ps 或 MT/s 显示（`MT/s = 2,000,000 / ps`）；与 MR ODT Codes 的 `odt_dq_code` 联动；UI 切 DRAM 类型时同步 LP4 1249 / LP5 10000 |
| `NT-ODT` / `nt-odt-upto` | LP5 **0..10000 ps**（默认 0=disabled） | 逐 period 阈值 `nt_odt = (threshold >= period)`；没有单独的 NT-ODT enable checkbox，阈值 >0 即启用、0 禁用；启用时 MR11 OP[3] NT_ODT_EN=1，MR41 OP[7:5] 使用 dropdown `odt_nt_dq_code` 覆盖值或 `LPDDR5_NT_DQ_ODT=3`（80Ω） | LP5 only；MR41 code 写入在 `proc_cbt` 路径跳过；需 DRAM 支持 NT-ODT；与 `odt_nt_dq_code` 联动；`Enhanced NT-ODT` 是独立的 MR0/时序能力选项，不是 MR11 NT_ODT_EN 开关 |
| `Enhanced NT-ODT` / `enhanced-nt-odt` | 0/1（checkbox） | timing 参数 `LPDDR5_ENHANCED_NT_ODT`；设备能力对应 MR0 OP[0] | LP5 only；`orbit_init.c` 中 MR0 OP[0] 校验当前被注释掉，不匹配不会被固件拒绝，需按颗粒 spec 确认 |
| `Read DBI` / `read-dbi-upto`、`Write DBI` / `write-dbi-upto` | **0..10000 ps** | 逐 period 阈值（`>=`），控制 timing entry `read_dbi`/`write_dbi`；MR3 OP[6] Read DBI / OP[7] Write DBI（LP4/LP5） | 阈值不是固定 MR 位；按 period 变化 |
| `Read LECC` / `read-lecc-upto`、`Write LECC` / `write-lecc-upto` | LP5 **0..10000 ps**（默认 625/625，与 SCP/GPU 构建一致） | 严格 `period < threshold`；控制 `read_link_parity`/`write_link_parity`，写 MR22 OP[6] RECC / OP[4] WECC（LP5）；同时影响 memcfg 表 | LP5 only；在慢速/wck-off DFS 点固件可能清除 link parity |
| `RPSTE` / `rpste-upto`、`WPSTE` / `wpste-upto` | LP4 **0..10000 ps**（默认 0/0） | `rpste` 控制 LP4 MR1 OP[7] RPST；`wpste` 控制 timing entry 的 post-amble flag（MR3 WPST 使用编译期 `LPDDR4_WPST=0`） | LP4 only；`threshold >= period` |
| `BG Mode` / `bg-mode-upto` | LP5 **0..10000 ps** | 逐 period 阈值控制 `bank_mode`，写 MR3 OP[3]（16-bank/bank-group） | LP5 only |
| `WCK 1:4` / `wck-1to4-upto` | **0..10000 ps** | `wck_ratio = (threshold >= tWCK) ? 4 : 2`；MR18 OP[7] CKR 在 ratio=2 时为 1；同时影响 memcfg/PHY | 必须使支持的 LP5 频点映射正确（314/333/357/364/418/556/628 → ratio 4，2500 → ratio 2）；否则频率校验拒绝 |
| `WCK HF` / `wck-hf-upto` | LP5 **0..10000 ps**（默认 624，generator 默认） | 控制 `wck_fm`；写 MR18 OP[3] WCK_FM | LP5 only |
| `WCK Always-On From/Upto` / `wck-always-on-from` / `wck-always-on-upto` | **0..10000 ps**（0=unbounded/1e6） | 控制 `wck_on`；写 MR18 OP[4] WCK_ON；有效窗口 `[upto_eff, from_eff]` | 名称与直觉相反；`0` 映射为无界 |
| `WCK PST1/2` / `wck-pst1-upto` / `wck-pst2-upto`；`RDQS PST1/2` | **0..10000 ps**（默认 0/0） | 控制 `wck_pst`/`rdqs_pst` 等 timing entry，写 LP5 MR10（WCK/RDQS post-amble 字段） | `pst2 <= pst1`；LP5 only |
| 其他 training / 周期字段 | 0/1 或上表范围 | 见第 2 节 | `orbit_field_registry` 中 `choices` 校验 0/1；数值型按 registry 范围校验；未知参数类型报错 |

> 说明：LP4 `otd_ck/cs/ca` 三个原表字段仍不参与 LP4 MR22 组装（保留兼容语义）；LP4 的 MR22 OP[3]/[4]/[5]/[6]/[7] 与 MR11 DQ/CA code 现在通过 3.5 节的 MR ODT Codes 白名单字段（`odt_lp4_odte_ck/cs`、`odt_lp4_odtd_ca`、`odt_x8_odtd_lower/upper`、`odt_dq_code`、`odt_ca_code`、`odt_soc_code`）覆盖；未置 mask bit 时仍使用 `mr_config.h` 编译期常量。

### 3.1 校验与错误提示

工具在两个层面校验：

1. **前端**（`templates/gui.html`）：
   - `orbit-phy-odt`、`write-odt-upto`、`nt-odt-upto`、`wck-*`、`*-lecc-upto`、DBI、RPSTE/WPSTE、校准周期等所有数值字段均在 `FIELD_RANGES` 中定义范围；
   - `mrr-byte-lane`、`byte-lane-inversion` 按 `0..255` / `0x00..0xFF` 校验（`validateSwapMaskField`），非法输入失焦/输入即显示 `Valid: 0-255 decimal or 0x00-0xFF hex`；
   - MR ODT Codes 字段在 `FIELD_RANGES` 中校验：mask `0..0x1FFF`、DQ/CA/SOC/WCK/NT code `0..7`、CS code `0..3`；编辑字段触发 `markOdtOverride()` 自动置位 mask；`write-odt-upto`/`CA ODT`/`nt-odt-upto`/WCK enable 关闭时对应 code 输入只读（`updateOdtLinkage`）；加载旧表/JSON 时 `mask=0` 显示类型默认值，部分 mask 仅覆盖置位字段，不静默改写未支持值；
   - `DQ Width` 与 `Byte Mode` 由 `validateDqByteMode` 强制联动检查，修改 DQ Width 自动同步 Byte Mode 并重置默认 MRR Byte Lane；手工/加载造成不一致时显示 `Linked to DQ Width...` 错误并阻止 Generate；
   - 输入框失焦即显示对应字段的 `field-error-msg`（如 `Valid: 0-7 code` / `Valid: 0-1249 ps`）；
   - 点击 **Generate Binary** 时 `validateTimingRanges()` 会重新校验所有数值字段、swap mask 与 DQ/Byte 联动（包括折叠卡片内字段），任一错误会在状态区列出字段名、当前值、合法范围并拒绝生成。
2. **后端**（`orbit_field_registry.py` + `ddr_config_init.py` + `gen_timing_params`）：
   - `validate_orbit_values()` 统一检查 `choices`、`jedec_min`、`jedec_max`（支持十进制/`0x` 十六进制字符串）；
   - `mrr_byte_lane` / `byte_lane_inversion` 限制 `0..0xFF`；`dq_width`/`byte_mode` 强制 `byte_mode == (1 if dq_width==8 else 0)`；
   - `odt_override_mask` 限制 `0..0x1FFF`；13 个 ODT 覆盖字段按上述 code/enable 范围校验（`validate_orbit_values` + `ddr_config_init` + `gen_timing_params`）；单独传 `odt_dq_code` 等字段而未传 `odt_override_mask` 时自动推导对应 mask bit，显式 mask（含 0）优先；自定义 `--orbit-odt-*` CLI 参数需 `--orbit-config-use-python`（C `ddr_config.h` 模板默认 mask=0 全零，旧 golden 字节不变）；
   - `gen_timing_params` 在解析 CLI/`--config` 后、以及合并 `--orbit-config-json` 后都执行校验，失败退出并打印 `orbit_config validation failed: ...`；CLI 省略 `--orbit-byte-mode` 时自动按 `dq_width` 推导，显式不一致直接报错；`--orbit-mrr-byte-lane`/`--orbit-byte-lane-inversion`/`--orbit-odt-*` 自定义需 `--orbit-config-use-python`；`--orbit-config-json` 也必须配合 `--orbit-config-use-python`，C orbit 路径会显式报错（`--orbit-config-json requires --orbit-config-use-python; the C orbit path does not parse JSON overrides`），不会静默忽略；
   - `ddr_config_init()` 直接调用方（含 GUI/Web/API）传入非法范围或不一致 `dq_width`/`byte_mode` 也会抛出 `ValueError`；
   - `gen_ddr_config` / C `ddr_config.h` 模板与 SCP `ddr_config.h` 同步校验 DQ width/byte mode 关系；
   - `firmware_image.replace_timing_in_bytes()` 的兼容性检查会检查既有拓扑/容量/类型/字节级一致性；MR ODT Codes 字段变化会作为 allowed customer change 写入报告 `changes/warnings`（需板级验证），但不会阻断替换；旧固件不认识尾部字段时会忽略，客户需确认目标固件版本。

### 3.2 默认值与代码同步

UI 中所有 `orbit_config` 默认值与 `ddr_config_init.py` / SCP `ddr_config.h` 的**有效存储值**逐项核对一致（`tests/test_ui_roundtrip.py::test_ui_defaults_match_code_defaults` 自动校验）：

| 参数 | SCP `ddr_config.h` 源码值 | 实际存储/UI 默认值 | 类型与范围（UI/registry/后端一致） |
|---|---:|---:|---|
| `temp_sensing_period` | 32000 us | **32000** | uint32 us；1000..10000000 |
| `periodic_training_period` | 164000 us | **32928**（`164000 & 0xFFFF`） | uint16 us；1000..65535（>65535 报错，不再静默截断） |
| `dynamic_self_refresh_threshold` | 32768 | **32768** | uint32 结构字段，写入 TIMING_CONFIGURE 16-bit 字段；0..65535 |
| `dynamic_power_down_threshold` | 65535 | **65535** | uint32 结构字段，写入 TIMING_CONFIGURE 16-bit 字段；0..65535 |
| `zq_calibration_period` | 160000 us | **160000** | uint32 us；1000..10000000（注释建议约 <=160000） |
| `phy_idle_cnt_th` | 128 | **128** | uint16；0..65535 |
| `t_refiab` / `t_refipb` / `t_zqcal` | 3904000 / 488000 / 1000000 | **3904000 / 488000 / 1000000** | uint32；按 registry 范围校验 |
| `dq_width` / `byte_mode` | 16 / 0 | **16 / 0**（`byte_mode = 1` 当且仅当 `dq_width=8`） | DQ width 4/8/16/32；byte mode 0/1 强制联动 |
| `mrr_byte_lane` / `byte_lane_inversion` | 由 DQ width 派生 / 0 | **0x55 / 0x00**（DQ 16 默认） | 0..0xFF 板级 lane swap/bit inversion mask |
| `phy_odt` | 5 | **5**（SoC；GPU DDR6400 调优版 6） | 3-bit；0..7 |
| `ca_odt` / `otd_ck` / `otd_cs` / `otd_ca` | 1 | **1 / 1 / 1 / 1** | 0/1 |
| `odt_override_mask` | 0（不覆盖） | **0** | `0..0x1FFF`；置 bit 才从表读取对应 ODT 覆盖值，旧表和默认新表全零 |
| MR ODT Codes 显示默认（effective） | LP4 3/2/4；LP5 5/2/6/5/1/3/0/1（DQ/CA/SOC/WCK/WCK_EN/NT/CS/CS_OP） | UI 按 DRAM 类型显示上述 SCP 默认值；实际存储字段在 mask=0 时为 0，固件回退 `mr_config.h`（GPU LP5 调优为 DQ=4/CA=1/CS_OP=0）；`otd_ck/cs/ca` 默认 1/1/1（disabled），LP4 `odt_lp4_odte_ck/cs`、`odt_lp4_odtd_ca` 默认 0（enabled） | code 0..7（CS 0..3）；enable/disable 0/1 |
| Timing 阈值（与 SCP/GPU code 默认一致） | `read/write-lecc=625`、`write-odt=10000(LP5)/1249(LP4)`、`read/write-dbi=10000`、`wck-1to4=630`、`wck-always-on=0/630`、`nt-odt=0`、`bg-mode=625`、`wck-hf=624`、`wck/rdqs-pst=0`、`rpste/wpste=0`、LP4 `variable-trrd=1`、`txsr-as-1st-ed=1`、`wdqs-ctrl-mode=1` | UI defaults 与上述一致；`write-odt-upto` 在 DRAM 类型切换时按 LP4 1249 / LP5 10000 更新。裸 CLI 为兼容原始工具使用 `--read/write-lecc-upto 0`、`--wck-1to4-upto 625`、`--write-odt-upto 0`，直接 CLI 复现构建默认时需显式传入（LP5 含 628→2512 时必须 `--wck-1to4-upto 630`）；legacy/standalone 的 `--wck-always-on-from/upto` 默认分别为 `1000000/1000000` 和 `1/0` | 0..10000 ps；LP4 write-odt 上限 1249 |
| training 开关 / `periodic_training` | 1 | **全部 1** | 0/1 |

- **`periodic_training_period` 说明**：SCP 源码字面量 `164000` 赋给 `uint16_t` 字段，实际存储为 `32928`；旧版 UI 显示 `164000` 容易让客户误以为写入的是 164000。当前 UI 与 `ddr_config_init.py`/`gen_timing_params`/registry 默认值统一为有效值 **32928**，并把范围收紧到 `1000..65535`，越界前后端报错。
- UI 默认值定义在 `templates/gui.html`（与 `orbit_field_registry.py` 的 `default`、`ddr_config_init.py` 对应），后续代码默认值改变时需同步修改并跑 `tests.test_ui_roundtrip` / `tests.test_ddr_config_init` / `tests.test_gui_matrix`。

### 3.3 DQ Width 与 Byte Mode 的联动约束

`dq_width` 与 `byte_mode` 在硬件/固件语义上必须一致：

- `dq_width` 是**单颗 DRAM die 的物理 DQ 宽度**（4/8/16/32）；仅 `dq_width=8` 表示 x8 die。
- `byte_mode=1` 表示 x8 byte mode；`byte_mode=0` 表示 x16。二者必须满足：**`dq_width == 8` ⇔ `byte_mode == 1`**；其余 DQ 宽度（4/16/32）必须为 `byte_mode=0`。
- 代码依据：
  - 生成 timing 参数时 `GenTimingParam.__init__` 直接使用 `self.byte_mode = (args.dq_width == 8)`，影响 RL/nWR/写恢复等时序计算；
  - `orbit_update_chips()` 在 `byte_mode=1` 时给 `chip[i].num_row` 加 1（x8 行地址）；
  - SCP `orbit_init.c` 的 CBT/CA Vref 逻辑使用 `cfg->dq_width == 8` 选择 byte-mode 流程；`orbit_config` 本身不存 `byte_mode` 字段，只通过 chip 行地址体现。
- 若二者不一致，timing entries 按 x16 计算而 orbit chip geometry 按 x8 计算（或反之），会造成容量/行地址/训练不一致，属于必须拦截的错误配置。

当前工具的联动/校验：

- **Web UI**：修改 `DQ Width` 时自动同步 `Byte Mode`（DQ=8→x8/1，其他→x16/0），并同时刷新默认 `MRR Byte Lane`；手工把 Byte Mode 改成与 DQ Width 不一致时，字段显示红色错误并在 `Generate Binary` 时拒绝；加载旧 JSON/二进制含不一致值时保留原值并显示错误，要求重新选择后才会生成（不静默改写）。`X8 ODTD` 字段只在 `byte_mode=1`（x8）显示；选择 x16 时隐藏并清除 override mask bit8/9，选择 x8 时显示。
- **CLI/JSON/后端**：`gen_timing_params`/`gen_ddr_config`/`ddr_config_init.py` 均拒绝显式不一致的 `dq-width`/`byte_mode`（CLI 未指定 `--orbit-byte-mode` 时自动按 `dq_width==8` 推导；显式不一致返回错误）；C 模板与 SCP `ddr_config.h` 也加入 `#error` 编译期检查；`gui.build_generate_cmd` 在 Web API 路径同样校验。
- **测试**：`tests/test_ui_roundtrip.py`、`tests/test_ui_param_coverage.py`、`tests/test_ddr_config_init.py`、`tests/test_c_python_parity.py` 覆盖联动值与拒绝路径。

### 3.4 板级 Swap / Byte Lane 选择

用户可以按单板硬件设计选择的是 **MRR byte lane / bit inversion**（即上表新增的两个显式字段）；但它们**不是完整的任意 DQ 物理 swap 引擎**：

- `mrr_byte_lane` 只控制 MRR（Mode Register Read）数据从哪个 byte lane 返回，用于 PCB/封装存在 byte lane 扭转时寻找正确的 MRR 返回通道；`byte_lane_inversion` 只标记单个 byte lane 内 8 位引脚顺序是否反转。它们不改变正常读写数据的 PHY/DQ 训练映射。
- 两者均已在 UI/CLI/JSON/timing table 暴露，范围 `0..0xFF`（UI 支持十进制或 `0x00..0xFF` 十六进制，失焦/Generate 报错；后端 registry/ddr_config_init 同样校验）。
- **注意 firmware 覆盖**：SCP/GPU 在 `DDR_BIT_SW=1` 且非 HH mini-PC 的构建里，`orbit_init.c` 仍会用硬编码 `0x101`/`0x202` 写 `ORBIT_MRR_BYTE_LANE`；此时表里的 `mrr_byte_lane` 不生效。SCP `sphy_v9r8_dcm_training()` 仅在 `DDR_BIT_SW=1` 且非 HH 时对 PHY1/PHY3 做 MRR opcode byte swap；GPU `sphy_v9r8_dcm_training()` 当前对 PHY1/PHY3 无条件 swap（详见 3.4.1）。`byte_lane_inversion` 始终按表写入。`DDR_BIT_SW` 是编译期板级宏（SCP LP5 arise-chip 强制 1、LP4 默认 0；GPU LP5 默认 1、LP4 0），**目前不能通过 timing table 修改**；若要开放给客户选择，必须新增显式表字段并在固件中同时替换 `DDR_BIT_SW` 的 MRR lane 与 DCM PHY1/3 swap 路径，且需要实板验证。
- 因此当前开放的是“MRR lane/inversion 微调”；真正的板级 `DDR_BIT_SW` 选择仍属于固件编译/板级配置项，不应在文档中误称为已开放。

#### 3.4.1 各构建/板型 Swap 行为对照

| 构建 / 板型 | `DDR_BIT_SW` 编译值 | `mrr_byte_lane` 写入行为 | PHY1/3 DCM opcode swap | 表字段 `mrr_byte_lane` 是否生效 |
|---|---:|---|---|---|
| SCP LP5 `arise-chip` 非 HH（PMIC/21A/24A/20A3/Laptop/未知） | **1**（`build/scp.mk` 对 LP5 强制 1） | `orbit_init` 硬编码写 `0x101`（OMC0/2）、`0x202`（OMC1/3） | **有**（`opcode >>= 8`） | 否（被硬编码覆盖） |
| SCP LP5 HH mini-PC | **1**（同一 LP5 构建；运行时 `arise2_is_hh_minipc()==1`） | 使用 timing table `mrr_byte_lane` 按 `mrr_mask` 拼 bits（DQ16/byte0 默认 `0x55` → `0x101`） | **无**（`phy13_swap = !is_hh_minipc()` 为假） | **是**（表默认 `mrr_byte_lane=0x55`，`byte_lane_inversion=0x00`） |
| SCP LP4 `arise-chip`（默认） | **0**（`build/scp.mk` 默认） | 使用 `orbit_init` 组装的 `mrr_byte_lane` bits（默认 DQ16→`0x55`→`0x101` 语义） | **无**（`DDR_BIT_SW` 条件不成立） | 是 |
| GPU LP5（默认） | **1**（`GPU_DDR_BIT_SW ?= 1`） | GPU `orbit_init` 同样硬编码写 `0x101`/`0x202` | GPU `sphy_v9r8_dcm_training` 对 PHY1/3 无条件 `opcode >>= 8`（无 `DDR_BIT_SW`/HH 条件分支） | 否（MRR lane 被硬编码覆盖） |
| GPU LP4（默认） | **0**（`GPU_DDR_BIT_SW ?= 0`） | GPU `orbit_init` 使用表 `mrr_byte_lane` bits | GPU `sphy_v9r8_dcm_training` 同样无条件对 PHY1/3 做 `opcode >>= 8`（当前 GPU 代码未按 `DDR_BIT_SW` 或 HH 区分，改动前需实板确认） | 是（仅 MRR lane；DCM 字段见左列） |

- HH mini-PC 的 `DDR_BIT_SW` 仍是 LP5 编译宏 **1**（并不会变成 0），只是运行时通过 `arise2_is_hh_minipc()` 对 `mrr_byte_lane` 和 PHY1/3 DCM swap 两个路径都做了 HH 例外；默认 timing table `mrr_byte_lane=0x55`（DQ16/byte0）、`byte_lane_inversion=0x00`。因此 HH 的 `0x55` 实际写入值与硬编码 `0x101` 相同（bit0+bit8 对应 field0/field1），但来源是表字段，可客户覆盖。

### 3.5 MR ODT Codes（`mr_config.h` 局部覆盖，append-only）

timing table 的 `orbit_config` 尾部在 `region_end` 之后、`prbs_result` 之前追加了 28 字节覆盖块（1ch prefix 由 360→**388 B**，2ch 由 408→**436 B**；都仍在 512 B DDR_CONG 拷贝长度内），既有字段偏移完全不变。默认 `odt_override_mask=0` 且 13 个字段全 0，固件回退到 `mr_config.h` 编译期常量；因此旧表（该区域原本是 0 填充）保持原行为，默认生成表与旧 golden 字节一致。

| UI 字段 | 字段名（bit） | 范围 | 写入 MR/位 | SCP effective 默认（LP4 / LP5） | 联动/说明 |
|---|---|---|---|---|---|
| DQ ODT Code `odt-dq-code` | `odt_dq_code` (0) | 0..7 下拉 | MR11 OP[2:0] DQ_ODT（LP4/LP5；`tp->write_odt=1` 时） | 3 / 5 | 下拉显示 0=Disable、1..6=RZQ/1..6、7=RFU；与 `write-odt-upto > 0` 联动只读；受 `write_odt` timing flag 控制 |
| CA ODT Code `odt-ca-code` | `odt_ca_code` (1) | 0..7 下拉 | MR11 OP[6:4] CA_ODT（LP4/LP5；`ca_odt=1` 时） | 2 / 2 | 与 `CA ODT` 开关合并在 MR ODT Codes 同一字段；不是 `otd_ca`（MR17 OP[5]）；下拉显示阻抗 |
| SOC ODT Code `odt-soc-code` | `odt_soc_code` (2) | 0..7 | LP4 MR22 OP[2:0] / LP5 MR17 OP[2:0] SOC_ODT | 4 / 6 | GPU LP5 调优仍 6 |
| WCK ODT Code `odt-wck-code` | `odt_wck_code` (3) | 0..7 | LP5 MR18 OP[2:0] WCK_ODT（主路径 + CBT） | 0 / 5 | LP5 only；受 `odt-wck-en` 控制 |
| WCK ODT Enable `odt-wck-en` | `odt_wck_en` (4) | 0/1 | LP5：1 写入 WCK_ODT code，0 强制不写/关闭 | 0 / 1 | LP5 only；关闭时 WCK code 输入只读 |
| NT DQ ODT Code `odt-nt-dq-code` | `odt_nt_dq_code` (5) | 0..7 下拉 | LP5 MR41 OP[7:5] NT_DQ_ODT（`tp->nt_odt=1` 时，主路径+CBT） | 0 / 3 | LP5 only；与 `nt-odt-upto > 0` 联动；下拉显示阻抗（0=Disable、1..6=RZQ/1..6、7=RFU） |
| CS ODT Code `odt-cs-code` | `odt_cs_code` (6) | 0..3 下拉 | LP5 MR19 OP[7:6] CS_ODT | 0 / 0 | LP5 only，2-bit；映射 0=RZQ/3(80Ω)/1=RZQ/2(120Ω)/2=RZQ/1(240Ω)/3=RFU；LPDDR5 固定 RZQ/3，LPDDR5X 可选 |
| CS ODT OP `odt-cs-odt-op` | `odt_cs_odt_op` (7) | 0/1 | LP5 MR11 OP[7] CS_ODT_OP | 0 / 1 | LP5 only；状态显示 Basic(0)/Option(1) |
| X8 ODTD Lower/Upper `odt-x8-odtd-lower/upper` | `odt_x8_odtd_lower` (8) / `odt_x8_odtd_upper` (9) | 0/1（1=disable 选中 byte） | LP4 MR22 OP[6]/[7]，LP5 MR17 OP[6]/[7] | 0/0 | 仅 x8/byte_mode=1 显示；x16 隐藏；0=follow、1=disable 选中 byte；状态显示 Lower/Upper Follow/Disable |
| LP4 ODTE CK/CS `odt-lp4-odte-ck/cs` | `odt_lp4_odte_ck` (10) / `_cs` (11) | 0/1（**0=enable, 1=disable**） | LP4 MR22 OP[3]/[4] ODTE_CK/CS | 0/0 | LP4 only；UI 开关 ON=enable 提交 0，OFF=disable 提交 1；状态显示 Enabled(0)/Disabled(1) |
| LP4 ODTD CA `odt-lp4-odtd-ca` | `odt_lp4_odtd_ca` (12) | 0/1（**0=enable, 1=disable**） | LP4 MR22 OP[5] ODTD_CA | 0/0 | LP4 only；与 LP5 `orbit-otd-ca`/`otd_ca`（MR17 OP[5]，同样 0=enable/1=disable）是同一个 JEDEC ODTD_CA 功能但存储不同（LP4 在 override mask 尾部，LP5 是直接 orbit 字段且板型可覆盖）；UI 用同一个类型化 **OTD CA Enable** 标签，LP4/LP5 切换时自动显示各自后端字段 |

> 说明：`CS ODT Code`（LP5 MR19 OP[7:6]，2-bit CS termination code）和 `CS ODT OP`（LP5 MR11 OP[7] behavior option）都不是 `OTD CS`（LP5 MR17 OP[4] ODTD_CS，非目标 rank CS ODT disable）；三者是不同寄存器位，当前固件没有使能耦合关系，UI 不做错误联动。

语义与默认行为：

- **UI**：拆成两张与 Training Options 同级的普通卡片并排在 Memory Topology 右侧：**MR ODT Codes**（DQ/NT-DQ/SOC/PHY ODT 下拉，以及整行的 CA ODT / WCK ODT Enable+Code 合并字段；PHY ODT 与 SOC ODT 不一致时显示非阻断警告；含 override 计数、Reset 与 linked 状态）和 **MR Options**（LP5: OTD CK/CS/CA Enable 开关 + CS ODT Code/OP + MR28 ZQ Background Mode；LP4: 类型化 OTD CA Enable（`odt-lp4-odtd-ca`, mask bit12）+ ODTE CK/CS Enable + X8 ODTD；LP4/LP5 专属字段按当前 DRAM 类型自动显隐）。同类字段分组对齐：ODT code/阻抗字段集中在 MR ODT Codes（CA/WCK 成对字段整行显示），开关与 CS ODT Code/OP、ZQ 模式集中在 MR Options；`CA ODT` / `WCK ODT` 的 toggle 与 code 合并为整行字段（toggle+Enable+下拉在同一行，避免窄列压缩选项），普通开关使用 toggle+标签同一行、参数名和状态徽标在第二行，避免标签换行；`X8 ODTD` 的 Lower/Upper 与状态对齐在同一行并在窄屏自动换行。所有 ODT code 用带 spec 阻抗说明的下拉框；所有 0=enable/1=disable 的开关（LP5 `orbit-otd-ck/cs/ca`、LP4 `odt-lp4-odte-ck/cs`、`odt-lp4-odtd-ca`）在 UI 中 ON=enable 提交字段值 0、OFF=disable 提交 1，并在旁边显示 `Enabled (0)` / `Disabled (1)` 状态；`X8 ODTD` 仅 byte_mode=1/x8 显示，选择 x16 时隐藏并清除 mask bit8/9；`CS ODT OP` 显示 Basic(0)/Option(1)；`ZQ Background Mode` 显示 Background(1)/Normal(0) 并与 `ZQ Calibration` 状态联动；`CS ODT Code`/`CS ODT OP`/`OTD CS` 为不同 MR 位，不做使能耦合；`markOdtOverride()` 置对应 bit 并给字段加 `override` 标记（即使编辑回默认值也显式覆盖），linked 字段下方显示当前使能状态；切换 DRAM 类型会把 mask 清 0、恢复该类型显示默认并同步 write-odt-upto（LP4 1249 / LP5 10000）；加载二进制/JSON 时旧表/旧 JSON（无 mask）显示默认并保持 mask=0；部分 mask 只覆盖对应字段，其余仍回退 `mr_config.h`。
- **固件**：`orbit_odt_ov(cfg, bit, field, compile_time_default)` 逐字段判断 mask bit；LP5 WCK enable 独立受 bit4 控制。SCP/GPU 的 `orbit_init.c` 均读取全部 13 个覆盖位（LP5 MR11/17/18/19/41、LP4 MR11/22），SCP/GPU 的 `sphy_v9r8_functions.c` 在 CBT 路径均读取 `odt_nt_dq_code`/`odt_wck_code`/`odt_wck_en` 对应 bit5/3/4；未置位时回退 `mr_config.h` 编译期默认。GPU 默认表 mask=0 时保留 `mr_config.h` 的 LP5 调优值（DQ=4/CA=1/CS_ODT_OP=0）；GPUCARD 的客户修改需自行板测。`tests/test_firmware_odt_static.py` 对上述常量、13 位消费、PHY 路径与 `mr_config_gen.h` include 链做静态核对。
- **默认值/类型差异**：SCP LP5 与 GPU LP5 编译期宏不同；工具 UI 显示 SCP `mr_config.h` 默认值，GPU 用户若需显式写入与 SCP 相同的值（如 GPU 上写 CA=2）直接编辑该字段即可（会置 mask bit）。只改一个字段时未置位的其他字段在 SCP 用 SCP 默认，在 GPU 用 GPU 调优默认。
- **兼容性**：旧固件（未包含该尾部解析）会忽略新增字段；旧表在新固件中因零填充 mask=0 行为不变；`firmware_image` 会把这些字段变化列为 allowed customer change 警告并提示板测。默认表/现有 golden 参考文件无需刷新。`tests/test_odt_mr_matrix.py` 覆盖 13 位逐位/组合序列化、CLI/JSON、C 路径拒绝 Python-only 覆盖以及 GUI 解析；`tests/test_ui_js_behavior.py` + `tests/js/odt_ui_harness.js` 在 Node DOM stub 中执行 GUI 实际 JS（mask/状态/X8 显隐/加载保持/MT-s 切换）；`tests/test_real_firmware_artifacts.py` 对真实 SCP/GPU 固件做修改后替换与重解析验证。

---

## 4. 主频（Main Frequency）对 Training 设置的动态影响

- 工具 UI 的 **Training Options** 卡片会根据当前 `Main Frequency` 自动执行与固件相同的频率门控：
  - LP4：主频内部 `tCK` 必须在 **469..938 ps**；
  - LP5：主频周期 `tWCK = dram_t_ck / wck_ratio` 必须 **<= 363 ps**（当前支持点中 6400/6000/5600 等；5500 的 tWCK=364ps 及更慢点不满足）。
- 当门控不满足时：UI 将 `Command Bus Training`、`CA Vref Training` 复选框自动置 0 并禁用，显示提示 “firmware forces command_bus_training=0 and ca_vref_training=0 at runtime”；切回合法主频时恢复用户之前的选择。
- 当 `Initial Training` 取消勾选时：UI 提示 `initial_training=0` 跳过主频训练，仅用于 `SPHY_V9R8_EMUL=1` 仿真，不建议真实芯片使用；CBT/CA Vref 也会被置 0/禁用（取决于 `initial_training` 前置条件）。
- 这些 UI 行为只影响最终写入 timing table 的字段值；固件侧仍保留自己的运行时判断（即使旧表里写了 1，门控失败时固件也会在 RAM 中改成 0）。

---

## 5. 未知板型与 `PHY ODT` 的运行时行为

当前 `SCP-firmware/product/arise2/module/arise2_omc/src/mod_arise2_omc.c::arise2_omc_start()`（`TARGET_MACHINE_ARISE_CHIP`）按板型强制覆盖：

| 板型 | `phy_odt` | `otd_ck/cs/ca` |
|---|---:|---|
| PMIC / 21A / 24A | 5 | 1 / 1 / 1 |
| 20A3 | 6 | 0 / 0 / 0 |
| Laptop | 7 | 0 / 0 / 0 |
| HH_MINIPC | 6 | 0 / 0 / 0 |
| **未知/识别失败（else）** | **保留 timing table 值**（默认表为 5） | **保留 timing table 值**（默认表为 1/1/1） |

因此：

- **已识别板型**：SoC chip 实板上 timing table 的 `phy_odt` 以及 `otd_ck/cs/ca` 会被上述板型值覆盖，不能依靠 timing table 改变这些参数。
- **未知/识别失败板型**：`mod_arise2_omc.c::arise2_omc_start()` 的 else 分支已改为**保留 timing table 中的 `phy_odt` 与 `otd_ck/cs/ca`**，并打印 `Get Power-Board Type Fail: keep timing-table phy_odt=... otd=...` 日志。工厂默认 timing table 本身就是 `phy_odt=5`、`otd=1/1/1`，因此未修改表的默认行为不变；客户为未知板型生成自定义表后可以直接调试这些参数。
- **GPU mode**（`arise2_gpu` `gpu_ramfw/gpu_onestagefw`）：无板级覆盖，`orbit_init()` 直接读取 timing table 中的 `phy_odt`；默认表值为 6（DDR6400 调优值），客户修改后生效但需满足 0..7 和 MR17 SOC_ODT/SI 约束。MR ODT Codes 覆盖值仅由 mask bit 启用；默认 mask=0 时保留 GPU `mr_config.h` 的 LP5 调优值（DQ_ODT=4/CA_ODT=1/CS_ODT_OP=0），客户显式设覆盖则按表值写入。

### 5.1 安全边界

- 未知板型保留表值依赖 `mod_arise2_omc.c` 的新 else 分支；旧固件仍会强制 5/1/1/1。客户替换 timing table 到旧固件时不会获得该项调试能力，需要配套新固件。
- 已识别板型（PMIC/21A/24A/20A3/Laptop/HH_MINIPC）仍按上表覆盖，保证量产板信号完整性/ODT 行为不变。

---

## 6. MR 寄存器能否一起开放到 timing table？

### 6.1 当前状态

当前 timing table 不能任意覆盖全部 MR，但已通过 3.5 节的 **MR ODT Codes 白名单 mask** 开放 DQ/CA/SOC/WCK/NT-DQ/CS ODT code 及若干 ODT enable/位（append-only 尾部）；其余 MR 仍只能通过已暴露的 timing/ODT 字段间接影响：

- `orbit_config` 里存在 `lp4_mr1/lp4_mr2/lp4_mr3/lp4_mr11/lp4_mr12/lp4_mr13/lp4_mr14/lp4_mr22` 和 `lp5_mr2/lp5_mr3/lp5_mr10/lp5_mr11/lp5_mr12/lp5_mr16/lp5_mr17/lp5_mr18` 字段，但它们主要是**运行时影子缓存**：`orbit_mrw_command()` 在发送 MRW 后把值写回这些字段。
- 启动时的 MR 初始值在 `orbit_init.c::orbit_timing_param_mrw_lpddr4/lpddr5()` 中由 compile-time 常量（`mr_config.h` 的 `LPDDR4_*`/`LPDDR5_*`）+ timing entry flag（`write_odt`/`nt_odt`/`read_dbi`/`write_dbi`/link parity/`bank_mode`/`wck_*`/PST 等）+ 少量 orbit 字段（`ca_odt`、LP5 的 `otd_ck/cs/ca`、`zq_bg_mode` 等）现场拼装；并不是从 `lp4_mr*`/`lp5_mr*` 影子字段读取初始值。
- 所以**直接改 timing table 里的 `lp4_mr*`/`lp5_mr*` 字节不会生效**（启动时会被 MRW 覆盖；部分字段仅在某些 reboot 路径被读取为上次状态）。
- 本次新增的 `odt_override_mask` + `odt_*_code/en` 位于 `region_end` 之后的表尾白名单块（旧表零填充=0，无版本头），由固件解析后替换对应 `mr_config.h` 宏的初值；它不覆盖 Vref、DFE、驱动强度等其他 MR 字段。

### 6.2 如果要开放任意 MR 修改（设计建议）

需要固件 + 工具 + 表结构一起改，不能只在 GUI 加输入框：

1. **显式覆盖接口**：新增白名单 MR override 字段（如 `mr_override_mask` + `mr_override_value[]`，或版本化 v2 timing table header）和 magic/version/CRC；不要复用现有影子字段。
2. **固件应用**：在 `orbit_timing_param_mrw_lpddr4/lpddr5()` 构造 `mr[]` 后、发出 MRW/DFS 队列前，仅对 mask 允许的 MR 应用覆盖值；保留位/只读位必须按 JEDEC 屏蔽或校验；DFS 队列后续使用的同一份 MR 值要一致。
3. **工具与校验**：在生成器/GUI/JSON 中增加 MR 字段和合法范围/位域定义；检查 MR 值与 timing entry/orbit 字段的一致性（如 ODT、SOC_ODT、Vref、FPS/CBT 位）；替换工具需校验版本/布局与未支持字段。
4. **实板验证**：MR 参数错误可能导致无法启动/训练失败/信号完整性问题，必须有安全恢复路径和板测矩阵。
5. **短期替代**：DQ/CA/SOC/WCK/NT-DQ/CS ODT code 及对应 enable 已可通过 3.5 节 timing table 白名单覆盖；其余固定 MR 常量（Vref、DFE、驱动强度/PDDS 等）仍需直接修改 `mr_config.h` 并重编固件（SCP / arise2_gpu），不能只改 timing table。

**当前未直接实现任意 MR 覆盖的原因（继续推进前需先解决）：**

- SCP `orbit_config` 位于 `EMMC_CM4_DDR_CONG_BASE`（0x1800 = 6144 B）；双通道 ctypes/固件结构已占 5944 B，剩余约 200 B，无法直接加入覆盖 64 个 MR 的完整 `mask/value` 表；需要扩大 DDR_CONG 区域或设计独立版本化 timing-table container，同时调整 memory map，风险高且需要板测。
- 现有 FIP/FWPK `scp-timing` 槽位是裸 4 KiB 表，没有版本/CRC 头；旧固件会静默忽略新增字段，若工具生成 MR 覆盖表但烧录到旧固件，客户会误以为覆盖生效。必须先有可校验的版本/能力标识，并让替换工具在目标不支持时明确拒绝。
- MR 初始化与 DFS MR 队列（`orbit_dfs_command`）、CBT/FSP 动态 MR16/18/12/14/15 路径耦合；任意覆盖必须区分一次性初始值、每频点值、DFL/FSP 位和训练结果写回，否则可能训练失败或 DFS 切频后配置丢失。需要在固件中实现白名单 + 位域校验 + 实板恢复方案后再开放。

### 6.3 当前已可通过 timing table 影响 MR 的字段汇总

- ODT/CA ODT/ODT 开关：`ca_odt`、`otd_ck/cs/ca`（仅 LP5）、`phy_odt`（GPU 或非覆盖固件）、`write-odt-upto`、`nt-odt-upto`，以及 3.5 节的 MR ODT Codes 白名单字段（`odt_override_mask`/`odt_*_code`/`odt_wck_en`/`odt_cs_odt_op`/X8/LP4 ODTE/ODTD）。
- DBI/LECC：`read-dbi-upto`、`write-dbi-upto`、`read-lecc-upto`、`write-lecc-upto`（LP5）。
- Post-amble/PST/频率模式：`rpste-upto`、`wpste-upto`（LP4）、`bg-mode-upto`、`wck-1to4-upto`、`wck-hf-upto`、`wck-always-on-from/upto`、`wck-pst1/2-upto`、`rdqs-pst1/2-upto`。
- ZQ：`zq_bg_mode`（LP5，MR28 ZQ 模式）。
- 训练相关 orbit 字段见第 2 节。
- 板级 MRR lane/inversion：`mrr_byte_lane`、`byte_lane_inversion`（已暴露于 UI/CLI/JSON，限制 0..0xFF；详见第 3.4 节）。“MR 寄存器开放”仍指任意 MR override（如 MR11/MR17 的任意 bit/电阻码/Vref），与上述 lane/inversion 字段不同；后者只影响 MRR 返回 lane/bit 顺序，不改变 MR 寄存器编程值。

---

## 7. 相关文档

- 频率计划与 MT/s UI：`docs/customer-frequency-plan-guide.md`
- SoC/GPU 固件类型识别与 timing table 替换：`docs/firmware-timing-replace-guide.md`
- timing table 变量总表：`docs/timing-table-variables-and-examples.md`
- 参数关系与 SCP 传递：`docs/parameter-relationships.md`
- 仓库内维护 skill：`.opencode/skills/ddr-timingtable-maintenance/SKILL.md`
