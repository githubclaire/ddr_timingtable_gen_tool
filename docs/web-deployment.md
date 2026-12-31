# Web 部署与客户访问（DDR Timing Table Generator）

## 1. 当前部署（本机服务 + 外网 HTTPS 隧道）

本机已部署两个 systemd user 服务（已 enable，`linger=yes`，开机后自动启动）：

| 服务 | 作用 | 命令 |
|---|---|---|
| `ddr-timing-web.service` | 本地 Web 服务（public 模式，绑定 `127.0.0.1:5010`） | `systemctl --user status ddr-timing-web.service` |
| `ddr-timing-tunnel.service` | HTTPS 隧道，把本地 5010 暴露到外网 | `systemctl --user status ddr-timing-tunnel.service` |

当前 URL 写入：

```bash
cat ~/.local/share/ddr-timing-tool/current_url.txt
```

服务定义在仓库 `deploy/`：

- `deploy/ddr-timing-web.service`
- `deploy/ddr-timing-tunnel.service`
- `deploy/tunnel.py`（localhost.run SSH 反向隧道，自动提取并保存 HTTPS URL）

重新安装/更新服务：

```bash
cp deploy/ddr-timing-web.service deploy/ddr-timing-tunnel.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now ddr-timing-web.service ddr-timing-tunnel.service
```

> 当前外网入口使用 localhost.run 免费匿名隧道（`https://<随机>.app.lhr.life`），
> 优点是不需要公网 IP/路由器端口映射即可立刻访问；缺点是 URL 在隧道进程重连/
> 服务重启后可能变化，免费线路还会限速。只要只更新本机网站并只重启
> `ddr-timing-web.service`（不重启 `ddr-timing-tunnel.service`），当前 URL 保持不变。
> 给客户长期固定网址请使用第 4 节的固定域名方案。

本地/内网调试地址：`http://127.0.0.1:5010/`（public 模式同样只开放安全接口）。

## 2. 客户使用流程与安全模式

启动服务时设置 `DDR_GUI_PUBLIC=1`，页面和 API 全部走浏览器上传/下载，不暴露
服务器文件系统路径：

- `GET /`：Web 页面（无缓存、支持 gzip；本机更新模板后刷新即生效）
- `GET /healthz`：健康检查 JSON
- `GET /api/config`：public 模式/版本/上传大小限制
- `POST /api/analyze-upload`：上传 raw timing / FWPK / FIP / FWU_FIP /
  GPU flash 完整 bin 并解析（JSON 内 base64）
- `POST /api/generate`：按页面参数在临时工作目录生成 timing table，返回
  `ddr_timing_table.bin` base64 供浏览器下载
- `POST /api/replace-upload`：上传输入固件 + 新 timing table，返回替换后的
  完整 bin base64 和报告（支持 FIP/FWU_FIP/FWPK/GPU flash，GPU flash 自动
  识别 `0x7000` 常规布局或 `0x12000` onestage 布局）

安全限制：

- public 模式下 path API（`/browse`、`/save-json`、`/load-json-path`、
  `/analyze`、`/replace-timing`、`/generate`）返回 HTTP 403。
- 默认最大请求体 32MB（`DDR_GUI_MAX_BODY_MB` 可调）；生成命令超时 120s；
  每次生成使用独立临时目录，避免并发请求互相覆盖。
- 不做客户端文件持久化；客户每次访问都从本机服务加载最新页面和生成逻辑，
  只需要更新本机代码并重启 `ddr-timing-web.service`，无需给客户发新版本。

## 3. 本地网站更新流程

```bash
cd /home/se/git/ddr_timingtable_gen_tool
# 修改代码/templates/gui.html 后运行相关测试
python3 -m unittest tests.test_gui_server tests.test_gui_validation tests.test_firmware_image -v
systemctl --user restart ddr-timing-web.service
curl -s http://127.0.0.1:5010/healthz
```

客户刷新同一个 URL 即可使用新版本；`Cache-Control: no-store` 避免浏览器缓存
旧页面。`ddr-timing-tunnel.service` 不需要重启，因此隧道 URL 不变（除非隧道
自己断线重连）。

## 4. 长期固定网址方案

如果客户需要长期固定域名，需要任选一种（本机服务不用改，只替换隧道/入口）：

1. **公司域名/反向代理 + 公网服务器**（推荐生产使用）：把本机服务放在有公网
   域名和 HTTPS 证书的服务器后（Nginx/Caddy 反向代理到
   `127.0.0.1:5010`，或把本服务部署到该服务器并设置
   `DDR_GUI_PUBLIC=1 DDR_GUI_HOST=127.0.0.1 DDR_GUI_PORT=5010`）。需要提供
   公网服务器登录/域名 DNS 管理权限。
2. **Cloudflare Named Tunnel + 自有域名**：需要 `cloudflared tunnel login`
   登录 Cloudflare 账号并拥有域名，然后 `cloudflared tunnel create` +
   `route dns` + `run`，例如：
   ```bash
   cloudflared tunnel login
   cloudflared tunnel create ddr-timing-tool
   cloudflared tunnel route dns ddr-timing-tool ddr-tool.example.com
   # config.yml: ingress -> http://127.0.0.1:5010
   cloudflared tunnel run ddr-timing-tool
   ```
   需要 Cloudflare 账号登录/隧道 token 或证书（本机当前没有该凭据）。
3. **临时方案**：继续使用当前 localhost.run 隧道 URL；它适合开发/短期演示，
   不建议作为客户永久 SLA 地址。

云服务器/域名准备好后，本地服务无需任何业务代码改动；只需把入口指向
`127.0.0.1:5010`（或部署同一仓库并运行 `gui.py`），所有用户访问同一个网址，
更新服务器上的本仓库并重启 Web 服务即可生效。
