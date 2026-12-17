# 更新日志 (CHANGELOG)

> 版本线与 tag 对应：`v4.0.0` · `v5.0.0` · `v8.6.0`。v6 / v7 系列按下列里程碑归档（此前未单独打 tag，可从对应提交回溯）。

## v9.1.0 (2026-12-17) — 模块化拆分 + Liquid Glass/无障碍修复 + Light 模式语义色校准 + CLI/测试加固
- **Liquid Glass 与语义色升级（`GlassAndA11y.swift`、`DesignSystem.swift`、`Theme.swift`）**：修复 `AgyGlassButtonStyle` 在 macOS 26+ 调用 `.buttonStyle(.glassProminent)` 的无效写法，改为 `.agyGlassCapsule` 并完整响应降低透明度与高对比度；将 `#available(macOS 26.0, *)` 集中收口至 `GlassAndA11y.swift`；升级 `Theme.SemanticPalette` 动态明暗语义色（浅色模式 ≥4.5:1 WCAG AA 可读性）。
- **巨石视图零回归拆解**：将 `Views.swift` 拆分为 `DashboardView` / `AccountsView` / `HandoffView` / `DoctorView` / `SettingsView` 5 个模块并移除死代码 `AboutView`；将 `Components.swift` 拆分为 `AccountCards` / `QuickSwitchHUD` / `NetworkPopoverAndEditor` 3 个模块；清理 `SwitchStore.swift` 中的死代码 `LockedDataBuffer` 与硬编码版本号。
- **Python CLI 与只读防篡改测试加固**：统一 `server.py` CLI 帮助版本为 `v9.1.0`，新增 `tests/test_v91_architecture.py` 验证版本输出及只读体检命令零篡改 `state.json`。

## v9.0.0 (2026-12-17) — 纯第三方 CLI 白名单防逃逸守卫（第 19 项体检）+ 一键脱敏诊断报告 + 开源首发套件
- **新增第 19 项防风控体检（`third_party_cli_guard.py`）**：支持纯第三方开发 CLI（GitHub CLI / Vercel CLI / Supabase CLI）可选共享（Opt-in，默认全隔离），严格叶级软链 + `state.lock` 排他锁 + 旧配置自动备份迁移；通过 `os.path.realpath()` 强校验黑名单（Google / Antigravity / Chromium / Keychain / `.ssh` / `.aws` / `.gitconfig`），触碰即红灯阻断。
- **一键复制脱敏诊断报告**：体检页新增「脱敏报告」按钮，自动隐藏真实用户名、邮箱与绝对路径，一键导出 19 项体检 Markdown 便于开源 Issue 排障。
- **新增 v9.0 开源首发宣发套件**：归档 `docs/NEON_V9_REVIEW.md` 与 `docs/LAUNCH_KIT_V9.md`。

## v8.9.9 (2026-12-15) — 关于页与 GitHub 新版本提醒 + 真实上下文哨兵修复 + 开源全面脱敏

- **新增「关于」页面与 GitHub Releases 自动更新提醒（`AboutView.swift`、`SwitchStore.swift`）**：
  - 在侧栏「系统设置」下方新增「关于」一级栏目，内置开源初心说明、GitHub Star 引导条与原生「近期更新」弹窗（直接读取打包内置 `CHANGELOG.md`）。
  - 接入 GitHub Releases 自动/手动检查更新（每 6 小时节流，仅查本项目 Releases）：发现新版本时侧栏「关于」图标亮起绿点并推送 macOS 系统通知。
  - 完整收录并致敬 9 个持续跟进学习的参考开源项目，支持一键直达各仓库 Releases 跟踪最新动态。
- **修复真实上下文与 `/compact` 长会话哨兵统计口径（`server.py`）**：
  - 修正 `_parse_transcript_usage()` 中 `total_in = input_tokens + cache_read_tokens`，升级 `ANALYTICS_CACHE_VERSION = 2` 自动重建缓存；彻底解决热缓存超长会话被误算为低上下文导致 `long_session_guard` 与 `cache_drops` 失明的问题（新增单元测试，总计 177 项全绿）。
- **对外开源全面脱敏**：将 `DEDICATED_VPS_IPS`、`AGY_FLASH_ONLY_IDS`、`CHROME_PRIMARY_EMAIL` 等个人配置改为环境变量动态注入，清理全部源码、脚本、文档与测试中的个人邮箱、账号名、公网 IP 与本机绝对路径。

## v8.9.8 (2026-12-15) — Liquid Glass 全面落地 + 竞品零风控精华吸收

- **macOS 26/27 原生 Liquid Glass 视觉体系与新 Logo**：
  - 按 `Duoasa/Liquid-Glass-Design-Spec` 重绘 1024px 视网膜图标（`make_icon.swift`）与矢量 SVG Logo（`logo.svg`），采用暗色微极光、同心玻璃内板与翡翠接力节点。
  - 主窗口、按钮组（`GlassEffectContainer`）、侧栏激活胶囊、浮动 Toast 与 `⌃⌥A` 悬浮 HUD（`QuickSwitchHUDView`）全面升级原生 `.glassEffect` + 四态无障碍降级；顶栏接入 `ToolbarSpacer(.flexible)` 左右分离，消除红绿灯旁挤压。
  - 结合 `impeccable` 与 `ui-ux-pro-max` 完成真截图像素级打磨：移除圆角卡单边装饰色条、修复琥珀预警按钮对比度、修复浏览器三卡等高与按钮折行、补齐侧栏底部「退出 / 强制退出」与顶部菜单栏 `⌥⌘Q` 强制退出入口。
- **周配额更早重置优先（`relay_strategy.py`）**：借鉴 `cockpit-tools v1.6.1`，在 `balanced` 与 `consume-first` 策略中加入纯本地连续加权，优先消耗即将重置的账号配额，不浪费每周额度（新增 2 项单元测试，总计 176 项全绿）。
- **活跃热力图月份标注（`AnalyticsView.swift`）**：为近 16 周热力图补齐顶部跨月标签并升级为统一 `BentoCard` 容器。

## v8.9.7 (2026-12-14) — Pro/G4 识别修复 + 体检页 VPS+ISP 预检卡片 + 一键新建干净 Ego Profile

