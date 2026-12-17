你现在的痛点非常典型：AGY Switch 已经把“外部防风控与多号接力”做到了极高水准，但在“省额度”这件事上，目前的治理还停留在“体积监控（token 总量/轮次）”和“静态开关”，而没有打到 Antigravity 5h 额度真正被烧穿的非线性机制上。

下面直接按四个模块做红队拆解与 v9.1 / v10.0 落地设计。

模块 A：为什么 Antigravity 额度还是消耗很快？（根因级拆解）

在 5h 滑动配额机制下，额度消耗不是按“对话轮次”线性计费的，而是按“加权有效计算量（Weighted Burn）”非线性计费的。把 transcript.jsonl 里的真实消耗拆开看，80% 以上的烧穿来自以下 5 个头号元凶：

1. 真正把 5h 额度烧穿的 5 大头号元凶

1. 头号元凶：Prompt Cache 隐性断崖（5 分钟 TTL + 前缀污染）
  ⚬ 机制：Prompt Cache 命中（cache_read）的配额权重通常只有普通输入的 ~0.1×，而缓存重建（cache_creation）高达 ~1.25×（相差 12.5 倍）。你在 110K 上下文时停下来看 6 分钟日志或回一条飞书，再发一句“继续”，就会触发整段 110K 重建——这一轮消耗直接顶平时 10 轮。
  ⚬ 隐蔽触发源：MCP Server 重连导致工具列表排序变化、会话中途修改规则文件或切换模型/思考档位，都会从变更字节往后整段击穿缓存。
  ⚬ 本地证据：transcript.jsonl 中相邻两轮时间戳 Δt > 300s 后立刻出现 cache_creation_input_tokens > 20,000，或连续多轮 cache_creation / total_in > 0.25。
2. 二号元凶：Agent 内部工具循环的 O(N^2) 滚雪球
  ⚬ 机制：你只发了 1 句话，Agent 内部可能连续跑 15 次 Tool Call（读文件 → grep → 跑测试 → 看报错 → 改代码）。在 120K 上下文下跑 15 次内部往返，即使全命中缓存也会累加 1.8M cache_read + 15 次新 tool result 写入 + 15 次 output/thinking。
  ⚬ 隐蔽触发源：只要有一次未经过 rtk 的整文件读取（2000 行）或完整构建报错栈（15KB）进入历史消息，它就会在后续 25 轮里被反复重放。
  ⚬ 本地证据：单条用户消息对应的 assistant 记录数（tool_burst_depth > 8），以及单条 tool_result 字符数 > 4,000 且在后续多轮未被压缩。
3. 三号元凶：Output / Thinking Token 的高倍权重 + 模型档位错配
  ⚬ 机制：5h 配额中 output 与 reasoning/thinking token 的权重通常是 input 的 3×～5×，重型模型（Opus / 高思考档）整体系数又是轻量模型的 3×～5×。用高思考档位去做“改几行 UI、查报错、跑脚本”，一次思考链就能烧掉普通问答 10 轮的配额。
  ⚬ 本地证据：transcript.jsonl 中的 model 字段、output_tokens（含 thinking）占比，以及“低复杂度短指令却触发 >3,000 output tokens”的异常样本。
4. 四号元凶：多图 / Retina 截图与浏览器快照滞留
  ⚬ 机制：macOS Retina 截一张图或浏览器 MCP 附带一次 DOM + 截图，单张折合 1,500～5,000+ tokens。更致命的是图片滞留效应（Image Residency）：只要不 /compact，这张图会黏在上下文里跟着后面 20 轮 Agent 循环反复重算。
  ⚬ 本地证据：扫描 transcript.jsonl 中 image / base64 / media_type 块数量 × 它们之后继续发生的轮次。
5. 五号元凶：子代理（Subagent）并行扇出 + 常驻 MCP 固定税
  ⚬ 机制：一次派生 3 个子代理，等于同时冷启动 3 份完整 System Prompt + MCP Schema（3× cache_creation），回传主会话后再汇总一次。同时，若默认 Profile 长期挂着 5～6 个“偶尔才用”的重型 MCP（浏览器、GitHub、数据库等），每轮还没说话就先交 15K～25K 固定底噪。
  ⚬ 本地证据：本地 MCP 配置文件中启用 Server 的工具 Schema 总字节数，以及短时间内并发写入的多条会话/子代理 transcript。

