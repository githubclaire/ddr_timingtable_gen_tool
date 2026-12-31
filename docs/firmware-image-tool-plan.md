# 固件镜像（FIP / FWU_FIP）Timing Table 解析与替换工具方案

> 状态：已实现并完成工具生成 FIP/FWU_FIP 的实板验证（2026-12-29）：`firmware_image.py`、`ddr_image_tool.py`、GUI Load/Replace 集成与 `tests/test_firmware_image.py`；安全启动/签名镜像仍需外部签名流程（未做签名设备板测）。
> 2026-12-31 更新：工具已支持按内容自动探测 GPU mode 完整 flash（`0x7000` 常规 / `0x12000` onestage 的 4 KiB timing 槽，基于 `_probe_gpu_flash` 解析验证），并支持浏览器内静态 Pyodide 上传/替换。面向客户的识别顺序、报告字段、错误处理和边界说明见 [firmware-timing-replace-guide.md](firmware-timing-replace-guide.md)。
> 更新（2026-12-30）：运行时容量/1ch OMC 支持完成后，替换兼容性已改为“同 DRAM 类型/channel 下允许 runtime `omc_channel`/region/容量变化并给出 `runtime topology change ...; board validation required` 警告；拒绝类型/channel 不一致及新表自身非法拓扑/超 32GB”；旧文中“默认硬拒绝 omc_channel/region 变化”的条目已过时，见第 5.3 节更新与 [runtime-ddr-config-changes.md](runtime-ddr-config-changes.md)。
> 适用仓库：`ddr_timingtable_gen_tool`
> 记录日期：2026-12-29
> 相关文档：[firmware-timing-replace-guide.md](firmware-timing-replace-guide.md)（客户替换指南）、[customer-frequency-plan-guide.md](customer-frequency-plan-guide.md)、[customer-customization-plan.md](customer-customization-plan.md)、[timing-table-variables-and-examples.md](timing-table-variables-and-examples.md)、[runtime-ddr-config-changes.md](runtime-ddr-config-changes.md)、[parameter-relationships.md](parameter-relationships.md)、[detailed-design-gui-and-analysis.md](detailed-design-gui-and-analysis.md)

## 1. 背景与目标

目前 `ddr_timingtable_gen_tool` 的解析入口（`gui.analyze_binary_file()`）只把输入当作**单个 4 KiB timing table** 处理；它能解析 raw timing table（以及历史 full-struct 布局），但不能导入实际发布的固件镜像：

- `fip.bin`（正常启动 FIP）
- `fwu_fip.bin`（FWU 升级用 FIP）
- 构建产物 `ddr_timing_table.bin`（多表 FWPK 容器）

此前 2026-12-29 的手工 `timing_only_l4_20261229` 验证证明“生成 timing → 打包替换 FIP → 上板启动”这条链路可行：

- 生成 LP5 level4/3200MHz 4 KiB timing table：MD5 `dc41896858477eb9a2c4a13d0e938c0d`
- 与原 LP4 表合并为 8316B `scp_timing_l4.bin`（FWPK）：MD5 `bd471432f0880df908b5ad413b8e5ceb`
- 替换 FIP 中 `scp-timing` 得到 `fip_l4.bin`：MD5 `c0352e195ee0903ecae0a7203c1b5245`
- 实板验证：SCP 以 3200MHz 启动，Linux 正常，`highmem_probe 1024`、`soc_memstress 1536`、`stress-ng` PASS。（后续 4K 测试发现旧 OMC1 固件的 GDM/GPU hang 是 OMC1 hash/remap `+0xC=0` 导致；修复为 `+0xC=1` 后 3200MHz 固件 4K 桌面 PASS，见第 9 节与 4K 矩阵。）

但当时是手工/脚本组合（`gen_timing_params`/`gen_ddr_config` → `pack_configs_tool.py` → `fiptool update --scp-timing`），不是工具内置能力；`fwu_fip.bin` 也没有替换验证。

本方案目标：

1. **统一解析输入**：支持 raw timing table、FWPK 容器、FIP、FWU_FIP，自动提取其中 `scp-timing` 的 timing table 并用现有解析器输出完整 timing/orbit 参数。
2. **提供安全的替换工具**：用新的 4 KiB timing table 替换 FIP/FWU_FIP（或 FWPK 表槽位），生成新 bin，保持其他字节完全不变，并做前后校验。
3. **复用已有能力**：timing 字段解析、orbit_config 解析、GUI 展示继续复用 `gui.py`/`orbit_config.py`/`ddr_config_init.py` 的现有逻辑，不复制一套解析规则。
4. **可测试、可上板验证**：替换后的 FIP 可直接走现有刷写与实板验证流程。

## 2. 实测镜像格式

以下结构均从当前仓库产物实测确认；**偏移会随构建配置变化，工具只能通过 TOC/offset 字段查找，严禁硬编码示例偏移或文件名**。

### 2.1 原始 timing table

- 大小：4096 bytes（前 0x800 为 timing entries，0x800 起为 orbit_config 配置前缀并补零）
- 现有 `analyze_binary_file()` 已支持
- timing-only 镜像（无 orbit_config）应继续支持解析 timing entries，并报告 `orbit_available=false`

### 2.2 FWPK 多表容器（`ddr_timing_table.bin` / FIP 的 `scp-timing`）

构建期由 `toolchains/pack_configs_tool/pack_configs_tool.py` 生成，格式：

```text
header (44 bytes, little-endian):
  u32  magic = 0x4657504b       # 文件字节序为 "KPWF" (4b 50 57 46)
  u32  flags                    # 当前为 0
  s32[32] default_name          # 默认表名，NUL 填充，如 timing_table_lpddr5
  u32  num_tables
TOC entries (num_tables * 40 bytes):
  s32[32] name                  # 如 timing_table_lpddr4 / timing_table_lpddr5
  u32  offset                   # 相对容器起始的 payload 偏移
  u32  size                     # payload 大小
payloads: 按 TOC offset/size 指向的表数据
```

实测 `scp_timing_l4.bin`（8316 bytes）：

