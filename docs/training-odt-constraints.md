# Training / ODT / MR 寄存器约束与字段定义

> 适用范围：`ddr_timingtable_gen_tool` Web GUI / GitHub Pages 静态页面 / CLI / JSON / API，以及 SCP-firmware / arise2_gpu 固件行为说明。
>
> 基准版本：2026-12-31。相关实现：`templates/gui.html`、`orbit_field_registry.py`、`ddr_config_init.py`、`gen_timing_params`、`firmware_image.py`；固件侧 `SCP-firmware/product/arise2/module/arise2_omc/src/{orbit_init.c,mod_arise2_omc.c}`、`arise2_omc/include/{mr_config.h,arise2_omc.h}`、`arise2_phy_v9r8/src/sphy_v9r8_functions.c`。

## 1. 先看结论

1. **Training 选项写入 timing table，但不是所有位都能自由控制训练行为**：存在频率门控、前置条件、冷/热启动差异和 wck_on 档临时屏蔽。
2. **`PHY ODT` 是 3-bit 编码，合法范围 0..7**（不是 0..15）；由 PHY `zq_con6.ZQ_DS0/DS1_TERM` 及 DVFS0/1 副本使用。
3. **当前 SoC chip 固件会在运行时按板型覆盖 `phy_odt`（以及 `otd_ck/cs/ca`）**；未知板型走 else 分支固定为 5，因此当前速度表里的 `phy_odt` 在 SoC 实板上不生效。GPU mode 没有该板级覆盖，使用 timing table 中的值。
4. **`otd_ck/cs/ca` 只有 LP5 路径使用（MR17 OP[3]/[4]/[5]）**；LP4 路径当前使用编译期常量 `LPDDR4_ODTE_CK/CS`、`LPDDR4_ODTD_CA`（MR22 OP[3]/[4]/[5]），timing table 里的 `otd_*` 值被忽略。
5. **UI/CLI/JSON 对 ODT/MR 相关参数做范围/枚举校验，超过范围报错**（前端字段级/Generate 校验 + 后端 `orbit_field_registry.validate_orbit_values` / `ddr_config_init` / `gen_timing_params`）。
6. **主频变化会动态门控 CBT / CA Vref Training**：UI 根据当前 Main Frequency 自动禁用/清零不满足条件的 `command_bus_training` 和 `ca_vref_training`，并显示提示；切回合法主频时恢复之前的选择。
7. **当前不能直接把任意 MR 寄存器作为 timing table 配置项开放**：`orbit_config` 中已有的 `lp4_mr*` / `lp5_mr*` 是运行时影子缓存，不是初始化输入；要开放任意 MR 覆盖需要固件与工具一起做版本化接口改动（见第 6 节）。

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

RZQ 典型值为 240Ω，ODT code N 通常表示 `RZQ / N`（具体以 PHY/DRAM spec 为准）。