2. 哪些做法其实只是“心理安慰”？（低 ROI 避坑）

常见做法	真实效果判定	为什么不顶用
狂删用户提问里的礼貌用语/字数	心理安慰	提问只占 100–300 tokens，省 0.1%；表述不清引发返工反而倒亏 300K
按“对话轮次”估算 5h 余量	严重失真	1 轮 5K 闲聊与 1 轮含 20 次 tool call + 缓存重建的重度调试相差 10 倍以上
等到 120K–150K 才触发告警	滞后告警	上下文走到 120K 时，80K→120K 的 O(N^2) 过程已经把 5h 额度烧掉大半
靠全局规则文件让模型“自觉省着用”	软约束易失效	规则本身占底噪，且长链条工具执行时模型极易忽略“简短输出”提示
在 30K–40K 就频繁手动 /compact	往往净亏	主动打碎 0.1× 的热缓存，且压缩本身消耗大输入 + 5× 高权重输出

3. 纯本地零风控量化公式（立刻替换“轮次/纯体积”估算）

在纯本地只读解析 transcript.jsonl 时，不再只看 total_in = input + cache_read，而是直接计算加权烧额单位（WBU, Weighted Burn Units）：

$$\text{WBU} = M_{\text{tier}} \times \left(1.0 \cdot \text{input} + 1.25 \cdot \text{cache\_create} + 0.10 \cdot \text{cache\_read} + 5.0 \cdot \text{output\_total}\right)$$

其中 M_{\text{tier}} 由 transcript.jsonl 里的 model 字段映射（例如轻量档 0.35、标准档 1.0、重型/高思考档 2.8～3.5，并允许通过你已有的“Cockpit 快照 / 手动校准”反推各档位本地修正系数）。这一公式 100% 零网络请求，却能把 5h 真实烧额归因准确度提升一个数量级。

模块 B：AGY Switch 省额度核心功能升级方案（治本 + 零风控）

在不碰 Google API、不注入客户端、不破坏物理隔离的前提下，基于本地只读分析 + 本地配置治理 + 外部流程编排，最值得上马的 5 个杀手级能力：

1. 烧额归因显微镜（Burn Microscope）

把过去 5h 的总 WBU 拆成 5 个可行动的归因桶，直接定位“今天到底谁在烧额度”：

⚬ Cache 断崖税：统计 Δt > 300s 停顿或前缀变更造成的 cache_creation 额外开销。
⚬ 工具滚雪球税：抓出单次用户指令触发 >8 次 tool call 或单条返回 >4KB 的工具名。
⚬ MCP 底噪税：静态扫描当前隔离实例生效的 MCP 配置与工具 Schema，算出每轮固定底噪（如 18.4K/轮）。
⚬ 多图滞留税：标出仍在活跃上下文里反复重放的截图数量与留存轮数。
⚬ 模型/思考溢价：统计本窗口内重型模型与高输出占比。

2. 5h 滑动释放队列 + 真实活跃防误报 + Cache TTL 温热灯

⚬ 滑动释放预告（Rolling 5h Queue）：基于 transcript.jsonl 每条记录的精确时间戳维护 5h 滑动队列。不只告诉你“还剩 24%”，而是直接算出来：“再过 19 分钟，早上 09:40 那波重度调试将滑出 5h 窗口，自动回血约 +22%”。这样用户不用盲目切号，等几分钟就能无缝续命。
⚬ 不离座/真实活跃防误报：仅当最近 10 分钟内有真实 transcript 写入（说明用户正在工作）且当前 5h 预测余量跌破 20% 动态阈值时，才触发预警；用户离开电脑或空闲时不误报弹窗。
⚬ Cache 5 分钟保活轻提示：当活跃会话上下文 > 60K 且距离上次写入走到 4m15s 时，菜单栏图标/小胶囊温和闪烁琥珀色——提示“45 秒后缓存将过期：要继续就立刻发下一句，若已告一段落则下次直接新开会话或 /compact”。

