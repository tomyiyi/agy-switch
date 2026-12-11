# agy-switch_handover.md — AGY Switch 账号 / 防风控 / 流量三线总接力单（2026-12-10 22:20）

- **仓库与基线**：`/Users/tom/Desktop/workspace/agy-switch`，分支 `main @ 796f55c`（已推送 `origin`，Tag `v8.6.0`）
- **实测状态**：**122/122 单测 PASS**，`./build.sh`（`-O -warnings-as-errors`）0 错 0 警已安装并重启 `/Applications/AGY Switch.app`；后台轻守护 `clash_ledger.py --daemon --interval 5` 运行中写 `~/.agy-switch/traffic.db`

## 1. 账号轮转与观察区（纯本地、停用 Cockpit 刷额度）
- **核心策略**：彻底停用 Cockpit Tools / 第三方云端刷额度，100% 走 AGY Switch 纯本地时间账本与公平轮转（`0d1cbdd` / `e8ef60d` / `8a779c2`）。
- **已落地机制**：`scan_account_metrics()` 精确提取 5h 窗口起止点、活跃分钟、静置时长与 7d 周负荷三档（轻/中/重）；超过 4h 旧 Cockpit 缓存自动失效；列表行支持「首选」徽章与一键「打满换号」；底部固定「观察 / 待处理 (3)」专属分区，推荐排序自动跳过观察锁账号，右键一键进出 24h 观察区。
- **当前 9 唯一账号状态**：
  - 正常可用（6 个）：`0-tomyi0702`、`1-suyhghsum`、`5-tomyi0703`、`9-busmusbrw`、`10-sutftdywy`、`4-djgarbage77`
  - 观察区（3 个）：`8-tomyi0701`（24h，次日复制链接进 Tabbit 单号验证）、`3-rewihbhsuh`（24h，次日复制链接进专属 Ego 单号验证）、`6-tomyi0705`（48h 至 **12-12 08:20**）

## 2. 防风控与浏览器隔离（18 项体检）
- **3 浏览器固定分工**：Chrome=`djgarbage@gmail.com`、Tabbit=`tomyi0701@gmail.com`、ego lite **7/8** 账号已 1 对 1 干净绑定（旧 `Profile 9/10` 已归档至 `~/.Trash/ego-archived-20261210/`）。
- **第 18 项体检**：已新增「Clash Rule 模式与双通道防漏哨兵」（核验 `mode=rule`、QUIC 阻断、`VPS-美国-LA-Hysteria2` 在线、近 24h 非 AI 漏网告警）。
- **唯一待收尾**：等 **12-12 08:20** `6-tomyi0705` 解锁后新建干净 ego Profile，并将混登的 `Profile 11` / `Profile 12` 移入废纸篓。

## 3. 流量分流与 Mihomo 流量账本（`796f55c`）
- **Clash Rule 模式双通道**：`sG3asWH5EQOT.js` 已备份并补齐 14 个大流量下载域名（`crunchdao.com`、`kaggle.com`、`minimax.io`、`trae.ai`、`fbsbx.com` 等）至 `📦 大流量下载(VPS+CNIX)`，`challenges.cloudflare.com` / `oauth2.googleapis.com` 锁守 `🚀 BiuBiu`；内核实测 **266 条规则已热生效**，`VPS-美国-LA-Hysteria2` 在线。
- **流量账本闭环**：`clash_ledger.py` + `TrafficLedgerCard.swift` 已嵌入用量看板（三通道环形图 + BiuBiu Top10 + 漏网行尾一键追加 VPS 分流规则）。
