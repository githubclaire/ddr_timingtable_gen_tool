# 运行时 DDR 容量与 1ch OMC 配置：改动清单与原因

> 适用仓库：`build`、`SCP-firmware`、`trusted-firmware-a`、`optee_os`、`edk2-platforms`、`u-boot`、`ddr_timingtable_gen_tool`、`toolchains`
> 更新日期：2026-12-30
> 相关文档：[timing-table-variables-and-examples.md](timing-table-variables-and-examples.md)（timing table 可控制变量与修改示例）、[customer-customization-plan.md](customer-customization-plan.md)（第 10/11/12 节：设计、板测矩阵与风险修复）、[parameter-relationships.md](parameter-relationships.md)（参数关系与 SCP 传递链路）。

## 1. 改造前的限制

在 2026-12-30 运行时容量/OMC 配置改造之前，DDR 容量与 OMC 选择是**编译期**属性：

- `build/Arise2_soc.mk` 根据 `DDR_DENSITY_GB`、`DDR_NUM_RANK`、`DDR_MIXED`、`DDR_DQ_WIDTH`、`DDR_TWO_CHANNEL` 推导 `TARGET_DDRSIZE`；`DDR_DEFAULT_CH` 只在 1ch 编译期选择 OMC0 或 OMC1。
- `TARGET_DDRSIZE` 不仅决定 timing table 的 `region_start/region_end`，还会移动整套固件内存布局：
  - 高容量时 GPU 保留窗口/VIDEO protected/TZC 位于 DRAM top 附近；
  - `<=2GB` 时走单独的“低容量布局”，TZC/secure/OP-TEE、FD 基址等整体下移；
  - SCP、TF-A、OP-TEE、EDK2、U-Boot 各自用编译期宏计算内存范围、MMU/TZC/GPU 保留区、SwInfo 大小。
- 因此同一个 `fip.bin` 仅替换 timing table 时，只允许在**相同 DRAM 类型、相同 channel、相同 `TARGET_DDRSIZE`/layout** 下调整频率/DFS/timing/部分 orbit 参数；容量或 1ch OMC0/OMC1 变化必须整套重编。
- 工具侧 `firmware_image.py` 原先把 `omc_channel`、`num_of_region`、`region_start/end` 变化一律视为不兼容而拒绝；无法通过交付表实现运行时容量/OMC 切换。
- 1ch OMC1 还存在独立的 hash/remap 缺陷：`vmem_hash_remap_setup()` 和 `mod_arise2_misc_setting_ram.c` 固定写 `VMEM_HASH/VMM_HASH +0xC=0`（OMC0）；在 OMC1-only 固件上，hash/remap 流量被发到未初始化的 OMC0，导致 4K 桌面 DRM disabled/GPU hang/reset。旧 OMC1 固件（如 MD5 `81a61f...`）因此不可用。
- 低容量改造过程中还暴露过：
  - SCP 部分模块未收到 `-DTARGET_DDRSIZE` 时回退 4096，1GB 下访问旧布局 ACPI 地址 `0xFDB7F108` 触发 bus fault；
  - 低容量下 GPU 保留区落在 AP SystemMemory 之外，UEFI 访问 `0xA0000000` 触发 translation fault / GOP 数据异常；
  - 旧 FD 基址 `0xA0000000` 在 1GB 下正好落入 GPU 保留区；
  - U-Boot 仓库缺少现用 DTS/DTSI/GOP 资源，DTS 路径未编译、未板测；DTS 中 EC 共享区仍使用旧布局地址 `0xFDB7F000`。

这些历史问题决定了不能只改 timing table 解析，必须同时把“运行时容量的来源、校验、消费方和 AP 侧内存布局”串成一条链。

## 2. 改造目标与边界

实现的方案遵循以下边界：

- **channel 数量仍是编译期固件属性**（`DDR_TWO_CHANNEL=0/1`）；不同 channel 的 `orbit_config` 布局/prefix 长度不同（1ch 388B、2ch 436B，含 ODT 覆盖尾部），**不支持同一固件 1ch/2ch 运行时切换**。
- **DRAM 类型仍是编译期固件属性**（LP4/LP5）；`dram_type` mismatch 的表被工具和固件拒绝。
- **同一固件内运行时可变**：
  - 总容量：由 timing table 的 `num_of_region/region_start/region_end` 决定；支持范围最低 1024MB、最高 32768MB，且不超过颗粒 geometry 和固件 `TARGET_DDRSIZE` 上限；
  - 1ch 固件的活动 OMC：由 `orbit_config.omc_channel`（0=OMC0，1=OMC1）决定；2ch 固件固定 OMC0+OMC1（`omc_channel=2`）；
  - 频率/DFS/timing/训练/功耗等其余 `timing_param`/`orbit_config` 字段继续通过表控制（见 `timing-table-variables-and-examples.md`）。
- **固定公共低地址布局**（所有支持容量 `>=1GB` 共用一套低地址保留区）：
  - GPU 窗口固定 `0xA0000000..0xC0000000`（512MB；video protected 152MB 在其顶部 `0xB6800000..0xC0000000`）；
  - TZC/secure/OP-TEE/HW config/ACPI channel/日志/PSTORE 等固定在 GPU 窗口以下（TZC `0x9E000000..0xA0000000`、OP-TEE share `0x9DC00000`、HW config `0x9DB80000`、ACPI channel `0x9DB7F000` 等）；
  - 固件/内核/ramdisk/共享区使用低地址（如 BL33 `0x88000000`、kernel `0x92000000`、ramdisk `0x8A000000`）。
  - 运行时内存范围由 SwInfo 派生：
    - Range A：`[AP_SYSTEM_MEM_BASE, MEM_RESVED_REGION0_BASE)`，始终存在；
    - Range B：`[0xC0000000, 0xC0000000 + min(total-1024MB, 1024MB))`（total>1GB 时存在）；
    - Range C：`[0x880000000, 0x880000000 + (total-2048MB))`（total>2GB 时存在）。
- 已知限制：1GB 下固定 512MB GPU 窗口使实际 `MemTotal` 只有约 373–379MB，默认 4K GNOME 桌面无法启动；桌面配置至少需要 2GB。该限制作为 `KNOWN_LIMIT` 记录，不通过伪装 PASS 掩盖。

## 3. 端到端数据流（改造后）

```text
ddr_timingtable_gen_tool / toolchains
  timing_param[0x000..0x7FF] + orbit_config[0x800..]
  (capacity/regions, omc_channel, density/chip geometry, freq/DFS, training...)
             │  生成/替换到 FIP/FWU_FIP/FWPK 的 scp-timing
             ▼
BL2 将 4KiB 表搬到 EMMC_CM4_TIME_TB_BASE / EMMC_CM4_DDR_CONG_BASE，启动 SCP
             ▼
SCP-firmware
  arise2_ddr_runtime_init():
    解析并校验 orbit_config（channel/OMC、rank/chip、region/geometry、1024..32768MB、<=TARGET_DDRSIZE）
    -> runtime_info {valid, channels, omc_channel, num_region, total_mb, geometry_mb, regions...}
    -> 无效时 chip 平台打印 reject 原因并安全停机（不再 USAGE FAULT）
  CMN600 snf_table / VMEM+VMM hash remap +0xC / OMC reset/PHY 路径使用运行时 omc_channel
  mod_arise2_omc: omc_get_channel/omc_get_total_size 返回运行时值
  SwInfo: magic 0x41524459，写入实际 channel/total/size/omc/ddr_type/gpu reserved 信息
             ▼
AP 启动链（TF-A/OP-TEE/EDK2/U-Boot）读取 SwInfo.Status/MemInfo
  - 按实际容量建立 DRAM0/DRAM1 映射、TZC/GPU reserved
  - 固定低地址 FD/BL32/共享区/固件装载
  - ACPI/DTS 暴露正确的 SystemMemory 范围
```

