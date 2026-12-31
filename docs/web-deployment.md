# Web 部署与客户访问（DDR Timing Table Generator）

本工具当前有两种部署形态，共用同一套 `templates/gui.html` 和 Python 逻辑：

| 形态 | 入口 | 计算位置 | 适用场景 |
|---|---|---|---|
| **静态纯浏览器（GitHub Pages 优先）** | `deploy/build_pages.py` 生成 `_site/` | 客户浏览器内 Pyodide | 无需服务器的永久固定网址；客户文件不上传 |
| **本机/服务器 Web 服务** | `python3 gui.py`（public 模式） | 服务端 Python | 公司内网/公网服务器反代；不受浏览器性能限制 |

两种形态都支持：

- 解析上传的文件：raw 4 KiB timing table、FWPK、SoC FIP / FWU_FIP（`scp-timing` 条目）、GPU mode 完整 flash 镜像（自动识别 `0x7000` 常规 / `0x12000` onestage timing 槽）。
- **UI 中替换固件 timing table**（`Replace Timing in Firmware...` 按钮）：
  - SoC：TF-A FIP / FWU_FIP（含 `scp-timing`）、FWPK 多表容器（自动选匹配表）；
  - GPU：完整 GPU flash 镜像（`gpu_flash_*.bin`，自动识别 `0x7000` / `0x12000` 4 KiB 槽）；
  - 只替换 4 KiB timing 表，并逐字节校验其余 ROM / 签名 RAM / 其它 payload 不变；结果在浏览器下载，不原地覆盖输入。
  - 界面可选手动目标表（auto/lpddr4/lpddr5）、输出文件名、诊断用 `allow_incompatible`、以及无变化时强制输出；错误/警告/报告直接显示在弹窗中。

> 说明：GitHub Pages 已启用并验证（2026-12-31）；公开地址为
> `https://githubclaire.github.io/ddr_timingtable_gen_tool/`。历史上旧 `gh-pages` 只发布过
> 旧版静态 HTML（旧 `/analyze`、`/generate` 路径 API），现在由 Actions 发布完整 UI + 浏览器端
> 后端 + `docs/` 客户文档，SoC/GPU 替换、MT/s/Gbps 频率界面和离线生成在静态页面同样可用。

## 1. GitHub Pages 纯浏览器部署（方案 1，推荐公网固定网址）

### 1.1 架构

`deploy/build_pages.py` 生成：

```text
_site/
├── index.html              # templates/gui.html + 注入 DDR_STATIC_MODE 和 browser-bridge.js
├── browser-bridge.js       # 拦截 /api/* 与 /preview-cmd，改为调用浏览器内 Python
├── py/                     # 根目录 Python 模块 + gen_timing_params + manifest.json
├── docs/                   # 客户频率指南 + SoC/GPU 替换指南 + Training/ODT/MR 约束（styled .html + 原始 .md）
└── vendor/pyodide/         # 固定版本 Pyodide 0.26.4（来自 jsDelivr，构建时校验 sha256）
```

站点内的客户文档入口：

- `/docs/customer-frequency-plan-guide.html`
- `/docs/firmware-timing-replace-guide.html`
- `/docs/training-odt-constraints.html`

> 文档由 `docs_render.py` 在构建/服务端渲染为带字体大小、颜色、目录、表格和代码块的独立 HTML 页面；原始 `.md` 同时保留用于下载/差异对比。页面上的链接均指向 `.html`；本地服务对旧的 `.md` 路径也返回渲染后的 HTML。

浏览器打开页面后：

1. `browser-bridge.js` 加载同源的 `vendor/pyodide`（不依赖运行时第三方 CDN）和 `py/*` 到 Pyodide 内存文件系统 `/py`。
2. 页面原有的 `/api/analyze-upload`、`/api/generate`、`/api/replace-upload`、`/preview-cmd`、`/api/config` 请求被桥接脚本拦截，在浏览器内调用 `web_browser_api.py`：
   - 分析/替换：`gui.analyze_binary_data` + `firmware_image.py`（纯 Python stdlib + ctypes，Pyodide 已实测可运行）；
   - 生成：`gen_timing_params --orbit-config-use-python`（纯 Python，不调用 gcc/子进程）。
3. 客户上传的文件只存在于浏览器内存/本地，**不会上传到 GitHub 或任何服务器**；生成/替换结果由浏览器 `Blob` 下载。
4. 页面顶部显示“浏览器本地模式”提示；首次加载约需下载 ~14 MiB 资源（由浏览器缓存）。

### 1.2 本地构建/验证