- 2 个表：`timing_table_lpddr4`（offset 0x7c, size 4096）、`timing_table_lpddr5`（offset 0x107c, size 4096）
- default：`timing_table_lpddr5`
- 元数据共 44 + 2*40 = 124 = 0x7c bytes
- 注意：工具里另有 `container_header.py` 的 opt-in **DDRT** 64B 容器（magic `DDRT`），当前不在 FIP/构建产物中使用；两者不要混淆，如未来遇到 DDRT 可单独识别。

### 2.3 FIP / FWU_FIP

TF-A FIP 格式（`trusted-firmware-a/include/tools_share/firmware_image_package.h`）：

```text
fip_toc_header_t (16 bytes, little-endian):
  u32 name            # 0xAA640001
  u32 serial_number
  u64 flags
TOC entries (40 bytes each, 重复直到全 0 UUID 结束项):
  u8[16] uuid         # 按原始 16 字节匹配，注意不要用不同字节序的 UUID 字符串比较
  u64 offset_address
  u64 size
  u64 flags
```

`scp-timing` 对应的 UUID 原始字节为：

```text
33 9a bc 9c d9 b4 4a c3 a7 05 23 d7 1d 5f 29 ce
```

（对应 `firmware_image_package.h` 的 `UUID_MEM_TIMING_BINARY` / `fiptool` 的 `--scp-timing`；若用 `uuid.UUID(bytes_le=...)` 打印会是 `9cbc9a33-b4d9-c34a-a705-23d71d5f29ce`，判断必须始终按**原始 16 字节**比较，或统一字节序转换后再比较。）

实测当前产物的 `scp-timing` payload 有两种形态：

| 镜像 | 文件大小示例 | `scp-timing` payload | 说明 |
|---|---:|---|---|
| `fip.bin` | 4194304（4MiB 对齐补零） | **8316B FWPK 容器**，默认 `timing_table_lpddr5` | 正常启动；`arm-tf` 使用合并后的 `ddr_timing_table.bin` |
| `fwu_fip.bin` | 261324 | **4096B raw timing table**（当前已知良好版本中为 LP5 2ch） | FWU 升级阶段；`arm-tf-fwu` 在 `ENABLE_ADC_BOARDID=1` 时使用单表 `ddr_timing_table_$(DDR_TYPE).bin` |

> 同一 UUID 在不同镜像/构建配置中是 FWPK 还是 raw table **不能靠文件名假设**，必须看 payload 内容/magic 递归判断。FIP 是否额外补零到 4MiB 也必须原样保留。

## 3. 推荐放置与模块划分

**放在 `ddr_timingtable_gen_tool` 仓库内，作为独立模块与 CLI，再由 GUI 调用。** 不把 FIP/FWPK 解析塞进 `gen_timing_params` 的生成逻辑，也不把全部代码堆进 `gui.py`。

建议文件划分：

```text
ddr_timingtable_gen_tool/
├── firmware_image.py          # 新：FIP/FWPK/raw table 的检测、解析、提取、替换
├── ddr_image_tool.py          # 新：CLI 入口：parse / extract / replace
├── gui.py                     # 改：analyze/load 统一走输入适配层，展示来源信息
├── templates/gui.html         # 改：FIP/FWU_FIP 导入、表选择、替换向导
├── tests/test_firmware_image.py  # 新：解析/替换/异常/回归测试
└── docs/                      # 本方案与使用说明
```

原因：

- 复用现有 timing table/orbit_config 解析、字段校验和 GUI 展示；
- 客户只需一个仓库即可完成“加载固件镜像 → 查看参数 → 生成/替换 timing → 输出新镜像”；
- 纯 Python 实现仅做最小 FIP/FWPK TOC 解析与同尺寸 payload 替换，不依赖本地 `fiptool` 二进制（当前 x86 `fiptool` 受 libcrypto/glibc 版本限制，无法直接运行）和签名工具。

长期建议：如果后续要扩展到通用 FIP 重打包、多分区更新、证书重新生成/签名，或别的产品也要改写 FIP，再把 FIP TOC 操作下沉为 `toolchains` 下的共享工具/复用 TF-A `fiptool`；`ddr_timingtable_gen_tool` 只保留 timing 业务封装。当前客户 timing 替换范围不需要这一步。

## 4. 统一输入解析设计

### 4.1 自动识别顺序

实现一个统一入口（供 CLI 与 GUI 共用）：

```python
load_input(path, table=None, dram_type_override=None, two_channel_override=None)
```

按内容/magic 识别，不按扩展名或文件名：

1. 文件过小/读失败：明确报错。
2. magic `0xAA640001`：按 FIP/FWU_FIP 解析 TOC。
   - 查找 `UUID_MEM_TIMING_BINARY` 原始字节；
   - 必须恰好找到 1 条（0 条或多条重复都报错）；
   - 检查 `offset + size <= file_size` 且无溢出；
   - 取该条 payload，递归识别为 FWPK 容器或 raw timing table。
   - 报告中记录 FIP type（按 TOC 内容可标注 `fip` / `fwu_fip` / 仅 `fip-image`）、TOC header、entry offset/size/flags、payload MD5。
3. magic `0x4657504B`（字节 `KPWF`）：解析 FWPK TOC。
   - 校验 header/TOC 边界、table 数量、name、offset/size 范围；
   - 选择表：显式 `table` 参数 > 容器 `default_name`（若匹配已知表）> 若只有一张表则选它；多表且 default 无效/不存在时报错，要求指定 `--table`。
   - 支持短名 `lpddr4`/`lpddr5` 映射到 `timing_table_lpddr4`/`timing_table_lpddr5`，也支持完整表名；未知表名报错并列出可用表。
4. magic `DDRT`（可选）：若未来使用 `container_header.py` 64B opt-in container，可在此分支解析；当前不作为主流程。
5. 其他：按 raw timing table（4 KiB，兼容现有 timing-only / 历史布局）交给现有解析逻辑。
6. 所有分支都输出统一结构，最终调用现有 timing/orbit 分析器（从“只接收路径”重构为“接收 bytes/data + 来源元数据”，保持 `analyze_binary_file(path)` 兼容包装）。

### 4.2 解析结果元数据

在现有 `analyze_binary_file()` 返回的 `data` 中增加（或并排提供）来源信息，例如：