- **修复 AI Pro / G4 账号误判（`server.py`）**：`_detect_account_model_tier()` 支持识别备注中的 `AI Pro` 与 `FREE/免费`，且过期超过 4 小时的旧 Cockpit 快照不再强行把 Pro 账号降级覆写为 `仅 Flash / G4=False`（`1-acct01` 与 `6-acct06` 恢复正确识别，`4-acct04` 保持 `FREE 免费`）。
- **App「运行体检页」集成 VPS + ISP 实时预检卡片（`DoctorView` + `--cli-egress-health` / `--cli-egress-heal`）**：纯本地只读 mihomo 展示主出口组、原生 ISP / VPS / 直连并发水位与 DIRECT 泄漏数，提供「刷新预检」与「一键自愈（绝不换节点）」按钮。
- **App「浏览器账号页」新增「一键新建干净 Ego Profile 并绑定」（`BrowserAccountsView` + `--cli-create-ego-profile`）**：自动分配新 `Profile N` 目录、写入 `Preferences` 与 `Local State` 并建立 1:1 绑定，杜绝覆盖现有 Profile。
- **单测与构建**：新增 2 项单元测试（总计 174 项全绿），`./build.sh` 0 错误 0 警告重新打包安装 `/Applications/AGY Switch.app`。

## v8.9.6 (2026-12-14) — 切号前出口预检门禁 + Google 账号域全收编 + 官方巡检去噪

- **切号主链路接入纯本地出口预检门禁（`server.py`）**：`check_egress_preflight_guard()` 在切号前只读 mihomo `/connections` 与 `/proxies`，发现 AI 认证域走 `DIRECT` 泄漏（`EGRESS_LEAK_BLOCKED`）或跨节点出口分裂（`EGRESS_SPLIT_BLOCKED`）立即拦截（支持 `--force` 旁路）；同时移除切号失败时的静默 `auto_select_clash_node()`，严守「自动流程绝不跨 IP 换节点」铁律。
- **补齐 7 个 Google 账号/改区/支付/音乐核心域（`egress_guard.py`）**：将 `policies.google.com`、`myaccount.google.com`、`payments.google.com`、`one.google.com`、`play.google.com`、`music.youtube.com`、`www.google.com` 收编进 `GOOGLE_SUFFIXES`，在 VPS+ISP 组合或任意订阅下均与 `accounts.google.com` 100% 同源。
- **官方巡检增强与去噪（`egress_guard.py`）**：新增 `antigravity.google/releases` 监控 + 变更时 macOS 原生系统通知 + 无 TUN 时自动走系统代理；对 `support.google.com` 仅提取 `<article>` 正文段，消除动态页脚导致的每日误报弹窗。
- **版本锚点与 App 打包对齐**：同步 `build.sh` / `server.py` / `Models.swift` / `README.md` / `DESIGN.md` / `CHANGELOG.md` 至 `v8.9.6`，新增 3 项预检门禁单元测试（总计 172 项全绿），并重新构建安装 `/Applications/AGY Switch.app`。

> 注：v8.8.1 ~ v8.9.5 的历史详细变更记录保留在本文件底部。

## v8.7.1 (2026-12-12) — 配额来源降级：Cockpit 关闭时策略不再失效

### 修复
- **接力策略在「Cockpit 常年关闭」下的失效缺陷**：原实现把「Cockpit 无快照 / 快照过期超过 4h」判为「余量未知」，
  直接阻断一切主动接力（`blocked_reason: current_quota_unknown`）。而 Cockpit 会主动调 Google 配额接口，
  多账号连续刷新必然触发二次验证（实测连挂三个账号），所以关闭它是**常规形态而非故障**。
  现改为三级配额来源：`cockpit`（新鲜快照，<4h）→ `calibrated_local`（手动校准 + 本地轮次）→ `local_turns`（纯本地估算）。
  只有三级全空才算「无数据」（阻断原因相应改为 `current_quota_no_data`）。
- **余量告警不再强制要求手动校准**：`a.calibrated` 前置条件移除，本地估算也能触发「建议立即接力」，
  文案尾部标注「本地估算 / 已校准」以区分可信度。

### 变更
- 账号卡配额徽章由单来源改为双来源：新鲜快照显示「实测」，否则显示「G4 估 NN%」+「5h NN% · 7d NN%」双胶囊。
- 账号卡「上次切出」后追加「· 已冷 X.X 小时/天」，直接回答「这个号冷了多久」。
- Inspector 的「快照已过期」橙色告警改为中性来源说明（`info.circle` + `function`），明确 Cockpit 关闭是常规形态。

### 说明
本地估算口径：`(1 - 已用轮数 / 额度)`，5h 与 7d 双窗口取剩余更少者作为保守值；数据源为本地 `transcript.jsonl`，
**不联网、不读 OAuth Token、不调用任何 Google 后端接口**。

### 追加修复（同日，装机验证阶段）
- **App 从 Finder 启动时「账号池 0 / 0」的真根因**：macOS 的 `/usr/bin/python3` 只是 Xcode shim，
  会 re-exec 成 `Python3.framework/.../Python.app/Contents/MacOS/Python` —— 一个 **GUI .app 内可执行**。
  由 Finder 启动的 App 里 fork 它时，进程挂成 `ps` 状态 `?`、CPU `0.0%`、trace 只写一行 `enter` 就静止，
  30s 后被熔断杀掉，UI 于是永远显示 0 个账号；同一命令在终端里只要 2.5s，极难复现。
  现按优先级挑选真正的 CLI 解释器：`AGYS_PYTHON` 环境变量 → Xcode CLI 版 → Homebrew → `/usr/local` → shim。
- **`state_lock` 不再允许无限期阻塞**：读锁最多等 2s，等不到降级为无锁读（`state.json` 为原子替换写，
  读到的永远是完整快照）；写锁等不到抛 `TimeoutError` 明确失败。任一进程持锁挂死不再拖死整个状态刷新。
- **轮询节奏重排**：60s 周期只跑 `--cli-status`（实测 2.5–3.0s）+ Gemini 槽位；`--cli-analytics` /
  `--cli-browser-guard` / `--cli-browser-matrix`（单次 15–30s）降为 10 分钟一轮并各自错开 6s，
  不再把串行 `cliQueue` 堵满、导致 status 排队超时。
- **`server.py` 的 `APP_VERSION` 仍停留在 8.6.0**（第六处版本锚点，未被守卫覆盖），已修正为 8.7.1。
- 装机验证：`status_snapshot.json` 正常生成（28.9KB / 9 账号），`cli_trace.log` 只余 `enter` 一行（无慢阶段），
  仪表盘显示「账号池 9 · 6 个 G4 · 8 可接力」、活跃账户 `9-acct09` PID 89,877、21 项余量与冷却时间全部就位。
- 单测 169 项全绿（`test_detect_running_instance_reads_home_env_for_isolated_app` 随实现由 `ps -eo`
  改为 `pgrep -fl` 同步更新，并加 `force=True` 绕过缓存）。

## v8.7.0 (2026-12-12) — 接力策略引擎 + 无障碍/玻璃化

> 对齐三家同赛道项目的策略层，但拒绝其主动刷配额的做法（需读 Token + 同 IP 并发，风控高危）。