```bash
cd /home/se/git/ddr_timingtable_gen_tool
python3 -m unittest tests.test_web_browser_api tests.test_gui_server tests.test_gui_validation tests.test_frequency_plan tests.test_firmware_image -v
python3 deploy/build_pages.py --output _site
# 可选：复用本地已下载的 Pyodide 0.26.4 资源目录，避免重复联网
python3 deploy/build_pages.py --output _site --pyodide-dir /tmp/opencode/pyodide-test --no-download

# 本地预览静态站点（纯浏览器模式和本机服务无关）
python3 -m http.server 8080 --directory _site
# 浏览器打开 http://127.0.0.1:8080/ ，点击 Load / Analyze Image... 和 Replace Timing in Firmware... 验证
```

构建脚本默认从 `https://cdn.jsdelivr.net/pyodide/v0.26.4/full/` 下载 5 个固定文件并校验
sha256；CI 中不需要提前缓存。`--no-download` 用于离线构建。

### 1.3 GitHub Actions 自动发布

`.github/workflows/deploy-pages.yml` 在 `master` 分支 push（或手动 `workflow_dispatch`）时：

1. checkout 仓库，安装 Python；
2. 运行 `python3 deploy/build_pages.py --output _site`；
3. 用 `peaceiris/actions-gh-pages` 强制把 `_site` 发布到 `gh-pages` 分支。

**启用状态（2026-12-31 已验证）**：GitHub Pages 已启用，`Deploy GUI to GitHub Pages` 与
`pages build and deployment` 均成功；固定网址为：

```text
https://githubclaire.github.io/ddr_timingtable_gen_tool/
```

如果重建/迁移仓库，管理员需在
`https://github.com/githubclaire/ddr_timingtable_gen_tool/settings/pages` 的
**Build and deployment → Source** 选择 **Deploy from a branch**，Branch 选择
`gh-pages` / `/ (root)`。

以后每次更新代码/文档并 push 到 `master`，GitHub Actions 自动构建发布（通常 1~2 分钟；
GitHub Pages CDN 可能还有约 `max-age=600` 缓存，必要时强刷或等几分钟），客户刷新同一网址即可用
新版本，**无需客户手动安装/更新**；浏览器端页面、`py/` 资源与 `docs/` 客户文档随发布更新。

> 注意：GitHub Pages 是公网托管，仓库当前为 public，代码本身公开；客户文件在浏览器内处理，
> 不会提交到仓库或上传服务器。若需访问控制/口令，需改用公司服务器或后续在静态页外包一层网关。

### 1.4 替换 UI 使用流程

1. 点击 `Replace Timing in Firmware...` 打开弹窗：
   - 第 1 项选择固件：SoC 的 FIP/FWU_FIP/FWPK，或 GPU 完整 flash 镜像；
   - 第 2 项选择新的 timing table（raw 4 KiB 或可解析容器，自动提取）；
   - 可选目标表（`Auto / default`、`lpddr4`、`lpddr5`）、输出文件名；
   - 默认拒绝不兼容表、默认相同表不生成输出（可勾选诊断选项覆盖）。
2. 点击 `Replace Timing`，进度/报告/警告显示在弹窗内；成功后浏览器自动下载结果文件，也可点
   `Download Result Again` 再次下载。
3. 另一个按钮 `Load / Analyze Image...` 用于查看固件中的 timing/orbit 信息，支持同样输入类型。

## 2. 本机服务 + 外网入口（当前已有，保留可用）

本机已部署两个 systemd user 服务（已 enable，`linger=yes`，开机后自动启动）：

| 服务 | 作用 | 命令 |
|---|---|---|
| `ddr-timing-web.service` | 本地 Web 服务（public 模式，绑定 `127.0.0.1:5010`） | `systemctl --user status ddr-timing-web.service` |
| `ddr-timing-tunnel.service` | HTTPS 隧道，把本地 5010 暴露到外网 | `systemctl --user status ddr-timing-tunnel.service` |

当前隧道 URL 写入：

```bash
cat ~/.local/share/ddr-timing-tool/current_url.txt
```

本机调试地址：`http://127.0.0.1:5010/`。服务定义在仓库 `deploy/`：

- `deploy/ddr-timing-web.service`
- `deploy/ddr-timing-tunnel.service`
- `deploy/tunnel.py`（localhost.run SSH 反向隧道，自动提取并保存 HTTPS URL）

> 当前外网入口使用 localhost.run 免费匿名隧道（`https://<随机>.app.lhr.life`），
> 只适合开发/临时演示：免费线路会周期轮换域名并限速（旧网址可能 502/失效），
> 不能作为客户永久 SLA 地址。客户长期固定网址请用第 1 节 GitHub Pages 或第 5 节服务器方案。

重新安装/更新服务：

```bash
cp deploy/ddr-timing-web.service deploy/ddr-timing-tunnel.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now ddr-timing-web.service ddr-timing-tunnel.service
```

