# 客户频率修改参考：Main tCK / Periods / DFS Levels

> 适用范围：使用 DDR Timing Table Generator（Web GUI / GitHub Pages 静态页面 / CLI / JSON / API）生成或修改 Arise2 DDR timing table 的客户。
>
> 基准版本：2026-12-31（`freq_plan.py` 频率联动校验已生效）。配套预编译 SCP/GPU mode 固件使用 **table-only PLL 与固定 rate map**（`ORBIT_PLL_SOLVER_EN=0`）。

## 1. 先看结论

频率计划由 3 组输入共同决定，但只有 **1 个主频最高速率**：

| 界面字段 | 含义 | 单位 | 作用 |
|---|---|---|---|
| **Main tCK (`dram-tck`)** | `orbit_config.dram_t_ck`，主频/启动频率 | **内部 tCK（ps）** | 最高有效频率（数值越小频率越高）；所有 DFS 都必须比它慢 |
| **Periods** | 生成 timing table 的周期列表 | **LPDDR5：tWCK（ps）**；**LPDDR4：内部 tCK（ps）** | 每条周期生成一条 timing entry；换算成内部 tCK 后必须包含 Main 和所有有效 DFS |
| **DFS Levels 0..2** | `orbit_config.dfs_lvl_t_ck[0..2]` | **始终是内部 tCK（ps）** | 主频以下的 DVFS 档位；`0` 表示未使用槽位 |
| **Freq Level** | `DDR_FREQ_LEVEL` 预设（0..4） | 无 | 一键套用预设 Main + DFS + `timingtable_size` + Periods；选择后会覆盖手工修改 |

关键规则：

1. **最高速率只看 `Main tCK`（orbit `dram_t_ck`）**；`Freq Level` 是主频/DFS 的预设选择器，不是独立运行期字段。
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

> 说明：LP5 产品速率名 6400/5500 对应 PLL 实际约 6368/5496 MHz；上表为软件内部 tCK 与对外命名约定。LP4 的 `Periods` 直接使用内部 tCK，不再乘 ratio。

---

## 3. 内置 Freq Level 预设

选择 `Freq Level` 会自动套用下表（同时更新 Main、DFS、`timingtable_size` 和 Periods）：

### 3.1 LPDDR5

| Freq Level | 主频档位 | Main tCK | DFS Levels | 有效点数 | Periods 预设（tWCK） |
|---:|---:|---:|---|---:|---|
| 0 | 6400 | 1256 | 1672, 2512, 5000 | 4 | 314, 418, 628, 2500 |
| 1 | 6000 | 1332 | 1672, 2512, 5000 | 4 | 333, 418, 628, 2500 |
| 2 | 5500 | 1456 | 1672, 2512, 5000 | 4 | 364, 418, 628, 2500 |
| 3 | 4800 | 1672 | 2512, 5000 | 3 | 418, 628, 2500 |
| 4 | 3200 | 2512 | 5000 | 2 | 628, 2500 |

### 3.2 LPDDR4

| Freq Level | 主频档位 | Main tCK | DFS Levels | 有效点数 | Periods 预设（内部 tCK） |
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
6. 未使用的 DFS 槽位必须填 **0**；GUI 中预设点数不足时会自动禁用多余槽位。
7. `timingtable_size` 自动 = 1 + 有效 DFS 非零数量，不需要也不能单独填写；把某 DFS 改为 0 即减少一个有效档位。

> GUI 中要启用多少个 DFS 输入槽由所选 `Freq Level` 决定：
> - 需要 3 个 DFS 槽：选 Level 0/1/2（三个槽可编辑）；
> - 需要 2 个 DFS 槽：选 Level 3（前两个槽可编辑）；
> - 需要 1 个 DFS 槽：选 Level 4（第一个槽可编辑）；
> - 要只有主频：选 Level 4 后把 DFS0 设为 0（并同步调整 Periods）。
> 如需把有效点数从预设的 4 个改成更少，直接把末尾 DFS 改为 0 并同步 Periods 即可；如需要比当前预设更多的槽位，先改选具有更多 DFS 槽的预设（会重置预设值），再做自定义修改。

### 4.2 Periods ↔ 内部 tCK 换算与精确匹配