- **新增 `relay_strategy.py` 零网络策略引擎**：4 种策略（balanced / most-quota / consume-first / rotate）、Gemini 与 Claude 配额池分开判定、**滞回**（目标须明显更空才切，防乒乓）、**切换动作级冷却**（默认 300s）、**一次失败一次切换**（FailoverCoordinator）、每账号并发槽位。
- **关键安全语义：配额未知即不动**。Cockpit 快照超过 4h 视为未知，而未知**不等于**耗尽——盲目切号会把「一次快照过期」变成一次真实的风控暴露。只有 `--relay-emergency`（当前账号确实报错）才允许在未知状态下切换。
- **CLI**：`--cli-relay-plan` 输出候选排名 + 每项分数与理由 + 是否建议切；`--relay-strategy` / `--relay-pool` / `--relay-emergency` 三个开关。`--cli-status` 新增 `relay_plan` 供 UI 展示。
- **短名入口 `bin/agys`**：生态里 `Antigravity-Tools-Lite` 的 CLI 命令就叫 `agy-switch`，装到 PATH 会撞名，命令行统一改用 `agys`。产品名仍是 AGY Switch。
- **删除前私有快照**：`delete_account` 现在先把账号元数据与资产清单写入 `~/.agy-switch/delete_backups/`（借鉴 agy-cli-manager v0.2.0 曾误删 `~/.gemini` 等目录且无回退依据的教训）。
- **设计系统收敛**：合并 9.5/10.5/11.5/12.5/13.5 共 **162 处碎片字号**到整数级，字号等级从 12 种降到 8 种。
- **Liquid Glass 渐进增强**：新增 `GlassAndA11y.swift`，`.agyGlass()` 内部单一 `#available` 判断，macOS 26+ 用真 `glassEffect`，以下回退 `ultraThinMaterial`。接入菜单栏 popover、状态胶囊、空状态操作按钮。
- **无障碍从 0 到可用**：账号卡整卡合并为一句朗读；工具栏 5 个按钮 + 接力 + 交接单按钮补 label/hint；装饰元素对 VoiceOver 隐藏。
- **键盘快捷键从 0 到 5 组**：接力 ⌘R（兑现 README 早已宣称的快捷方式）、刷新 ⌘⇧R、交接 ⌘H、体检 ⌘D、详情栏 ⌘⇧I。
- **动效与状态**：KPI 数值 `numericText` 滚动过渡；搜索无结果改用原生 `ContentUnavailableView`；首页新增接力决策结论行（含策略徽章与暂停原因）。
- **工程质量**：新增版本一致性守卫（五处版本锚点不一致即阻断构建）与 GitHub Actions CI（版本守卫 + 单测 + 零警告 + 安全红线扫描）；单测 124 → **161 项**。

## v8.6.0 (2026-12-10)

- **界面换代（品牌侧栏 + 极简工具栏）**：侧栏改为品牌头像式导航（`8c40020`），顶部工具栏收敛为纯图标，带未读告警红点；所有标签加防截断处理；新增自绘 `MinimalDonutChart` 环形图替代进度条。
- **异常槽位隔离**：重复实例 / 异常账号在 `AccountsView` 中与正常账号分区展示，接力可用数统一口径，补 `APP_VERSION` 硬编码回退缺陷（`84d6859`）。
- **浏览器账号矩阵**：新增独立 `BrowserAccountsView`，三浏览器（Chrome / Ego / Safari）矩阵，DoH / QUIC 状态行与一键启动隔离配置（`4a04e59`、`57dd5e9` 同期）。
- **48h 高敏观察锁**：Ego 配置 1:1 绑定 + 切号前观察锁拦截，防止二次验证触发（`d934a88`、`e8ef60d`）。

## v8.5.0 (2026-12-10) — 视觉宪法落地

- **Phase 1**：严格双色 `Theme`（`canvasBg` / `cardBg` / `border` / 单一 `accent`）+ `BentoCard` 统一卡片，首页改为 4-KPI + 双面板 `DashboardHeroBento`（`11f5a05`）。
- **Phase 2**：6 页签可折叠极简侧栏 + `HubViews` 六通道运行监控（`35bee7e`）。
- **Phase 3**：CLI 超时守卫、真实同步指标、6 项 PRO 首次引导、原生冷却状态 UI（`dd63aa3`）。

## v8.0.0 (2026-12-07 ~ 12-09)

- **系统代理 / PAC 守卫**：检测系统级代理与 PAC 劫持，避免 Antigravity 走错出口（`4066cdf`）。
- **账号国家守卫**：按账号记录期望出口国家并校验漂移。
- **`--cli-statusline` 状态栏**、5h 恢复倒计时菜单栏、聚合通知。
- **Cockpit SQLite 实时配额观测接入**：只读订阅本地配额快照，与 v8.0.0 对齐（`4c4671d`）。

## v7.x 系列 (2026-12-03 ~ 12-07)

- **v7.9.2 ~ v7.9.8 视觉收敛四连**：Google 挑战零风险检测 + 本地日志雷达 + VPS IP 上限守卫（`4b7fa53`）→ 近期度彩色徽章与描边区分（`7500801`）→ Gemini 4 徽章高对比实心紫（`f43cab3`）→ 全视图徽章字号放大（`8d84169`）→ 语义色限制到 3 个 + 三级字阶 + 5h 恢复倒计时（`6f548ed`）。
- **v7.8.0**：按账号绑定 Clash 节点、5H/7D 双镜头切换、Git worktree 哨兵（`5946b16`）。
- **v7.7.0**：15 天自动备份、菜单栏指标可定制、Cockpit 风险标记守卫（`a040b3b`）。
- **v7.6.x**：出口 IP 冲突守卫、统一用量单位、自适应热力图（`ad8db56`）；随后 4 个补丁修容量条与 Gemini 原生多槽位（`2e9a2ad` / `4430b70` / `10d8655` / `6b547ee`）。
- **v7.5.x**：脏出口 IP 黑名单、Cockpit 冲突/后台轮询哨兵（`c59f433`）；主账号优先排序 + Bento 接力池 + 响应式布局（`3706850`）；独享 G4 池分离与 4.5s 探活超时（`5b2e4ad`）。
- **v7.4.0**：主实例 CDP 9229 免改包简中注入（`8a0408c`）。
- **v7.3.x**：Clash 区域自愈、交接单可靠自动粘贴、**快切冷却守卫**（`cc00cee`）；主账号串号守卫（`45df13e`）。
- **v7.2.0**：去重后的家庭 G4 配额池（`e0034e5`）。
- **v7.1.0**：反风控姿态审计、**切换速率守卫**、原生接力对话（`0574865`）。
- **v7.0.0**：Apex 旗舰版，MCP App 驾驶舱、SessionStart hook、IP 类型识别、缓存雷达、轮次守卫、agy CLI 同步（`62a8771`）。