`TARGET_DDRSIZE` 的角色在改造后变为**固件支持容量上限/默认 fallback**，而不是运行时固定容量；`DDR_DEFAULT_CH` 变为构建默认 OMC/fallback，运行时 1ch 由表内 `omc_channel` 决定。

## 4. 各仓库改动与原因

### 4.1 生成器与镜像替换工具（`ddr_timingtable_gen_tool` / `toolchains`）

| 改动 | 原因 |
|---|---|
| `gen_ddr_config` / `ddr_config_init.py` / `gen_timing_params`：增加/对齐 `--density`、`--num-rank`、`--mixed`、`--dq-width`、`--byte-mode`、`--default-ch`、`--target-ddr-size` 等参数；由拓扑推导或显式覆盖容量，校验下限 1024MB、上限 32768MB、不超过 geometry、MB 对齐 | 让生成的 `orbit_config` 自洽：chip geometry、`omc_channel`、region 区间与目标容量一致；提前拦截错误表 |
| `DDR_FREQ_LEVEL` 扩展为 0..4（LP5 6400/6000/5500/4800/3200 组；LP4 对应组），`--orbit-lp5-freq-set` 标记废弃；生成器与 `ddr_config.h`/`scp.mk` 频率集合 lockstep | 支持 6400 档及统一主频/DFS 语义；避免新增档位时 timing table 与 orbit `t_ck` 不匹配 |
| 生成器/种子数据/布局测试同步：`orbit_config.py`/`arise2_omc.h`/`ddr_config.h.template`/golden/`tests/test_c_python_parity.py`/`test_build_scp_parity.py`/`test_original_toolchain_compare.py` | 保持 C/Python/原工具链逐字节一致；1ch 388B/2ch 436B prefix 与字段偏移不能漂移（新增 ODT 覆盖尾部在 `region_end` 之后，既有偏移不变） |
| `firmware_image.py` 增加 `_validate_runtime_topology()` 与 32GB 上限校验；替换兼容性从“一律拒绝 omc/region 变化”改为：**允许同 channel/同类型下的容量、OMC、region 等运行时变化（记 changes/warnings，要求板测）**，硬拒绝 `dram_type`/`two_channel` 不一致及新表自身非法拓扑（容量/geometry/region 不匹配、1ch OMC 非 0/1、2ch OMC≠2、超 32GB 等）；`--allow-incompatible` 仅作危险实验覆盖 | 工具不再阻止合法的运行时表替换，但仍拒绝必然启动失败的表；所有替换仍证明目标槽位外字节零变化 |
| `ddr_image_tool.py` parse/extract/replace 与 GUI 复用同一后端；`tests/test_firmware_image.py` 19 项（含 32GB 边界）通过 | 客户/验证脚本统一用一条命令查看、替换和审计 timing table |
| `toolchains/ddr_timingtable_gen_tool` 同步拓扑/32GB 校验与 6 位置参数构建接口（本地提交 `6ada2c2d`） | `build/scp.mk` 使用 toolchains 副本，必须与独立仓库行为一致 |

### 4.2 构建配置（`build`）

| 改动 | 原因 |
|---|---|
| `Arise2_soc.mk`/`scp.mk`：从 `DDR_DENSITY_GB/DDR_NUM_RANK/DDR_MIXED/DDR_DQ_WIDTH/DDR_TWO_CHANNEL` 推导 `TARGET_DDRSIZE`，传给 `gen_ddr_config`/SCP/TF-A/OP-TEE/EDK2；校验 1ch 仅允许 `DDR_DEFAULT_CH=0/1`；`TARGET_DDRSIZE` 下限 1024MB、上限 32768MB（`ARISE2_DDR_MAX_MB`） | 拓扑与生成器使用同一套公式；非法构建参数在 make 阶段就失败；32GB 地址窗口（DRAM0 2GB + DRAM1 30GB）之外的容量无法安全映射 |
| 低容量布局（`14d443a`）后演进为**通用固定低地址布局**（`38a80c7`）：GPU/TZC/secure/日志/ACPI channel/固件/内核/ramdisk 地址不再随容量移动；`edk2.mk` 生成时使用低 FD 基址/公共布局宏；`optee.mk` 传入低布局宏 | 解决 1GB/2GB 下旧 top-anchored GPU 保留区与 FD 基址冲突、SCP/EDK2/OP-TEE 各自切换布局的问题；让同一套固件无需为每个容量维护不同代码路径，只需根据 SwInfo 增减 SystemMemory range |
| 32GB 上限宏 `ARISE2_DDR_MAX_MB=32768` 在 `arise2_config.h` 统一；`uboot.mk` 探测本机 dtc 支持的 `-Wno-*` 选项（兼容 dtc 1.5.0） | 防止越界表/日志溢出；U-Boot DTS 在旧工具链（Ubuntu 20.04）可编译 |
| `build/gpu.mk`（GPU 模式，2026-12-30 已修改，commit `cc1fd46`） | GPU 模式使用独立 `arise2_gpu` 仓库；`GPU_TARGET_DDRSIZE` 推导 LP5 8192/4096/2048（density 16/8/4，2ch）与 LP4 2048/1024（2ch density4 / 1ch density4）；`GPU_DDRCFG_COMMON_ARGS` 为 `gen_ddr_config` 传递 `--density $(GPU_DDR_DENSITY) --num-rank 1 --mixed 0 --dq-width 16 --byte-mode 0 --target-ddr-size $(GPU_TARGET_DDRSIZE) --clean`；新增 `GPU_DDR_TIMING_OVERRIDE`（校验 4096B 后直接覆盖 `gpu_ddr_timing_table.bin`，跳过 generator）；1ch LP4 1024 可用命令行 `GPU_DDR_DEFAULT_CH=0/1` 选择默认/fallback OMC；运行时仍可通过 4KiB timing table 替换选择容量与 1ch OMC0/OMC1（类型/channel/geometry 固定） | 之前仅传 6 个位置参数会让 toolchains `gen_ddr_config` 默认 density=16/geometry=8192，和 `GPU_TARGET_DDRSIZE=4096/2048` 的固件不一致并被 runtime parser 拒绝；修正后基础表和 custom/override 表均按固件拓扑生成，支持容量/1ch OMC 表替换构建 flash 镜像 |

### 4.3 SCP-firmware