1. **LPDDR4**：`Periods` 输入就是内部 tCK：`内部 tCK = period`。
2. **LPDDR5**：`Periods` 输入是 tWCK，按 `wck-1to4-upto` 换算：
   - 当 `period <= wck-1to4-upto`：ratio = 4，`内部 tCK = period × 4`；
   - 当 `period > wck-1to4-upto`：ratio = 2，`内部 tCK = period × 2`。
   - 当前默认 `wck-1to4-upto = 630`，因此 LP5 预设：314→1256、333→1332、357→1428、364→1456、418→1672、556→2224、628→2512；2500→5000。
   - **注意**：如果把 `wck-1to4-upto` 改小（例如 625），628 会按 ×2 变成 1256，不再匹配 2512，工具会拒绝；修改频率时请同时确认该阈值。
3. Main 和每个有效 DFS 必须**精确等于** `Periods` 换算后的某一条内部 tCK（整数完全相等，不支持近似/容差匹配）。
4. 这些活动点必须出现在 **前 4 条 timing entry** 中：固件 `orbit_init()/orbit_dfs()` 只搜索 `timing_params[0..3]`；如果活动点在后面的 entry 里，固件会返回 `ORBIT_ERR_NO_DRAM_FREQUENCY`。
5. `Periods` 存储上限：LP4 最多 6 条、LP5 最多 5 条；但超出前 4 条且未被 Main/DFS 引用的条目不会参与启动/切频查找。建议直接只保留 Main + 有效 DFS，最清晰、最不易出错。
6. `Periods` 换算出的内部 tCK **不能重复**（例如 LP5 中 314 和 628 在阈值 625 下都会得到 1256，属于重复，会被拒绝）。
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

### 4.4 单位与显示

- `Main tCK` 和 `DFS Levels` 始终显示为内部 tCK（ps）；LP5 即使 Periods 显示 tWCK，Main/DFS 仍填内部 tCK。
- 界面可切换到 MHz 显示单位；切换后输入值会换算回 ps 计算，四舍五入可能引入 1ps 偏差。**建议修改频率时保持 ps 单位**，避免因 MHz 取整造成精确匹配失败。

---

## 5. Web 界面修改步骤

1. 打开工具页面（客户固定网址：`https://githubclaire.github.io/ddr_timingtable_gen_tool/`，或本地服务 `http://127.0.0.1:5010/`）。
2. 在页面顶部选择正确 DRAM 类型：**LPDDR4 或 LPDDR5**（必须与目标固件一致）。
3. 先在 **Freq Level** 选择最接近需求的预设（选择后 Main / DFS / Periods 会自动整套更新）。
4. 如需自定义，再手工修改：
   - `Main tCK`：内部 tCK（ps）；
   - `DFS Levels 0..2`：内部 tCK（ps）；不用某档填 `0`；
   - `Periods`：LP5 填 tWCK（ps）；LP4 填内部 tCK（ps）；
   - 如有需要检查 `wck-1to4-upto`（LP5，默认 630）与 `min-dram-tck`。
5. 点击 **Generate Binary**。校验通过后下载 `ddr_timing_table.bin`（4 KiB）；失败时页面会列出具体原因，按提示修正后重试。
6. 如需替换到 SoC FIP/FWU_FIP/FWPK 或 GPU 完整 flash 镜像，使用 **Replace Timing in Firmware...** 上传输入固件和新生成的 timing table，下载替换后的镜像。（替换不会修改固件中的 PLL/rate-map 支持列表。）

> 重要：修改 `Freq Level` 会覆盖当前所有自定义 Main/DFS/Periods；请先选好预设，再做手工微调。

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

校验结果：通过；内部点 `[1456, 1672, 2512, 5000]`，全部在支持列表内，`timingtable_size=4`。

### 示例 B：LPDDR5 使用支持列表中的额外 DFS 1428 / 2224

```text
Main tCK = 1256
DFS      = 1428, 2224, 2512
Periods  = 314, 357, 556, 628
# 314×4=1256, 357×4=1428, 556×4=2224, 628×4=2512
```

校验结果：通过；1428（5600）和 2224（3600）虽非内置预设，但在固件 PLL 表与 rate map 中，可合法作为自定义档位。

### 示例 C：LPDDR4 将主频改为 938（2133 档）并保留 2 个 DFS

```text
Main tCK = 938
DFS      = 1631, 2500, 0
Periods  = 938, 1631, 2500
```