## v6.x 系列 (2026-12-02 ~ 12-03)

- **v6.5.0**：免手自动化、G4 优先排序、冷却自动解除、Clash 组修复（`1b4beeb`）。
- **v6.4.1**：串号邮箱识别并标记「需重登」，排除出推荐池（`bc345ce`）。
- **v6.4.0**：简中注入词库扩展、3TB 旧会话归档、上游版本雷达、满血恢复通知、按组 Clash 节点 UI（`d543d7a`）。
- **v6.3.0**：`GOMEMLIMIT=4GiB` 内存守卫、按家庭组绑定 Clash 节点、Cockpit 重置时间展示（`635e9e9`）；随后补 `zh_ui_enabled` 持久化与 CDP Origin 头（`733aec1`）。
- **v6.2.0**：**无损 CDP 简体中文 UI 引擎，不修改 Antigravity.app**（`08426e6`）。
- **v6.1.x**：支持 Antigravity 2.37+ 登录态、修 11s SMB 退出挂起、自动冷却守卫（`87f96ca`、`842c673`）；只读同步 Cockpit 本地配额缓存，落地 G4/Claude 实时徽章与智能排序（`d0a789a`）。
- **v6.0.0**：Linear × OrbStack 旗舰重设计 —— 原生工具栏、右侧 Inspector、Raycast 式菜单栏 popover（`958d308`）；随后 Obsidian Aurora Hero + 512K Vial 6:4 Bento 驾驶舱与统一透明标题栏（`dab7348`）。
- **v6.0 同期 UI 工作**：账号池按家庭组折叠、主子账号强视觉区分、三视图切换、结构化角色编辑器。

## v5.12.0 (2026-11-29)
- **Gemini App 跨号无缝工作接力闭环（`--cli-gemini-handoff` / `--cli-gemini-sync`）**：
  - **自动桥接共享工作区与 Skills/MCP**：新建或同步 Gemini 隔离实例时，自动软链共享真实 `Desktop`（避免新账号变成空白新目录找不到原工作区）、`~/.gemini/skills`、`~/.gemini/GEMINI.md` 及初始自定义 MCP 配置（严守红线，绝不触碰 `auth` 登录态）。
  - **原生多账号槽位感知**：只读识别 `com.google.GeminiMacOS/Data/user1, user2...` 槽位与当前激活槽位，以及 `~/.gemini/tasks/c_*` 最近任务目录。
  - **切号自动生成 `HANDOFF_GEMINI.md` & 带绝对路径续接词**：支持在「Gemini App」页填写一句交接备注并一键生成工作区交接单（自动关联 `git status` 与现有 `HANDOFF.md` / `HANDOFF_AUTO.md`，打通 Antigravity ↔ Gemini App 双向接力），切号时自动复制带原工作区绝对路径的续接提示词。
- **单元测试扩充至 18 项**：新增 `test_gemini_handoff_and_shared_assets_bridge`。

## v5.11.0 (2026-11-29)
- **P2 跨账号全池历史对话全文检索（`--cli-search` + `SearchView`）**：
  - 侧边栏新增 **「全池检索」**，100% 本地只读复用 Antigravity 原生 SQLite `conversations_fts` 索引（多词空格 AND 匹配，支持中英文），实测横跨 11 个隔离账号全池检索 `<450ms`。
  - 自动按 `conversation_id` 跨账号去重并优先归属拥有本地非软链 `transcript.jsonl` 的隔离账号，结果卡片标注命中角色（`用户` / `AI` / `标题`）与上下文摘要，支持一键 **「复制上下文」**、**「生成交接单」** 或 **「切到此号」**。
- **单元测试扩充至 17 项**：新增 `test_search_all_conversations_cross_account_dedup_and_snippet` 覆盖多词检索、跨账号归属去重、摘要截取与单号筛选。

## v5.10.0 (2026-11-29)
- **P0 全池本地只读用量看板（`--cli-analytics` + `AnalyticsView`）**：
  - 严格遵守本地只读安全红线（零公网、零 CDP 注入、零触碰 OAuth），只读解析全账号池 `transcript.jsonl` 与 `conversation_summaries.db`，内置 `(realpath, mtime, size)` 增量缓存（冷扫 `~650ms`、热扫 `<50ms`）与软链共享会话自动去重。
  - 提供 **7 天 / 30 天 / 90 天 / 全部** 窗口与按账号下钻筛选，呈现总 Token 吞吐（Fresh Input / Cache Read / Output 拆解）、缓存命中率、**短间隔异常掉缓存检出**（自动排除 `CHECKPOINT` 压缩导致的合法重建）、公开列表价等效参考费用（支持 `¥ CNY / $ USD` 切换）、**近 16 周 GitHub 风格活跃热力图**、各账号用量排行条形图与 Top 20 最近活跃会话明细。
- **P1 当前活跃上下文健康度监控（`ActiveContextBanner`）**：
  - 在「总览」页与「用量看板」顶部实时展示当前运行账号最新会话的真实 Context Token 占用进度、缓存命中率、已压缩次数与异常掉缓存红标预警。
- **单元测试扩充至 16 项**：新增 `test_collect_usage_analytics_dedup_cache_drop_and_active_context` 覆盖软链去重、掉缓存检出、压缩防误报、SQLite 标题读取与增量缓存一致性。

## v5.8.0 (2026-11-25)
- **全场景 Clash 节点直控闭环**：继总览页后，顶部系统菜单栏（`⚡` 下拉菜单新增「切换 Clash 节点」子菜单与「自动优选」）及全局浮窗 `QuickSwitchHUDView`（`⌃⌥A` 底部哨兵胶囊点击弹出 `NetworkSentinelPopover`）现已全数打通，不打开主窗口即可随时切换与优选健康节点。
- **账号池全布局视觉对齐与搜索增强**：`AccountsView` 搜索框扩展支持邮箱与家庭组字母（如搜 `busmus` 或 `D`）；列表模式 `AccountListRow` 与紧凑模式 `CompactMiniAccountCard` 同步呈现同邮箱撞车提醒（`duplicateTarget`），三种布局体验完全一致。

