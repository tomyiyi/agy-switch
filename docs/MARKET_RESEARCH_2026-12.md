# AGY Switch 全网竞品调研与市场分析（2026-12）

> 调研方法：通过 `omni-research` 全局多源找资料流水线（VPS `SearXNG` + `Tavily` 并发、`gh` CLI 一手仓库/Release 直读、`search_web` 社区交叉验证），对照 `AGY Switch v7.9.8` 现有能力与防风控硬红线过滤提炼。

---

## 一、全网竞品全景图（2026-12 实测一手数据）

| 仓库 | Star | 最新版本 / 日期 | 定位与核心卖点 |
| --- | ---: | --- | --- |
| `farion1231/cc-switch` | 159,623★ | `v4.0.49` (2026-12-06) | 跨平台 AI 编码全家桶配置管家（支持 19 款应用自定义配置目录、极简中文排版、本地备份）。 |
| `pingdotgg/t3code` | 91,696★ | `v0.1.14` (2026-12-05) | 跨端控制 Claude Code / Codex / OpenCode，主打 Git Worktree 线程接力与无缝续流。 |
| `lbjlaq/Antigravity-Manager` | 35,075★ | `v5.0.6` (2026-12-06) | Antigravity 专业切号与管理工具（含账号封禁探测持久化、多账号切换、定价/配额视图）。 |
| `steipete/CodexBar` | 23,621★ | `v0.85.0` (2026-11-21) | macOS 原生菜单栏多模型用量/配额监控标杆（Merge Icons 模式、状态告警、零登录复用本地会话、伴生 CLI）。 |
| `jlcodes99/cockpit-tools` | 21,087★ | `v1.5.9` (2026-12-05) | 通用 AI IDE 多账号工具（支持按账号保存代理环境变量、启动前遵循 PAC/系统代理规则检查出口国家）。 |
| `ryoppippi/ccusage` | 19,771★ | `v20.1.2` (2026-11-25) | 极轻量 CLI / Statusline 用量统计器（强调不拖慢终端 Statusline 的本地只读统计）。 |
| `BoyGR/antigravity-account-switcher` | 13★ | `v2.1.0` (2026-12-06) | VS Code 扩展型 Antigravity 切号器（聚合配额耗尽通知、一键切到最佳可用号）。 |
| `mttpla/aiusagebar` | 2★ | `v1.1.0` (2026-06-30) | macOS 菜单栏用量条（按套餐类型自适应展示 `5h session` / `7d weekly` 或 `Spend` 预算）。 |

---

## 二、AGY Switch 最值得学习的纯本地零风控清单

> 说明：以下均已剔除 AGY Switch `v7.9.8` 已具备的能力（独立隔离目录/UUID、5h 倒计时与已用沉底、3 色极简字阶、本地日志风险雷达、脏 IP / 24h 同 IP 2 号上限拦截、Dock 单图标去重、工作区同步、`--cli-doctor`、`contextUsageIndicatorEnabled` 自动同步）。

### P0 · 立刻见效、高价值
1. **启动前按账号检查代理出口国家 + 遵循 PAC/系统代理例外**（源自 `cockpit-tools v1.5.9`）
   - **做法**：AGY Switch 已有脏 IP 与 24h 同 IP 碰撞拦截，可进一步支持「账号级预期出口国家/地区」校验，并在探测时遵循 macOS 系统代理例外与 PAC 规则，避免假美区/错区节点在切号瞬间触发风控。
   - **零风控边界**：仅做切号前本地单次出口探测，不碰任何 Google OAuth 接口。
2. **原生 macOS 菜单栏常驻极简状态胶囊（Merge Icons + 聚合提醒）**（源自 `CodexBar v0.85.0` + `BoyGR/antigravity-account-switcher v2.1.0`）
   - **做法**：在 macOS 顶部菜单栏提供可选的极简单图标/数字（如当前活跃号 `5h` 剩余时间或可用号数量），并把多桶耗尽/恢复提醒合并为单条聚合系统通知，避免多条通知轰炸。
   - **零风控边界**：100% 读取本地 `state.json` 与时间戳推算，零后台网络轮询。

### P1 · 体验拉开差距
3. **19+ AI 工具配置目录统一纳管入口**（源自 `cc-switch v4.0.49`）
   - **做法**：在设置页允许用户为同机使用的 Claude Code、Codex、OpenCode、Gemini CLI、Qoder CLI 等指定/发现配置目录，实现「切 Antigravity 账号时，关联 CLI 配置一并对齐或备份」。
   - **零风控边界**：纯本地文件/软链管理，不触碰云端凭据。
4. **按套餐类型自适应展示行（Pro/Free 5h+7d vs 按量/AI Credits 预算）**（源自 `aiusagebar v1.1.0`）
   - **做法**：为不同账号类型自动切换最简展示字段，避免无用字段占位，进一步保持界面清爽。
5. **伴生轻量 CLI / Statusline 输出**（源自 `CodexBar` + `ccusage`）
   - **做法**：基于 `server.py --cli-status` 输出极短单行状态（如 `AGY: 7-tomyi0702 (4h12m) | 5 ready`），方便直接嵌入终端 Prompt / tmux / Raycast。

### P2 · 长期生态护城河
6. **Git Worktree 跨号接力联动**（源自 `t3code v0.1.14`）
   - **做法**：切号时不仅带回原工作区目录，还能识别当前是否处于 `git worktree`，把对应分支与 `HANDOFF_GEMINI.md` 摘要自动带到新号上下文。

---

## 三、坚决不学的高危雷区对照

| 竞品高危特性 | 代表来源 | 为什么坚决不学 |
| --- | --- | --- |
| 后台定时轮询 OAuth 刷新额度 | `cockpit-tools` / `Antigravity-Manager` | 同 IP + 同设备指纹高频刷官方配额接口，极易触发 `VALIDATION_REQUIRED` / `TOS_VIOLATION` |
| 无重启热切号 | `cockpit-tools` | 运行中热覆盖登录态，极易串号或损坏 `state.vscdb` |
| 定时 / 启动自动唤醒 | `cockpit-tools` | 脚本批量发假请求，属于典型非人类自动化特征 |
| 向官方客户端注入插件/胶囊 | `cockpit-tools` | 破坏 `/Applications/Antigravity.app` 官方签名隔离 |
| 第三方反代网关 | `Antigravity-Manager` / `Gateway` | 非官方 UA 与集中式反代流量特征明显，高风控 |
