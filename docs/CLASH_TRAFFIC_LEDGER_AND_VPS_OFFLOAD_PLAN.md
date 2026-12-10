# Clash Rule 模式双通道分流优化 + AGY Switch 流量账本集成需求方案

> 生成时间：2026-12-10｜适用项目：`/Users/tom/Desktop/workspace/agy-switch` + 本机 Clash Verge Rev（Mihomo 内核）
> 依据：本机 Clash 真实生效脚本实读 + 3 个 GitHub 开源仓源码级拆解（`severin-ye/mihomo-traffic-ledger`、`TYBLHQY/mihomo-skill`、`tankeito/clash-verge-auto-switch`）

---

## 一、本机现状与今日流量漏网根因（实测事实）

1. **当前模式**：始终为 **Rule（规则）模式**，绝不切全局（避免 Antigravity / Google 会话出口 IP 跳变触发风控）。
2. **本机 BiuBiu 生效配置**：`profiles.yaml` 当前激活 `RsMoUZfu5ZN4`（`BiuBiu`，30GB 套餐，节点 `US 美国04 ATT [x1.5]`），已绑定专属分流脚本 `profiles/sG3asWH5EQOT.js`。
3. **`sG3asWH5EQOT.js` 已有双通道基础**：
   - `AI_GROUP = "🚀 BiuBiu"`（美区住宅/洁净 IP，专供 AI 对话与鉴权）
   - `DL_GROUP = "📦 大流量下载(VPS+CNIX)"`（`fallback` 组：优先自建 `VPS-美国-LA-Hysteria2` `107.150.27.20:443`，兜底 `cnix_768g` 768G 机场）
4. **今日（12-10）仍消耗 BiuBiu `7.70 GB`（上传 `3.74 GB` + 下载 `3.59 GB`）的 3 个真实根因**：
   - **根因 A（下载漏网规则）**：`sG3asWH5EQOT.js` 的 `downloadDomains` 漏掉了今日实际触发大下载的域名与更新器——如 `crunchdao.com`（`685 MB` `X.reduced.parquet`）、客户端静默更新器（Orca `258 MB`、MiniMax Code `253 MB`、TRAE CN `460 MB`）、以及 `Antigravity` / `Codex` 进程自身拉取 runtime/更新包时命中了 `aiProcessRules` 走 `🚀 BiuBiu`；
   - **根因 B（`VPS-美国-LA-Hysteria2` 健康状态与兜底不可见）**：无法直观看到 `VPS-美国-LA-Hysteria2` 当前是否存活、有没有静默回退到 `cnix_768g`，也看不到 `downloadRules` 之外还有哪些隐藏大流量域名落进了 `🚀 BiuBiu`；
   - **根因 C（无进程/域名级流量账本，排障全靠盲猜）**：Clash Verge Rev 自带界面只看瞬时连接，无法按天/小时回溯「到底是哪个进程、哪个域名吃了 BiuBiu 几个 GB」。

---

## 二、3 个 GitHub 开源仓源码级拆解结论（取其精华、避其雷区）

| 开源仓库 | 真实可复用核心设计（已核验源码） | 明确不照搬的缺陷 / 风控雷区 |
| :--- | :--- | :--- |
| **`severin-ye/mihomo-traffic-ledger`** | 1. `connection_ledger.go`：`session_key = conn.ID + "\|" + conn.Start` 防 ID 复用；`startedAt >= monitorStartedAt` 屏蔽老连接历史字节防污染；检测 `uploadTotal/downloadTotal` 回退自动重置基线。<br>2. `rollup.go`：SQLite WAL + `hour/day` 预聚合表 `traffic_rollups`，按 `process × host × outbound × route_type` 秒级聚合查询。<br>3. `evaluateAutoSwitch` 思路：监测「非 AI 大流量域名/进程单分钟超阈值走 BiuBiu」时触发告警/分流建议。 | 1. 3677 行单文件 + 5 张冗余流量表过度设计；<br>2. 仅支持 HTTP/Windows Named Pipe，**不支持 macOS Unix Socket**；<br>3. **绝不照搬自动切 AI 节点组**（会触发 Google 换 IP 风控）。 |
| **`TYBLHQY/mihomo-skill`** | 1. `references/routing.md`：严格自上而下分流顺序 + `no-resolve` 必加 + `AND,((NETWORK,UDP),(DST-PORT,443)),REJECT` 置顶。<br>2. `empty-fallback: REJECT` 防正则筛空静默泄漏。<br>3. `mihomo -t` 预检 + `GET /connections` 核验命中规则与真实出站。 | 纯静态 YAML 模板，无 Clash Verge Rev `main(config)` JS 覆写与 macOS 多客户端场景。 |
| **`tankeito/clash-verge-auto-switch`** | 1. `switch_fastest.py`：零依赖自动发现 macOS Clash Verge Rev `config.yaml` 中的 `external-controller-unix` / `external-controller` / `secret`（自动忽略占位符 `set-your-secret`）。<br>2. `follow_selected_chain` 顺 `now` 链解析真实最终出口节点。 | 1. **无防抖/容差，差 1ms 就切节点**（严重触犯 AGY Switch 稳定单美区 IP 红线，严禁照搬）；<br>2. 频繁 `subprocess` fork `curl` 测速性能差，应改用 Python 标准库 `http.client.HTTPConnection` 直连 `socket.AF_UNIX`。 |

---

## 三、结合 AGY Switch 的 3 阶段落地需求方案（严格遵守纯本地零风控红线）