## v5.7.0 (2026-11-25)
- **Clash Verge 本地控制直连与一键优选 (`--cli-clash-switch` / `--cli-clash-auto`)**：零外部依赖直连 `/var/run/clash-verge-service/users/*/verge-mihomo.sock`，在总览页节点哨兵直接显示当前节点名（如 `US · 美国东部`）；点击弹出原生 `NetworkSentinelPopover`，展示出口 IP/通道健康度与合规候选节点，支持点击秒切与用 `antigravity.google/favicon.svg` 并发测活「自动优选」最快健康节点。
- **视觉减法与卡片标题零截断**：移除推荐池卡片冗余的静态「已登录」绿色胶囊，家庭组主号徽章收敛为克制的描边样式，彻底释放顶行宽度让 `6-acct06` 等长账号名完整显示；顶部状态栏去掉重复的「跨组首选」，统一为「可接力 X / 总池 Y」对齐用户心智。
- **Hero 主卡第一眼辨识度 & 撞车显性提示**：`main` 主账号识别到登录邮箱后主标题优先展示 `主账号 · acct09`，扫一眼即可确认身份；对未登录但与已登录账号邮箱前缀撞车的实例（如 `9-acct09` 与 `main`）在卡片内显性提示避免重复登录。
- **交接单轻量 Markdown 渲染 & 语义 Toast**：`HandoffView` 预览支持标题/列表/引用/分隔线排版；底部 Toast 增加成功/警告/错误语义配色与弹簧进出场动画；单测扩充至 13 项。

## v5.6.0 (2026-11-25)
- **并发非阻塞代理节点哨兵 (`--cli-network` + `--force`)**：3 路并发探测反重力鉴权、Google 登录与出口地域（总耗时 `<0.8s`），彻底移出 `--cli-status` 阻塞链路（刷新耗时降至 `~0.27s`）；切号拦截支持「仍要强制启动」旁路弹窗且不阻断「去登录」，修复 `ipinfo.io` 限流与 `ok` 字段语义。
- **真·全键盘 Cockpit HUD (`⌃⌥A`)**：完整打通 `↑/↓` 高亮选择、`↩` 确认、`⌘1~⌘5` 秒切、`Esc` 关闭、呼出自动聚焦并重置搜索词、消除首选卡片重复展示，统一窗口与内容尺寸（`460×430`）。
- **安全可控的自动粘贴 (`--cli-autopaste`)**：默认关闭，可在「通用设置」手动开启；开启后仅在最前窗口确为 `Antigravity` 且非「去登录」时执行粘贴，彻底杜绝误贴到其他应用。
- **独立 `email` 字段 & 同邮箱跨组防碰撞**：主标题保持简洁短名，真实 Google 邮箱作为独立灰色副标题单行展示防截断；当 `main` 登录了与池中同组邮箱一致的账号时自动推导所属家庭组并排除同邮箱重复实例。
- **3TB 防假死探测 & 原子写入**：挂载探测增加 `/Volumes` 预检与 `0.8s` 超时保护，交接单远端镜像采用临时文件 + `os.replace` 原子写盘，全面透出节点哨兵与 3TB 状态至总览页与体检页。
- **Combine 菜单栏即时刷新 & 单测扩充**：顶部状态栏订阅 `store.$status` 零延迟刷新，未校准账号显示真实 5h 轮数；单测扩充至 12 项并彻底隔离 3TB 盘。

## v5.2.0 ~ v5.5.0 (2026-11-24 ~ 2026-11-25)
- 新增系统级全局快捷键 `⌃⌥A` 与 Cockpit HUD 极简浮窗即时搜索。
- 新增顶部状态栏动态额度/轮次指示器与黑苹果 3TB 中心仓（SSOT）交接单远端镜像。
- 新增启动前反重力代理节点哨兵与 `app_storage.json` 真实 Google 邮箱反解。

## v5.1.0 (2026-11-24)
- **全池 Skills / 官方插件 / Rules 一键无损合流共享 (`--cli-sync-assets`)**：彻底解决多开账号间 `~/.gemini/antigravity/skills` 与 `~/.gemini/config/skills` 双源分裂、以及在一个账号安装的官方插件切号后消失的痛点；自动无损合流并全池软链共享，增量同步 `config.json` 插件注册表（零触碰登录凭据）。
- **运行体检页增强**：新增「全账号 Skills 与官方插件共享」深度检测与右上角「一键对齐 Skills 与插件」按钮，切号与新增账号时自动保持对齐。

## v5.0.0 (2026-11-24)
- **跨家庭组智能选号引擎**：自动解析家庭组（A-F）与独享状态，「一键接力」与首页推荐池遵循 **排除当前家庭组 → 独享组优先 → 近 5h/7d 最空闲优先**，并自动跳过带 `⚠️/二次验证` 标记的异常号。
- **macOS 原生顶部菜单栏快捷控制台**：点击顶部 `⚡` 实时展示当前运行账号、一键跨组接力（`⌘R`）、指定账号秒切、生成交接单与主窗口唤醒。
- **结构化家庭组与角色编辑器**：新增账号与备注编辑支持分段选择 `A-F 组`、`主账号 / 成员`、`独享组` 与 `异常待验证`，告别手敲方括号语法。
- **主账号强视觉区分 & 分组折叠**：主账号采用顶部 3.5px 主题色渐变色条 + 22px 皇冠圆章 + `15pt Bold` + 实心胶囊；账号池支持按家庭组折叠/展开，首页支持多工作区下拉秒切与最近接力轨迹展示。
- **模块化架构重构与并发加固**：1800 行单文件拆分为 `macos/Sources/` 6 个高内聚模块；后端引入 `fcntl.flock` 排他文件锁 + `os.replace` 原子写盘；Swift 侧采用串行 CLI 队列与真实退出解锁防串号；修复冷启动明暗主题失效与 AppleScript 引号转义隐患；新增零副作用单测 `tests/test_server.py` 并实现零编译警告构建。

## v4.0.0 (2026-11-23)
- **真实数据卡片重构**：移除基于推测的虚假云端百分比进度条，全面改为诚实展示本地真实数据（登录态、近 5h / 7d 对话轮数、家庭组/备注标签）。
- **账号池三视图布局**：支持网格 / 紧凑 / 列表三种视图自由切换，适配多账号快速检索。
- **真实登录态识别**：基于 `.gemini/jetski-standalone-oauth-token` 准确区分 `已登录` 与 `待登录` 账号。

## v3.4.0 (2026-11-23)
- **新增「关于」页面**：对标 CC Switch 风格，展示应用版本、GitHub 仓库入口、更新日志与一键 Star 卡片。
- **「设置 → 通用」增强**：新增明暗外观切换（跟随系统 / 浅色 / 深色）与自定义低额度提醒线（默认 15%）。
- **补齐规范升级说明文档**：新增 `CHANGELOG.md`。

## v3.3.0 (2026-11-23)
- **≤ 15% 低额度双重主动预警**：后台每 60 秒巡检，余量 ≤ 15% 时首页弹出橙色横幅 + 发送 macOS 系统通知（防刷屏）。
- **首页 3 步无缝接力引导条**：直观展示交接单生成与 `Cmd+V` 续接流程。

## v3.2.0 (2026-11-23)
- 回归纯粹单开串行接力体验，移除卡片上的 IDE 双开干扰项。

