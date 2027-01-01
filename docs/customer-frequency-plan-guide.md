# 客户频率修改参考：Main Frequency (MT/s) / Periods / DFS Levels

> 适用范围：使用 DDR Timing Table Generator（Web GUI / GitHub Pages 静态页面 / CLI / JSON / API）生成或修改 Arise2 DDR timing table 的客户。
>
> 基准版本：2026-12-31（`freq_plan.py` 频率联动校验已生效）。配套预编译 SCP/GPU mode 固件使用 **table-only PLL 与固定 rate map**（`ORBIT_PLL_SOLVER_EN=0`）。

## 1. 先看结论

频率计划由 3 组输入共同决定，但只有 **1 个主频最高速率**：

| 界面字段 | 含义 | 客户界面单位 | 作用 |
|---|---|---|---|
| **Main Frequency (`dram-tck`)** | `orbit_config.dram_t_ck`，主频/启动频率 | **MT/s** | 最高有效频率；下拉选项以 MT/s 为主，并附内部 tCK/tWCK ps 方便核对 |
| **DFS Levels 0..2** | `orbit_config.dfs_lvl_t_ck[0..2]` | **MT/s**（`0` = 未使用） | 主频以下的 DVFS 档位；下拉按支持点自动过滤顺序，选项附带 tCK/tWCK ps 参考 |
| **Periods / Data Rates** | 生成 timing table 的周期列表（只读自动派生） | **MT/s**，小字显示 LP5 tWCK / LP4 tCK ps 参考 | 根据所选 Main/DFS 自动派生并换算成实际 DDR 数据速率；客户无需手算 WCK ratio |
| **Freq Level** | `DDR_FREQ_LEVEL` 预设（0..4） | 无 | 一键套用预设 Main + DFS + `timingtable_size` + Periods；选择后会覆盖手工修改 |

关键规则：

1. **最高速率只看 `Main Frequency`（界面以 MT/s 显示，对应 orbit 内部 `dram_t_ck`）**；`Freq Level` 是主频/DFS 的预设选择器，不是独立运行期字段。
2. **修改 `Freq Level` 会整套重置 Main / DFS / Periods 预设**；需要自定义频率时，先选好 Freq Level，再手工修改 Main / DFS / Periods。
3. 手工修改三者后不会自动互相改写，必须自行保持一致；点击 **Generate Binary** 时工具会强制校验，不一致会拒绝生成并提示原因。
4. **不能任意填写频率**：当前预编译固件只支持第 2 节列出的有限频点；其他频率会被工具拒绝，需要固件侧扩展 PLL/rate-map 或启用 PLL solver 后才能支持。
5. 最多 **4 个有效频率点** = 1 个 Main + 最多 3 个 DFS；`timingtable_size` 自动等于有效点数，无需单独填写。

---

## 2. 当前固件支持的频率点

预编译固件运行时只认识以下频率；有效 Main/DFS 必须全部来自对应列表（且与 timing table 精确匹配）：

### 2.1 LPDDR5（LP5）支持列表

| 内部 tCK（ps） | 产品速率档位 | 对应 Periods tWCK（ps） | WCK ratio | 备注 |
|---:|---:|---:|---:|---|
| 1256 | 6400 | 314 | 4:1 | 内置 Level 0 主频 |
| 1332 | 6000 | 333 | 4:1 | 内置 Level 1 主频 |
| 1428 | 5600 | 357 | 4:1 | 非内置预设，可用作自定义 Main/DFS |
| 1456 | 5500 | 364 | 4:1 | 内置 Level 2 主频 |
| 1672 | 4800 | 418 | 4:1 | 各档常见 DFS |
| 2224 | 3600 | 556 | 4:1 | 非内置预设，可用作自定义 Main/DFS |
| 2512 | 3200 | 628 | 4:1 | 内置 Level 4 主频 |
| 5000 | 800 | 2500 | 2:1 | 各档最低频 DFS |

### 2.2 LPDDR4（LP4）支持列表

| 内部 tCK（ps） | 产品速率档位 | 对应 Periods（ps） | WCK ratio | 备注 |
|---:|---:|---:|---:|---|
| 471 | 4246 | 471 | 2:1 | 内置 Level 0/1 主频 |
| 938 | 2133 | 938 | 2:1 | 内置 Level 2 主频 |
| 1631 | 1226 | 1631 | 2:1 | 内置 Level 3 主频 |
| 2500 | 800 | 2500 | 2:1 | 内置 Level 4 主频/最低频 |