| 文件/改动 | 原因 |
|---|---|
| 新增 `product/arise2/src/arise2_ddr_runtime.c` + `include/arise2_ddr_runtime.h`（`fad83f2d`）：从 `EMMC_CM4_DDR_CONG_BASE` 读取 `struct orbit_config`，解析并校验 `omc_channel`、`num_rank`、`chip[i].size`、`num_of_region/region_start/region_end`，推导 `total_bytes/total_mb/geometry_mb`；范围 `[1024MB, min(geometry, TARGET_DDRSIZE, 32768MB)]`，要求 MB 对齐；输出 `runtime_info`；非 chip 目标保留编译期 fallback | 运行时容量/OMC 的唯一事实来源；把原本编译期决定的 region/OMC/几何关系检查移到启动时，错误表不会进入 CMN/OMC/PHY 初始化 |
| `arise2_ddr_runtime.c` 增加相反 channel 布局探测（`60170154`）：基于 1ch/2ch `orbit_config` 字段偏移差识别 `2ch>1ch` / `1ch>2ch`，并压缩拒绝原因字符串 | 旧实现把 2ch 表放 1ch 固件时常误报 `invalid rank count`；短原因保证 80 字节日志行完整打印 `reject` 和后续 halting 日志。该探测只用于分类诊断，不会放行跨 channel 启动（v1 表没有自描述 header，布局仍依赖编译期类型/channel） |
| `mod_arise2_omc.c`（`fad83f2d`、`60170154`）：`arise2_ddr_runtime_init()` 在早期初始化；`vmem_hash_remap_setup()` 按 runtime `omc_channel` 写 `VMEM_HASH +0xC`（1ch OMC1 写 1，OMC0 写 0；2ch 固定 0）；`omc_get_channel/omc_get_total_size` 返回运行时 channel/total；`arise2_omc_init` 校验失败时打印 `[DMC] invalid DDR timing table, halting SCP boot` 后 `__DSB(); __WFI()` | 解决旧 1ch OMC1 hash/remap 流量发往 OMC0 导致 4K 桌面 GPU hang 的根因；同时确保 SwInfo 和上层看到的是表内实际容量而非编译期 `TARGET_DDRSIZE`。早期版本返回 `FWK_E_DATA` 会被 framework 转成 `__builtin_trap()` 产生 `USAGE FAULT`，改为 WFI 安全停机后日志干净，AP BL2 20s 超时，可用 J-Link fastboot 恢复 |
| `mod_arise2_misc_setting_ram.c`：`+0xC` 选择使用 runtime `omc_channel` | 与 `vmem_hash_remap_setup` 保持同一 OMC 选择，避免两条 hash/remap 初始化路径不一致 |
| `config_cmn600.c`：`snf_table` 改为指向可变的 `arise2_cmn_snf_table[2]`；`arise2_cmn600_update_snf_table()` 根据 runtime OMC 选择 DMC0/DMC1（1ch OMC1 两个 slot 都指 DMC1，2ch 分别 DMC0/DMC1） | 1ch OMC0/OMC1 切换后，CMN HN-F 到 DMC 的路由必须同步切换；此前 `snf_table` 在编译期固定为某个 OMC |
| `product/arise2/scp_ramfw/CMakeLists.txt` 等：加入 runtime 源文件并确保 `-DTARGET_DDRSIZE` 传递到所有 SCP 模块（`7099672a`）；`build/arise2/include/arise2_config.h` 的 32GB 宏生效 | 修复部分模块缺失 `TARGET_DDRSIZE` 回退 4096 导致低容量访问错误地址的宏泄漏；统一所有模块的容量上限/默认定义 |
| `product/arise2/module/arise2_omc/include/ddr_config.h`、`arise2_omc.h` 与生成器同步：在 `orbit_config` 增加/确认 `omc_channel`、region、chip geometry 字段，补齐 `DDR_FREQ_LEVEL`/拓扑参数化 | SCP 与生成器共享同一结构布局；避免运行时读取偏移与生成器写入偏移不一致 |

### 4.4 AP 启动链（TF-A / OP-TEE / EDK2 / U-Boot）

这些组件原来使用编译期 `TARGET_DDRSIZE`/布局宏建立内存映射；改造后统一从 SCP 的 SwInfo 读取实际容量，并在读取后进行上限校验（`<=32768MB`，非法值回退/拒绝），避免 SCP 表异常时 AP 越界映射或崩溃。

| 仓库 | 主要改动 | 原因 |
|---|---|---|
| `trusted-firmware-a` | `8e00e324d` 低容量布局适配；`40b8c207d` 在 BL2/BL31 按 SwInfo 容量动态建立 DRAM0/DRAM1、TZC/GPU 保留区映射与 loader 内存范围；`289d849e0` 对 SwInfo 容量做 32GB 上限校验 | BL2 等待 SCP RAM Ready 后必须用 SCP 实际容量而非编译宏建立 MMU/TZC；否则 1GB/2GB 或运行时容量表会出现映射缺失/越界/保留区错位 |
| `optee_os` | `b6e0190c` 低容量适配；`c85ba283` 从 SwInfo 派生非安全 DRAM range（1ch/2ch 及 DRAM1 条件注册，避免无符号下溢）；`e8803127` 限制总内存不超过 32GB | OP-TEE core/kernel 的共享内存、页表和非安全内存描述必须与实际 DRAM 范围一致；避免 `total - 2GB` 下溢以及超范围表进入 OP-TEE |
| `edk2-platforms` | `870e7c79` 低容量内存映射与 GPU reservation；`6159f9a8` 运行时容量构造 GCD/内存 HOB、GPU window/DT/ACPI 范围；`c22a1dec` SwInfo 读取上限 32GB；`b6dce361` 修正 DTS EC 共享区地址为固定布局 `0x9DB7F000` | UEFI 运行时需要正确的 SystemMemory/Reserved/ACPI/DTS 拓扑；固定低地址布局下 GPU reserved/TZC/共享区不再随容量移动；DTS EC 地址旧值 `0xFDB7F000` 在 1GB DTS 下会触发 `ec_events_probe` SError |
| `u-boot` | `33e07682c3` 低容量适配；`b01b2b854b` 按运行时容量适配 DRAM banks/MMU/reserved memory；`fef2d00de6` 在 `ft_board_setup()` 按 SwInfo patch `/memory` A/B/C 范围，并新增 SATA `sataboot` 启动 Linux；`36609cd0b3` 修复 DTS EC 地址 | U-Boot DTS 路径原来只暴露编译期 Range A，内核看不到 Range B/C 高容量；DTS 下 EC 共享区需与固定低地址布局一致；SATA 启动解决 eMMC 内 Windows bootmgfw 不能启动 Linux 的问题；使 ACPI（EDK2）与 DTS（U-Boot）两条路径都可用 |
| 启动/验证配套 | 板端 DTS 网络接口 `end1` 添加静态 NetworkManager profile；4K 桌面验证脚本/矩阵；文档与 skill 更新 | 使 ACPI/DTS 两路径均可 SSH 管理并完成自动化验证 |

### 4.5 板级与已知限制处理

- 1GB 容量下固定 512MB GPU 窗口导致 `MemTotal` 仅约 373MB（ACPI）/379MB（DTS），4K 桌面无法启动；矩阵脚本对 1GB 正例标记 `KNOWN_LIMIT`，其余 ≥2GB 正例必须实际进入 4K GNOME 桌面并做真实截图/Pillow 像素检查。
- 低容量下 GDM 内存紧张，压测前需停止桌面会话；桌面配置最低 2GB。

## 5. 验证结果摘要

完整记录见 `docs/customer-customization-plan.md` 第 11/12 节和 `arise2-soc-ddr-layout` skill：

- 最终全量矩阵（ACPI/EDK2 + DTS/U-Boot，`/home/se/proj/arise2/soc_fw/runtime_matrix_final_20261230_r2/summary.tsv`，`MATRIX_EXIT=0`）：
  - 正向 18 项：ACPI 9 + DTS 9；其中 **14 项 PASS**（≥2GB，全部有实际 3840x2160 截图，`SCREENSHOT_NONBLACK_RATIO=1.0000`、`SCREENSHOT_COLORS=126`、`HANG_DETECT=NOC_HANG=OOM_KILL=0`），**4 项 1GB KNOWN_LIMIT**（两路径均正常启动到系统但桌面受固定 GPU 窗口限制）。
  - 负向 24 项：ACPI 12 + DTS 12 全部 `PASS`；验证 `[DDR_RT] invalid timing table (...), reject`、`[DMC] invalid DDR timing table, halting SCP boot`、无 `USAGE FAULT`、AP `Timeout of 20000 ms expired waiting for SCP RAM Ready flag`，随后 JTAG fastboot 恢复。