```json
{
  "source": {
    "input_path": "...",
    "file_size": 4194304,
    "container_kind": "fip",
    "fip": {
      "magic": "0xAA640001",
      "serial_number": "0x12345678",
      "flags": "0x0",
      "timing_entry_uuid_raw": "339abc9cd9b44ac3a70523d71d5f29ce",
      "timing_entry_offset": "0x55200",
      "timing_entry_size": "0x207c",
      "timing_entry_flags": "0x0",
      "timing_payload_kind": "fwpk"
    },
    "fwpk": {
      "magic": "0x4657504B",
      "flags": 0,
      "default_table": "timing_table_lpddr5",
      "tables": [
        {"name": "timing_table_lpddr4", "offset": "0x7c", "size": 4096},
        {"name": "timing_table_lpddr5", "offset": "0x107c", "size": 4096}
      ],
      "selected_table": "timing_table_lpddr5"
    },
    "extracted_timing_md5": "..."
  },
  "basic": {},
  "orbit": {},
  "timing_entries": {}
}
```

CLI 输出 JSON；GUI 在 Inspector/Status 中显示来源路径链，例如：

```text
FIP: scp-timing entry @0x55200 (8316B) -> FWPK default=timing_table_lpddr5
     -> selected timing_table_lpddr5 (4096B) -> 解析结果
```

### 4.3 CLI 接口

建议统一提供：

```text
ddr_image_tool.py parse   <input> [--table lpddr4|lpddr5|full_name] [--json] [--dram-type ...] [--two-channel 0|1]
ddr_image_tool.py extract <input> [--table ...] --output timing_4k.bin
ddr_image_tool.py replace --input <fip|fwu_fip> --timing <4k_table_or_fwpk>
                          [--table lpddr4|lpddr5] --output <new_fip.bin>
                          [--dry-run] [--report-json report.json]
                          [--allow-incompatible] [--force]
```

`parse`/`extract` 必须能处理 raw timing table、FWPK、FIP、FWU_FIP；`replace` 默认只输出新文件，支持 `--dry-run` 只做校验与 diff 报告。

### 4.4 GUI 接口

- 现有 “Load Binary” 入口允许选择 FIP/FWU_FIP/`ddr_timing_table.bin`/4 KiB timing table；文件对话框过滤仍可 `.bin`，靠内容识别。
- 解析成功后显示来源链；若 FWPK 内含 LP4+LP5 两张表：
  - 默认加载 `default_table`；
  - 提供表选择器（`LP4`/`LP5` 或具体表名）用于重新解析并填充 GUI；
  - 提示当前选择与默认表是否一致，避免客户以为编辑的是默认表。
- 增加 “Extract Timing Table” 导出 4 KiB 文件。
- 增加 “Replace Timing in Firmware Image…” 向导（原始 FIP/FWU_FIP + 当前生成或外部 timing table + 目标表槽位 + 输出路径），运行后显示：
  - 原/新 FIP MD5、文件大小；
  - 目标 entry/表槽位、变化字节数与偏移范围；
  - 校验结果（其他字节/其他条目完全不变、输出可重新解析、兼容性检查结果）；
  - 警告（如 FWU/签名风险、容量/通道/OMC 不匹配等）。

## 5. 替换实现设计

### 5.1 支持的输入组合

| `--input` | 现有 target 形态 | `--timing` 输入要求 | 行为 |
|---|---|---|---|
| `fip.bin` | `scp-timing` 是 FWPK（8316B，双表） | 4 KiB raw table，或 FWPK 容器 | 按 `--table`（或由新表 `dram_type` 唯一匹配命名表）替换 FWPK 中对应表 payload；保留另一张表、`default_name`、flags、元数据与文件其余字节 |
| `fwu_fip.bin` | `scp-timing` 是 raw 4 KiB table | 4 KiB raw table | 直接替换该 entry 的 4096B payload；保持 entry offset/size/flags 与整个文件其余字节不变 |
| 未来/其他 FIP | FWPK 或 raw（按内容判断） | 同上 | 自动按现有 payload 形态处理；不假定文件名 |

- 替换前先用与 `parse` 相同的逻辑提取并解析旧 target table。
- 若 `--timing` 给的是 FWPK 容器，则按 `--table`/`dram_type` 从中取对应 4 KiB 表（方便使用生成器输出或 build 产物）。
- 如果目标槽位大小与输入表大小不一致（例如期望 4096，但给了 4095/4097/8316 未指定表）：**报错拒绝**，不自动 resize/重排。
- 目标表大小仍为 4096 时，只是字节级同尺寸覆盖；不修改 FIP TOC、offset、padding、其他 entry。

### 5.2 文件写入与安全

1. 输入只读打开/读取，输出先写同目录临时文件，校验通过后再原子 rename 到 `--output`；失败不留下半成品。
2. 默认拒绝 `input == output`（禁止原地覆盖）；默认拒绝覆盖已存在的 `--output`，除非显式 `--force`（或提供明确备份策略）。
3. 替换后重新打开输出文件：
   - 重新解析 FIP TOC 与目标 entry；
   - 重新解析提取出的 4 KiB timing table，验证字段与输入新表一致（字节级相等）；
   - 对比输入/输出除目标 entry payload 目标范围外所有字节一致（其他表、TOC header/entries、padding、其他 FIP entry 全部不变）；
   - 校验文件大小与输入完全相同；
   - 输出 `changed_bytes`、变更范围（十六进制 offset/length）、输入/输出 MD5。
4. 若新字节与旧字节完全相同：报告 no-op，默认不写文件（或需要 `--force` 才写出），避免客户误以为已修改。
5. 对 `--dry-run` 做同样的解析/兼容性/字节 diff 校验，但不写文件。

### 5.3 兼容性校验（防止生成能打包但启动失败的 FIP）

替换前必须比较旧 target table（从原镜像提取）与新 timing table 的 `orbit_config`/timing 信息：

**2026-12-30 更新后的兼容性规则（以当前 `firmware_image.py` 为准）**：

**默认硬拒绝（除非显式 `--allow-incompatible` 且记录风险）**：