> **MT/s**：DDR 数据速率以 `MT/s` 表示（例如 LPDDR5-6400 = `6400 MT/s`，LPDDR4-4266 = `4246 MT/s`）。
>
> 说明：LP5 产品速率名 6400/5500 对应 PLL 实际约 6368/5496 MHz；上表为软件内部 tCK 与对外命名约定。LP4 的 `Periods` 直接使用内部 tCK，不再乘 ratio。

---

## 3. 内置 Freq Level 预设

选择 `Freq Level` 会自动套用下表（同时更新 Main、DFS、`timingtable_size` 和 Periods）：

### 3.1 LPDDR5

| Freq Level | 主频档位 | 主频内部 tCK (ps) | DFS Levels | 有效点数 | Periods 预设（tWCK） |
|---:|---:|---:|---|---:|---|
| 0 | 6400 | 1256 | 1672, 2512, 5000 | 4 | 314, 418, 628, 2500 |
| 1 | 6000 | 1332 | 1672, 2512, 5000 | 4 | 333, 418, 628, 2500 |
| 2 | 5500 | 1456 | 1672, 2512, 5000 | 4 | 364, 418, 628, 2500 |
| 3 | 4800 | 1672 | 2512, 5000 | 3 | 418, 628, 2500 |
| 4 | 3200 | 2512 | 5000 | 2 | 628, 2500 |

### 3.2 LPDDR4

| Freq Level | 主频档位 | 主频内部 tCK (ps) | DFS Levels | 有效点数 | Periods 预设（内部 tCK） |
|---:|---:|---:|---|---:|---|
| 0 / 1 | 4246 | 471 | 938, 1631, 2500 | 4 | 471, 938, 1631, 2500 |
| 2 | 2133 | 938 | 1631, 2500 | 3 | 938, 1631, 2500 |
| 3 | 1226 | 1631 | 2500 | 2 | 1631, 2500 |
| 4 | 800 | 2500 | 无 | 1 | 2500 |

---

## 4. 必须同时满足的约束（完整清单）

### 4.1 数量与顺序

1. 有效点数 = 1 个 Main + 0..3 个 DFS，**总数不超过 4**（`timingtable_size` ∈ 1..4）。
2. **Main 必须是所有有效点中数值最小的 tCK（最快频率）**。
3. **DFS 必须严格慢于 Main 且严格递增**：`Main < DFS0 < DFS1 < DFS2`（均为内部 tCK）。
4. 主频和所有有效 DFS 必须**互不相同**。
5. DFS 槽位必须从 **Level 0 开始连续**：例如 `[1672, 2512, 0]` 合法；`[0, 2512, 5000]` 或 `[1672, 0, 5000]` 非法（中间不能有空槽）。
6. 未使用的 DFS 槽位必须为 **0**；GUI 中在下拉框选择 `0 — unused` 后，后续 DFS 槽会自动清零并禁用。
7. `timingtable_size` 自动 = 1 + 有效 DFS 非零数量，不需要也不能单独填写；把某 DFS 选为 0 即减少有效档位。

> **GUI 固定选项交互（2026-12-31 更新）**：
> - `Main Frequency` 和 `DFS Levels 0..2` 都是**受约束下拉框**，以 **MT/s** 显示，
>   只列出当前 DRAM 支持的固定频点（选项后附内部 tCK/tWCK ps 参考）；
>   DFS 下拉会根据当前 Main / 前一个 DFS 自动过滤，只允许选择 `0 — unused` 或比前一个点更慢的
>   支持频点，从 UI 上避免填出不支持频率、重复、乱序或中间空洞。
> - `Periods / Data Rates` 不再是可编辑输入框：由 Main + 有效 DFS 自动派生并以只读方式显示
>   **MT/s**，小字显示 LP5 tWCK / LP4 tCK ps 与 LP5 内部 tCK/ratio 参考；每个 DFS 槽
>   只有在前一个槽非 0 时才可继续选择（选 0 会停止后续 DFS）。
> - 选择 `Freq Level` 预设仍会一次性套用整套 Main / DFS / Periods；手工修改任一频率下拉框后，
>   界面标记切换为 **Custom (supported points)**。
> - 高级/调试入口保留在折叠的 **Advanced / Debug Frequency Options** 卡片中：包含
>   `min-dram-tck`、`wck-1to4-upto` 以及“额外未使用 Period 行（debug only）”输入；普通客户保持默认/留空。
> - 加载旧 JSON/二进制时：如果包含不支持的 Main/DFS 值，会保留原值并以警告标出，要求客户从
>   支持下拉列表重新选择后才允许生成；如果 Periods 与当前选择自动派生结果不一致，也会提示
>   并要求重新选择，不会静默改写；合法的自定义支持组合会标明 Custom。

