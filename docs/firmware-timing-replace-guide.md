# 固件类型识别与 Timing Table 替换说明（SoC / GPU）

> 适用工具：`DDR Timing Table Generator` Web GUI（本地服务 / GitHub Pages 静态页面）、`ddr_image_tool.py` CLI、`/api/*` 上传接口。
>
> 基准版本：2026-12-31。实现位于 `firmware_image.py`（`load_timing_source()` / `_probe_gpu_flash()` / `replace_timing_in_bytes()`）。

## 1. 核心原则

替换工具**不依赖文件名、扩展名或用户手工选择 SoC/GPU**，而是按文件内容结构和 magic 自动识别输入类型：

1. 读取上传/指定的完整固件镜像字节；
2. 按固定顺序识别：FIP/FWU_FIP → 独立 FWPK → GPU mode 完整 flash → raw timing table；
3. 提取目标 timing table，定位其在镜像中的绝对偏移和槽位大小；
4. 选择新 timing table（可从新表/容器中自动提取），要求槽位大小完全一致；
5. 做兼容性校验后只改写目标槽位，并对输出做逐字节保持校验和重新解析验证。

> 文件名只用于输出默认命名（例如 `<input>.new.bin`），不会参与类型判断。把 SoC FIP 改名为 `.gpu.bin` 或反过来不会改变识别结果。

## 2. 自动识别顺序

| 顺序 | 判断条件 | 识别为 | 说明 |
|---:|---|---|---|
| 0 | 文件为空 | 拒绝 | `input image is empty` |
| 1 | 开头 4 字节为 ASCII `DDRT` | 拒绝 | 版本化 DDRT 容器暂不支持 |
| 2 | 开头 4 字节小端 = `0xAA640001` | **SoC FIP / FWU_FIP** | TF-A FIP TOC header magic |
| 3 | 开头 4 字节 = `0x4657504B`（文件字节为 `KPWF`） | **独立 FWPK 容器** | `pack_configs_tool.py` 生成的多表容器 |
| 4 | 非以上格式，且满足 GPU 布局探测 | **GPU mode 完整 flash** | 尝试 `0x7000` / `0x12000` 两个 4 KiB 槽位 |
| 5 | 以上都不匹配，长度 ≥ 32 字节 | **raw timing table** | 仅可解析/分析，不能作为替换输入 |

## 3. SoC 固件：FIP / FWU_FIP

### 3.1 识别与分类

- 开头 magic 为 `0xAA640001` 时按 TF-A FIP TOC 解析；
- TOC 中查找原始 16 字节 UUID：

```text
UUID_MEM_TIMING_BINARY = 33 9a bc 9c d9 b4 4a c3 a7 05 23 d7 1d 5f 29 ce
                         (报告显示名 scp-timing)
```

- 必须**恰好存在 1 个** `scp-timing` 条目：
  - 缺失：`FIP image has no scp-timing entry`
  - 多个：`FIP image has N scp-timing entries ... expected exactly 1`
- 校验 TOC 边界、条目重叠、null-UUID 终止项等；畸形 TOC 直接拒绝。
- 根据 FIP 中是否包含 FWU 专属 UUID 分类：
  - `trusted-fwu-cert`
  - `scp-bl2u`
  - `bl2u`
  - `ns-bl2u`

  包含任一 FWU 条目 → `container_kind = fwu_fip`；否则 `fip`。

### 3.2 `scp-timing` 内部载荷

`scp-timing` payload 可能是：

- **内嵌 FWPK 容器**：payload 开头 4 字节匹配 FWPK magic；
  - 解析 FWPK 表目录，按 `--table` / `table` 参数（`lpddr4`、`lpddr5` 或完整表名）或默认表选择；
  - `timing_payload_kind = fwpk`，`selected_table` 记录选中的表名；
  - 目标偏移 = `scp-timing` 条目绝对偏移 + FWPK 选中表相对偏移。
- **raw 4 KiB timing table**：常见于 `fwu_fip.bin` 或旧格式；
  - `timing_payload_kind = raw`，`selected_table = null`；
  - 目标偏移 = `scp-timing` 条目绝对偏移。

### 3.3 安全警告