- `dram_type` 不一致（LP4/GUI 生成 LP5 等，entry 布局不同）
- `two_channel` 不一致（1ch 360B prefix vs 2ch 408B prefix）
- 新表自身 runtime 拓扑/容量不合法：1ch `omc_channel` 不是 0/1、2ch 不是 2；`num_rank` 不是 1/2；`chip[i].size<=0`；`num_of_region` 不是 1/2 或 region 区间与容量/geometry 不匹配；容量不是 MB 对齐、小于 1024MB、超过 32768MB 或超过 chip geometry
- 旧/新 timing entry 格式无法解析（无有效 timing entries 或结构损坏）

**允许但警告（`changes` + `warnings`，要求上板验证）**：

- 同类型同 channel 下的运行时容量/OMC/region 变化：`omc_channel`（1ch OMC0/OMC1）、`num_of_region`、`region_start`、`region_end`（例如 1ch 4GB OMC1 → 2GB OMC0 或 1ch 4GB OMC0 → OMC1；SCP 启动时会解析校验）
- `density` / `num_rank` / `mixed` / `byte_mode` / `dq_width` 变化（需与 region/容量/geometry 自洽）
- 频率点/DFS/`dram_t_ck`/`dfs_lvl_t_ck`/`timingtable_size`/阈值/训练参数等变化（纳入 changes 供审计）

说明：`--allow-incompatible` 只用于显式危险覆盖/负向实验，不能绕过解析失败；替换后仍需实板验证 SCP `[DDR_RT]` 日志、内存/桌面测试，安全启动镜像需重新签名。

**无法检查时**：

- 若旧镜像中 target table 是 timing-only/`orbit_available=false`，不能比较 `dram_type/two_channel/omc_channel/regions`；至少校验新表可解析且大小正确，并在报告中标明 `compat_checks_skipped` / 警告，替换仍需显式确认（或 `--allow-incompatible`）。

### 5.4 FIP/FWU_FIP 签名与证书注意

- 当前调试流程（`EDKSECURE_BOOT=0`）实测可直接替换 `fip.bin` 的 `scp-timing` 并启动。
- FIP TOC 中存在各类证书/内容签名条目（如 `TRUSTED_BOOT_FW_CERT`、`SCP_FW_CONTENT_CERT` 等）；`fwu_fip.bin` 还包含 FWU 证书及 updater 条目。
- 本工具只做 TOC/payload 字节替换，**不改证书、不重签名**；若目标设备启用安全启动/签名校验，直接替换可能导致验签失败，必须走签名工具重新生成对应 FIP/FWU 证书/签名后使用。
- `fwu_fip.bin` 的 `scp-timing` 只服务 FWU/updater 阶段（当前实测为 raw 4KiB LP5 2ch 表）；正常启动使用 `fip.bin` 的 FWPK 默认表。替换 `fip.bin` 不会自动同步 `fwu_fip.bin`；如需两者一致，分别替换并各自上板/升级流程验证。
- 工具应在解析/替换报告里明确检测到的 FIP 类型、是否包含 FWU 证书/updater 条目，并输出警告；绝不声称输出已签名/验签通过。

## 6. Corner cases 清单（实现与测试必须覆盖）

### 6.1 格式解析/识别

1. **空文件/过小文件/读权限失败/目录作为输入** → 明确错误，不崩溃。
2. **FIP 文件头 magic 正确但 TOC 截断、TOC 缺全 0 终止项、entry offset+size 越界/溢出、offset/size 未对齐或重叠** → 拒绝解析。
3. **FIP 中找不到 `timing` UUID，或出现多个相同 UUID 条目** → 报错（不能默认取第一条）。
4. **UUID 字节序**：必须按 TF-A `uuid_t` 原始 16 字节匹配；不能拿不同字节序生成的 UUID 字符串直接比较（同一原始字节的显示字符串会因 endianness 不同而不同）。
5. **`fip.bin` 4MiB padding**：FIP 文件大小可能大于最后 entry 末尾（补零对齐）；解析不能把 padding 当错误，替换不能截断 padding。
6. **`fwu_fip.bin` 大小不固定/不补齐**：不能假设总为 261324 或 4MiB；按实际文件长度与 entry 边界校验。
7. **FIP `scp-timing` payload 形态不确定**：可能是 FWPK 8316B，也可能是 raw 4KiB（当前实测两种都存在）；必须递归识别，不能按文件名/大小写死。
8. **FWPK 容器边界/字段异常**：magic 对但表数为 0、TOC 截断、name 不完整/非 NUL 填充、offset/size 越界、表之间重叠、`default_name` 不存在、重复表名、未知表名 → 报错或按设计明确拒绝。
9. **FWPK 中两张表都选/选择错表**：
   - 默认按 `default_name` 选择；
   - 显式 `--table` 优先；
   - 表名支持短名/全名映射；若新表 `dram_type` 与目标表不匹配必须拒绝；
   - 若 `--table` 指定但容器不存在该表，列出可用表并报错。
10. **FWPK 中表大小变化/新增表/删除表**：当前替换只支持同槽位同尺寸（4096）覆盖；若版本升级导致容器布局变化，v1 明确拒绝，后续再设计重排。
11. **raw timing table 是 timing-only（无 orbit_config）**：支持解析 timing entries 并报告 `orbit_available=false`；替换兼容性检查降级并警告。
12. **`DDRT` opt-in container 与 FWPK 混淆**：magic 不同（`DDRT` vs `KPWF`/`0x4657504B`）；不要误识别；当前可仅报“unsupported container type”或后续单独支持。
13. **旧时代 full-struct 镜像/timing table 4KiB vs 更大旧格式**：保持现有解析兼容性；FIP 内 entry 必须按 size 精确提取，不要用固定 4096 读取整个 entry 导致多读。
14. **FIP 中多个 timing-like 表**：只认 UUID 原始字节匹配的 `UUID_MEM_TIMING_BINARY`，不要模糊匹配名字或扫描所有 entry。

### 6.2 替换语义/安全