### 4.2 Periods ↔ 内部 tCK 换算与精确匹配

1. **LPDDR4**：`Periods`（LP4 下即内部 tCK）：`内部 tCK = period`。
2. **LPDDR5**：`Periods`（tWCK）按 `wck-1to4-upto` 换算为内部 tCK：
   - 当 `period <= wck-1to4-upto`：ratio = 4，`内部 tCK = period × 4`；
   - 当 `period > wck-1to4-upto`：ratio = 2，`内部 tCK = period × 2`。
   - 界面与 SCP/GPU 构建默认 `wck-1to4-upto = 630`，因此 LP5 预设：314→1256、333→1332、357→1428、364→1456、418→1672、556→2224、628→2512；2500→5000。直接调用 CLI 时裸默认值为 **625**（为保持原始工具行为），所以 CLI 生成含 `628→2512` 的 LP5 预设（如 Level 0/4）时必须显式传 `--wck-1to4-upto 630`。
   - **注意**：如果把 `wck-1to4-upto` 改小（例如 625），628 会按 ×2 变成 1256，不再匹配 2512，工具会拒绝；修改频率时请同时确认该阈值。
3. Main 和每个有效 DFS 必须**精确等于** `Periods` 换算后的某一条内部 tCK（整数完全相等，不支持近似/容差匹配）。
4. 这些活动点必须出现在 **前 4 条 timing entry** 中：固件 `orbit_init()/orbit_dfs()` 只搜索 `timing_params[0..3]`；如果活动点在后面的 entry 里，固件会返回 `ORBIT_ERR_NO_DRAM_FREQUENCY`。
5. `Periods` 存储上限：LP4 最多 6 条、LP5 最多 5 条；但超出前 4 条且未被 Main/DFS 引用的条目不会参与启动/切频查找。GUI 默认只生成 Main + 有效 DFS 对应的 Periods；额外未使用行只在 Advanced / Debug 卡片中输入（debug only，追加在活动点之后，仍需满足 memcfg/去重/`min-dram-tck` 等校验）。
6. `Periods` 换算出的内部 tCK **不能重复**（例如 LP5 中 314 和 628 在阈值 625 下都会得到 1256，属于重复，会被拒绝）。GUI 自动派生时已避免重复；手工 JSON/CLI 或 Advanced 额外行仍需满足。
7. 每个 `Periods` 必须满足 `period >= min-dram-tck`（单位与 Periods 相同：LP5 为 tWCK，LP4 为 tCK）。GUI 修改 `Speed Bin` 时会按 `round(2,000,000 / speed_bin)` 自动更新 `min-dram-tck`（例如 LP5 6400→313ps，LP4 4266→469ps）。该字段是最大工作频率约束，不会单独改变 Main/DFS。
8. memcfg 范围约束仍然生效：
   - LP4：`Periods` 468..5000 ps；
   - LP5：按当前 WCK ratio 与 Read LECC 是否启用判定逐条范围（大致：LECC 开且 ratio 4 时约 235..624；LECC 开且 ratio 2 时约 469..1249；无 LECC 且 ratio 2 时约 625..4999；无 LECC 且 ratio 4 时约 235..4999；以页面逐条校验为准）。
   - LP5 还要求满足 WCK always-on 窗口等既有约束；页面会给出具体错误提示。

### 4.3 固件支持点约束

1. 每个有效 Main/DFS 必须同时出现在：
   - SCP 固件 `pll_lookup_table`（含当前 timing entry 的 WCK ratio）；以及
   - SCP 固件 `ddr_t_ck_rate_map`。
2. 当前固件默认 `ORBIT_PLL_SOLVER_EN=0`（table-only 模式），因此不在第 2 节列表内的频率即使手工写进 timing table，运行时也无法正确编程 PLL/切频；工具会在生成前直接拒绝。
3. 自定义频率示例：LP5 可以使用 1428（5600 档）或 2224（3600 档）作为 Main/DFS，只要严格满足顺序/Periods 精确匹配/支持列表；LP4 只能使用 471/938/1631/2500。
4. 超过支持列表的新频率 **不能只靠修改表格或替换 timing table 启用**，必须同步修改 SCP 固件的 `pll_lookup_table`、`ddr_t_ck_rate_map`（或启用并验证 PLL solver）、生成器 memcfg/PHY 支持范围，并重新做生成测试与实板验证。

### 4.4 单位与显示（MT/s）