- 工具/单测：`tests.test_firmware_image` 19/19 通过（含 32GB 接受/33GB 拒绝边界）；全量 `tests/` 165 项中 164 通过，唯一失败为原环境依赖 `test_gui_matrix.test_original_repo_4k_images_auto_identify`（依赖 `/home/se/git/arise2/out/Arise2-chip/bin` 旧产物），与本轮改动无关；`gen_ddr_config` 32768MB 接受、33792MB 拒绝，`make TARGET_DDRSIZE=33792` 报错。
- 最终产物（MD5）：
  - ACPI/EDK2：1ch `12d0cc4db2be0edb3752b66ed5c2f04b`，2ch `2b052d46845ba9831e18754a41a1bcdf`
  - U-Boot/DTS：1ch `8423200b6309328c557523a69972f16f`，2ch `288392df20e17e66acd72d08e64b6157`
  - 稳定回退：`/home/se/proj/arise2/soc_fw/verify_hashfix_20261229/4gb_derived/fip.bin` `a4f2d1c086d8fe00b2d3d042d730de12`

## 5.1 合并 origin/master 后的实板验证（2026-12-30）

- 合并了 `SCP-firmware`、`build`、`trusted-firmware-a`、`optee_os`、`edk2-platforms`、`u-boot`、`toolchains` 的最新 `origin/master`（`SCP-firmware` 额外修复新 `scp_bl2u` 目标的 runtime source/CMake 3.18 兼容，提交 `d503c410`）；`edk2` checkout 同步到 `b929478c8f`。
- 以 1ch LP5 4GB OMC1 配置重新构建两个路径的 `fip.bin` 并上板（`fwu_fip.bin` 固定使用已知良好 `7dc2a0d2d838c0e3b0d163b388cdbf6a`）：
  - ACPI/EDK2 `fip.bin` MD5 `42eeee4a2a370e7328c1fc33ec134086`：SCP `[DDR_RT] table accepted: 1ch OMC1 total=4096 MB geometry=4096 MB`、AP BL2 DDR 4096MB、4K Wayland 截图 PASS（非黑 1.0000、颜色 130）、1024MB `soc_memstress` 5 patterns `total_bad=0`、`stress-ng` 15s PASS、`HANG_DETECT=NOC_HANG=OOM_KILL=0`。但上游 `GLF→GLNF` ACPI HID 迁移（`build 2de8624`、`edk2-platforms 5ff09630`）与当前板端旧内核 6.18.39 的 GLF 匹配表不一致，默认启动无 Ethernet/eMMC/devfreq；验证时临时用 driver_override 绑定 `stmmaceth` + 手工 IP，并绑定 `glf_sdhci` 核对 eMMC `boot0/1` MD5 与 `fip.bin` 一致。
  - U-Boot/DTS `fip.bin` MD5 `1ee9be7bc442c731632d8cb7d541bc33`：SCP/BL2/4K 截图（颜色 127）/内存压测全部 PASS，DTS 默认网络 `end1`、eMMC、`omcfreq=6000000000`、`boot0/1` MD5 均正常。
- 记录与证据：`/home/se/proj/arise2/soc_fw/merge_verify_20261230/`（`summary.tsv`、`summary.md`、构建/串口/4K 截图/压测日志）。测试后已恢复稳定回退固件 `a4f2d1c086d8fe00b2d3d042d730de12`（`MemTotal=3394088 kB`、`DEVFREQ=6000000000`、4K PASS），并清理板端测试工具。
- 待办：ACPI 路径要默认恢复 Ethernet/eMMC/devfreq，需同步更新板端内核驱动 ACPI ID（支持 `GLNF0005/0006/0013`）或在 firmware/rootfs 兼容策略中保留 `GLF` 匹配；本次未改动该上游 HID 迁移。

## 5.2 合并后板端 rootfs/内核更新与固化验收（2026-12-30）

- **ACPI HID 兼容根因与解决**：合并后上游 ACPI DSDT/EDK2 使用 `GLNF0005`（devfreq）、`GLNF0006`（eMMC/SDHCI）、`GLNF0013`（Ethernet），板端旧内核 `6.18.39+deb12-arm64`（提交 `1cc374616906`）只匹配 `GLF*`，默认 ACPI 启动无 Ethernet/eMMC/devfreq。更新板端内核到 `linux-6.18` `gerrit/master` `b5704652832542e4a212b681540b98855b4ffbf1` + 板端 `board_kernel.config`（`LOCALVERSION=+deb12-arm64`，gcc 10.2.1）；该提交含 `78c2ebf99b54 change HID from GLF to GLNF`，在 clk/gpio/pinctrl/i2c/spi/uart/rtc/pwm/audio/usb/watchdog 等 39 个驱动中同时保留旧 `GLF` 并新增 `GLNF` 双匹配。
- **gf_dmc probe 挂死与修复**：master 版 `drivers/devfreq/gf_dmc.c` 在板端旧 SCP 固件上 probe 停在 `SMCCC: SOC_ID` 后（`gf-dmc-freq ... ready` 不打印）；将 `gf_dmc.c` 回退为 `1cc374616906` 版本并仅在 ACPI 表补 `GLNF0005`（保留原用户态 governor，不启用 master 新 policy/ICC 路径）后正常。最终内核 `vmlinuz` MD5 `68ff9b98df5669765bb5cbcae8fd111f`；补丁、配置、日志与 artifacts 记录在 `/home/se/proj/arise2/soc_fw/rootfs_update_20261230/`（`summary.md`、`artifacts/`）。
- **板端部署与备份**：更新 `/boot/vmlinuz-6.18.39+deb12-arm64`、`/boot/initrd.img-6.18.39+deb12-arm64`、`/boot/config-*`、`/boot/System.map-*` 及 `/lib/modules/6.18.39+deb12-arm64`（保留 `updates/dkms` 外部模块）；原内核/initrd 备份在 `/boot/*.old` 与 `/root/kernel_backup_glnf_20261230/boot/`，原模块树备份在 `/root/kernel_backup_glnf_20261230/lib_modules/`。`modules.alias` 确认 `GLNF0013/GLF0013 -> dwmac_generic`；Image 内建 `GLNF0005/GLF0005`（gf_dmc）与 `GLNF0006/GLF0006`（sdhci-glf）。
- **默认设备与双 HID 兼容 smoke**：
  - 合并 ACPI `fip.bin` `42eeee4a2a370e7328c1fc33ec134086`（1ch 4GB OMC1）：无需任何 `driver_override`/手工绑定，默认 `enaglnf13i0=192.168.1.123/24`、eMMC `boot0/1` MD5 与 `fip.bin` 一致、`GLNF0005:00=6000000000`，`board_4k_check` `RESULT=PASS`（4K 截图 3840x2160、非黑 1.0000、颜色 126、hang=0）。
  - 稳定 GLF 固件 `a4f2d1c086d8fe00b2d3d042d730de12`：新内核默认 `enaglf13i0`、eMMC、`GLF0005:00=6000000000` 正常，确认不破坏旧固件回退兼容。
  - 2ch LP5 8GB 合并产物 smoke：ACPI `fip.bin` `2ab93fe2c1b1e780048376880464a72a` 与 DTS `fip.bin` `3114f44be00f95f1224f73157dcc5c12` 均 `table accepted: 2ch OMC2 total=8192 MB geometry=8192 MB`、BL2 DDR 8192MB、默认网络/devfreq/eMMC 正常（证据 `acpi_2ch_smoke/`、`dts_2ch_smoke/`）。