校验结果：通过；`timingtable_size=3`（Main + 2 DFS），第 3 个 DFS 槽为 0。

### 示例 D：减少有效档位（LP5 只保留主频和 1 个 DFS）

```text
Main tCK = 1256
DFS      = 1672, 0, 0
Periods  = 314, 418
```

校验结果：通过；`timingtable_size=2`。

---

## 7. 常见非法修改（会被拒绝）

| 修改方式 | 示例（LP5） | 结果/原因 |
|---|---|---|
| 只改 Main 不改 Periods | Main=1456，Periods=`314 418 628 2500` | 1456 不在换算后的 timing entries 中 |
| 只改 DFS 不改 Periods | DFS=1332,1672,2512；Periods 仍为 `314 418 628 2500` | 1332 不在 timing entries 中 |
| 填了不支持频率 | Main 或 DFS=1500 | 不在 SCP PLL/rate map 支持列表 |
| DFS 比 Main 快或乱序 | Main=1672，DFS=1456,2512,5000 | 必须严格递增（Main 必须最快） |
| DFS 出现重复或与 Main 重复 | Main=1256，DFS=1256,2512,5000 | 主频/DFS 必须唯一 |
| DFS 中间为 0 后面非 0 | DFS=0,2512,5000 | DFS 槽位必须从 Level 0 连续 |
| 有效点超过 4 个 | Main + 4 个非零 DFS | 最多 1 Main + 3 DFS |
| period 小于 `min-dram-tck` | min=400，Periods 含 314 | 超过最大工作频率约束 |
| WCK 阈值不匹配 | `wck-1to4-upto=625`，Periods 含 628 但仍期望 2512 | 628 按 ×2 变为 1256，匹配失败 |
| 内部 tCK 重复 | LP5 阈值 625 下 Periods 同时含 314 和 628（均→1256） | duplicate internal t_ck |
| 活动点排在第 5 条及以后 | 主频/DFS 只在旧 Periods 的第 5 条出现 | `orbit_init` 只搜索前 4 条 |
| 选择 Freq Level 后期望保留自定义值 | 先改自定义再改 Freq Level | Freq Level 会重置 Main/DFS/Periods 预设 |

---

## 8. 常见报错关键字与处理

工具报错会尽量指出具体字段和原因（界面/后端可能为英文关键字）：

| 报错关键字 | 含义 | 处理 |
|---|---|---|
| `dram_t_ck=... is not present in converted timing entries` | Main 不在 Periods 换算出的内部 tCK 中 | 修改 Periods（LP5 记得按 WCK ratio 换算）或在 Periods 中加入对应 tWCK |
| `dfs_lvl_t_ck[...]=... is not present ...` | 某 DFS 不在 Periods 中 | 同步修改 Periods 或 DFS 值 |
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
| `Main tCK (dram-tck)` | CLI `--dram-tck`；JSON `dram_t_ck` | 覆盖 orbit 主频；与 Freq Level 预设不同值需 `--orbit-config-use-python`（GUI/Web 默认使用 Python 路径） |
| `Periods` | 位置参数 `periods`（空格分隔整数） | LP5 是 tWCK，LP4 是内部 tCK |
| `DFS Levels 0..2` | JSON `dfs_lvl_t_ck: [d0, d1, d2]` | 内部 tCK；未用槽 0；有效项连续；`timingtable_size` 自动推导 |
| `Freq Level` | `--orbit-freq-level {0..4}` | 预设选择器；显式传参时工具执行频率联动校验 |
| `wck-1to4-upto` | `--wck-1to4-upto` | LP5 WCK 4:1/2:1 换算阈值；默认 630 |
| `min-dram-tck` | `--min-dram-tck` | 每个 period 必须大于等于该值 |

JSON 覆盖示例（`override.json`，配合 `--orbit-config-use-python --orbit-config-json override.json`）：

```json
{
  "dram_t_ck": 1456,
  "dfs_lvl_t_ck": [1672, 2512, 5000]
}
```

> 直接调用 CLI 时，如果**没有显式传** `--orbit-freq-level`、`--dram-tck` 或 `--orbit-config-json`，为兼容历史调用会跳过频率联动校验；通过 GUI/Web API 或显式频率参数生成时会强制校验。建议客户始终显式指定 Freq Level / Main / DFS，并检查生成命令输出和校验结果。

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