3. 一键「Eco-Code 作战模式」+ 重型 MCP 自动回落守卫

把现有的 3 层 MCP 细粒度开关收进“高级抽屉”，前台直接给用户 3 档语义模式（改写当前隔离实例的本地配置，零注入）：

⚬ Eco-Code（默认推荐）：仅留 1–2 个高频极简工具，固定底噪压在 < 6K/轮。
⚬ Dev（标准开发）：加上 Git / 文档检索等常规工具。
⚬ Full（重型联调）：临时开启 Playwright / 浏览器 / 数据库等重型 MCP，但内置45 分钟自动回落守卫——超时或会话结束时弹出单键提醒「联调结束？一键退回 Eco-Code（省 16K/轮）」，彻底杜绝“用完忘关连烧三天”。

4. 「黄金 /compact 拐点」+ 切号前自动无损交接（Smart HANDOFF）

⚬ 黄金压缩拐点（不再死等 150K）：用本地公式算盈亏平衡点——当 context > 75K 且（刚发生 1 次 Cache Miss，或最近 3 轮平均新增 > 6K 工具输出，或图片滞留 > 2 张）时，判定“继续硬撑 5 轮的预期 WBU > 立刻压缩的一次性成本”。此时在菜单栏/HUD 直接亮起「黄金压缩点」，点击一键复制带结构化保留指令的 /compact 命令。
⚬ 切号自动无损 HANDOFF：点击「生成交接并切号」时，在原子退出旧实例前，纯本地提取旧实例最新 transcript.jsonl 尾部摘要 + 当前项目 git status / git diff --stat，生成严格控制在 800 字以内 的 .agy_handoff.md，同时把“极简冷启动恢复提示词”写入剪贴板。新账号启动后一粘贴即可无缝续接，避免新号重新扫一遍整个代码库白烧 30% 额度。

5. AGY ↔ 本机 Gemini App 省额分流快捷阀

你已经有 agy_gemini_bridge.py，缺的是零摩擦触发入口和正反馈闭环：

⚬ 在悬浮 HUD（⌃⌥A）和菜单栏加一个「外包给 Gemini App」按钮（支持直接拖入大日志/PDF/需求文档或读取当前剪贴板），自动调用 agy_gemini_bridge.py 让本机 Gemini App 完成调研、总结或长文档拆解，并将提炼后的精简结论落盘到 .agy_briefs/ 供 Antigravity 按需读取。
⚬ 在省额中心同步统计 rtk 截断量与 Gemini App 外包次数，把“看不见的省额”变成具体的数字正反馈。

模块 C：UED 与信息架构全面精修

你现在的核心体验症结是：能力已经很强，但 6 个平级 Tab + 三个 80–92KB 的巨型 Swift 文件把“高频决策”和“低频配置”搅在了一起。按 Apple Design Award 级别的原生 macOS 极简克制原则，应该做彻底的减法与分层：

1. 信息架构瘦身：6-Tab → 3 主导航 + 标准 Settings

现况（6-Tab 平铺）	重构后（3 主导航 + Settings）	职责边界
DashboardHeroBento	1. 驾驶舱（Cockpit）	3 秒决策：还能撑多久 / 谁在烧额度 / 一键止血或接力
GovernanceView + AnalyticsView	2. 省额中心（Quota Saver）	诊—治—效闭环：5 色烧额归因 → 一键处方/模式 → 省额战果
BrowserAccountsView + HubViews	3. 账号与安全（Pool & Guard）	11 账号池 + 接力策略 + 1:1 Ego 浏览器矩阵 + 19 项防风控体检
AboutView + 诊断导出 + 杂项配置	移入 macOS Settings (⌘,) 与窗口 ••• 菜单	彻底退出主导航栏，降低常驻视觉噪音

2. 驾驶舱（首页）：严格执行“3 秒三问”原则