- **固化验收矩阵（分两级）**：
  - 完整 42 项主矩阵（`scripts/run_runtime_matrix.sh`，每次合入必跑）：ACPI/DTS 各 9 正向 + 12 负向；正向覆盖 1ch OMC0/OMC1 × 1024/2048/4096MB、2ch 2048/4096/8192MB；负向覆盖 512MB/超上限/非法 OMC/region 错/geometry 减半/跨 channel 表；每项校验 SCP accept/reject、AP BL2、boot0/1 MD5、默认 Ethernet/eMMC/devfreq、4K 真实截图、hang/OOM；负向验证 reject+halting 日志+无 USAGE FAULT+20s 超时+JTAG 恢复。
  - 固定 6 项补充验收（`scripts/run_merge_acceptance.sh`）：ACPI/DTS × {1ch 4GB OMC1, 1ch 2GB OMC1, 2ch 8GB}，每项默认设备+4K → 停 GDM 执行 highmem_probe/soc_memstress/stress-ng → reboot → 默认设备+4K；另有阶段 3 恢复稳定 GLF 固件并校验默认设备+4K（`HID_COMPAT_GLF`）。
  - 脚本增强：`board_4k_check.sh` 默认校验 Ethernet IPv4 ready、eMMC boot0/1 非空且 MD5 一致、devfreq 自动选择 `*0005*`/`omcfreq`/`*dmc*` 节点并支持 `EXPECTED_DEVFREQ`；`run_board_memtest.sh` 增加 `MEMTEST_VERIFY`（三项 RC 必须全 0）；新增 `run_merge_acceptance.sh` 串联完整 42 项 + 6 项补充 + HID 双兼容恢复 + 清理，强校验 `fwu_fip` MD5 `7dc2a0d2d838c0e3b0d163b388cdbf6a`。
- **完整 42+6+restore 实跑结果（2026-12-31，`/home/se/proj/arise2/soc_fw/merge_acceptance_20261230/`）**：
  - `FULL_MATRIX_RESULT=PASS`（`full/summary.tsv`）：42 项 = 18 正向（14 PASS + 4 个 1GB KNOWN_LIMIT）+ 24 负向全部 PASS；14/14 个 ≥2GB 正例真实 4K 截图 PASS（非黑 1.0000、颜色 126）、`HANG_DETECT=NOC_HANG=0`、OOM=0；默认设备/eMMC boot0/1 MD5/devfreq 均通过。
  - `SUPPLEMENTAL_RESULT=PASS`（`supplemental/summary.tsv`）：6/6 PASS（ACPI/DTS × 1ch OMC1 4GB、1ch OMC1 2GB、2ch 8GB）；每项默认设备+4K、`HIGHMEM_RC=MEMSTRESS_RC=STRESSNG_RC=0`、reboot 后默认设备+4K 全部 PASS（截图颜色 127）。对应 FIP MD5：ACPI 1ch OMC1 4GB `35fa7abf9ed2decf886d855f73a528dc`、DTS 4GB `067b7eb89957704818986c20026139b3`、ACPI 2GB `18d080ae0879dcce185745c6cc3f8441`、DTS 2GB `578628d079bdbcec33ab03b7442c3d5b`、ACPI 2ch 8GB `c297ca96f4cd691841304bcb6e30e51d`、DTS 2ch 8GB `ad6d6f843d1e6c9f7c00eab47d7213fe`。
  - `RESTORE_RESULT=PASS`、`HID_COMPAT_GLNF=PASS`、`HID_COMPAT_GLF=PASS`：稳定 GLF 固件 `a4f2d1c086d8fe00b2d3d042d730de12` boot0/1 一致、`MemTotal=3394088 kB`、`DEVFREQ=6000000000`、`enaglf13i0`、4K 截图 PASS（颜色 127）；板端已清理临时工具并保留内核/模块回退备份。
  - 首轮补充验收失败根因（非功能失败）：`deploy_tools` 上传 `/root/verify_tools` 后未 `sync`，紧接着刷机重启导致工具未落盘（`Exec format error`）；且补充用例使用 here-string 驱动 while，循环内命令消费 stdin 只跑第一项。已修复为上传后 `sync; chmod +x`、`mapfile/for` 遍历并复跑 6/6 PASS；失败记录保留在 `acceptance_summary.attempt1.txt` / `supplemental_attempt1_tool_not_synced/`。

## 6. GPU mode 适配：已加入的代码与待测试事项

> 结论：当前 `SCP-firmware` 的 SOC 修改不会自动作用于 GPU mode；其中“timing table 契约 + runtime parser/validation + runtime OMC/capacity 消费”的核心部分已按 GPU 固件架构移植到独立仓库 `arise2_gpu` 的 `product/arise2` 代码中，并完成了交叉编译与主机侧 parser 测试。由于当前没有 GPU 卡，**尚未做刷写、启动、DDR 初始化、4K/渲染和压力测试**。

### 6.1 GPU mode 的代码位置

- GPU 模式固件由 `build/gpu.mk` 构建，使用独立仓库 `/home/se/git/arise2/arise2_gpu`（`ARISE2_GPU_PATH`），目标为 `firmware-gpu_romfw` / `firmware-gpu_ramfw` / `firmware-gpu_onestagefw`；不是 `SCP-firmware` 的 `scp_ramfw`。`SCP-firmware` 中 2024 年的 `origin/GPU_MODE_VALIDATION` 分支是旧结构，不是当前 `build/gpu.mk` 使用的代码源。
- `arise2_gpu` 当前工作分支 `feature/gpu-ddr6400-mr-opt` 下已修改/新增（GPU 侧独立提交 `eb9b657`，已同步 GitHub `githubclaire/arise2_gpu`）；GPU 构建入口 `build/gpu.mk` 已修改（`build` 仓库提交 `cc1fd46`，同步 `githubclaire/build`）：