## v3.0.0 (2026-11-22)
- 全面落地方向 A（Apple 冷灰通透风）5 画面设计。
- 交接中心新增 `.handoff_history` 历史归档时间轴与一键恢复。
- 设置页新增常用多工作区快捷切换列表。

## v2.0.0 ~ v2.1.0 (2026-11-22)
- 视觉重塑：3 层表面深度、顶部全局 Telemetry 汇总条、3 列自适应紧凑卡片、底部轻量图标操作栏。
- 优化默认轮数参考线（5h=200 / 7d=1000）与一键解除全部冷却。

## v1.0.0 ~ v1.6.0 (2026-11-22)
- 初始开源版本：原生 SwiftUI 侧边栏架构、轮询安全退出防串号、6 项运行体检、账号池增删改备注、真实额度校准、LaunchAgent 开机自启与专属视网膜图标。

## v8.8.0 — AI 出口一致性守卫（2026-12-12）

### 背景：一个会话同时从三个地区出去

`mihomo /connections` 抓到的真实链路（150 条活跃连接）：

| 主机 | 实际出口 |
|---|---|
| `accounts.google.com` | 🇭🇰 HK 香港01 |
| `www.googleapis.com` | 🇭🇰 HK 香港01 |
| `aicode.googleapis.com` | CNIX 美国机房 |
| `signaler-pa.googleapis.com` | VPS 美国 LA |

根因：`♻️ 美港自动` 是 fallback 组，27 个成员横跨「美国10 + 香港8 + CNIX8 + VPS1」，
fallback 对**每条新连接独立**挑第一个健康节点，同一账号因此被拆到三个地区。

官方依据：
- Antigravity Additional ToS §6：使用第三方软件/工具访问服务即构成违约，可作为暂停或终止账号的理由。
- Google 账号帮助《调查帐号中的可疑活动》：发现可疑登录方式时会**停用该登录方式**，30 天内未确认即从账号删除。

### 新增 scripts/egress_guard.py

- `--audit` 读 `/rules` + `/connections`，判定 AI 域名是否单一出口（22 个域名 + 7 个进程名）
- `--heal` 注入规则 → payload 热重载 → 节点健康判定 → 必要时整池巡检换节点 → 清连接池
- `--probe` 逐个实测住宅节点，用真实 TLS 往返打分（不按名字、不按延迟排序——机房永远更快但会被掐）
- `--watch-official` 抓 3 个官方页面算正文摘要哈希，变化即告警

### 已知的 Clash Verge 持久化坑（重要）

改 `profiles/<rules 覆写>.yaml` **不会生效**：App 不重读该文件，即使点「重新激活订阅」、
甚至 Quit 重启 App，生成的 `clash-verge.yaml` 仍是旧内容。`Merge.yaml` 头部 2026-11-13
的注释也记录了同一教训（`prepend-rules` 被丢弃）。唯一可靠通道：
改 `clash-verge.yaml` 文本 → `PUT /configs?force=true` 带 payload 热重载。
→ 因此持久化改由 launchd 定时自愈保证，而不是指望配置覆写。

### 实测：10 个「美区」节点里只有 4 个真能连 Google

| 节点 | accounts.google.com | aicode | 结论 |
|---|---|---|---|
| 美国01 CN2* | 000 | 000 | 死 |
| 美国02 CN2（实为 AS906 DMIT 机房） | 000 | 404 | 半死 |
| 美国03 RCN | 000 | 404 | 半死 |
| 美国04 ATT | 000 | 404 | 半死 |
| 美国05 Frontier（实为 AS5650 Verizon） | 302 | 404 | 可用 |
| 美国06 WAVE | 000 | 404 | 半死 |
| 美国07 COX | 302 / 3.1s | 404 / 2.2s | 可用（最快） |
| 美国08 CenturyLink | 302 | 404 | 时通时不通 |
| 美国09 Interwrx | 000 | 404 | 死 |
| 美国10 Verizon | 302 | 404 | 可用 |

同一节点两次测量结果可完全不同（COX 第一次 000、第二次 302）——住宅 IP 被 Google 限速的典型特征。
这就是「昨天好好的今天全崩」的机器层解释，也是必须自动巡检的理由。

### 换节点冷却

`--heal` 换节点后写 `~/.agy-switch/last_node_switch`，30 分钟内不再换。
没有冷却时，"可用性修复"会变成"IP 频繁漂移"，反而踩 Google 的风控条件。
换节点同时 `DELETE /connections`，避免同一会话半走旧 IP、半走新 IP。

## v8.8.1 — Cloudflare 验证分流 + VPS 出口 IP 更正（2026-12-12）

### 1. Cloudflare 人机验证从 AI 出口剥离

`challenges.cloudflare.com`（Turnstile / JS Challenge）原先跟主流量一起走 `🚀 BiuBiu`。
实测单条连接可达 10MB 量级（本轮抓到 11.5M + 6.1M，占会话总流量 1/3），是 AI 出口配额的隐形消耗源。

新增 `CF_CHALLENGE_SUFFIXES`，指向 `📦 大流量下载(VPS+CNIX)`（VPS，独立出口 203.0.113.20）。
依据：Turnstile 是站点内嵌 iframe 验证，不校验与主请求的 IP 一致性，换出口不影响通过率。

顺带清掉订阅自带的 2 条重复规则（289 → 287）。

### 2. 重要更正：VPS 与 CNIX 并非同一 IP

此前记录的「VPS-美国-LA-Hysteria2 与 8 个 CNIX 共用 142.252.100.67」**不成立**。

实测：
- `VPS-美国-LA-Hysteria2` → **203.0.113.20**（LAX，独立）
- `CNIX-美国E01~E20` → 142.252.100.67（AS46783 EASY LINK LLC）

两者是不同机器、不同 IP、不同带宽。含义：
- VPS 跑 AI 流量不承担 biubiu 机房 IP 的连带风险
- 下载走 VPS 不会挤占反重力的 CNIX 带宽（此前「抢同一台机器」的判断同样作废）
- VPS 是当前池子里唯一「独立 IP + 独立带宽 + 不限额」的出口

### 3. VPS 纳入 Google 出口组备选（不自动切换）

新增 `VPS_NODE` 常量和 `_ensure_vps_in_egress_group()`，自愈时把
`VPS-美国-LA-Hysteria2` 挂进 `🚀 BiuBiu` 组（19 → 20 个成员）。
订阅生成时组里没有 VPS，导致 `PUT /proxies/🚀 BiuBiu` 选它会返回 400；现在可切。

实测（节点级 5 端点 × 3 轮，走 `GET /proxies/{name}/delay`，不改规则）：

| 节点 | 通过 | 延迟区间 |
|---|---|---|
| VPS-美国-LA-Hysteria2 | **15/15** | 183–510ms |
| CNIX-美国E05-Gemini | 14/15 | 232–1441ms |