## 3. 本机服务模式与安全边界

启动服务时设置 `DDR_GUI_PUBLIC=1`，页面和 API 走浏览器上传/下载，不暴露服务器文件系统路径：

- `GET /`：Web 页面（无缓存、支持 gzip；本机更新模板后刷新即生效）
- `GET /healthz`：健康检查 JSON
- `GET /api/config`：public 模式/版本/上传大小限制
- `POST /api/analyze-upload`：上传 raw timing / FWPK / FIP / FWU_FIP / GPU flash 解析
- `POST /api/generate`：按页面参数在临时工作目录生成 timing table 返回 base64
- `POST /api/replace-upload`：上传输入固件 + 新 timing table，返回替换后的完整 bin base64 和报告
- `GET /docs/customer-frequency-plan-guide.html`、`GET /docs/firmware-timing-replace-guide.html`、`GET /docs/training-odt-constraints.html`：客户文档（styled HTML；本地服务对 `.md` 路径也渲染为 HTML）

安全限制：

- public 模式下 path API（`/browse`、`/save-json`、`/load-json-path`、`/analyze`、
  `/replace-timing`、`/generate`）返回 HTTP 403。
- 默认最大请求体 32MB（`DDR_GUI_MAX_BODY_MB` 可调）；生成命令超时 120s；
  每次生成使用独立临时目录，避免并发请求互相覆盖。
- 输入文件不持久化；客户每次访问都从服务端加载最新页面和生成逻辑。

## 4. 本地/服务器更新流程

### 本机服务模式

```bash
cd /home/se/git/ddr_timingtable_gen_tool
python3 -m unittest tests.test_web_browser_api tests.test_gui_server tests.test_gui_validation tests.test_firmware_image -v
systemctl --user restart ddr-timing-web.service
curl -s http://127.0.0.1:5010/healthz
```

客户刷新同一 URL 即可使用新版本；`Cache-Control: no-store` 避免浏览器缓存旧页面。
只重启 `ddr-timing-web.service` 时隧道 URL 不变（除非隧道自己断线重连）。

### GitHub Pages 静态模式

```bash
# 修改代码后提交并 push 到 master 触发 Actions；也可本地先构建检查
git push origin master
# 或手动触发 workflow_dispatch
```

更新在 Actions 构建完成后生效，客户刷新固定 GitHub Pages 网址即可，无需改动客户环境。

## 5. 以后购买服务器时的迁移（方案 1 可平滑迁移）

**可以，且迁移成本很低**，因为方案 1 的 `_site/` 是完全自包含的静态站点：

1. **直接静态托管（零后端）**：把构建产物 `_site/` 拷到新服务器（Nginx/Caddy/对象存储/CDN），
   将域名 A/CNAME 指向服务器并配置 HTTPS 即可。`browser-bridge.js`、`py/`、`vendor/pyodide/`
   使用相对路径，不需要改任何业务代码；客户文件仍只在浏览器内处理。以后更新只需替换 `_site/`
   或由 CI 同步。**无需域名切换代码，仅换 DNS/入口。**
2. **改用服务端计算（可选）**：如果希望文件在服务器端处理、或不想让浏览器首次加载 ~14 MiB Pyodide，
   可以在新服务器部署同一仓库：
   ```bash
   git clone https://github.com/githubclaire/ddr_timingtable_gen_tool.git
   cd ddr_timingtable_gen_tool
   DDR_GUI_PUBLIC=1 DDR_GUI_HOST=127.0.0.1 DDR_GUI_PORT=5010 python3 gui.py
   ```
   前面加 Nginx/Caddy 反向代理到 `127.0.0.1:5010` 并配 HTTPS/域名。页面同一套 UI/API，
   `gui.py` 直接提供 `/api/*` 上传/下载接口，无需浏览器桥接；数据留在公司服务器。
3. **公网服务器/域名所需条件**：服务器 SSH 登录权限、域名 DNS 管理权限、HTTPS 证书
   （Let's Encrypt/Caddy 自动申请即可）。如果使用 Cloudflare Named Tunnel + 自有域名，
   需要 Cloudflare 账号登录/隧道 token 或证书：
   ```bash
   cloudflared tunnel login
   cloudflared tunnel create ddr-timing-tool
   cloudflared tunnel route dns ddr-timing-tool ddr-tool.example.com
   # config.yml: ingress -> http://127.0.0.1:5010
   cloudflared tunnel run ddr-timing-tool
   ```
4. 现有本机 `ddr-timing-web.service` 无需改业务代码；上述两种迁移方式可按需选择，静态站点
   与服务器模式可以共存（例如内网用服务器、外网用静态/GitHub Pages）。