| 文件 | 改动与原因 |
|---|---|
| `product/arise2/module/arise2_omc/include/arise2_ddr_runtime.h`（新增） | 定义 GPU 侧 runtime DDR 信息结构（channels/omc_channel/num_region/total_mb/geometry_mb/regions）与 `arise2_ddr_runtime_init/valid/get/omc_channel/total_mb` API |
| `product/arise2/module/arise2_omc/src/arise2_ddr_runtime.c`（新增） | 从 `EMMC_CM4_DDR_CONG_BASE` 的 `struct orbit_config` 解析并校验：1ch `omc_channel` 仅 0/1、2ch 必须 2；`num_rank` 1/2；`chip[i].size>0`；`geometry=128*NUM_OF_OMC*sum(chip)`；region 数量/区间与容量/geometry 严格匹配；容量 MB 对齐且 `[1024MB, min(geometry, TARGET_DDRSIZE, 32768MB)]`；保留相反 channel 布局诊断（`channel mismatch 2ch>1ch/1ch>2ch`）；非 chip 目标走编译期 fallback；打印 `[DDR_RT] table accepted: ...` / `[DDR_RT] invalid timing table (...), reject`。不包含 SOC 的 CMN600 `snf_table` 逻辑，因为 GPU 产品没有该模块 |
| `product/arise2/module/arise2_omc/src/mod_arise2_omc.c` | ① `omc_get_channel()`/`omc_get_total_size()` 改为返回 runtime 值，使 GPU `SwInfo` 报告实际容量/channel；② `arise2_omc_start()` 在把 flash 中 timing table 拷贝到 `EMMC_CM4_TIME_TB_BASE`/`EMMC_CM4_DDR_CONG_BASE` 后调用 runtime parser；chip 平台非法表打印 `[DMC] invalid DDR timing table, halting GPU boot` 后 `__DSB(); __WFI()` 安全停机；③ 新增 `ddr_hash_remap_setup()` 同时配置 `VMM_HASH_BASE` 和 `VMEM_HASH_BASE`：2ch 保持原寄存器写入值，1ch 按 runtime `omc_channel` 写 `+0xC=0/1` 修复 OMC1 hash/remap 流量误发 OMC0；在 `arise2_omc_start()` 校验后、`orbit_init()` 前调用，并在 `ddr_resume()` 重新下发；非 QT/chip 目标仍在 init 中调用 fallback 版本；④ 频率查表补充 `1332ps -> 6000MHz`（工具链 6000 档 t_ck） |
| `product/arise2/module/arise2_gpu_ram/src/mod_arise2_gpu_ram.c` | 移除模块 init 中编译期 `VMM_HASH` 写入（仅保留 2ch `FB_CHI_ID_CTRL=0x7`）；hash/remap 统一由 OMC 模块在 runtime 表解析后配置，避免 1ch OMC1 在解析前写死为 OMC0 |
| `product/arise2/module/arise2_omc/CMakeLists.txt`、`src/Makefile` | 加入 `arise2_ddr_runtime.c`；将 `DDR_DEFAULT_CH`（CMake 传入，默认 0）加入编译定义，供非 chip/未初始化 fallback 使用 |
| `product/arise2/include/system_mmap.h` | 给 `VIDEO_PROTECTED_BASE`/`GPU_RESVED_BASE` 增加 `#ifndef` 保护，兼容共享 `build/arise2/include/arise2_config.h` 已定义的固定低地址布局宏（消除 `-Werror=redefined`）；`DRAM1_END` 仅保留为编译期 fallback，运行时容量消费方使用 `arise2_ddr_runtime_*()` |
| `product/arise2/gpu_onestagefw/config_sw_info.c` | 删除当前 `struct mod_sw_info_cfg` 不存在的 `.reserved_table/.reserved_size` 初始化项，恢复 onestage 目标可编译 |
| `product/arise2/module/arise2_omc/include/ddr_config.h` | 同步 `DDR_FREQ_LEVEL=0..4` 频率集合、`ORBIT_*` 拓扑参数、`TARGET_DDRSIZE` 推导、单/双 region 容量逻辑、`dq_width/mrr_byte_lane/num_rank` 参数化，同时保留 GPU 分支的 DDR6400 调优默认值（`phy_odt=6`、`otd=0/0/0`、`periodic_training_period=100000`、`dynamic_self_refresh_threshold=32`、`dynamic_power_down_threshold=64`、`regional/dram_clock_gating=1`、`phy_low_power=1`、`bg_intr_size=PAGE_SIZE_8` 等） |
| `build/gpu.mk`（`build` 仓库 `cc1fd46`，原工作区已有 0..4 频率/`GPU_TARGET_DDRSIZE` 推导改动一并提交） | ① 修正 `GPU_TARGET_DDRSIZE` 注释（LP5 4096 为 2ch 8Gb die）；② 新增 `GPU_DDRCFG_COMMON_ARGS` 向 toolchains `gen_ddr_config` 传 `--density $(GPU_DDR_DENSITY) --num-rank 1 --mixed 0 --dq-width 16 --byte-mode 0 --target-ddr-size $(GPU_TARGET_DDRSIZE) --clean`；③ 新增 `GPU_DDR_TIMING_OVERRIDE`：非空时校验文件 4096B 并直接复制为 `GPU_TIMING_BIN`，跳过 `gen_timing_params/gen_ddr_config`，便于构建指定容量/1ch OMC 表的 flash 镜像；④ 1ch LP4 1024 构建可用命令行 `GPU_DDR_DEFAULT_CH=0/1` 覆盖默认/fallback OMC |

- **未修改/不适用**：SOC 侧 TF-A/OP-TEE/EDK2/U-Boot/ACPI/DTS 固定低地址布局改动不适用于 GPU 卡固件（GPU 固件没有 AP BL33/ACPI/DTS 启动链，也不需要复制这些文件）。`build/.vscode/` 与其他用户文件保持不动。

### 6.2 已完成的代码验证（无 GPU 卡，不代表实板通过）

1. **交叉编译 `gpu_ramfw` 通过**（`arm-none-eabi-gcc`，`arise2_gpu` `Makefile.cmake`，临时 build 目录 `/tmp/opencode/arise2_gpu_build_test*`，`LOG_LEVEL=ERROR DEBUGGER=n`）：
   - 配置 A：2ch LP5，`DDR_TYPE=1`、`DDR_TWO_CHANNEL=1`、`DDR_FREQ_LEVEL=1`、`DDR_DEFAULT_CH=2`、`TARGET_DDRSIZE=8192`、`TIMINGTAB_OFFSET=0x7000`：`firmware-gpu_ramfw` 编译/链接通过（`arise2-gpu_ram` 77504 字节，符号/字符串包含 `[DDR_RT] table accepted`、`[DMC] invalid DDR timing table, halting GPU boot`）。
   - 配置 B：1ch LP4，`DDR_TYPE=2`、`DDR_TWO_CHANNEL=0`、`DDR_FREQ_LEVEL=4`、`DDR_DEFAULT_CH=0`、`TARGET_DDRSIZE=1024`：`firmware-gpu_ramfw` 编译/链接通过。
2. **主机侧 parser 逻辑验证**（临时 harness 直接编译 `arise2_ddr_runtime.c`，用最终板测矩阵的表作为输入）：
   - 1ch 接受：`1ch_o0_1024`、`1ch_o0_2048`（1024/2048MB OMC0）、`1ch_o1_4096`（4096MB OMC1）；
   - 1ch 拒绝：`1ch_region_bad`（region/geometry mismatch）、`1ch_512mb`（region/geometry mismatch）、`1ch_8gb`（capacity out of range）、`1ch_omc2`（channel mode mismatch）、2ch 表（channel mismatch 2ch>1ch）；
   - 2ch 接受：`2ch_2048`、`2ch_4096`、`2ch_8192`（OMC2）；
   - 2ch 拒绝：`2ch_region_bad`、`2ch_512mb`、`2ch_16gb`、`2ch_omc0`、1ch 表（channel mismatch 1ch>2ch）。
   所有结果与 SCP-firmware 侧校验语义一致，证明 parser/容量/OMC/region/反向 channel 逻辑在 GPU 适配代码中可用。