VPS 出口 203.0.113.20（AS36352 HostPapa / ColoCrossing，洛杉矶），与 CNIX 的
142.252.100.67（AS46783 EASY LINK）不同机不同 IP。切换等于换登录地，
所以只保证「随时能切」，不替用户切。验证：切过去 204、实测 239ms、切回 204。

## v8.8.3 — 修复「自愈跨 IP 跳变」导致账号被判 ToS 违规（2026-12-12）

### 事故

反重力账号被 Google 判定 `This service has been disabled in this account for violation of Terms of Service`。

自愈日志里的直接证据：

```
· 当前节点完全不通: CNIX-美国E05-Gemini → 启动整池巡检
· 切换到可用住宅节点 US 美国08 CenturyLink [x1.5] (HTTP 204)
· 清空旧连接强制重建 (HTTP 204)
```

即：同一 Google 账号在几分钟内，出口从 `142.252.100.67`（AS46783，洛杉矶机房）
跳到 `149.19.158.66`（AS3561，另一城市住宅）。IP、ASN、地理位置同时改变，
正是 Google《调查帐号中的可疑活动》所定义的「可疑登录方式」。

**这是本工具的设计缺陷，不是用户操作问题。** v8.8.0 为了「可用性优先」把住宅节点
放进兜底池，等于把账号主动推进了最危险的状态。

### 修复

1. 新增 `_node_family()`：按出口 IP 族归类（`cnix` / `vps` / `us01`… / `hk`）。
2. 自愈换节点**只在同族内进行** —— 同族 = 同一个出口 IP，Google 看到的来源不变。
3. 同族无可用节点时**只告警、不切换**，并说明跨族的风险，交人工决定。
4. 删除「按节点名判当前节点非法」的逻辑：用户手动切到 VPS 是合法选择，
   定时任务不得推翻。

结论：自动化只允许做「无感知的等价替换」（同 IP 换入口），
任何改变出口 IP 的动作都必须人工触发。

## v8.8.4 — 自动流程彻底禁止换节点，新增 DIRECT 泄漏检查（2026-12-12）

### 封号事故的完整因果链（已定位到具体账号与时刻）

`6-acct06` 实例的 `language_server.log`：

```
11:07:58  [auth-status] rpc=has_auth_token has_token=true
11:08:03  [auth-status] rpc=get_auth_status valid=true
11:08:03  AICode rejected: LOCATION_NOT_ELIGIBLE
11:08:04  fetchLicenses 403 → "Detected location: CN" (error_number 1008)
12:37:16  [auth-status] reason=tos_violation valid=false
```

即：启动后 8 秒，有 AI 请求从中国大陆出口发了出去（Clash 内核重载/规则回落
到订阅默认的窗口期），Google 记下「这个账号在中国」；29 分钟后判定 ToS 违规。

叠加因素：当天自愈两次把出口跨 IP 切换（→ US 美国05 Frontier、→ US 美国08
CenturyLink），以及 3 个账号同时从同一个 IP 跑反重力。

### 修改

1. `heal(allow_switch=False)` 默认**永不更换出口节点**，只体检+告警。
   要换必须显式 `--heal --allow-switch`，且仍限制在同族内。
2. 新增 `detect_leak()` 与 `--leak` 命令：列出所有走 DIRECT 的 AI 连接。
   heal 里自动调用，检出即清空连接池强制重连。
3. launchd 恢复装载，只做「规则守护 + 泄漏检查」，不做任何 IP 变更。

设计原则定稿：
- **规则守护必须持续**（停了就会泄漏，泄漏一次等于自曝一次）
- **出口 IP 绝不能自动变**（变了就是换登录地，只能人工决定）

## v8.9.0 — 反重力启动前预检（2026-12-12）

新增 `scripts/antigravity_preflight.py`，五项检查，任一不过就提示不要启动：

| 检查 | 判据 | 为什么 |
|---|---|---|
| 泄漏 | 无 AI 认证域名走 DIRECT | 走 DIRECT = 从国内出口暴露，是 tos_violation 的直接证据 |
| 多开 | 同时只跑 1 个实例 | 多账号同 IP 是「账号农场」特征，一封一片 |
| 规则 | AI 规则完整且指向正确 | 订阅刷新/内核重载会冲掉规则，之后流量直连 |
| 出口 | 所有 AI 连接同源同一节点 | 出口分散 = 同账号多地登录 |
| 封禁 | 日志无 tos_violation | 已封的号不要再动，避免连带 |

实现细节（都踩过坑）：
- 出口统计必须把 `chains[-1]` 里的**策略组名解析成当前节点**，
  否则 `🚀 BiuBiu` 和它自己选中的 `CNIX-美国E05-Gemini` 会被判成两个出口。
- 只统计 `GOOGLE_SUFFIXES + OPENAI_SUFFIXES`（AI 认证域名），
  排除 `mtalk.google.com` / `content-autofill` / `optimizationguide`
  这些浏览器杂项，否则每次都是假警报，检查会被当噪音忽略。

CLI：
  agys --cli-preflight       启动前五项检查
  agys --cli-account-status  只看账号封禁状态与实例列表
  agys --cli-leak            只查 DIRECT 泄漏

## v8.9.1 — 适配 cnix-原订阅（2026-12-12）

订阅从 `BiuBiu -清洗` 换成 `cnix-原订阅`（profile `RaK16vDPZslH`）后，旧代码全线失效：`EGRESS_GROUP="🚀 BiuBiu"` 在新订阅里不存在，规则注入引用 `📦 大流量下载(VPS+CNIX)` / `CNIX-美国E05-Gemini` 全部非法，`PUT /configs?force=true` 直接 400。

### 改动
- `EGRESS_GROUP` → `🔍 Google`（新订阅唯一的 Google 分流组，成员只含美国节点）
- `OPENAI_EGRESS` → `🔍 Google`（新订阅没有独立 OpenAI 组，MATCH 兜底 `🐟 漏网之鱼` 挂在日本节点上，ChatGPT 会走东京）
- `_build_prepend_rules()` 重写：新增 `DOMAIN-SUFFIX,google,{EGRESS_GROUP}`，覆盖 `.google` 顶级域；静态资源改回 AI 出口（原改 DIRECT 导致 `ssl.gstatic.com` 被判泄漏，且这类域名国内根本直连不通）；仅 `challenges.cloudflare.com` 保留 DIRECT
- 移除 `_ensure_vps_in_egress_group()` 调用：新 `🔍 Google` 组不含 VPS 成员，硬塞进去属配置风险

