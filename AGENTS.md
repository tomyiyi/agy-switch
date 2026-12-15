# AGENTS.md — AGY Switch 开发与维护规范

## 架构概览

- **后端引擎**：`server.py`（Python 3 标准库，零第三方依赖，通过 `state.lock` 排他锁 + 原子 `os.replace` 维护 `~/.agy-switch/state.json`）。
- **原生客户端**：`macos/Sources/*.swift`（模块化 SwiftUI + AppKit 菜单栏应用，打包内置 `server.py` 至 `.app/Contents/Resources/`）。
- **安全红线**：严格只读本地文件与进程状态，**严禁提取 Google OAuth `refresh_token` 或调用未公开私有云端额度接口**。

## oil-dev 开发约定

- **局部快测命令**：`python3 -m unittest discover -s tests -v`
- **完整构建与打包门禁**：`./build.sh`（须 0 错误、0 编译警告通过）
- **打包产物尾端验证门禁（强制）**：源码单测全绿不等于交付完成；每次 `./build.sh` 后必须在**脱离源码目录（`cd /tmp`）**的环境下对 `/Applications/AGY Switch.app/Contents/Resources/server.py` 跑真实 CLI 冒烟（如 `--cli-relay-plan`、`--cli-egress-health`），验证打包产物自身闭环无缺依赖后方可交付。
- **UI 视觉门禁**：改动 `macos/Sources/*.swift` 前必读 `DESIGN.md` 与 `.agents/skills/impeccable/reference/craft-floor.md` + `.agents/skills/liquid-glass-design-spec/SKILL.md`；改动后必须 `./build.sh` 并抓取运行中窗口真实截图，核验等高对齐、无截断、无玻璃叠玻璃后交付。
- **高风险模块**：`server.py`（进程退出编排、SQLite 跨号备份、`state.json` 并发锁）、`build.sh`（签名与应用包结构）

## 防风控硬红线（严禁触碰）

1. **绝不做云端 OAuth 轮询与反代**：严禁后台自动刷新额度、提取 `refresh_token`、无重启热切号（`dual_switch_no_restart`）、定时/启动自动唤醒（`startup_wakeup`）、向官方客户端注入插件（`quota_capsule`）或搭建第三方反代网关。
2. **绝不在 Cockpit Tools 切号或常驻**：切号 100% 只走 AGY Switch；Cockpit 全部 `*_auto_refresh_minutes` 必须为 `-1`，仅需查额度时手动刷完即 `Cmd + Q` 退出。
3. **禁止破坏隔离与高频空切**：每个隔离实例独享 `brain` 日志、`installation_id` 与 `sidecar` UUID，绝不软链 `projects/` 或 `brain/`；禁止 10 分钟内连续空切多号，禁止跨 macOS↔Windows 强搬加密 Cookie。
4. **网络与浏览器硬门禁（2026-12-12 四级容灾版）**：Clash 仅用清洗订阅 + 拦截 QUIC (`UDP 443 REJECT`)，避开脏 IP 与加拿大 OVH 假美区节点。出口容灾规则（两组均为 fallback + timeout 2s，按梯队优先级取第一个活节点：住宅优先于机房 IP；biubiu 僵尸节点 TLS 握手 6s 过不了 2s 测速线，不会横跳；禁用 url-test——其按延迟选点会让 VPS(184ms) 抢走出口，Google agent 长连接在机房 IP 上会被终止）：**ChatGPT/Codex 走「美区住宅→CNIX美国Gemini×8」**（♻️ 美区自动组；**VPS 彻底剔除**——实测 OpenAI 边缘对 HostPapa 机房 IP 稳定重置 TLS，OpenAI 不支持香港，禁给港节点）；**Gemini/Antigravity 走「美区住宅→香港家宽→CNIX美国→VPS」四级**（♻️ 美港自动组；Google 系对 VPS 无敌意，VPS 可作最后梯队）。CNIX 第四梯队 = 5 个机场「IPv6双栈 Gemini」标注 + 3 个低抖动备用（22 个美区节点 8 轮实测 21 个稳定，`us01.accuhearts.com` 全灭淘汰）。**美国住宅是唯一主锚点**——Google 按近一年常用登录地自动调整账号关联地区，香港只许做容灾兜底梯队，严禁长期固定香港出口（防关联漂移殃及 ChatGPT 与支付资料）；CNIX 出口是共享机房 IP，只许做梯队不许做主力；「美港自动」「美区自动」落到梯队末尾视为 error 级告警。Mac/Windows 全浏览器锁死 `DnsOverHttpsMode = off` 与 `QuicAllowed = 0`。

## 已踩关键工程坑（改动前必看）

- **切号后看不到「工作」目录**：根因是 `app_storage.json` 的 `projectsGroupBy` 默认 `"status"`；`sync_projects()` 必须同时同步非 sidecar `projects/*.json` 与 `projectsGroupBy="project"`（绝不碰 `agy.onboarding.lastLoginUsername`）。
- **Dock 双图标**：隔离 `.app` 必须直接执行 `Contents/MacOS/launcher`，绝不用 `open -n` 写入 LaunchServices Recent Apps。
- **macOS 原生 Gemini.app**：无视 `$HOME` 隔离，原生槽位存于 `~/Library/Application Support/com.google.GeminiMacOS/Data/user1..4`，切勿重建无效 `$HOME` 沙盒。
- **单测与推送**：始终用 `/usr/bin/python3 -m unittest discover -s tests -v`（macOS Python 3.9），推送用 `HOME=/Users/tom GIT_TERMINAL_PROMPT=0 git push origin main`。

## 开源参考边界（每周定期跟踪，详见 `docs/ANTI_RISK_AND_ROADMAP.md`）

- 仅借鉴 **CC-Switch**（热力图下钻/托盘轻量/本地加密备份）、**Cockpit Tools**（账号级独立代理/多入口路径记忆）、**Antigravity-Manager**（5H/7D 双透镜/精确进程收敛）、**T3 Code**（Git Worktree 交接联动）的**纯本地零风控能力**；一律拒绝其云端轮询/热切/注入/反代特性。