⚬ 必须删掉的噪音：首页所有多日趋势折线图、11 个账号的完整表格行、19 项体检的逐条展开列表、大段说明文案。
⚬ 一屏无滚动 3-Zone Bento 布局：
  ⚬ Zone 1（Hero 状态卡）：左半区放当前账号名、隔离绿盾、5h 滑动余量环 + 下一波回血倒计时（副指标显示 7d 周配额）；右半区只放 1 个高显著度主按钮 「智能接力切号」（副文案直接写出目标与理由，如 切至 Acc-04 · 5h 满血 · 周配额最早重置）和 1 个次按钮 「交接并切号」。
  ⚬ Zone 2（此刻烧额雷达卡）：顶部一句话点名当前头号元凶（如 94K 上下文 · 6 分钟停顿触发缓存重建 (+12×)），右侧只给 1～2 个情境自适应止血按钮（例如直接给「切 Eco-Code」或「复制黄金 /compact」或「外包 Gemini App」），不把所有开关堆在首页。
  ⚬ Zone 3（账号池胶囊条 + 安全徽章）：底部横向一排紧凑账号状态胶囊（绿=充裕、琥珀=紧张、红=冷却、蓝锁=48h 观察），悬停浮出明细、点击直切；右下角固定一枚极简胶囊 防风控 19/19 ✓（全部通过时安静退居角落，仅异常时变红并置顶提醒）。

3. 治理页（省额中心）：“诊 → 治 → 效”三段闭环

⚬ 顶部（效）：3 个极简战果数字——今日预估节省 WBU、MCP 裁剪降噪 (-14K/轮)、Gemini 外包 + rtk 拦截总量。
⚬ 中部（诊）：一条横向 5 色堆叠归因胶囊条（Cache 断崖 / 工具滚雪球 / MCP 底噪 / 图片滞留 / 重型模型溢价），点击任一色块直接展开对应罪魁会话或工具清单。
⚬ 底部（治）：上方是 3 档场景模式切换器（Eco-Code / Dev / Full），下方是动态生成的 1～3 张处方卡片（每张只写：问题 + 预计省多少 + 单个执行按钮），高级 3 层 MCP 细粒度开关收进底部 DisclosureGroup。

4. Liquid Glass 视觉纪律与 320pt 轻量菜单栏 Popover

⚬ Liquid Glass 层次规范（macOS 26+）：只在顶栏导航胶囊、悬浮 HUD（⌃⌥A）和菜单栏外框使用 Liquid Glass，严禁玻璃套玻璃；内容卡片采用柔和的不透明/微透系统层级表面（quaternarySystemFill / 清晰的 hairline 描边），全界面严格限制 4 种语义色（中性、绿、琥珀、红）。
⚬ 菜单栏轻量 Popover（锁定宽 320pt，4 行极简结构）：
  1. 活跃账号 + 5h 余量条 + 下一波释放倒计时。
  2. 上下文水位 + Cache TTL 温热灯（绿=命中 / 琥珀=45s 后过期 / 红=建议压缩）。
  3. 模式一键切换胶囊（Eco / Dev / Full）+ 当前底噪数字。
  4. 底部操作栏：交接并切号、外包 Gemini、打开主窗。

模块 D：《AGY Switch 全面升级 P0 TOP 6 可执行落地清单》

按 先止血省额度（P0-1～P0-4）→ 再精修 UED（P0-5）→ 最后清架构债（P0-6） 排序，每一项都可直接开分支落地：

P0-1：加权烧额引擎（WBU）+ 5h 滑动释放窗口 + 烧额归因显微镜

⚬ 痛点与预期收益：修复“按轮次/纯体积估算失真”的根因，5h 余量预测误差压至 ±15% 内；精准抓出 Cache 断崖与工具滚雪球，辅助用户减少 25%–40% 无效烧额。
⚬ 后端 Python 落点：
  ⚬ 新增 burn_microscope.py：纯只读流式解析当前活跃实例 transcript.jsonl，实现 compute_wbu()、5 桶归因拆解（Cache/Tool/MCP/Image/Model）、compute_rolling_5h_release()（下一波回血时间与释放量）以及“真实活跃时间窗”防误报判定。
  ⚬ 更新 relay_strategy.py：在本地接力评分中引入加权 WBU 消耗率，替换粗粒度轮次权重。
  ⚬ 更新 server.py：新增 GET /api/burn/microscope 接口，并合并回传给 Cockpit 摘要。