客户界面以实际 DDR 数据速率 **MT/s** 表示，仅使用 MT/s，不再显示或换算其他速率单位，**无需手算 tWCK/tCK 与 WCK ratio**：

- **Main Frequency / DFS Levels** 下拉选项以 `MT/s` 显示，例如：
  - LP5：`6400 MT/s — tCK 1256 ps / tWCK 314 ps`
  - LP4：`4246 MT/s — tCK 471 ps`
  附带的 ps 仅作核对参考；实际提交给生成器的仍是内部 tCK。
- **Periods / Data Rates** 每行显示数据速率 `MT/s`，小字显示自动派生出的 `tWCK/tCK ps`（以及 LP5 的内部 tCK/ratio），例如：
  - Main `6400 MT/s · tWCK 314 ps → tCK 1256 ps (ratio 4)`
  - DFS `4800 MT/s · tWCK 418 ps → tCK 1672 ps (ratio 4)`
- **换算公式**：
  - DDR 数据速率 `MT/s = 2,000,000 / period_ps`（LP5 `period_ps` 为 tWCK；LP4 为 tCK）；
  - LP5 内部 tCK = `tWCK × WCK ratio`（默认阈值 630 下 314/333/357/364/418/556/628 采用 ratio 4，2500 采用 ratio 2 → 内部 tCK 5000）；
  - 以上换算由工具自动完成，客户只需选择/确认 MT/s 档位。
- **单位切换与双向读数**：Timing Thresholds 卡片的单位切换为 **`ps / MT/s`**。在 ps 模式下，每个可编辑阈值输入框下方会自动显示等效数据速率读数（`= 6369 MT/s` 形式）；切换到 MT/s 时，输入框及其单位标签切为 MT/s，并显示对应的 ps 读数。换算统一使用 `MT/s = 2,000,000 / ps`（字段为 tWCK 或 tCK 周期；LP5 内部 tCK 与 WCK ratio 由工具自动处理）。固定 MT/s 下拉和自动 Periods 保持内部 ps 提交，不受单位切换影响。加载 JSON 或分析二进制时字段值为规范 ps，界面会自动切回 ps 模式显示，避免把 ps 值误当 MT/s。Advanced 中的 `min-dram-tck` / `wck-1to4-upto` 仍以 ps 为基准语义，切换 MT/s 时也会按同一公式换算显示。
- **阈值方向**：`*-upto` 字段的语义是“周期 ≤ 阈值时启用”，换算成 MT/s 后等价于“数据速率 ≥ 显示值（MT/s）时启用”；阈值越大表示功能覆盖到越慢的频点（在 MT/s 模式下数值越小）。`wck-always-on-from/upto` 仍是周期窗口语义，填入 MT/s 时仅作为等效数据速率显示，后台始终按换算后的 ps 窗口判断。
- 受支持档位使用软件 `rate map` 的标称 MT/s（与 `SwInfo`/`DdrFreqIdx` 及客户 datasheet 对标）；恰好位于 6400/5500 等边界的产品名与 PLL 实际频率可能有约 0.5% 差异（如 6400→实际约 6368 MT/s），这是原有 PLL/命名约定。Advanced 中添加的额外未使用 Period 行的 MT/s 为按公式计算的近似值（界面显示 `≈`）。

---

## 5. Web 界面修改步骤

1. 打开工具页面（客户固定网址：`https://githubclaire.github.io/ddr_timingtable_gen_tool/`，或本地服务 `http://127.0.0.1:5010/`）。
2. 在页面顶部选择正确 DRAM 类型：**LPDDR4 或 LPDDR5**（必须与目标固件一致）。
3. 在 **Memory Topology → Freq Level** 选择最接近的预设（选择后会一次性套用 Main / DFS / Periods）。
4. 如需自定义，只操作受约束下拉框（界面以 **MT/s** 显示）：
   - **Main Frequency**：从支持列表中选择主频数据速率（如 `6400 MT/s`，选项后附内部 tCK/tWCK ps 参考）；
   - **DFS Levels 0..2**：下拉只列出 `0 — unused` 和比前一个频点更慢的支持 MT/s 档位；
     不用某档选 `0`，后续槽位会自动清零并禁用；
   - **Periods / Data Rates**：无需填写，随 Main/DFS 自动派生并以只读方式显示 MT/s（小字附 LP5 tWCK / LP4 tCK 及内部 tCK/ratio 参考）；
   - 界面顶部会显示 `Preset Level N` 或 `Custom (supported points)`；如果选择/高级阈值组合不合法，
     Frequency Plan 卡片内会显示 `Frequency plan error`，Generate 前校验会拒绝。