15. **输入输出路径相同**：默认拒绝；防止误覆盖唯一固件。
16. **输出已存在**：默认拒绝，需 `--force`（或明确覆盖开关）；建议先写临时文件。
17. **替换后其他字节被改变**：必须用全文件对比验证只有目标 payload 的目标范围变化；不能只比文件大小。
18. **替换后文件大小变化**：拒绝（同尺寸替换）。
19. **新旧表完全相同/no-op**：默认不写文件并提示，避免无意义改动。
20. **新 timing table 来自 `gen_timing_params` 但 `omc_channel` 与目标固件不同**（2026-12-30 更新：1ch 固件允许运行时 OMC0↔OMC1，工具同 channel/类型下允许该变化并输出 `runtime topology change omc_channel ...; board validation required` 警告；2ch 必须 `omc_channel=2`，非法值拒绝）。
21. **容量/region 变化**（2026-12-30 更新：同 channel/类型下允许合法的运行时容量/region 变化并给出警告，要求上板验证；容量必须 MB 对齐、`[1024, 32768]MB`、`<= geometry` 且 region 数与区间严格匹配；非法/越界拓扑拒绝）。
22. **`dram_type`/channel 不一致**（LP4 表替换 LP5 槽位、2ch 表替换 1ch 槽位）→ 仍然硬拒绝。
23. **target table 在新/旧表中 `orbit_available=false` 或解析失败** → 记录警告/拒绝；不能盲目写。
24. **FWU_FIP vs 正常 FIP 混淆**：替换 `fip.bin` 不等于更新 `fwu_fip.bin`；两者需分别处理并各自验证；工具最好在报告中明确标出输入类型和影响范围。
25. **安全启动/签名镜像**：替换会改变受签名保护的镜像字节；工具不得静默声称可用，报告应提示重新签名/证书校验风险；`fwu_fip` 证书条目不得被修改。
26. **字节序/整数宽度**：FIP/FWPK 所有 offset/size 为小端 u32/u64；Python `struct` 明确用 `<`，不要依赖本机字节序。
27. **大文件/内存/性能**：FIP 4MiB 可直接读入内存；读取时仍校验边界，避免恶意 size 导致大分配/崩溃。
28. **文件权限/只读输出目录**：原子写失败需清理临时文件并报错，不能破坏输入。

### 6.3 测试与交付

29. 测试 fixtures 至少覆盖：
    - 真实 `fip.bin`（scp-timing = FWPK 8316B，多表 + default）
    - 真实 `fwu_fip.bin`（scp-timing = raw 4096B）
    - 真实 raw 4KiB timing table（含正常 orbit 与 timing-only 无 orbit）
    - 真实 FWPK `scp_timing_l4.bin`（含 LP4+LP5 两表、default=LP5）
    - 合成 malformed：坏 magic、截断 TOC、无 timing UUID、重复 UUID、越界 offset/size、坏 FWPK default/表名/偏移
30. 测试 `parse` 对同一镜像不同 `--table` 的选择；验证提取出的 4KiB 字节 MD5/参数和原表一致。
31. 测试 `replace`：
    - FIP + 新 4KiB 表：输出目标表内容等于新表，其余字节/表/容器头/default flag 完全不变，输出可重新 parse；
    - FWPK 输入（若支持）或 FWPK 内表替换：另一张表与 default 保持不变；
    - FWU_FIP raw 表替换：仅 4096B entry payload 变化，其他证书/updater 条目/文件大小不变；
    - 不兼容表（dram_type/two_channel 不一致、新表自身非法 topology/容量、大小不对、无效表）拒绝；同类型同 channel 的 runtime `omc_channel/region/容量` 变化允许并产生 `runtime topology change` 警告；
    - `--dry-run` 不写文件；in-place/已存在输出拒绝；no-op 行为。
32. 与现有工具回归：`make test` 165 项不得回归（其中 `test_firmware_image.py` 19 项；唯一环境依赖 `test_original_repo_4k_images_auto_identify` 需默认 2ch `out/` 产物）；新增测试加入 `tests/` 自动发现。
33. 上板验证：用新工具生成的新 FIP 走 `flash_fip_auto.sh -m optee` 刷写（使用已知良好 `fwu_fip.bin`），确认 SCP `BUILD OPTIONS: lp5 1ch!`、`DDR FREQ: 6000 MHz`（或替换后的目标频率）、Linux 启动、`SwInfo`、内存压测 PASS；测试后恢复已验证的 1ch OMC1 4GB 固件（含 OMC1 hash/remap 修复的 `a4f2d1c086d8fe00b2d3d042d730de12`）。
34. 如果需要同时更新 `fip.bin` 和 `fwu_fip.bin`，分别验证正常启动路径与 FWU 更新路径；当前 `fwu_fip` 替换后的升级路径尚未板测，需单独列入验收。

### 6.4 其他易漏边界

- **外部 `fiptool update --align` 会重排/补齐**：它可能改变 entry offset 或把文件补齐（例如 4MiB），因此只能作为对照/兜底生成工具；我们的替换工具必须保持原文件 TOC/offset/padding 不移动，并验证除目标 payload 外其余字节逐字节一致。不要假定“用 fiptool 更新后的文件大小与原文件一致”。
- **FIP 必须从文件 offset 0 开始**：整段 eMMC dump、带前置 header 或内含 secondary FIP 的文件不能直接按 FIP 解析；当前应明确报错并提示先切出完整 FIP（若客户需要，再增加显式 `--offset` 参数，不要用搜索 magic 的方式自动猜测）。
- **内容识别置信度低**：raw 4 KiB timing-only（尤其全零/极端测试表）在现有 LP4/LP5/1ch/2ch 评分下可能识别不稳定。工具应输出识别分数/置信提示，并支持显式 `--dram-type`/`--two-channel`/`--table` 覆盖；替换兼容性检查若缺少 orbit 前缀不能假装通过，应降级为警告并要求明确确认。
- **非零 FIP flags/entry flags、非排序 TOC**：不要假设 flags=0 或 entry 按地址排序；解析时遍历全部 TOC 项，输出时原样保留所有 flags 和非目标 TOC 项。
- **单表 FWPK / 默认名与内容不一致**：即使 FWPK 只有一张表，也以 TOC name 和 default_name 为准；若 default 名指向不存在表或表名/内容类型矛盾，应报错或要求显式 `--table`，不能按顺序取第 0 个。
- **输入/输出跨文件系统/符号链接/只读挂载**：原子写临时文件必须与目标输出同目录；临时文件清理和错误返回要覆盖写入失败、磁盘满、权限不足；不要部分覆盖原文件。
- **GUI 与 CLI 行为一致**：GUI 的 Load/Extract/Replace 必须调用同一个 `firmware_image.py` API，测试覆盖两者结果一致，避免 GUI 自己再写一套解析/替换逻辑。
- **字段兼容 != 时序语义合法（2026-12-29 实板反例）**：替换前比较 `dram_type/two_channel/omc_channel/regions` 只能拦截打包/拓扑级错误；`dram_t_ck`/`dfs_lvl_t_ck`/`timingtable_size`/timing entries 之间还需满足 SCP `orbit_init` 的 rate-map、training/DFS 顺序和 JEDEC 约束。实板曾出现 `fwu_fip` raw 表改成 4800/3 档后通过字段检查但 `SCP_BL2U` `[DMC] init fail: 1`。工具调用者应使用生成器约束检查或实板验证；后续可在 `validate_timing_compatibility` 增加 DRAM 频率集合/DFS/格式约束强校验。

