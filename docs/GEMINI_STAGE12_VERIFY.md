# Gemini App 阶段 1+2 红队验收意见

以下基于对 /Users/tom/Projects/workspace/agy-switch 当前源码及本机实测输出的交叉审计，按 P0 / P1 / P2 列出真正遗漏的 8 项高价值问题与可执行修复方案（全部严守纯本地、零云端轮询、零注入、不破 19 项防风控红线）：

P0（阻塞闭环 / 实测已坏，优先修复）

1. relay_strategy.py 的 WBU 优先调度在生产链路是「断头路」

⚬ 涉及文件：server.py（list_accounts 约 L940–L1060）、relay_strategy.py（L290, L441）
⚬ 根因：全仓检索 wbu_remain_5h_pct 与 wbu_used_pct_5h，只有 relay_strategy.py 在读取和单测在 mock；server.py:list_accounts() 实际写入 accounts 字典的仍是旧字段 remain_5h_pct / weighted_turns_5h，压根没把 WBU 指标灌进去。此外 list_accounts() 末尾调用 pick_best_candidates(accounts, running_id, preferred_group=pref_grp) 未传 strategy_cfg，默认仍走旧版轮次排序。
⚬ 修复：
  1. 在 server.py:_parse_transcript_cached() 已有的一次遍历里顺带累加近 5h 的 wbu_5h（直接复用 burn_microscope.compute_wbu，零额外磁盘 I/O）；
  2. 在 list_accounts() 中写入 wbu_5h、wbu_used_pct_5h、wbu_remain_5h_pct（按账号校准预算或默认预算折算）；
  3. 确保 --cli-relay-plan 与主调度路径统一走带 WBU 权重的 relay_strategy。

2. rtk 省额探针 CLI 参数与 JSON 字段双重写错，导致 rtk_available 恒为 false

⚬ 涉及文件：savings_ledger.py（_probe_rtk_savings L286–L313）
⚬ 根因：本机 /opt/homebrew/bin/rtk 实际已装（rtk 1.3.0），但代码里存在两个硬伤：
  1. 第 293 行调用 rtk gain --json，实测 rtk 1.3.0 直接报错 error: unexpected argument '--json' found（正确参数是 rtk gain -f json）；
  2. 第 301 行读取 summary.tokens_saved，但 rtk 1.3.0 实际输出的 JSON 结构是 {"summary": {"total_commands": ..., "total_saved": ...}}——即使修好 -f json，读到的省额也永远是 0。
⚬ 修复：优先执行 [rtk_bin, "gain", "-f", "json"]（失败再回退 --json 兼容旧版），并将 (obj.get("summary") or {}).get("total_saved") 置于解析优先级首位。

3. 活跃账号切 Eco-Code 必遭自锁 + requires_restart 生效闭环断裂

⚬ 涉及文件：server.py（L7152, L7209）、QuotaBurnStore.swift（L214–L249）
⚬ 根因：
  1. 当当前运行的隔离账号拥有独立非软链 mcp_config.json 时，--cli-burn-microscope 返回 mcp_mode.target = "<running_id>"；用户在岗点击 Eco-Code 调 --cli-mcp-mode，会命中 apply_mcp_profile 的 strict_idle_probe 直接返回 blocked(instance_active)，造成「正在烧额反而切不了省额模式」；
  2. 即便 target == "master" 落盘成功，QuotaBurnStore.swift:238 文案写的是 （新开会话生效）——但 Antigravity 的 MCP server 列表是在进程启动时加载的，必须重启客户端才生效，而后端返回的 requires_restart: true 被前端完全忽略。
⚬ 修复：
  1. 当 --cli-mcp-mode 返回 blocked(instance_active) 时，UI 弹出单键闭环动作「生成 .agy_handoff.md 并重启当前号应用 Eco-Code」（先优雅退出旧进程满足 idle 守卫 → 原子写 profile → 原地重拉当前账号）；
  2. 成功态当 requires_restart == true 时明确提示「需重启当前 Antigravity 生效」，并附带一键原地重启按钮。

4. Gemini 外包分流阀前端硬编码离线模式，且多文件拖放静默丢件

⚬ 涉及文件：macos/Sources/QuotaPrimitives.swift（L262, L283–L290, L444）
⚬ 根因：
  1. 「外包剪贴板」、拖放文件、菜单栏「外包 Gemini」三处全部硬编码 liveDispatch: false——按钮文案写着外包给本机 Gemini App，实际从未调用 scripts/agy_gemini_bridge.py，只跑了本地头尾正则截断 _build_local_brief_fallback；
  2. 第 283 行 .onDrop 在 for provider in providers 中循环逐个调 bridgeStore.offloadFiles([url])，而 runOffload 首行是 guard !isOffloading else { return }，拖入 ≥2 个文件时第 2 个起全部被静默吞掉。
⚬ 修复：
  1. 默认传 liveDispatch: true（savings_ledger.py 本身已有 12s 超时与失败自动回退本地摘录的兜底，零阻塞），或在按钮旁提供「仅本地压缩 / 派单 Gemini App」切换；
  2. .onDrop 用 DispatchGroup / TaskGroup 聚合所有拖入的 URL 后一次性调用 bridgeStore.offloadFiles(urls)。

P1（体验失真 / 状态撕裂 / 通知与剪贴板竞态）

5. DEFAULT_5H_WBU_BUDGET = 2_000_000 静态硬编码偏小，未与历史撞顶自校准打通