- FIP 含证书条目（`trusted-fwu-cert`、`trusted-boot-fw-cert`、`scp-fw-content-cert` 等）时：
  - 给出 warning：直接替换 timing 不会更新签名/证书；
  - 安全启动镜像必须走重新签名流程；
  - 工具不会修改任何证书字节。
- `fwu_fip`：提示 FWU/updater 阶段的 timing 表与正常 `fip.bin` 是分开的，直接修改可能影响 FWU 签名检查（仅提示，不阻止诊断用途）。

## 4. 独立 FWPK 容器

- 开头匹配 `FWPK_MAGIC = 0x4657504B`；
- 解析 FWPK header + TOC，校验表数量、名称、边界、偏移重叠、默认表存在性；
- 通过 `--table` / `table` 或 `dram_type` 选择目标表；未指定时使用默认表；
- `container_kind = fwpk_container`，目标偏移/大小来自所选表的 TOC 条目；
- 支持在浏览器/CLI 中作为输入固件或新 timing table 来源（新来源会自动提取选中表）。

## 5. GPU mode 完整 Flash

### 5.1 已知布局

按 `build/gpu.mk` 生成的完整 GPU flash 镜像支持两种布局：

| 布局 | 报告 `gpu.layout` | 4 KiB timing 槽位偏移 | 典型文件 |
|---|---|---:|---|
| 常规 ROM + timing + signed RAM | `gpu_ramfw` | `0x7000` | `gpu_flash_*.bin` |
| onestage | `gpu_onestage` | `0x12000` | `gpu_onestage_*.bin` |

槽位大小固定 `GPU_TIMING_TABLE_SIZE = 0x1000`（4096 字节）。

### 5.2 内容探测条件

`_probe_gpu_flash()` 按 `gpu_ramfw` → `gpu_onestage` 顺序尝试，只有同时满足以下条件才判定为 GPU flash：

1. 文件长度 ≥ `offset + 0x1000`；
2. 该 4 KiB 块非全 0；
3. 调用 `gui.analyze_timing_data()` 能成功解析；
4. 解析结果 `orbit_available = true`；
5. 至少存在一条有效 timing entry。

满足后报告：

```json
{
  "container_kind": "gpu_flash",
  "timing_payload_kind": "gpu_timing_table",
  "timing_payload_offset": 28672,
  "timing_payload_size": 4096,
  "gpu": {
    "layout": "gpu_ramfw",
    "timing_offset": 28672,
    "timing_size": 4096,
    "has_runtime_parser": true,
    "dram_type": "lpddr5",
    "two_channel": true
  }
}
```

### 5.3 Runtime parser 标记

工具会检查整份镜像中是否同时包含：

```text
[DDR_RT] table accepted
[DMC] invalid DDR timing table, halting GPU boot
```

- 两者都存在：`has_runtime_parser = true`；
- 缺少时仍允许替换（诊断/旧固件兼容），但产生 warning：
  `GPU flash image does not contain runtime DDR parser markers ... replacing its timing table cannot enable runtime capacity/OMC selection on legacy GPU firmware`。

### 5.4 探测失败时会发生什么

如果 GPU 镜像的 timing 槽损坏、全零、无法解析出 orbit/timing entry，GPU 探测失败，流程会继续落到“raw timing table”分支（把整份文件当作 raw 表读取）：

- 作为 `Replace Timing...` 的**输入固件**时会以 `replacement input must be a FIP/FWU_FIP, FWPK or GPU flash image, not a raw timing table` 拒绝替换，不会盲目写入错误位置；
- 由于整份固件不是有效的 4 KiB raw timing table，解析/生成流程也会失败或拒绝；
- 请先修复 GPU 镜像的 timing 槽（`0x7000` / `0x12000`）或换用完整可解析的 GPU flash 镜像，不要把损坏镜像当作 raw timing table 强行处理。

> 识别顺序固定；把损坏 FIP 改名不会绕过 FIP 解析错误（有 FIP magic 时会严格按 FIP 报错，不回退到 GPU/raw）。

## 6. 新 timing table 的来源

`Replace Timing...` 的“新 timing table”可以是：

