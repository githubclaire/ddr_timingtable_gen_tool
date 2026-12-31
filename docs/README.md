# DDR Timing Table Generator Docs

These documents were generated from the current runnable code in the repository root, not from the historical notes under `plan/`, `reports/`, or `doc/`.

- [architecture.md](architecture.md): system purpose, component model, CLI/local/static-Pages runtime flows, firmware replacement, outputs, and dependencies.
- [customer-frequency-plan-guide.md](customer-frequency-plan-guide.md): **客户频率修改参考**：MT/s/Gbps 界面换算、Main Frequency / Periods / DFS Levels 联动、支持频点、内置预设、合法/非法示例与报错处理（中文，可直接提供给客户）。
- [firmware-timing-replace-guide.md](firmware-timing-replace-guide.md): **客户固件 timing table 替换参考**：SoC FIP/FWU_FIP/FWPK 与 GPU mode 完整 flash 的内容自动识别顺序、目标槽位、校验与报告、错误排查（中文，可直接提供给客户）。
- [training-odt-constraints.md](training-odt-constraints.md): **Training / ODT / MR 约束与定义**：training 开关实际控制点与主频门控、PHY ODT 0..7 范围与板级覆盖、OTD/CA ODT/MR 寄存器映射、默认值同步、未知板型调试建议和 MR 开放设计（中文，可直接提供给客户）。
- [timing-table-variables-and-examples.md](timing-table-variables-and-examples.md): timing_param/orbit_config 可控制变量、修改方式、CLI/JSON/GUI/替换示例与约束（中文）。
- [runtime-ddr-config-changes.md](runtime-ddr-config-changes.md): 从仅替换 timing 参数到运行时容量/1ch OMC0/OMC1 配置的跨仓库改动、原因、验证与 GPU mode 适配（中文）。
- [parameter-relationships.md](parameter-relationships.md): 参数关系图、SCP-firmware 传递链路、freq level/dram_t_ck 映射与 spec/code 约束分析（中文）。
- [customer-customization-plan.md](customer-customization-plan.md): 客户自定义 DRAM 颗粒适配需求、1ch/容量/频率限制、全部约束与改动实施计划（中文）。
- [firmware-image-tool-plan.md](firmware-image-tool-plan.md): FIP/FWU_FIP/FWPK/GPU flash 镜像解析与 timing table 替换工具方案、实测格式与 corner cases（中文；客户指南见 `firmware-timing-replace-guide.md`）。
- [detailed-design-timing-generation.md](detailed-design-timing-generation.md): CLI generator and timing-table calculation design.
- [detailed-design-orbit-config.md](detailed-design-orbit-config.md): orbit-config schema, initialization, and Python/C compatibility path.
- [detailed-design-gui-and-analysis.md](detailed-design-gui-and-analysis.md): local/public/static-Pages web UI, MT/s/Gbps frequency plan, command orchestration, analysis and replacement flows.
- [detailed-design-testing.md](detailed-design-testing.md): current test inventory under `tests/`, validation strategy, static/browser checks and known caveats.
- [improvements.md](improvements.md): prioritized technical improvements and a recommended refactoring roadmap.