5. **Advanced / Debug Frequency Options（默认折叠）**：
   - `min-dram-tck`：最大工作频率约束（默认由 Speed Bin 自动计算，一般保持默认）；
   - `wck-1to4-upto`（LP5）：界面/构建默认 630（裸 CLI 默认 625）；修改后可能使选定频点与派生 Periods 的换算不再匹配，工具会拒绝，除非恢复匹配阈值；
   - **Extra unused Period rows**：仅调试用，追加未使用 timing 行（ps，空格/逗号分隔）；普通客户留空；
     仍受 memcfg、去重、`min-dram-tck` 和最大行数（LP4 6 / LP5 5）约束。
6. 点击 **Generate Binary**。校验通过后下载 `ddr_timing_table.bin`（4 KiB）；失败时页面会列出具体原因，按提示修正后重试。
7. 如需替换到 SoC FIP/FWU_FIP/FWPK 或 GPU 完整 flash 镜像，使用 **Replace Timing in Firmware...** 上传输入固件和新生成的 timing table，下载替换后的镜像。（替换不会修改固件中的 PLL/rate-map 支持列表。）
8. 如加载旧 JSON/二进制：若其中含不支持/非法 Main/DFS 或 Periods 与派生不一致，会显示警告并要求重新从支持下拉列表选择；修复前 Generate 会被拒绝，不会静默改写客户文件中的选择。

> 重要：修改 `Freq Level` 会覆盖当前所有自定义 Main/DFS/Periods；请先选好预设，再做下拉微调。

---

## 6. 合法修改示例

### 示例 A：LPDDR5 将主频改为 5500 档（内部 tCK 1456）

从 Level 0 默认开始：

```text
Level 0 默认：
Main tCK = 1256
DFS      = 1672, 2512, 5000
Periods  = 314, 418, 628, 2500

修改为：
Main tCK = 1456        # 5500 档主频
DFS      = 1672, 2512, 5000
Periods  = 364, 418, 628, 2500   # 364×4 = 1456；其余保持匹配
```

GUI 操作：`Main Frequency` 下拉选 `5500 MT/s`（对应内部 tCK 1456；DFS 保持 4800/3200/800 MT/s），Periods/Data Rates 自动显示 `5500 / 4800 / 3200 / 800 MT/s`（小字参考 tWCK 364/418/628/2500 ps）。
校验结果：通过；内部点 `[1456, 1672, 2512, 5000]`，全部在支持列表内，`timingtable_size=4`。

### 示例 B：LPDDR5 使用支持列表中的额外 DFS 1428 / 2224

```text
Main tCK = 1256
DFS      = 1428, 2224, 2512
Periods  = 314, 357, 556, 628
# 314×4=1256, 357×4=1428, 556×4=2224, 628×4=2512
```

GUI 操作：Main=`6400 MT/s`，DFS0=`5600 MT/s`（tCK 1428）、DFS1=`3600 MT/s`（tCK 2224）、DFS2=`3200 MT/s`（tCK 2512）；Periods 自动派生为 `314 357 556 628 ps`，状态为 Custom。
校验结果：通过；1428（5600）和 2224（3600）虽非内置预设，但在固件 PLL 表与 rate map 中，可合法作为自定义档位。

### 示例 C：LPDDR4 将主频改为 938（2133 档）并保留 2 个 DFS

```text
Main tCK = 938
DFS      = 1631, 2500, 0
Periods  = 938, 1631, 2500
```

GUI 操作：LPDDR4 下选 Main=`2133 MT/s`（tCK 938）、DFS0=`1226 MT/s`（tCK 1631）、DFS1=`800 MT/s`（tCK 2500）、DFS2=`0`；Periods 自动派生为 `938 1631 2500 ps`。
校验结果：通过；`timingtable_size=3`（Main + 2 DFS），第 3 个 DFS 槽为 0。

### 示例 D：减少有效档位（LP5 只保留主频和 1 个 DFS）

```text
Main tCK = 1256
DFS      = 1672, 0, 0
Periods  = 314, 418
```

GUI 操作：Main=`6400 MT/s`、DFS0=`4800 MT/s`、DFS1=`0`（DFS2 自动清零禁用）；Periods 自动派生为 `314 418 ps`。
校验结果：通过；`timingtable_size=2`。

---

## 7. 常见非法修改（会被拒绝）