## 7. 实施阶段与验收

1. **阶段 1：`firmware_image.py` 解析/提取**
   - 支持 raw/FWPK/FIP/FWU_FIP 检测、TOC 校验、提取、来源元数据；
   - 提供 CLI `parse`/`extract` 与单元测试；
   - 与真实 `fip.bin`/`fwu_fip.bin`/`scp_timing_l4.bin` fixture 对齐。
2. **阶段 2：`replace` CLI**
   - 同尺寸安全替换、兼容性检查、输出差异报告、原子写入；
   - 用真实 FIP 替换生成新 FIP，验证与手工 `fip_l4.bin` 流程等价，并上板验证一次。
3. **阶段 3：GUI 集成**
   - `Load Binary` 自动识别 FIP/FWU_FIP/FWPK/raw；
   - 多表选择、来源展示、Extract；
   - Replace 向导 + 报告展示；
   - 更新 README / docs 使用说明。

验收标准：用户只拿 `ddr_image_tool.py`（以及 GUI）即可完成“从 FIP/FWU_FIP 读取 timing 参数”和“替换 timing 生成新 FIP”；任何替换输出都能在写入前后证明只改了目标 timing 字节；`dram_type`/channel 不匹配、新表自身非法 topology/容量/大小不对会被拒绝，同类型同 channel 的 runtime 容量/OMC/region 变化以警告形式允许并要求上板验证（2026-12-30 更新）。

## 8. Corner case 对实施与测试方案的影响

总体三阶段架构不变，但**仅按 happy path 实现是不够的**：第 6 节的 corner case 必须转化成对应的实现约束和专项测试。映射如下：

| 风险域 | 对应 corner case | 实施要求（相对基础方案的增量） | 专项测试/验收 |
|---|---|---|---|
| 输入识别与递归提取 | 1, 5, 6, 7, 11, 12, 13, 14, 6.4 中低置信度/FIP offset 0 | `load_input` 按 magic 分派，不按扩展名；FIP payload 递归识别 FWPK/raw；支持 `--dram-type/--two-channel/--table` 显式覆盖；非 offset 0 的 FIP 明确报错不扫描魔数 | raw/FWPK/FIP/FWU_FIP 四类输入；timing-only/无 orbit；低置信度 override；DDRT/未知 magic；非零偏移 dump |
| FIP TOC 严格校验 | 2, 3, 4, 26, 6.4 flags/非排序 TOC | 独立 `parse_fip_toc()`：`<` 小端、遍历至全 0 终止项、边界/溢出校验、原始 16B UUID 精确且唯一、保留所有 flags/非目标项与 padding | 真实 `fip.bin`/`fwu_fip.bin`；合成截断/缺终止/越界/重复 UUID/无 UUID/非零 flags/乱序 TOC |
| FWPK 解析与选表 | 8, 9, 10, 6.4 单表/default 无效 | 独立 `parse_fwpk()`；严格校验 header/TOC/offset/size/重叠/重名；`--table` > default > 唯一单表的选择顺序；同槽位同尺寸才允许替换；保留 default_name/flags/另一张表 | 真实双表 FWPK；合成 0 表/坏 default/坏表名/越界/重叠/重名；`--table` 选择正确性；表大小不一致拒绝 |
| 替换写入与不变量 | 15~19, 27, 28, 6.4 fiptool 重排 | `replace` 只改目标 payload 字节；同目录临时文件+原子 rename；拒绝 in-place/默认拒绝覆盖输出；no-op 不写；`--dry-run`；输出文件大小/TOC/padding 必须与输入一致 | 全文件逐字节对比仅目标范围变化；target 重新解析等于新表；其他 entry/table/default/flags/证书/padding 不变；无输入破坏；模拟写失败清理临时文件 |
| 兼容性校验 | 11, 20, 21, 22, 23 | 2026-12-30 实现：`validate_timing_compatibility()` 硬拒绝 `dram_type`/`two_channel` 与非法新表 topology（1ch omc 0/1、2ch omc=2、rank/chip、region/geometry、容量 `<1024`/`>32768`/非 MB 对齐/超 geometry）；同 channel/类型的 `omc_channel`/region/容量与 density/rank/dq/byte/freq 变化作为 `changes`+`warnings` 要求板测；orbit 不可用降级警告；`--allow-incompatible` 仅作危险覆盖 | 矩阵测试：类型/channel mismatch 与非法 topology 拒绝；1ch OMC0/OMC1/容量/2ch 合法运行时变化通过并输出 warning；512MB/8GB/16GB/region 错误拒绝；新增 1ch OMC1 默认表仅在与旧表不同时作为 warning（不再默认拒绝，2ch 必须 omc=2） |
| 签名/FWU/目标区分 | 24, 25, 34 | 报告/元数据区分 FIP/FWU_FIP；检测证书/updater 条目并输出签名风险警告；绝不修改证书条目；不自动同步 fip/fwu_fip | 断言只改目标 timing entry、证书/其他条目字节完全不变；警告/标签存在；`fwu_fip` 替换单独做升级路径验收（未验证前明确标注） |
| GUI/CLI 一致性 | 6.4 | GUI 不另写解析/替换逻辑，统一调用 `firmware_image.py`；多表选择、来源展示、Extract、Replace 向导复用同一校验和报告 | GUI/server 测试：Load FIP/FWU_FIP/FWPK、切换表、Extract、Replace 输出校验；CLI 与 GUI 输出/报告一致 |
| 回归与上板 | 29~34 | 新增测试基于真实 fixture + 运行时合成最小 FIP/FWPK fixture；保留已有 146 测试不回归；替换后的 FIP 走 `flash_fip_auto.sh` 板测 | 全量 `make test`；工具生成新 FIP 上板启动/4K 桌面与内存压测 PASS；测后恢复修复后 1ch OMC1 4GB 固件 |