| UI 字段 / 字段名 | 类型与范围 | 最终位置 / MR 定义 | 当前代码 / 约束 |
|---|---|---|---|
| `PHY ODT` / `orbit-phy-odt` / `phy_odt` | 整型 **0..7**（3-bit） | SPHY-V9R8 `zq_con6.ZQ_DS0_TERM`（bits[5:3]）、`ZQ_DS1_TERM`（bits[13:11]），以及 DVFS0/1 bank 的 `ZQ_DS0/1_TERM`（bits[18:16]/[26:24]） | Code 1=240Ω、2=120Ω、3=80Ω、4=60Ω、5=48Ω、6=40Ω、7≈34Ω；0 按 PHY/DRAM spec 为关闭/Hi-Z。**SoC chip 覆盖表**：PMIC/21A/24A/unknown=5，20A3=6，Laptop=7（同时覆盖 `otd_ck/cs/ca`）。GPU 无覆盖，使用表值（DDR6400 调优默认 6，LP5 应与 MR17 SOC_ODT=6 匹配）。GUI 原 0..15 已收紧为 0..7；越界前后端均报错 |
| `OTD CK` / `orbit-otd-ck` / `otd_ck` | 0/1 | LP5：MR17 OP[3] `ODTD_CK`（CK ODT termination disable）；LP4：MR22 OP[3] 使用编译期 `LPDDR4_ODTE_CK`（当前 0） | LP5 由 `cfg->otd_ck` 写入；LP4 路径当前不使用 `cfg->otd_ck`。SoC 板型可能运行时覆盖 |
| `OTD CS` / `orbit-otd-cs` / `otd_cs` | 0/1 | LP5：MR17 OP[4] `ODTD_CS`；LP4：MR22 OP[4] 使用编译期 `LPDDR4_ODTE_CS`（当前 0） | 同上；LP4 当前不使用 `cfg->otd_cs` |
| `OTD CA` / `orbit-otd-ca` / `otd_ca` | 0/1 | LP5：MR17 OP[5] `ODTD_CA`；LP4：MR22 OP[5] 使用编译期 `LPDDR4_ODTD_CA`（当前 0） | 同上；LP4 当前不使用 `cfg->otd_ca` |
| `CA ODT` / `orbit-ca-odt` / `ca_odt` | 0/1 | 使能时写 MR11 OP[6:4] CA ODT 码：LP4 `LPDDR4_CA_ODT=2`（120Ω）、LP5 `LPDDR5_CA_ODT=2`（120Ω）；0 关闭 | ODT code 是 `mr_config.h` 编译期常量，不能在 timing table 单独改阻抗码 |
| `Write ODT` / `write-odt-upto` | LP4 **0..1249 ps**；LP5 **0..10000 ps** | 逐 period 阈值 `write_odt = (threshold >= period)`；启用时写 MR11 OP[2:0] DQ_ODT：LP4 `LPDDR4_DQ_ODT=3`（80Ω）、LP5 `LPDDR5_DQ_ODT=5`（48Ω） | 这是阈值不是阻抗码；LP4 后端旧行为会把 >1249 钳位到 1249，Web UI/新校验应报范围错误；支持 ps 或 MT/s 显示（`MT/s = 2,000,000 / ps`） |
| `NT-ODT` / `nt-odt-upto` | LP5 **0..10000 ps** | 逐 period 阈值 `nt_odt = (threshold >= period)`；启用时 MR11 OP[3] NT_ODT_EN=1，MR41 OP[7:5] = `LPDDR5_NT_DQ_ODT=3`（80Ω） | LP5 only；MR41 code 写入在 `proc_cbt` 路径跳过；需 DRAM 支持 NT-ODT |
| `Enhanced NT-ODT` / `enhanced-nt-odt` | 0/1（checkbox） | timing 参数 `LPDDR5_ENHANCED_NT_ODT`；设备能力对应 MR0 OP[0] | LP5 only；`orbit_init.c` 中 MR0 OP[0] 校验当前被注释掉，不匹配不会被固件拒绝，需按颗粒 spec 确认 |
| `Read DBI` / `read-dbi-upto`、`Write DBI` / `write-dbi-upto` | **0..10000 ps** | 逐 period 阈值（`>=`），控制 timing entry `read_dbi`/`write_dbi`；MR3 OP[6] Read DBI / OP[7] Write DBI（LP4/LP5） | 阈值不是固定 MR 位；按 period 变化 |
| `Read LECC` / `read-lecc-upto`、`Write LECC` / `write-lecc-upto` | LP5 **0..10000 ps** | 严格 `period < threshold`；控制 `read_link_parity`/`write_link_parity`，写 MR22 OP[6] RECC / OP[4] WECC（LP5）；同时影响 memcfg 表 | LP5 only；在慢速/wck-off DFS 点固件可能清除 link parity |
| `RPSTE` / `rpste-upto`、`WPSTE` / `wpste-upto` | LP4 **0..10000 ps** | `rpste` 控制 LP4 MR1 OP[7] RPST；`wpste` 控制 timing entry 的 post-amble flag（MR3 WPST 使用编译期 `LPDDR4_WPST=0`） | LP4 only；`threshold >= period` |
| `BG Mode` / `bg-mode-upto` | LP5 **0..10000 ps** | 逐 period 阈值控制 `bank_mode`，写 MR3 OP[3]（16-bank/bank-group） | LP5 only |
| `WCK 1:4` / `wck-1to4-upto` | **0..10000 ps** | `wck_ratio = (threshold >= tWCK) ? 4 : 2`；MR18 OP[7] CKR 在 ratio=2 时为 1；同时影响 memcfg/PHY | 必须使支持的 LP5 频点映射正确（314/333/357/364/418/556/628 → ratio 4，2500 → ratio 2）；否则频率校验拒绝 |
| `WCK HF` / `wck-hf-upto` | LP5 **0..10000 ps** | 控制 `wck_fm`；写 MR18 OP[3] WCK_FM | LP5 only |
| `WCK Always-On From/Upto` / `wck-always-on-from` / `wck-always-on-upto` | **0..10000 ps**（0=unbounded/1e6） | 控制 `wck_on`；写 MR18 OP[4] WCK_ON；有效窗口 `[upto_eff, from_eff]` | 名称与直觉相反；`0` 映射为无界 |
| `WCK PST1/2` / `wck-pst1-upto` / `wck-pst2-upto`；`RDQS PST1/2` | **0..10000 ps** | 控制 `wck_pst`/`rdqs_pst` 等 timing entry，写 LP5 MR10（WCK/RDQS post-amble 字段） | `pst2 <= pst1`；LP5 only |
| 其他 training / 周期字段 | 0/1 或上表范围 | 见第 2 节 | `orbit_field_registry` 中 `choices` 校验 0/1；数值型按 registry 范围校验；未知参数类型报错 |