### 模块 1：优化本机 BiuBiu 分流脚本 `sG3asWH5EQOT.js`（立竿见影止血，不碰 AI 出口）
1. **补齐大流量漏网域名 → `📦 大流量下载(VPS+CNIX)`**：
   - 赛事/数据集：`crunchdao.com`、`kaggle.com`、`kaggleusercontent.com`、`wandb.ai`
   - 客户端静默更新与 Runtime CDN：`orca` 更新源、`minimax.io` / `minimaxi.com`、`trae.ai`、`electronjs.org`、`releases.hashicorp.com`、`download.jetbrains.com`
2. **AI 进程内嵌大文件下载精准分流**：
   - 在 `aiProcessRules` 之前，确保 `downloadRules`（GitHub Releases / S3 / Azure Blob 非 ChatGPT 传图 / PyPI / npm / HuggingFace / Docker）优先命中 `📦 大流量下载(VPS+CNIX)`，防止 `codex` / `Antigravity` 拉取大包走 BiuBiu。
3. **保留并加固健康兜底**：
   - 保持 `VPS-美国-LA-Hysteria2` 为 `📦 大流量下载(VPS+CNIX)` 第一顺位，`cnix_768g` 自动健康兜底；`🚀 BiuBiu` 永远锁定美区洁净节点，下载 100 GB 也不影响 AI IP。

### 模块 2：AGY Switch 新增纯本地只读「Mihomo 流量账本」引擎（`clash_ledger.py` + `server.py`）
1. **零依赖 Unix Socket 连接器**（借鉴 `clash-verge-auto-switch` 发现机制 + Python 标准库 `socket.AF_UNIX`）：
   - 自动发现 Clash Verge Rev `external-controller-unix`（本机 `/var/folders/.../verge-mihomo.sock`）与 `secret`，零外部依赖、零 `curl` fork 开销。
2. **精简双表 SQLite WAL 账本**（`~/.agy-switch/traffic.db`，借鉴 `mihomo-traffic-ledger` 核心算法并去冗余）：
   - 严格使用 `session_key = id + "|" + start` + `startedAt >= monitorStartedAt` 防历史字节污染 + Counter Reset 检测；
   - 仅保留 2 张表：`traffic_rollups`（`hour` / `day` 两粒度，维度：`process`、`host`、`outbound`、`route_type`）+ `traffic_alerts`（记录非 AI 进程/域名走 `🚀 BiuBiu` 单次超 `50 MB` 的漏网告警）。
3. **只读采集 + CLI/状态接口**：
   - 新增 `--cli-traffic-summary [--hours 24]`：返回今日 `🚀 BiuBiu` vs `📦 大流量下载(VPS+CNIX)` vs `DIRECT` 三通道流量占比、`BiuBiu 流量消耗 Top 10（进程 × 域名）`、`VPS-美国-LA-Hysteria2` 实时存活状态、以及漏网大流量告警列表。
   - **严守红线**：100% 纯本地只读，绝不自动切换 `🚀 BiuBiu` 节点，绝不碰 `PUT /proxies` 造成 AI IP 抖动。

### 模块 3：AGY Switch 原生 UI 集成 + 「一键改走 VPS」闭环（SwiftUI + 健康体检第 18 项）
1. **用量看板新增「流量分流账本」卡片**（复用现有极简两色调 `Theme.swift` + `MinimalDonutChart`）：
   - 顶部三通道占比条：`🚀 BiuBiu（AI 专属）` / `📦 VPS+CNIX（大流量）` / `DIRECT（直连）` + `VPS-美国-LA-Hysteria2` 绿/红状态点；
   - 下方展示 **BiuBiu 消耗 Top 10（进程 × 域名 × 上传/下载 MB）**，明确标注「AI 正常上下文」vs「⚠️ 非 AI 漏网下载」；
   - 对非 AI 漏网域名提供 **「一键加入 VPS 分流」** 按钮（安全备份 `sG3asWH5EQOT.js` 后原子追加至 `downloadDomains` 并触发重载提示）。
2. **健康体检新增第 18 项「Clash Rule 模式与双通道防漏哨兵」**（借鉴 `mihomo-skill`）：
   - 自动核验 `mode == "rule"`、QUIC `UDP 443 REJECT` 置顶、`📦 大流量下载(VPS+CNIX)` 存活、`🚀 BiuBiu` 锁定美区单组。

---

## 四、请 Gemini App 深度评审并输出以下交付物

请阅读本方案与 `/Users/tom/Desktop/workspace/agy-switch` 现有代码结构（`server.py`、`fleet_telemetry.py`、`browser_guard.py`、`macos/Sources/AnalyticsView.swift`、`macos/Sources/DoctorView.swift`），直接给出：
1. **架构红队挑刺**：指出上述方案中可能踩坑的边界条件（如 Clash Verge Rev 重载 `sG3asWH5EQOT.js` 的正确方式、Unix Socket 权限/断连重连、`traffic.db` 体积自动裁剪、后台采集器放在 AGY Switch 主进程定时刷新还是独立轻守护）。
2. **`clash_ledger.py` 完整可执行模块设计**（Python 3.9 兼容、零第三方依赖、含单元测试用例清单）。
3. **`sG3asWH5EQOT.js` 漏网域名/进程精确补丁清单**（确保不误伤 Google/OpenAI/Claude 鉴权与 ChatGPT 传图）。
4. **SwiftUI 极简两色调卡片布局方案**（防撑开、兼容 `MinimalDonutChart`）。