实施顺序对应调整：

- **阶段 1**：不仅实现 happy path 解析，还必须同时完成“严格 TOC/FWPK 校验 + 显式覆盖参数 + 来源元数据 + malformed fixture 测试”。
- **阶段 2**：不仅实现字节覆盖，还必须同时完成“兼容性校验器 + 原子写入 + 全文件 diff 不变量验证 + dry-run/no-op/覆盖保护 + 交付报告”。
- **阶段 3**：GUI 只做薄封装并复用阶段 1/2 API；增加 FIP/FWU_FIP 来源显示、多表选择、Extract 和 Replace 向导，并做 GUI/CLI 一致性测试。
- 每条 corner case 都应有对应的测试断言；无法自动测试的（如签名设备、FWU 升级实板路径）必须在交付文档中保留为显式未验证项和手工验收步骤。

## 9. 当前实现与验证记录（2026-12-29）

已实现文件：

- `firmware_image.py`：FIP/FWU_FIP/FWPK/raw 识别、严格 TOC 校验、FWPK 选表、兼容性校验、同尺寸原位字节替换、全文件 diff/回读验证、原子写。
- `ddr_image_tool.py`：`parse` / `extract` / `replace` 子命令（支持 `--table`、`--dram-type`、`--two-channel`、`--dry-run`、`--report-json`、`--force`、`--allow-incompatible`、`--json`）。
- `gui.py` / `templates/gui.html`：`Load Binary / FIP` 自动识别 FIP/FWU_FIP/FWPK/raw，展示来源链和表选择器；`Replace Timing...` 向导调用 `/replace-timing` 后端。
- `tests/test_firmware_image.py`：覆盖 raw/FWPK/FIP/FWU_FIP 解析、多表选择、FIP/FWPK malformed、替换字节不变量、兼容性拒绝与 allow override、无 orbit 降级、CLI/GUI endpoint。

验证结果：

- `python3 -m unittest tests.test_firmware_image -v`：17/17 PASS。
- 完整 `make test`：当前总数为 **165 tests**（164 通过；`test_original_repo_4k_images_auto_identify` 依赖本机 `out/Arise2-chip/bin` 的默认 2ch timing 产物，若为 1ch 产物需先恢复默认 2ch 产物再运行；后续补充 GPU mode 时需按当前 `tests/test_firmware_image.py` 19 项为准）。
- 真实镜像 smoke：`ddr_image_tool.py parse` 可解析现有 4GiB FIP（`scp-timing` 8316B FWPK）与 FWU_FIP（`scp-timing` 4096B raw LP5 2ch）；用 `ddr_image_tool.py replace` 以已验证的 4GiB FIP + level4/3200MHz LP5 表生成的新 FIP，MD5 为 `c0352e195ee0903ecae0a7203c1b5245`，与此前实板验证过的 `timing_only_l4_20261229/fip_l4.bin` **逐字节一致**，且其余字节零变化。
- **工具生成的 FIP 板测（3200MHz level4，旧 OMC1 固件）**：用本工具对 `restore_omc1_verified_20261229/fip.bin`（MD5 `81a61f...`，未包含 OMC1 hash 修复）替换 LP5 电平表得到 `fip.bin` MD5 `c0352e195ee0903ecae0a7203c1b5245`（与旧 `fip_l4.bin` 逐字节一致），使用已知良好 `fwu_fip.bin` 刷写。SCP 日志 `BUILD OPTIONS: lp5 1ch!` / `DDR FREQ: 3200 MHz` / `Module initialization complete!`；Linux 启动 `SwInfo.ChannelSize=0x1000`、`DdrFreqIdx=0x7`、`MemTotal=3394088 kB`、devfreq `3200000000`；停 GDM 后 `highmem_probe 1024`（`other=0`）、`soc_memstress 1536` PASS、`stress-ng` PASS；但 GDM 运行时 `arise2` 驱动持续 `hang detect`。日志目录 `/home/se/proj/arise2/soc_fw/tool_fip_l4_verify_20261229/`。
  - **后续更正（2026-12-29 4K 诊断）**：该 `hang detect` 并非 3200MHz 低速档固有问题，而是旧 OMC1 固件 `VMM_HASH/VMEM_HASH +0xC=0` 把 hash/remap 流量指向未初始化 OMC0 导致；修复 `DDR_DEFAULT_CH==1` 时写 `+0xC=1`（提交 `4bb35094`）后，用本工具对新 OMC1 4GB FIP 替换同一 3200MHz 表得到 `306f436043b12ba8bfb8835636cbc2bc`，4K 桌面 PASS（DRM enabled、`gnome-shell` 3840x2160 primary plane、Wayland active、`hang detect` 等计数全 0）。旧 `fip_l4.bin` 在 4K 矩阵中仍 FAIL（原因同其他旧 OMC1 固件）。
  - 本轮早期板测需要临时静态 IP（主机无 DHCP 服务）。