- 生成器输出的 raw 4 KiB `ddr_timing_table.bin`；
- FWPK 容器（自动提取选中表）；
- FIP/FWU_FIP/GPU flash（自动提取其中 timing 表，再与目标槽位大小比较）。

选表规则：

- 若输入固件选中了具体表名（如 FIP 内嵌 FWPK 的 `timing_table_lpddr5`），新来源也尝试按该表名/DRAM 类型提取；
- 替换前要求 `len(new_timing_table) == target_slot_size`，否则拒绝。

## 7. 替换安全校验

`replace_timing_in_bytes()` 执行以下检查和保护：

1. 输入必须是 FIP/FWU_FIP/FWPK/GPU flash；**raw timing table 不能作为替换输入**（只能作为新表来源）。
2. 新表大小必须与目标槽位完全一致（GPU 固定 4096 字节）。
3. 兼容性校验（`validate_timing_compatibility`）：
   - DRAM 类型（LPDDR4/LPDDR5）必须一致；
   - channel（1ch/2ch）必须一致；
   - OMC channel、runtime capacity/region/chip geometry 等拓扑字段校验；
   - 字段变化记录到 `compatibility.changes`；
   - 可接受的变化给出 warning（需上板验证），不兼容变化默认拒绝；
   - `allow_incompatible` 仅用于诊断，开启后不兼容项降级为 warning（仍会记录）。
4. 目标槽位越界检查、旧表内容一致性检查；
5. 写入输出副本（不修改输入，默认拒绝同路径原地覆盖）；
6. 逐字节对比输入/输出，要求目标槽位之外 **0 字节变化**；
7. 重新解析输出镜像，确认目标表等于新表、大小不变；
8. 新表与旧表完全相同时默认视为 no-op 不生成输出（`force` 可强制生成）。

## 8. 报告字段说明

Web 替换弹窗、`/api/replace-upload`、CLI `replace --json` 返回的报告主要字段：

| 字段 | 含义 |
|---|---|
| `success` | 是否成功 |
| `input.container_kind` | `fip` / `fwu_fip` / `fwpk_container` / `gpu_flash` |
| `input.timing_payload_kind` | `fwpk` / `raw` / `gpu_timing_table` |
| `input.timing_entry_offset/size` | 外层 timing 载荷位置/大小 |
| `input.gpu.layout` | GPU 布局：`gpu_ramfw` / `gpu_onestage` |
| `input.gpu.timing_offset` | GPU timing 槽绝对偏移（`0x7000` / `0x12000`） |
| `input.gpu.has_runtime_parser` | 是否包含 GPU runtime DDR parser 标记 |
| `input.gpu.dram_type/two_channel` | GPU timing 表解析出的 DRAM 类型/通道 |
| `target.table_name` | FWPK 选中表名（GPU/raw 为 `gpu_timing_table` / `null`） |
| `target.absolute_offset/size` | 实际写入的绝对偏移与槽位大小 |
| `target.old_md5/new_md5` | 旧/新 timing 表 MD5 |
| `compatibility` | 兼容性结果、changes、errors、warnings |
| `warnings` | 证书/FWU/legacy GPU/兼容性变化等警告 |
| `output.file_size/md5/changed_bytes` | 输出镜像大小、MD5、实际变化字节数 |
| `output.changed_ranges` | 变化区间（应全部位于目标槽位内） |
| `output.verified_unchanged_outside_target` | 目标范围之外零变化校验结果 |
| `output.noop` | 新旧表是否完全相同 |
| `written` | 是否生成输出文件（Web/CLI） |
| `output_name/output_b64/output_md5/output_size` | Web/API 输出下载字段 |

Web 界面识别结果展示在状态/报告文本中；FIP/FWPK 显示 `container`、`gpu_layout`（如有）及 changed 字节数/警告。

## 9. 使用方式

### 9.1 Web GUI

1. 点击 `Replace Timing in Firmware...`；
2. 选择固件镜像（`FIP` / `FWU_FIP` / `FWPK` / GPU 完整 flash 均可，无需选择 SoC/GPU）；
3. 选择新的 timing table（推荐由本工具生成并通过频率校验的 4 KiB 表）；
4. 目标表选 `Auto / default` 或 `lpddr4` / `lpddr5`（仅用于 FWPK 多表选择）；
5. 点击 `Replace Timing`，页面显示报告并自动下载结果；不会覆写原文件。