> 说明：LP4 `otd_ck/cs/ca` 和 `ca_odt` 的阻抗/使能常量在 `mr_config.h` 中；LP4 路径写 MR22/MR11 使用的是 `LPDDR4_ODTE_CK/CS`、`LPDDR4_ODTD_CA`、`LPDDR4_CA_ODT` 等编译期定义。若要客户通过 timing table 修改 LP4 的这些 MR 位，需要同时修改固件使 `orbit_timing_param_mrw_lpddr4()` 读取表字段（见第 6 节）。

### 3.1 校验与错误提示

工具在两个层面校验：

1. **前端**（`templates/gui.html`）：
   - `orbit-phy-odt`、`write-odt-upto`、`nt-odt-upto`、`wck-*`、`*-lecc-upto`、DBI、RPSTE/WPSTE、校准周期等所有数值字段均在 `FIELD_RANGES` 中定义范围；
   - 输入框失焦即显示对应字段的 `field-error-msg`（如 `Valid: 0-7 code` / `Valid: 0-1249 ps`）；
   - 点击 **Generate Binary** 时 `validateTimingRanges()` 会重新校验所有数值字段（包括折叠卡片内字段），任一超范围会在状态区列出字段名、当前值、合法范围并拒绝生成。
2. **后端**（`orbit_field_registry.py` + `ddr_config_init.py` + `gen_timing_params`）：
   - `validate_orbit_values()` 统一检查 `choices`、`jedec_min`、`jedec_max`；
   - `gen_timing_params` 在解析 CLI/`--config` 后、以及合并 `--orbit-config-json` 后都执行校验，失败退出并打印 `orbit_config validation failed: ...`；
   - `ddr_config_init()` 直接调用方（含 GUI/Web/API）传入非法范围也会抛出 `ValueError`；
   - `firmware_image.replace_timing_in_bytes()` 的兼容性检查**不专门校验** training/ODT/MR 位，替换报告只做既有拓扑/容量/类型检查和字节级验证；修改这些位后仍需自行验证。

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
| `phy_odt` | 5 | **5**（SoC；GPU DDR6400 调优版 6） | 3-bit；0..7 |
| `ca_odt` / `otd_ck` / `otd_cs` / `otd_ca` | 1 | **1 / 1 / 1 / 1** | 0/1 |
| training 开关 / `periodic_training` | 1 | **全部 1** | 0/1 |

- **`periodic_training_period` 说明**：SCP 源码字面量 `164000` 赋给 `uint16_t` 字段，实际存储为 `32928`；旧版 UI 显示 `164000` 容易让客户误以为写入的是 164000。当前 UI 与 `ddr_config_init.py`/`gen_timing_params`/registry 默认值统一为有效值 **32928**，并把范围收紧到 `1000..65535`，越界前后端报错。
- UI 默认值定义在 `templates/gui.html`（与 `orbit_field_registry.py` 的 `default`、`ddr_config_init.py` 对应），后续代码默认值改变时需同步修改并跑 `tests.test_ui_roundtrip` / `tests.test_ddr_config_init` / `tests.test_gui_matrix`。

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
| PMIC / 21A / 24A / 未知/识别失败（else） | 5 | 1 / 1 / 1 |
| 20A3 | 6 | 0 / 0 / 0 |
| Laptop | 7 | 0 / 0 / 0 |
| HH_MINIPC | 6 | 0 / 0 / 0 |

因此：

- **已识别板型**：SoC chip 实板上 timing table 的 `phy_odt` 以及 `otd_ck/cs/ca` 会被上述值覆盖，不能依靠 timing table 改变这些参数。
- **未知/识别失败板型**：当前 else 分支仍然强制 `phy_odt=5`、`otd=1/1/1`，所以 **timing table 设置也不会生效**（仅打印 `Get Power-Board Type Fail`）。
- **GPU mode**（`arise2_gpu` `gpu_ramfw/gpu_onestagefw`）：无板级覆盖，`orbit_init()` 直接读取 timing table 中的 `phy_odt`；默认表值为 6（DDR6400 调优值），客户修改后生效但需满足 0..7 和 MR17 SOC_ODT/SI 约束。

### 5.1 更方便客户调试的固件修改建议（尚未修改固件时）

推荐在未知板型分支保留 timing table 值而不是写死 5，同时保留明确日志（默认表仍是 5，客户未改表时行为不变，改了表即可调试）：

```c
else
{
    /* Unknown board: keep timing-table phy_odt/otd_* values for debugging.
     * Factory default table already contains phy_odt=5, otd_ck/cs/ca=1. */
    FWK_LOG_CRIT("Get Power-Board Type Fail: keep timing-table phy_odt=%u otd=%u/%u/%u",
                 omc_config->phy_odt, omc_config->otd_ck,
                 omc_config->otd_cs, omc_config->otd_ca);
}
```