- **工具生成的 FWU_FIP 板测（FWU raw slot 替换路径）**：对已知良好 `fwu_fip.bin` 的 4096B raw `scp-timing` 条目做 1 字节差异替换（padding 字节 0→1，保持时序行为不变；工具报告 changed=1、目标范围外 changed=0、新 MD5 `449f158aa4dfbc62e79c4dabcd7ae022`），配合已验证 `fip.bin` 走完整 `fastboot flash fwu_fip` → `NS_BL2U` → `flash fip` → 重启流程：fastboot 写入成功，SCP 日志先 FWU 阶段 `lp5 2ch!`/`DDR FREQ: 5500 MHz`/模块初始化完成，再正常启动 `lp5 1ch!`/`6000 MHz`；板卡返回 SSH，`boot0/1` MD5 恢复为 `81a61f7d633b193226b1a40a4a3ecc68`。日志目录 `/home/se/proj/arise2/soc_fw/tool_fwu_verify_20261229b/`。
  - 反例记录：尝试把 `fwu_fip` 的 raw timing 从 5500 改为 4800（`dram_t_ck=1672`, `timingtable_size=3`, `dfs=[2512,5000]`）虽通过字段级兼容性检查，但实板 `SCP_BL2U` 报 `[DMC] init fail: 1`，fastboot 停留；经 J-Link 恢复 magic + 已知良好 `fwu_fip`/`fip` 刷回。后续确认该反例只改了 orbit 字段而未重建 timing entries（entry0 仍为 1456）；说明字段兼容性检查不能替代完整 timing 语义校验，该反例日志在 `/home/se/proj/arise2/soc_fw/tool_fwu_verify_20261229/`。
- **`fwu_fip` 合法实际 timing 修改板测（非 padding，2026-12-29）**：
  - 用 `gen_timing_params` 按 `--orbit-freq-level 2`（5500）+ 2ch/16Gb/dq16/rank1/`--target-ddr-size 32768` 重建的 4KiB 表与旧 `fwu_fip` raw 表逐字节一致（MD5 `9509448b51255d13cc4fb571cf0aaa4d`）。
  - 用同一参数按 `--orbit-freq-level 3`（4800，periods `418 628 2500`）生成完整合法 2ch LP5 4800 表 MD5 `50596df8b4882c40dac9125ce1d6947f`；`ddr_image_tool.py replace` 替换到已知良好 `fwu_fip` 得到 MD5 `3f33879a4ce6793ccf69b318499f8e85`（`compatible=true`，目标槽内 changed=566，目标外 changed=0）。
  - 完整实板流程（J-Link → fastboot flash fwu_fip → NS_BL2U → flash fip → reboot，日志 `/home/se/proj/arise2/soc_fw/fwu_legal_timing_20261229/run/`）：FWU 阶段 SCP_BL2U `BUILD OPTIONS: lp5 2ch!` / `[DMC] DDR FREQ: 4800 MHz` / `[FWK] Module initialization complete!`，随后正常启动 `lp5 1ch!` / `DDR FREQ: 6000 MHz`，SSH 返回，最终 `fip` MD5 `a4f2d1c086d8fe00b2d3d042d730de12`，4K 桌面 PASS。说明生成器生成完整表后的实际 timing 修改可被 FWU 流程接受；字段级检查仍非充分条件，工具后续应加入 entries/rate-map/JEDEC 语义校验。
- **1ch OMC1 4K 缺陷与 4K 矩阵**：工具生成的 `fip_l4.bin` 及 OMC1 历史 bin 4K 桌面失败根因定位为 `DDR_DEFAULT_CH` 未控制 `VMM_HASH/VMEM_HASH +0xC` 通道选择；已在 SCP-firmware 本地提交 `4bb35094` 修复并重编 1GB/2GB/4GB derived 固件，4K 桌面检查脚本见全局 skill `arise2-soc-ddr-layout`（`board_4k_check.sh`/`run_4k_matrix.sh`，日志 `/home/se/proj/arise2/soc_fw/4k_matrix_20261229/`）。1GB 低容量因仅 373MB `MemTotal`，4K 下 DRM/fbcon 正常且无 GPU hang，但 GNOME 会话无法稳定启动，记录为 4K 桌面 FAIL（内存限制）；2GB/4GB/3200MHz 均 PASS。
- 未完成：签名/安全启动镜像的实板验签路径未验证（当前调试固件 `EDKSECURE_BOOT=0`，工具仅验证警告和不修改证书条目）；真实 1ch/2ch 板级 1GB/2GB 等全栈回归已在前述独立验证中完成。


## 10. 后续：运行时容量/Channel 配置对镜像工具的影响

> 2026-12-30 更新：运行时容量与 1ch OMC0/OMC1 已在 **同 DRAM 类型/channel** 的现有 v1 表布局上实现（无需等 v2 header）；工具已支持合法运行时拓扑变化并做校验，详见 `runtime-ddr-config-changes.md`。以下 v2 自描述表/CRC 与更严格语义校验仍是后续演进方向（尚未实现）：

- timing table v2（后续）：新增 magic/version/header_size/payload_size/CRC、`dram_type`、`channels/active_omc_mask`、`total_size_mb`、region/channel 槽位与 chip geometry 等元数据；采用固定最大 2ch/4PHY 布局或版本化/TLV 布局，解析器按新 header 严格校验，不能假设 360/408 B 前缀固定；当前 v1 表无 header/CRC，靠编译期类型/channel + runtime parser 校验。
- `parse/extract/replace` 与 GUI 展示：来源中展示表版本、已声明容量/channel/active OMC、region 列表与目标固件能力；`replace` 对当前 v1 已区分“同类型/channel 合法 runtime 变化（警告+上板验证）”与“类型/channel 不一致/非法 topology（拒绝）”；v2 后继续展示 CRC/头字段。
- 校验器升级：当前已校验 runtime 拓扑一致性（capacity/region/geometry/OMC/rank/chip、1024..32768MB、MB 对齐、32GB 上限）；后续增加 v2 header/CRC、timing entries 与 `dram_t_ck/dfs_lvl_t_ck/timingtable_size`、rate-map/JEDEC 语义强校验；`--allow-incompatible` 仍仅作危险覆盖。
- 字节级不变量/原子写/全文件 diff、FWU_FIP 证书/签名警告与分离更新策略保持；签名镜像仍需外部签名流程。
- 测试：现有 19 个 `test_firmware_image` / 165 项总测试回归保持；v2 表头上线时再扩展 header/CRC/旧格式迁移/TLV fixtures。