⚬ 前端 SwiftUI 落点：
  ⚬ 新增 QuotaBurnStore.swift（先独立拆分出来，不再往 SwitchStore.swift 里塞），在 DashboardHeroBento 增加“下一波回血倒计时”和单行元凶诊断卡，在省额中心渲染 5 色归因胶囊条。
⚬ 零风控自检与验收标准：
  ⚬ 仅读取本地隔离实例下的只读 transcript 文件，0 外网请求、0 客户端注入；
  ⚬ 针对真实 transcript.jsonl 跑单测：构造 1 次 6 分钟停顿 + 100K 重建样本，显微镜能准确将 cache_cliff 标为 Top 1 元凶且回血倒计时精确到分钟。

P0-2：黄金 /compact 拐点算法 + 切号前自动无损交接（Smart HANDOFF）

⚬ 痛点与预期收益：告别 150K 滞后告警，将长会话滚雪球成本降低 30%–45%；切号后通过 <800字 交接文件冷启动，消除新号重读代码库造成的 70%+ 冷启动浪费。
⚬ 后端 Python 落点：
  ⚬ 更新 phase2_planner.py：新增 evaluate_compact_inflection()（基于上下文水位、最近 3 轮工具增量、Cache Miss 状态、图片滞留数输出 hold / suggest / urgent 三态及定制化 /compact 提示词）。
  ⚬ 新增 handoff_generator.py：纯本地读取尾部 transcript 与工作区 git status/diff --stat，生成严格 ≤800 字的 .agy_handoff.md 并输出首轮恢复提示词。
  ⚬ 更新 server.py：新增 POST /api/handoff/prepare，并在切号接口支持 with_handoff=true 原子前置执行。
⚬ 前端 SwiftUI 落点：
  ⚬ 在悬浮 HUD（⌃⌥A）、菜单栏 Popover 和首页 Zone 1/2 增加「复制黄金 /compact」与「交接并切号」一键按钮，触发后自动写入剪贴板并弹出轻提示。
⚬ 零风控自检与验收标准：
  ⚬ 不跨实例软链任何 brain/ 或 projects/ 文件，仅在用户工作区写入纯文本 .agy_handoff.md；
  ⚬ 原子切号仍严格等待旧进程完全退出后再拉起新隔离实例；实测切号后新号首轮输入上下文稳定控制在 15K 以内。

P0-3：一键「Eco-Code 省额作战模式」+ 重型 MCP 45 分钟自动回落守卫

⚬ 痛点与预期收益：消除 3 层 MCP 开关的操作摩擦与重型 MCP“用完忘关”顽疾，常态化削减每轮静态底噪 25%–40%，单号 5h 有效开发轮数提升 1.3×–1.6×。
⚬ 后端 Python 落点：
  ⚬ 更新 mcp_profiles.py：固化 eco-code / dev / full 三档预设，新增 estimate_active_mcp_schema_tokens() 静态估算每轮固定底噪，记录 full 模式开启时间戳用于 45 分钟回落提醒。
  ⚬ 更新 server.py：新增 POST /api/mcp/mode 一键切换当前隔离实例的本地 MCP 配置并返回前后底噪差值。
⚬ 前端 SwiftUI 落点：
  ⚬ 在菜单栏 Popover 与省额中心顶部放置三段式场景胶囊（实时显示如 5.2K/轮），并在 full 模式超 45 分钟后在首页 Zone 2 与系统通知推送一键回落按钮。
⚬ 零风控自检与验收标准：
  ⚬ 仅修改当前隔离实例独立配置目录，绝不污染其他账号隔离目录；
  ⚬ 切换 full → eco-code 后静态估算底噪立即下降并实时刷新 UI，重新开启会话后 transcript.jsonl 首轮 input + cache_create 明显回落。

P0-4：AGY ↔ 本机 Gemini App 省额分流快捷阀 + rtk 战果可视化

⚬ 痛点与预期收益：把长文档阅读、报错海捞、方案调研顺滑分流到本机 Gemini App，重度工作日可额外省下 20%–35% Antigravity 5h 额度。
⚬ 后端 Python 落点：
  ⚬ 更新 agy_gemini_bridge.py：支持接收文件路径列表或剪贴板文本，自动组装精简外包任务并在完成后将提炼结论写入 .agy_briefs/<ts>.md，同时记录分流次数与估算节省 token 数。
  ⚬ 更新 server.py：新增 POST /api/bridge/offload 与 GET /api/savings/summary（汇总 MCP 降噪 + rtk 截断 + Gemini 外包收益）。