如需严格区分“生产安全默认”和“调试放开”，可再加编译期开关（默认生产 fallback 5；调试构建用 `-DARISE2_UNKNOWN_BOARD_KEEP_TABLE_ODT=1` 保留表值），或仅对未知板型启用表值。GPU mode 已经按表值工作，无需该修改。

---

## 6. MR 寄存器能否一起开放到 timing table？

### 6.1 当前状态

当前 timing table 只能通过**已暴露字段**间接影响 MR 寄存器，不能任意覆盖全部 MR：

- `orbit_config` 里存在 `lp4_mr1/lp4_mr2/lp4_mr3/lp4_mr11/lp4_mr12/lp4_mr13/lp4_mr14/lp4_mr22` 和 `lp5_mr2/lp5_mr3/lp5_mr10/lp5_mr11/lp5_mr12/lp5_mr16/lp5_mr17/lp5_mr18` 字段，但它们主要是**运行时影子缓存**：`orbit_mrw_command()` 在发送 MRW 后把值写回这些字段。
- 启动时的 MR 初始值在 `orbit_init.c::orbit_timing_param_mrw_lpddr4/lpddr5()` 中由 compile-time 常量（`mr_config.h` 的 `LPDDR4_*`/`LPDDR5_*`）+ timing entry flag（`write_odt`/`nt_odt`/`read_dbi`/`write_dbi`/link parity/`bank_mode`/`wck_*`/PST 等）+ 少量 orbit 字段（`ca_odt`、LP5 的 `otd_ck/cs/ca`、`zq_bg_mode` 等）现场拼装；并不是从 `lp4_mr*`/`lp5_mr*` 影子字段读取初始值。
- 所以**直接改 timing table 里的 `lp4_mr*`/`lp5_mr*` 字节不会生效**（启动时会被 MRW 覆盖；部分字段仅在某些 reboot 路径被读取为上次状态）。

### 6.2 如果要开放任意 MR 修改（设计建议）

需要固件 + 工具 + 表结构一起改，不能只在 GUI 加输入框：

1. **显式覆盖接口**：新增白名单 MR override 字段（如 `mr_override_mask` + `mr_override_value[]`，或版本化 v2 timing table header）和 magic/version/CRC；不要复用现有影子字段。
2. **固件应用**：在 `orbit_timing_param_mrw_lpddr4/lpddr5()` 构造 `mr[]` 后、发出 MRW/DFS 队列前，仅对 mask 允许的 MR 应用覆盖值；保留位/只读位必须按 JEDEC 屏蔽或校验；DFS 队列后续使用的同一份 MR 值要一致。
3. **工具与校验**：在生成器/GUI/JSON 中增加 MR 字段和合法范围/位域定义；检查 MR 值与 timing entry/orbit 字段的一致性（如 ODT、SOC_ODT、Vref、FPS/CBT 位）；替换工具需校验版本/布局与未支持字段。
4. **实板验证**：MR 参数错误可能导致无法启动/训练失败/信号完整性问题，必须有安全恢复路径和板测矩阵。
5. **短期替代**：需要调整固定 MR 常量（如 DQ/CA ODT 电阻码、SOC_ODT、Vref、DFE 等）时，直接修改 `mr_config.h` 并重编固件（SCP / arise2_gpu），而不是只改 timing table。

### 6.3 当前已可通过 timing table 影响 MR 的字段汇总

- ODT/CA ODT/ODT 开关：`ca_odt`、`otd_ck/cs/ca`（仅 LP5）、`phy_odt`（GPU 或非覆盖固件）、`write-odt-upto`、`nt-odt-upto`。
- DBI/LECC：`read-dbi-upto`、`write-dbi-upto`、`read-lecc-upto`、`write-lecc-upto`（LP5）。
- Post-amble/PST/频率模式：`rpste-upto`、`wpste-upto`（LP4）、`bg-mode-upto`、`wck-1to4-upto`、`wck-hf-upto`、`wck-always-on-from/upto`、`wck-pst1/2-upto`、`rdqs-pst1/2-upto`。
- ZQ：`zq_bg_mode`（LP5，MR28 ZQ 模式）。
- 训练相关 orbit 字段见第 2 节。

---

## 7. 相关文档

- 频率计划与 MT/s/Gbps UI：`docs/customer-frequency-plan-guide.md`
- SoC/GPU 固件类型识别与 timing table 替换：`docs/firmware-timing-replace-guide.md`
- timing table 变量总表：`docs/timing-table-variables-and-examples.md`
- 参数关系与 SCP 传递：`docs/parameter-relationships.md`
- 仓库内维护 skill：`.opencode/skills/ddr-timingtable-maintenance/SKILL.md`