3. **`build/gpu.mk` 生成/覆盖验证**（`OUT_BUILD_PATH=/tmp/...`）：
   - LP5 2ch：`GPU_LPDDR_TYPE=lpddr5 GPU_TARGET_DDRSIZE=8192 GPU_DDR_FREQ_LEVEL=1` 生成 `gpu_ddr_timing_table.bin`，解析为 `lpddr5/two_channel=True`、`omc_channel=2 density=16 num_rank=1 dq_width=16 num_of_region=2`、region 覆盖 8192MB；GPU runtime parser host 测试 `accepted: 2ch OMC2 total=8192 geometry=8192 regions=2`。
   - LP4 1ch：`GPU_LPDDR_TYPE=lpddr4 GPU_TARGET_DDRSIZE=1024 GPU_DDR_FREQ_LEVEL=4 GPU_DDR_DEFAULT_CH=1` 调用 generator 参数为 `... 2 0 4 1 --density 4 ... --target-ddr-size 1024 --clean`，解析 `two_channel=False omc_channel=1 density=4 num_of_region=1 region 0x80000000..0xBFFFFFFF`；GPU runtime parser host 测试 `accepted: 1ch OMC1 total=1024 geometry=1024 regions=1`。
   - `GPU_DDR_TIMING_OVERRIDE=<4096B table>` 分支跳过 generator 并复制表到 `GPU_TIMING_BIN`，`cmp` 验证与输入完全一致。
4. **`gpu_onestagefw`**：所有 C 对象编译通过，但链接 `mem0` 溢出（本仓库 HEAD 在当前 `build/arise2/include/arise2_config.h` 下已有约 1576 字节 `.rodata` 溢出；加入 runtime parser 后约溢出 3180 字节）。该目标当前未纳入 `make gpu` 的常规构建（`build/gpu.mk` 的 `gpu` 目标构建 `gpu_romfw`+`gpu_ramfw`；`gpu_onestage` 为单独目标），如需启用 onestage 需另行调整其链接/内存布局（或裁剪日志/功能），不属于本次 runtime 逻辑失败。
5. **证据**：编译日志、host parser harness、SUMMARY 保存在 `/home/se/proj/arise2/soc_fw/runtime_rt_20261230/gpu_mode_code_check/`（代码级验证，无 GPU 卡实机测试）。

### 6.3 上 GPU 卡前仍需确认/修改的事项

1. **`build/gpu.mk` 已对齐（commit `cc1fd46`）**
   - `GPU_DDRCFG_COMMON_ARGS` 已把 `--density/--target-ddr-size/--dq-width/--num-rank/--mixed/--byte-mode` 传入 `gen_ddr_config`；`GPU_DDR_TIMING_OVERRIDE` 允许用预生成的 4KiB 表直接构建 flash 镜像；`GPU_DDR_DEFAULT_CH=0/1` 可在 1ch LP4 1024 构建时覆盖默认 OMC。
   - 使用方式示例：基础固件 `make -C build gpu GPU_LPDDR_TYPE=lpddr5 GPU_TARGET_DDRSIZE=8192 GPU_DDR_FREQ_LEVEL=1`（8GB 物理卡，运行时可换 2/4/8GB 表）；1ch LP4 `make -C build gpu GPU_LPDDR_TYPE=lpddr4 GPU_TARGET_DDRSIZE=1024 GPU_DDR_FREQ_LEVEL=4 GPU_DDR_DEFAULT_CH=0`；替换表构建 `make -C build gpu ... GPU_DDR_TIMING_OVERRIDE=/path/to/runtime_table.bin`（必须 4096B、同 DRAM 类型/channel/物理 geometry）。
   - 生成 1ch OMC1 替换表时用 toolchains `gen_ddr_config 0 0 2 0 <freq> 1 --density 4 --num-rank 1 --mixed 0 --dq-width 16 --byte-mode 0 --target-ddr-size 1024 --clean`（第 6 个位置参数 `macro_deflaut_ch=1`；第 4 个 `macro_two_channel=0`），再把得到的 `ddr_config.bin` 与 timing half 合成 4KiB 表；或在独立生成器中用 `--orbit-default-ch 1` 生成完整 4KiB 表，再由 `GPU_DDR_TIMING_OVERRIDE` 打包。
2. **`TARGET_DDRSIZE` 上限语义**：当前 GPU runtime parser 与 SOC 一致，强制 `total_bytes <= TARGET_DDRSIZE`。若希望 GPU 固件在 `TARGET_DDRSIZE=4096` 编译时也能接受 8GB 表（只要 `geometry` 允许），需要把上限改为 `min(geometry, 32768)` 并确认 GPU 所有内存/VRAM/framebuffer/驱动路径都不依赖编译期 `TARGET_DDRSIZE`；建议等实板测试时再确认策略。
3. **实板验证项（拿到 GPU 卡后）**：
   - 使用已固化的 `ddr-stress-suite/tools/host/gpu_ddr_runtime_matrix.py` 全量矩阵执行（先单负向 smoke 验证 halt 后 PCIe/glfdbg 恢复路径，再按物理卡匹配的 `--profile` 跑全量；详见 6.3.1）；基础镜像必须由当前 `arise2_gpu` 源码重建；
   - 通过 GPU flash 流程（glfdbg 取代历史 YMODEM/现有 gpu flash 工具）刷入 `gpu_ramfw` 镜像，确认 UART 出现 `[DDR_RT] table accepted: ...`，无 `[DMC] invalid DDR timing table, halting GPU boot`；检查 SwInfo 的 channel/total/ddr freq 字段；
   - 验证 1ch LP4 1024MB（OMC0/OMC1）和 2ch LP5 2/4/8GB 的 DDR 初始化、training、DFS、内存读写/压力、渲染/4K/Heaven 稳定性；
   - 重点验证 1ch OMC1 的 `VMM_HASH`/`VMEM_HASH +0xC`、`FB_CHI_ID_CTRL`、NOC MIU channel、OMC reset/PHY 路径和 SwInfo/GPU 驱动对 runtime 容量的理解；
   - 若使用 `gpu_onestage` 目标，先解决其 `mem0` 链接溢出并做同样的 runtime 逻辑验证；
   - 如后续要支持同一 GPU 固件 1ch/2ch 或 LP4/LP5 切换，仍需单独的布局/描述符方案（当前与 SOC 一样只固定类型/channel，支持同类型内的容量与 1ch OMC0/OMC1）。

### 6.3.1 GPU mode 全量验收矩阵（2026-12-31 固化，脚本已离线验证，待实卡）

已把 GPU mode runtime DDR 全量验收流程固化为两个可复用脚本（`ddr-stress-suite@githubclaire/ddr-stress-suite`）：