| 修改方式 | 示例（LP5） | 结果/原因 |
|---|---|---|
| 手工 JSON/CLI 只改 Main 不改 Periods | Main=1456，Periods=`314 418 628 2500` | 1456 不在换算后的 timing entries 中（GUI 下拉会自动派生 Periods，不会出现此问题） |
| 手工 JSON/CLI 只改 DFS 不改 Periods | DFS=1332,1672,2512；Periods 仍为 `314 418 628 2500` | 1332 不在 timing entries 中（GUI 自动派生） |
| 填了不支持频率 | Main 或 DFS=1500 | 不在 SCP PLL/rate map 支持列表；GUI 下拉不提供该选项，加载旧文件时会警告并要求重选 |
| DFS 比 Main 快或乱序 | Main=1672，DFS=1456,2512,5000 | 必须严格递增（Main 必须最快） |
| DFS 出现重复或与 Main 重复 | Main=1256，DFS=1256,2512,5000 | 主频/DFS 必须唯一 |
| DFS 中间为 0 后面非 0 | DFS=0,2512,5000 | DFS 槽位必须从 Level 0 连续 |
| 有效点超过 4 个 | Main + 4 个非零 DFS | 最多 1 Main + 3 DFS |
| period 小于 `min-dram-tck` | min=400，Periods 含 314 | 超过最大工作频率约束 |
| WCK 阈值不匹配 | `wck-1to4-upto=625`，Periods 含 628 但仍期望 2512 | 628 按 ×2 变为 1256，匹配失败 |
| 内部 tCK 重复 | LP5 阈值 625 下 Periods 同时含 314 和 628（均→1256） | duplicate internal t_ck |
| 活动点排在第 5 条及以后 | 主频/DFS 只在旧 Periods 的第 5 条出现 | `orbit_init` 只搜索前 4 条 |
| 选择 Freq Level 后期望保留自定义值 | 先改自定义再改 Freq Level | Freq Level 会重置 Main/DFS/Periods 预设 |
| 加载旧 JSON/二进制含不支持/非法组合 | Main=1500 或 Periods 与派生不一致 | 显示警告并强制重新选择，修复前禁止 Generate |

---

## 8. 常见报错关键字与处理

工具报错会尽量指出具体字段和原因（界面/后端可能为英文关键字）：

| 报错关键字 | 含义 | 处理 |
|---|---|---|
| `Loaded frequency plan contains unsupported/invalid` / `please re-select` | 加载的旧值含不支持/非法 Main/DFS，或 Periods 不匹配派生结果 | 从支持下拉列表重新选择 Main/DFS 或 Freq Level 预设 |
| `dram_t_ck=... is not present in converted timing entries` | Main 不在 Periods 换算出的内部 tCK 中（CLI/JSON/Advanced 阈值不匹配时；界面已直接用 MT/s 选择档位，一般不会遇到） | GUI 重新选择 Main/DFS（MT/s 下拉）让 Periods 自动派生；或恢复匹配的 `wck-1to4-upto` |
| `dfs_lvl_t_ck[...]=... is not present ...` | 某 DFS 不在 Periods 中 | GUI 重新选择 DFS；CLI/JSON 需同步 Periods |
| `is not in SCP ddr_t_ck_rate_map` / `is not in SCP PLL lookup table` | 频率不在固件支持列表 | 改用第 2 节支持的频点；不要只改表 |
| `must be strictly increasing` | Main/DFS 顺序错误 | 主频必须最小，DFS 依次增大（更慢） |
| `must be unique` | 主频/DFS 重复 | 去掉重复值并调整有效点数 |
| `DFS slots must be contiguous from Level 0` | DFS 槽有空洞 | 从 DFS0 开始连续填写，未用槽放最后填 0 |
| `must be 0` / `timingtable_size=... requires ...` | 未使用槽非 0 或有效数量不一致 | 把不用的 DFS 改为 0，自动推导 `timingtable_size` |
| `below min-dram-tck` | period 小于最小 period（频率过高） | 增大 period 或核对 Speed Bin / `min-dram-tck` |
| `outside timing_params[0..3]` | 活动点排在第 5 条以后 | 把 Main/所有 DFS 对应的 period 放到前 4 条 |
| `DUPLICATE internal t_ck` / `duplicate internal t_ck` | 多个 period 换算后得到相同内部 tCK | 去掉重复 period 或调整 WCK 阈值 |

---

## 9. CLI / JSON / API 对应参数

Web 界面字段与命令行/JSON 字段对应关系：