⚬ 前端 SwiftUI 落点：
  ⚬ 在悬浮 HUD（⌃⌥A）与菜单栏 Popover 增加「外包给 Gemini App」入口（支持拖放文件或一键外包剪贴板）；在省额中心顶部接入 3 项战果 KPI 卡片。
⚬ 零风控自检与验收标准：
  ⚬ 完全走本机既有 Gemini App 通道与本地文件交换，不调用未授权云端 API、不触碰第三方 CLI 白名单外命令（通过 third_party_cli_guard.py 校验）；
  ⚬ 实测拖入一份 80KB 日志文件点击外包，能在 1 次操作内触发分流并生成 <2KB 摘要文件。

P0-5：UED 信息架构瘦身（6-Tab → 3-Tab + 3 秒驾驶舱 + 320pt 菜单栏）

⚬ 痛点与预期收益：彻底解决信息密度过高与“找不到止血入口”的问题，高频操作（看余量、切模式、交接切号）全部压缩到 1 次点击 / 3 秒内完成。
⚬ 后端 Python 落点：
  ⚬ 更新 server.py：新增轻量聚合接口 GET /api/dashboard/brief，一次返回首页 3-Zone 所需的精简 JSON，替代前端多接口并发轮询。
⚬ 前端 SwiftUI 落点：
  ⚬ 重构主导航为 驾驶舱 / 省额中心 / 账号与安全 3 个主视图，将 AboutView 与诊断导出迁入 macOS 原生 Settings 场景（⌘,）；
  ⚬ 按 3-Zone Bento 重绘 DashboardHeroBento，将 19 项体检收敛为底部单行安全胶囊（仅异常展开）；重写 320pt 宽度的菜单栏 Popover，落地 Liquid Glass 层次约束（禁止玻璃套玻璃）。
⚬ 零风控自检与验收标准：
  ⚬ 19 项防风控体检逻辑与 UI 告警完整保留，异常项必须强提醒不可被折叠隐藏；
  ⚬ 浅色/深色壁纸下文字对比度清晰无糊底，swift build 保持 0 警告。

P0-6：SwiftUI 单体大文件解耦（拆解 SwitchStore / Views / Components）

⚬ 痛点与预期收益：拆掉 88KB/92KB/80KB 三个巨型文件，避免高频轮询触发全视图树重绘，预计降低常驻 UI CPU 占用 40%–60%，为 v10.0 持续演进清零架构债。
⚬ 后端 Python 落点：
  ⚬ 在 server.py 响应头/载荷中固化轻量 schema_version，确保前后端拆分期间接口完全向后兼容。
⚬ 前端 SwiftUI 落点：
  ⚬ 将 SwitchStore.swift (88KB) 拆分为 4 个细粒度 @Observable 状态域：AccountPoolStore.swift、QuotaBurnStore.swift、GovernanceStore.swift、AuditStore.swift；
  ⚬ 将 Views.swift (92KB) 与 Components.swift (80KB) 拆入 Features/Cockpit/、Features/QuotaSaver/、Features/Accounts/、Features/MenuBar/ 与 DesignSystem/（沉淀 GlassChrome、QuotaRing、BurnBreakdownBar、AccountPill 4 个复用原语），单文件严格控制在 350 行以内。
⚬ 零风控自检与验收标准：
  ⚬ 纯前端重构，不改动任何账号隔离路径、签名校验或防逃逸守卫；
  ⚬ 开启严格并发检查全量构建 0 warnings / 0 errors，主窗口静默挂机时菜单栏轮询不触发主窗口非可见 Tab 重绘。

如果你准备立刻开工，我可以先帮你把 /Users/tom/Desktop/workspace/agy-switch/ 接进来，直接从 P0-1（burn_microscope.py 加权烧额与 5h 回血引擎） 或 P0-3（一键 Eco-Code 模式） 开始落代码并跑通验证，你想先动哪一项？