⚬ 涉及文件：burn_microscope.py（L34）、server.py（L991–L1010, L7160）
⚬ 根因：server.py:7160 调 analyze_instance_burn() 时未传任何个性化 window_budget_wbu，全部按静态 2_000_000.0 计算。在 Opus / Neon-High（M_tier = 2.8~3.2）+ 5.0 * output 权重下，重度思考 10 余轮即可打穿 200 万 WBU，导致 5-tomyi0703 实测过早显示 0.0%，引发误报疲劳。
⚬ 修复：复用 state.json 已有的 calibrated_limits 机制，新增 calibrated_wbu_budgets：按账号模型档位设合理初值（G4/Pro 起步 4_000_000，Free 1_500_000），并在 server.py:991 捕获真实 RESOURCE_EXHAUSTED 本地日志时，用当时 total_wbu_5h 做 0.6/0.4 指数平滑回写，纯本地越用越准。

6. QuotaBurnStore / SavingsBridgeStore 多实例状态撕裂 + 悬浮 HUD（⌃⌥A）未接入

⚬ 涉及文件：BurnMicroscopeCard.swift（L6）、QuotaPrimitives.swift（L216, L355–L356）、Components.swift（QuickSwitchHUDView L1041）、main.swift（L643–L748）
⚬ 根因：
  1. BurnMicroscopeCard 与 CompactMenuBarQuotaStrip 各自 @StateObject private var burnStore = QuotaBurnStore()，SavingsKpiRibbon 与菜单栏也各自持有 SavingsBridgeStore()。菜单栏切了 Eco-Code 或外包了文件后，主窗口不会同步刷新，且每次展开 Popover 都会重复拉起 Python 子进程；
  2. 编码最高频入口 QuickSwitchHUDView（⌃⌥A）仍只有切号搜索，未接入黄金 /compact、Eco-Code 快切和剪贴板外包。
⚬ 修复：在 AppDelegate（main.swift）创建唯一的 QuotaBurnStore 与 SavingsBridgeStore 实例，以 @ObservedObject / .environmentObject 统一注入主窗口、菜单栏与 HUD；在 QuickSwitchHUDView 底部增加 1 行紧凑快捷键条（复制黄金 /compact、一键 Eco-Code、外包剪贴板）。

7. Full 模式 45 分钟守卫缺少后台定时与系统通知，「交接并切号」存在剪贴板覆盖竞态

⚬ 涉及文件：QuotaBurnStore.swift（全文件）、BurnMicroscopeCard.swift（L322–L329）、server.py（--cli-auto-paste-delayed L6983）
⚬ 根因：
  1. QuotaBurnStore 没有 Timer 后台轮询，只在 .onAppear（且 payload == nil）时拉一次。切到 Full 模式后只要不手动点刷新，45 分钟回落守卫既不会刷新 UI，也从未调用 notify_macos / UNUserNotificationCenter 弹系统通知；
  2. BurnMicroscopeCard.swift:322 点「交接并切号」先写入 .agy_handoff.md 并复制 cold_start_prompt 到剪贴板，随后调用 store.switchTo(target.id)；若用户开启了 auto_paste，server.py:6983 会无条件用旧 RELAY_PROMPT（指向 HANDOFF.md）覆盖剪贴板，直接冲掉刚生成的 .agy_handoff.md 冷启动词。
⚬ 修复：
  1. 在共享 QuotaBurnStore 增加轻量 5 分钟定时器（仅在 full_guard.active == true 或主窗口可见时触发，纯本地读盘零风控），首次命中 should_remind_fallback == true 时发一次去重 macOS 系统通知；
  2. server.py:--cli-auto-paste-delayed 在写剪贴板前检查工作区 .agy_handoff.md 的 mtime，若在 120 秒内更新，则优先保留/写入 .agy_handoff.md 冷启动词而非旧 RELAY_PROMPT。

P2（统计口径与旧单体技术债）

8. --cli-savings-summary 统计口径偏窄 + 旧单体文件与死代码残留

⚬ 涉及文件：server.py（L7256–L7272）、HubViews.swift（HealthHubView L318）、SwitchStore.swift（88KB）/ Views.swift（92KB）/ Components.swift（80KB）
⚬ 根因：
  1. server.py:7257 用单账号的 turns_5h 冒充全池 turns_today，且硬编码 mcp_target="master"，跨多账号工作一天后「今日累计省额」严重偏低；
  2. HubViews.swift:318 仍残留 6-Tab 时代的未引用视图 HealthHubView（里面甚至还写着过时的 "18 项防风控体检"）；三大 80KB+ 旧单体虽未继续膨胀，但 SwitchStore.swift 仍同时承担进程监控、切号弹窗、网络与分析状态，后续改动风险高。
⚬ 修复：
  1. --cli-savings-summary 改为汇总 list_accounts() 全池 turns_today，并按当前活跃账号动态决定 mcp_target；
  2. 删除 HubViews.swift 中未引用的 HealthHubView；
  3. 下一阶段按状态域渐进拆分 SwitchStore.swift（先拆 DoctorStore / AnalyticsStore，不动核心切号状态机）。

建议落地顺序：先一次性合入 P0-1 ~ P0-4（改动均集中在 Python 侧与 QuotaPrimitives.swift / QuotaBurnStore.swift，风险最低且立刻修通 rtk、WBU 调度、Eco-Code 闭环和真外包），再做 P1-5 ~ P1-7 的共享 Store 提升与 45 分钟通知/剪贴板竞态修复。需要我直接按这个顺序帮你出修复补丁并跑通 224+ 单测与 ./build.sh 吗？