| Web 界面 | CLI / JSON | 说明 |
|---|---|---|
| `Main Frequency (dram-tck)` | CLI `--dram-tck`（ps）；JSON `dram_t_ck`（ps） | 界面显示 MT/s，提交内部 tCK；覆盖 orbit 主频；与 Freq Level 预设不同值需 `--orbit-config-use-python`（GUI/Web 默认使用 Python 路径） |
| `Periods` | 位置参数 `periods`（空格分隔整数） | LP5 是 tWCK，LP4 是内部 tCK |
| `DFS Levels 0..2` | JSON `dfs_lvl_t_ck: [d0, d1, d2]` | 内部 tCK；未用槽 0；有效项连续；`timingtable_size` 自动推导 |
| `Freq Level` | `--orbit-freq-level {0..4}` | 预设选择器；显式传参时工具执行频率联动校验 |
| `wck-1to4-upto` | `--wck-1to4-upto` | LP5 WCK 4:1/2:1 换算阈值；界面/构建默认 630（裸 CLI 默认 625，直接 CLI 需显式传 630） |
| `wck-always-on-from/upto` | `--wck-always-on-from/upto` | LP5 WCK always-on 窗口；legacy 默认 `1000000/1000000`，standalone 默认 `1/0`（默认关闭） |
| `min-dram-tck` | `--min-dram-tck` | 每个 period 必须大于等于该值 |

> 单位约定：界面阈值字段可在 `ps` 和 `MT/s` 之间切换（`MT/s = 2,000,000 / period_ps`）；保存的 JSON、发送到 `/api/generate` 的参数以及 CLI 仍统一使用 **ps**（`dram_t_ck`/`dfs_lvl_t_ck[]` 为内部 tCK ps，`periods` 为 LP5 tWCK / LP4 tCK ps）。加载旧 JSON/二进制时不会静默改写不支持的频率选择。

CLI 入口同时支持 standalone（`gen_timing_params [选项] periods...`，无前导位置参数）与 legacy 构建契约（前两个 `0/1` 位置参数为 `<machine_mode> <use_release_timing>`，写入 `timing_table.bin` 并交给 6 位置参数 `gen_ddr_config` 生成 `ddr_config.bin`）。GUI/Web API 使用 Python orbit 路径；`--orbit-config-json` 必须配合 `--orbit-config-use-python`，C orbit 路径会显式报错而不是忽略 JSON。频率阈值裸 CLI 还默认 `read/write-lecc-upto=0`、`write-odt-upto=0`，复现构建/界面默认时请显式传入 `625`/`10000`（LP5）或 `1249`（LP4）。

JSON 覆盖示例（`override.json`，配合 `--orbit-config-use-python --orbit-config-json override.json`）：

```json
{
  "dram_t_ck": 1456,
  "dfs_lvl_t_ck": [1672, 2512, 5000]
}
```

> 直接调用 CLI 时，如果**没有显式传** `--orbit-freq-level`、`--dram-tck` 或 `--orbit-config-json`（或通过 `--config` 提供对应键），为兼容历史调用会跳过频率联动校验；通过 GUI/Web API 或显式频率参数生成时会强制校验。建议客户始终显式指定 Freq Level / Main / DFS，并检查生成命令输出和校验结果。

---

## 10. 需要新增当前列表之外的频率怎么办

当前列表由预编译固件决定，工具仅校验并生成表格，不能单独让固件识别新频率。新增频率需要：

1. 在 SCP-firmware `pll_lookup_table` 增加/确认对应 `(period, WCK ratio)` PLL 配置，或在构建中启用并验证 `ORBIT_PLL_SOLVER_EN`；
2. 在 `ddr_t_ck_rate_map` 增加该内部 tCK 到速率的映射；
3. 检查生成器 `lpddr4_config.py` / `lpddr5_config.py` / `sphy_v9r8_config.py` 的 memcfg/PHY 支持范围，并同步更新 `freq_plan.py` 的支持列表；
4. 使用生成器做正/负向生成校验，并进行实板频率切换、压力与稳定性验证；
5. 更新客户支持列表文档与工具页面版本。

在完成上述固件侧改动之前，请只使用第 2 节列出的支持频点，否则工具会拒绝生成；请勿通过手工改二进制绕过校验。

### 10.1 关于 `ORBIT_PLL_SOLVER_EN`