- `tools/host/gpu_runtime_matrix_tables.py`：读取每个基础 GPU flash 镜像 `0x7000` 的 4 KiB timing table，按 table 自身 `dram_type/channel/geometry/density/dram_t_ck` 自动识别 topology，生成正向/负向 runtime 表与替换后的完整 flash 镜像（只修改 `0x7000..0x7fff` 4 KiB 槽位），并写 `cases.json/tsv`（含基础/镜像/表 MD5、期望 UART 行、`DdrTypeIdx`/`DdrFreqIdx`）。正表只改容量/region 与 1ch `omc_channel`；负表覆盖 7 类 reject 分支（region 错、512MB、容量超上限、非法 OMC、chip geometry 减半/归零、相反 channel 表），并用 Python parser 镜像自检。
- `tools/host/gpu_ddr_runtime_matrix.py`：支持无卡离线 `--prepare-only`/`--dry-run` 和实卡执行。默认 5 个已提交 topology（LP5 2ch 8192/4096/2048MB、LP4 2ch 2048MB、LP4 1ch 1024MB）共 **44 项 = 9 正向 + 35 负向**；默认压力模式在 6 个代表正例（每 profile 最大容量，LP4 1ch OMC0/OMC1 各一）追加 `screen_gpu_card.py --fault-modes --duration 120`、`ddr_bar2_matrix.py --stop-graphics` 与冷重启持久化；其余正例逐项做 UART + SwInfo + driver + `glmark2 --validate` 快速功能校验。
- 实卡流程（`.100` Arise2，`0000:0b:00.0`，`arise2`，`/dev/ttyUSB0` 禁用 `/dev/ttyUSB1`，S5+WoL `enp13s0`）：只读快照当前 flash → 刷入并全量回读校验稳定镜像（默认旧 6000 稳定镜像 `3aeb...`；旧镜像缺 runtime parser、orbit region 为 legacy 布局，脚本允许作为恢复镜像并按 legacy `8192MB/2ch` 校验 SwInfo，但不允许作为 runtime 基础镜像）→ 基线 boot/SwInfo/quick GPU 验证 → 逐项 flash/reboot。每次刷写必须 `glfdbg sf -p` 成功 + `sf -d` 回读前缀 `cmp`/MD5 PASS 后才允许重启；任何失败不重启。正向精确检查 `[DDR_RT] table accepted: ...`、SwInfo（Magic `0x41524459`、ChannelSize/ChannelNum/TotalMemSize、UmaMode=0、DdrTypeIdx 4/2、DdrFreqIdx、BoardCode `0x20`、video memory）、驱动与无 fault、`glmark2 --validate` 非软件渲染。负向精确检查 `[DDR_RT] invalid timing table (<reason>), reject` + `[DMC] invalid DDR timing table, halting GPU boot` 且无 accepted/fail/USAGE FAULT；每个负向后立即恢复稳定镜像并验证 boot/UART/SwInfo/driver/quick GPU。恢复任一环节失败即 `RECOVERY_FAILED=YES` 中止，不再刷写/重启并保留远端目录供手动恢复；全部通过后再次恢复稳定镜像并清理远端 `/home/se/arise2_runtime_matrix`，输出 `summary.tsv/json` 与 `acceptance_summary.txt`。
- 硬件前须确认基础镜像来自当前 `arise2_gpu` 源码（含 `DDR_RT` 标记；脚本硬件模式检测并拒绝旧镜像），一次只运行与物理卡匹配的单个 `--profile`（禁止跨卡型刷写）；先跑单负向 smoke（`--profile <p> --kinds negative --cases neg_512mb`）验证 GPU RAMFW halt 后 ROM 已配 PCIe、主机可经 `glfdbg sf` 恢复稳定镜像，再跑全量（完整命令/参数/风险见 `ddr-stress-suite/docs/gpu-runtime-ddr-matrix.md` 与 `arise2-soc-ddr-layout` skill）。
- 已完成离线验证（2026-12-31）：用 5 个合成 topology 基础镜像准备出 44 项并核对仅 4KiB 表槽位变化/镜像 MD5；44 个生成表全部送入按当前 `arise2_ddr_runtime.c` 编译的 5 个 C parser harness（LP5/LP4 × 1ch/2ch），正例 `VALID=1` 且 CH/OMC/TOTAL/GEOM/NREG 全匹配，负例 `VALID=0` 且 reject reason 精确匹配；历史稳定 6000 UART/dmesg 解析（SwInfo 字段、fault 计数）与 mock 全流程/恢复失败中止逻辑测试通过。**当前仍无 GPU mode 卡，尚未执行实板矩阵或验证 halt 后 PCIe 恢复路径；离线结果不等同实板 PASS。**
- `ddr_timingtable_gen_tool` 已补 GPU mode 完整 flash bin 的 timing table 替换：`firmware_image.py`/`ddr_image_tool.py` 自动识别常规 GPU flash（`0x7000` 槽位）和 onestage（`0x12000` 槽位），`parse`/`extract`/`replace` 均支持；替换仅改 4KiB timing 槽位并验证其余 ROM/签名 RAM 字节完全不变，沿用 FIP/FWPK 的 DRAM 类型/channel/拓扑兼容校验；旧版无 runtime parser 标记的 GPU 镜像可替换但给出“无法凭替换启用 runtime capacity/OMC”警告（真实旧稳定 6000 镜像 MD5 `3aeb...` 实测可识别/替换）。同时 Web GUI 增加浏览器上传/下载 API（`/api/analyze-upload`、`/api/generate`、`/api/replace-upload`）与 `DDR_GUI_PUBLIC=1` 安全模式，已部署本机 `ddr-timing-web.service` + 外网 HTTPS 隧道（见 `docs/web-deployment.md`）。

### 6.4 对“当前 SCP 修改能否改到 GPU mode”的直接回答

- **不能直接 `cp`/`cherry-pick` SCP-firmware 文件**：GPU 固件在 `arise2_gpu` 仓库，模块副本、启动顺序、内存映射、构建入口和 SOC 不同；SOC 的 CMN600/CMM、AP BL2/EDK2/ACPI/DTS、固定低地址 FD/ramdisk/kernel 布局均不适用。
- **核心思路可以并且已经移植到 GPU 代码**：runtime parser/validation、32GB/1GB 边界、1ch OMC0/OMC1 与 capacity 校验、hash/remap 运行时 OMC 选择、SwInfo runtime total/channel、异常表安全停机等已落入 `arise2_gpu` 并完成编译/主机 parser 验证；`build/gpu.mk` 已补齐 generator 拓扑/容量参数与 `GPU_DDR_TIMING_OVERRIDE` 覆盖入口，生成表已通过 parser 校验；GPU 硬件驱动本身在 `orbit_init.c` 中已按 `orbit_config.omc_channel`/`region_*` 编程，只缺 runtime 校验和几个编译期消费方。
- **测试待通知**：当前无 GPU 卡，未做刷写/启动/DDR/渲染测试；`gpu_onestagefw` 的 `mem0` 链接溢出需在启用 onestage 前处理（`gpu` 常规目标不受影响），不影响本次已完成的 SoC ACPI/DTS 验证结论。

## 7. 风险与未覆盖项

- **表格式不是自描述**：4 KiB v1 表没有 magic/version/CRC，布局依赖 `dram_type` + channel 编译期属性；相反 channel 探测只做错误分类，不能放行跨 channel/类型。未来如需更通用的运行时配置，应升级为带自描述 header/CRC 的 v2 表格式。
- **未实板覆盖**：当前板物理 DRAM 为 8GB，32GB 上限/33GB 拒绝只做单测/工具/构建验证；真实 >8GB 颗粒板不可用。
- **未覆盖场景**：S3 休眠/热复位/DFS 全频率切换组合、LP4/LP5 同固件、ECC timing table、GPU reserved UI 大小变化、长时间浸泡；安全启动 `EDKSECURE_BOOT=1`/正式签名 FIP/FWU_FIP 验签缺少密钥/签名镜像，未验证。
- **已知限制**：1GB 默认 4K 桌面不可用（固定 512MB GPU 窗口，`MemTotal` 约 373–379MB）；敏感/低内存压测需停桌面会话。
- **GPU mode**：runtime parser/OMC/capacity 适配已落入 `arise2_gpu` 并完成交叉编译、主机 parser 与离线矩阵镜像/脚本验证（`gpu_ddr_runtime_matrix.py`，44 项 + 压力/恢复）；当前仍无 GPU mode 卡，尚未做刷写/启动/渲染/BAR2 与负向 halt 后 `glfdbg` 恢复的实板验证，不能把 SOC 全量矩阵 PASS 或离线验证外推到 GPU mode。