### 顺带修掉的三个真实缺陷
1. **热重载 400**：`clash-verge.yaml` 里残留 39 条引用旧 biubiu 组的规则（`🚀 BiuBiu` 22 条、`CNIX-美国E05-Gemini` 10 条、`📦 大流量下载(VPS+CNIX)` 7 条），mihomo 因目标不存在拒绝加载。已清理，规则 1143 → 1104，重载 204。
2. **`antigravity.google` 走日本**：订阅只有 `DomainSuffix google.com`，`.google` 是独立 gTLD 不匹配，反重力主站掉进 `🐟 漏网之鱼` → `🔰 手动选择` → `IPv6 日本 B01`。注入 `.google` 规则后落美国 B09。
3. **ChatGPT 全系走日本**：`chatgpt.com` / `openai.com` 无专门规则，同样落兜底日本。指向 `🔍 Google` 后全部走美国。

### 新订阅体检结论（重要）
5 个「美国 B0x IPv6双栈 Gemini」节点全部解析到 **同一台服务器 `38.114.92.67`**，出口也是它，**Los Angeles US，AS46783 EASY LINK LLC**。与旧 biubiu 的 `142.252.100.67` 属同一 ASN、同一上游机场。即：
- 换节点不改变出口 IP，**没有真正的冗余**
- 换订阅只是换了 IP 段和延迟（新：226–464ms，50/50 探测通过；旧：最高 1441ms，14/15）
- `CNIX源·2.4TB(Antigravity)`（`RfpwV5R74ff6`）与本次 `cnix-原订阅` 同源同大小，本质一致

### 验证
`--leak` 通过、`--audit` 24/24 规则一致、`--cli-preflight` 四项通过（仅「封禁」因 0705 已封而过不了）、14 条 AI 连接全部同源美国 B09。

## v8.9.2 — 修注入规则被重复定义覆盖导致的 gstatic 泄漏（2026-12-12）

### 根因
`scripts/egress_guard.py` 里 `_inject_into_runtime()` **定义了两次**。Python 后定义覆盖前定义，实际执行的是旧版「增量注入」：只把规则追加进 `rules:` 段、并靠 `existing` 跳过已存在的条目。首次注入时这笔规则落在 `rules:` 段第 3546 行，之后订阅刷新、`--heal` 反复运行都只判定「已存在」而不会前移。

订阅的 GEOSITE / GEOLOCATION-CN 类规则里含 `gstatic.com`，位置在 3372 附近，**排在注入规则之前**，于是 `ssl.gstatic.com` / `www.gstatic.com` 被判定走 DIRECT —— 即 Google 域名的请求从中国大陆出口发出，属于明确的泄漏信号。

### 改动
- 删除重复的 `_inject_into_runtime()`，只保留唯一实现并委托给 `_rebuild_prepend_in_runtime()`（整段重建 + 插到 `rules:` 之后第一行）
- 注入区带 `# >>> agy-egress-guard` / `# <<< agy-egress-guard` 标记，后续重建只替换标记块，不碰订阅规则

### 验证
- `gstatic.com -> 🔍 Google` 移到第 3375 行，紧跟 `rules:`
- `--leak` 通过：无 AI 流量走 DIRECT
- 清连接后 11 条 AI 连接（含 gstatic / chatgpt.com / chat.openai.com / ws.chatgpt.com / signaler-pa.clients6.google.com）全部落 `美国 B09 IPv6双栈 Gemini`

## v8.9.3 — 节点瘦身 147→30（2026-12-12）

订阅 `cnix-原订阅` 给 147 个节点，实际只用得到其中一小撮。新增 `scripts/prune_nodes.py`（`bin/agys --cli-prune`），把节点表收敛到 30 个。

### 为什么必须脚本化
订阅每次刷新都会把节点表恢复成机场全量，GUI 里手删的会全部回来。所以清理必须可重复：**刷新订阅 → `--cli-prune`**。加 `--dry-run` 只看不删。

### 保留规则
- 五个 `美国 B0x IPv6双栈 Gemini`（AI 出口，硬钉）
- `IPv6 日本 B01 移动宽带优化`（漏网之鱼 / GitHub 组当前链路）
- 各组运行时 `now` 指向的节点（`GET /proxies` 实时读取，避免删掉当前选中项）
- 每个地区前 2 个（B01/B02 类最优线路），保证换地区还有备选

### 删除规则
- 实测死节点：`国泰航空机上Wifi免认证` 9.4s、`美国东部` 000 不通、`1 官网 tcp.bet` 3.8s
- 同地区第 3 个及以后

### 关键坑
删节点后**必须同步过滤每个 proxy-group 的 `proxies` 列表**，否则 mihomo 因引用不存在的成员直接返回 400。空组回退 `DIRECT`。脚本里已内置，失败自动回滚到备份。

### 验证
147 → 30，重载 204；`--leak` 通过；`--audit` 24/24 一致；`🔍 Google` 仍为 `美国 B09 IPv6双栈 Gemini`；`chatgpt.com` 200、`antigravity.google` 200、`accounts.google.com` 302。

## v8.9.4 — 出口组动态识别 + 修三段 Google 域名漏网（2026-12-12）

用户把订阅从 `cnix-原订阅`（`RaK16vDPZslH`）切回 `BiuBiu -清洗`（`RsMoUZfu5ZN4`，13:16:34），出口组名从 `🔍 Google` 变成 `🚀 BiuBiu`。硬编码的 `EGRESS_GROUP` 让 audit 把正确配置全判成错误、让 heal 往不存在的组注入规则。

### 改动
- 新增 `_refresh_egress_group()`：每次 audit / heal / 构建规则前用 `/proxies` 实测，按 `🔍 Google` → `🚀 BiuBiu` → `♻️ 美区自动` → `♻️ 美港自动` 优先级挑第一个存在的组。换订阅不再需要改代码。
- `GOOGLE_SUFFIXES` 补 4 条实测漏网域名：
  - `clients6.google.com`（`signaler-pa.clients6` / `alkalimakersuite-pa.clients6` 的实际后缀，原来只写了 `signaler-pa.googleapis.com`，差一层）
  - `firestore.googleapis.com`（Orca Helper 实时数据库）
  - `mtalk.google.com`（Google 云消息推送，多个浏览器 Helper 常驻）
  - `firebasestorage.googleapis.com`

### 为什么这 4 条必须补
biubiu 订阅里 `📦 大流量下载(VPS+CNIX)` 组指 VPS（`203.0.113.20`），上面这些域名不在注入列表里就会掉进去，形成「同一个 Google 账号，主流量走 142.252.100.67、推送与实时库走 203.0.113.20」——两个 IP，是 Google 关联判定的直接诱因。

### 验证
`--audit` 28/28 规则一致、活跃出口单一 `🚀 BiuBiu → CNIX-美国E05-Gemini`；清连接后 23 条 AI 连接全部同源；`chatgpt.com` 200、`gemini.google.com` 302、`antigravity.google` 200、`aistudio.google.com` 302；出口 `142.252.100.67 / LAX / US`。