- SCP-firmware 的 `orbit_raw_functions.h` 定义了编译期宏 `ORBIT_PLL_SOLVER_EN`，默认值为 **0**（table-only 模式）；源码使用 `#ifndef`，因此只有固件重新编译时通过编译定义（例如 `-DORBIT_PLL_SOLVER_EN=1`）才能开启，**不是运行期字段，也不能通过 timing table、GUI 或 Web API 切换**。
- `build/scp.mk` 当前没有暴露 `ORBIT_PLL_SOLVER_EN` 的 make 选项，现有 `EXTRA_CONFIG_ARGS` 也不包含该宏；客户使用的预编译固件不能通过外部参数打开，需要改固件构建/源码后重新编译并刷写。
- 开启后，`orbit_change_period()` 在 `pll_lookup_table` 找不到 `(period, ratio)` 时才会调用 `find_optimal_pll_params_optimized()` 求解 M/S/P/K；已有表项仍优先使用。table-only 模式下查表失败会直接放弃 PLL 切换（避免写坏时钟）。
- 该 solver 在 SoC SCP 中目前属于未验证的 bring-up 路径：源码注释明确指出其 `f_actual` 自检的 `/32768` 公式与 `k/65536` 定义不一致（默认表项包含分数 K，说明表项需人工/正确公式生成）；启用前必须修正并做实板频率切换、锁定时间、稳定性验证。
- GPU mode 的 `arise2_gpu` 当前 `orbit_raw_functions.c` 是固定 divisor switch 实现，**没有** `ORBIT_PLL_SOLVER_EN`/solver 逻辑；如需在 GPU 固件支持新频率，需要先移植/适配对应 PLL 逻辑并补齐其频点 case（当前快照也需核对 LP5 6000/1332 case）。

### 10.2 关于 `ddr_t_ck_rate_map` 与 `SwInfo`

即使 PLL 能生成某个频率，固件里还有两处会约束或反映频率点：

1. **运行时 DVFS rate map（`mod_arise2_omc.c` 的 `ddr_t_ck_rate_map[]`）**
   - 只有表中的 `t_ck -> rate`（如 LP5 1256→6400、1332→6000、1428→5600、1456→5500、1672→4800、2224→3600、2512→3200、5000→800；LP4 471→4246、938→2133、1631→1226、2500→800）才会被 `omc_ddr_rates_init()` 列入提供给 AP 的 rate 列表；
   - `omc_rate_to_level()` / `set_ddr_rate()` 无法选择表外 t_ck；未知 t_ck 会被跳过/返回错误。新增频率必须同步扩展此表，否则启动/DVFS 邮件接口无法使用该档。
2. **`SwInfo`（`mod_arise2_sw_info`）的主频索引**
   - `sw_info.mem_info.ddr_info = (ddr_freq << 24) | memory_size`，其中 `ddr_freq` 是 `enum mem_freq`（`MEM_FREQ_800=0, 1226, 1866, 2133, 2400, 2666, 2933, 3200, 3600, 4000, 4246, 4800, 5200, 5500, 5600, 6000, 6400, 6800...10000`）的枚举索引，占 6 bit；
   - `omc_get_ddr_type_and_freq()` 和 `omc_get_ddr_freq_mhz()` 只根据 **启动主频 `dram_t_ck`** 做 `switch` 映射：
     - LP4：471→4246、938→2133、1631→1226、2500→800；
     - LP5：1256→6400、1332→6000、1428→5600、1456→5500、1672→4800、2224→3600、2512→3200、10000→800；其他情况默认落到 `MEM_FREQ_800`（800）。
   - 因此新增 **主频** 时还必须在这两个 `switch` 中增加 case/枚举（若枚举没有该速率）；否则不会报错，但 `SwInfo.DdrFreqIdx` 会静默变成 `MEM_FREQ_800(0)`，日志 `[DMC] DDR FREQ` 也会错误显示 800。
   - `SwInfo` 只在启动初始化时记录一次**主频**，不记录 DFS 档位列表；运行时 DFS 档位列表以 `ddr_t_ck_rate_map`/间接邮箱 `GET_DDR_INFO` 为准。当前工具支持列表中的 5000（800M，最低 DFS 档）在 `omc_get_ddr_type_and_freq` 中依赖默认值得到 `MEM_FREQ_800`，功能等价但建议后续补显式 case。

---

## 11. 与其他参考文档的关系

- 参数完整关系与 SCP 传递链路：`docs/parameter-relationships.md`
- 所有 timing/orbit 变量、CLI/JSON 示例：`docs/timing-table-variables-and-examples.md`
- 客户自定义颗粒/容量/OMC 的约束：`docs/customer-customization-plan.md`
- 固件镜像解析与 timing 替换安全边界：`docs/firmware-image-tool-plan.md`
- 在线工具使用说明：`docs/web-deployment.md`
- **固件类型识别与 timing table 替换说明（SoC / GPU，含自动检测顺序、报告字段与安全校验）**：`docs/firmware-timing-replace-guide.md`
- **Training / ODT / MR 约束与定义（主频门控、PHY ODT 0..7、MR 寄存器映射、MR 开放设计）**：`docs/training-odt-constraints.md`