### 9.2 CLI

```bash
# 查看识别结果与解析内容
python3 ddr_image_tool.py parse input.bin
python3 ddr_image_tool.py parse input.bin --json

# 提取 timing table
python3 ddr_image_tool.py extract input.bin -o timing.bin --table lpddr5

# 替换并生成新镜像（输出路径不能与输入相同）
python3 ddr_image_tool.py replace --input input.bin --timing timing.bin \
    --output output.bin --report-json replace_report.json --json
```

## 10. 常见错误与排查

| 错误/现象 | 原因 | 处理 |
|---|---|---|
| `DDRT container is not supported yet` | 输入是版本化 DDRT 容器 | 使用 FIP/FWU_FIP/FWPK/GPU flash 或 raw timing table |
| `not a FIP image: magic ...` | FIP magic 不对但被当 FIP | 检查是否选错文件或镜像损坏 |
| `FIP image has no scp-timing entry` | FIP 不含 `UUID_MEM_TIMING_BINARY` | 确认是含 scp-timing 的 SoC FIP/FWU_FIP |
| `FIP image has N scp-timing entries ... expected exactly 1` | TOC 中有多个 timing 条目 | 检查 FIP 打包流程/表合并 |
| `FIP TOC ... out of bounds` / `overlaps` | FIP TOC 畸形/截断 | 重新生成或获取完整镜像 |
| `replacement input must be a FIP/FWU_FIP, FWPK or GPU flash image, not a raw timing table` | 输入被识别为 raw 或 GPU 槽探测失败 | 确认是完整固件镜像；GPU 检查 timing 槽 `0x7000`/`0x12000` 是否完整可解析 |
| `new timing table size X does not match target slot size Y` | 新表不是目标槽位大小（GPU 必须 4096） | 重新生成正确 4 KiB timing table |
| `replacement rejected: ...` + `report.errors` | DRAM 类型/channel/OMC/容量等不兼容 | 修正 timing table；不要用不兼容表刷机 |
| `warning: FIP contains certificate entries ...` | 安全启动镜像含签名/证书 | 替换后必须按签名流程重新签名 |
| `warning: FWU_FIP timing entry ...` | 修改的是 FWU/updater 阶段表 | 确认目标阶段，避免只改错表 |
| `GPU flash image does not contain runtime DDR parser markers ...` | 旧版 GPU 固件无 runtime parser | 仅作兼容替换；要启用 runtime 容量/OMC 需换用含 parser 的新固件 |
| `output file already exists`（CLI） | 输出已存在未加 `--force` | 换输出路径或显式 `--force` |

## 11. 边界与注意事项

- 本工具只替换 timing table 的 4 KiB 槽位/对应 FWPK 表条目，**不会**：
  - 更新 FIP/FWU 签名或证书；
  - 修改固件中的 `pll_lookup_table`、`ddr_t_ck_rate_map`、`SwInfo` 频率枚举映射（见 `customer-frequency-plan-guide.md` 第 10 节）；
  - 改变容量/通道等编译期固件属性（runtime capacity/OMC 支持的前提是目标固件本身包含 runtime parser 和对应布局能力）。
- 替换工具的兼容性检查主要覆盖 DRAM 类型/channel/runtime 拓扑与容量字段，并把 MR ODT Codes 字段变化作为 allowed customer change 写进报告 `changes/warnings`（不阻断但需板级验证）；**不替代完整的频率计划语义校验**，也不会校验/告警 training、`phy_odt`、`otd_ck/cs/ca`、`ca_odt` 等所有字段变化。旧固件不认识 ODT 覆盖尾部字段时会忽略它们。请使用本工具生成且已通过频率/范围校验的 timing table（见 `customer-frequency-plan-guide.md` 和 `training-odt-constraints.md`）。
- 修改后建议按实板验证流程检查启动日志、`SwInfo`、内存压力/稳定性；低容量/特殊拓扑遵循对应固件发布说明。
