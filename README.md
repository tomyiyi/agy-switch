<p align="center">
  <img src="antigravity-plugin/assets/logo.svg" width="112" height="112" alt="AGY Switch Liquid Glass Logo" />
</p>

<h1 align="center">AGY Switch</h1>

<p align="center">
  专为 <strong>macOS + Antigravity</strong> 打造的原生多账号隔离池管理与<strong>跨家庭组智能工作接力</strong>工具<br/>
  零第三方依赖（SwiftUI 原生桌面端 + Python 3 标准库后端）· 纯本地只读 · 严守零风控安全边界
</p>

<p align="center">
  <img src="https://img.shields.io/badge/version-v8.9.9-111827?style=flat-square" alt="Version" />
  <img src="https://img.shields.io/badge/platform-macOS%2014%2B-0071E3?style=flat-square" alt="Platform" />
  <img src="https://img.shields.io/badge/stack-SwiftUI%20%2B%20Python%203-10B981?style=flat-square" alt="Stack" />
  <img src="https://img.shields.io/badge/tests-177%20passed-22C55E?style=flat-square" alt="Tests" />
  <img src="https://img.shields.io/badge/design-Liquid%20Glass-5C94FA?style=flat-square" alt="Liquid Glass" />
</p>

<p align="center">
  <img src="docs/assets/cover-v8.9.9.png" width="820" alt="AGY Switch v8.9.9 Cover" />
</p>

---

## 为什么开发 AGY Switch？（开源初心 & 零风控架构对照）

自从 Google 推出 Antigravity 这么好用的工具后，手头几个不同的账号都能派上用场，但手动来回切换账号既麻烦又容易踩坑，于是从零开发了这个开源工具。一路迭代到现在，把大家日常最常遇到的坑——**多账号物理隔离、切号稳定性、网络与浏览器防风控，以及超长会话缓存与 `/compact` 额度消耗优化**——都做成了自动化兜底，让新手用户上手也不用折腾。

市面上不少多账号工具通过读取 OAuth `refresh_token`、后台定时轮询私有额度接口、无重启热切号或搭建反代网关来“实时查额度”，极易触发 `VALIDATION_REQUIRED` / `TOS_VIOLATION` 风控。AGY Switch 坚守 **100% 纯本地只读** 红线：

| 维度 | AGY Switch（纯本地零风控） | 常见云端轮询 / 热切 / 反代工具 |
|---|---|---|
| **OAuth Token 与云端接口** | **绝不读取 Token、绝不联网查额度** | 提取 `refresh_token` 并发轮询私有接口 |
| **配额与冷却估算** | 只读本地 `transcript.jsonl` 5h/7d 双窗口推算 | 依赖高频后台轮询刷新 |
| **账号环境隔离** | 独立实例目录、独立 `brain` / `installation_id`、1:1 浏览器 Profile | 共享环境或直接覆写登录态 |
| **切号前出口预检** | 纯本地只读 mihomo 连接，拦截 AI 域直连泄漏与跨节点分裂，**绝不自动换 IP** | 无出口检查或自动频繁跳 IP |
| **客户端形态** | macOS 原生 SwiftUI + AppKit（零 Electron、零第三方 Python 包） | Electron / 重型浏览器外壳 |

---

## 核心能力（v8.9.8）

### 1. 纯本地零风控与出口预检哨兵（v8.9.4 – v8.9.7）
- **切号前出口预检门禁**：`--cli-switch` 切号前自动只读本地 mihomo `/connections` 与 `/proxies`，发现 AI 认证域走 `DIRECT` 泄漏（`EGRESS_LEAK_BLOCKED`）或跨节点出口分裂（`EGRESS_SPLIT_BLOCKED`）立即拦截；彻底禁用静默自动换节点，严守「自动流程绝不跨 IP 跳变」铁律。
- **VPS + ISP 双通道实时预检与一键自愈**：运行体检页内置实时预检卡片，展示主出口组、原生 ISP / VPS / 直连并发水位与泄漏数，支持「一键自愈」（自动注入核心 AI/Google 规则与顶部 `UDP 443 QUIC REJECT`，绝不切换代理节点）。
- **浏览器多号隔离与一键新建干净 Profile**：支持 1:1 绑定独立浏览器 Profile，实时审计多号混登、DoH / QUIC 策略；「浏览器账号页」支持一键安全分配全新 `Profile N` 并自动绑定，杜绝串号与覆盖。
- **官方政策变动巡检**：定时监控 Google / Antigravity 官方政策与发布页变更并推送 macOS 原生通知（正文提取去噪，无 TUN 下自动走系统代理）。

### 2. 全池本地只读用量看板 & 跨号全文检索
- **用量与上下文健康度**：只读解析全账号池 `transcript.jsonl` 与 `conversation_summaries.db`（增量缓存 + 软链去重），展示真实 Token 吞吐、缓存命中率、短间隔异常掉缓存预警、等效 API 参考价（USD/CNY）、近 16 周活跃热力图与活跃会话 Context 进度条。
- **原生 FTS5 全池历史检索**：支持空格分隔多词 AND 检索全部隔离账号历史对话，自动去重并精准归属原账号，一键「复制上下文」「生成交接单」或「切到此号」。
- **三级配额来源降级**：`cockpit`（新鲜快照 <4h）→ `calibrated_local`（手动校准 + 本地轮次）→ `local_turns`（纯本地 5h/7d 保守估算），即使完全关闭第三方查额工具，接力策略依然全天候有效；自动精准识别 `AI Pro (G4)` 与 `FREE` 账号。

### 3. 跨家庭组智能接力 & 原生菜单栏控制台
- **跨家庭组智能选号**：自动识别 `A–F` 家庭组与独享状态；「一键跨组接力」遵循 **避开当前家庭组 → 独享组优先 → G4 优先 → 5h/7d 最空闲优先**，自动跳过异常/冷却观察期锁定账号。
- **顶部菜单栏 `⚡` 快捷控制台**：无需离开编码窗口，随时查看当前运行账号、`⌘R` 一键跨组接力、指定满血号秒切或一键生成交接单。
- **交接中心 & 18 项运行体检**：自动提取最新会话 + `git status` 生成 `HANDOFF_AUTO.md`（保留最近 10 份 `.handoff_history/` 归档一键回溯）；内置 **18 项本地环境体检**（实例防冲突、启动器、Skills 软链、工作区、brain 隔离、浏览器多号混登、Clash 双通道与 QUIC 防漏等）。
- **Gemini App 多账号同步**：支持原生槽位切换、交接单自动续接与统一 MCP / Skills 资产同步。

---

## 命令行入口（`agys`）

命令行统一使用短名 **`agys`**（`bin/agys`），避免与生态中其他 `agy-switch` CLI 撞名：

```bash
bin/agys --cli-status                                  # 账号池状态与当前出口
bin/agys --cli-relay-plan                              # 接力决策计划（候选排名 + 理由）
bin/agys --cli-relay-plan --relay-strategy consume-first --relay-pool gemini
bin/agys --cli-relay-plan --relay-emergency            # 容灾模式：豁免滞回与切换冷却
bin/agys --cli-egress-health                           # VPS + ISP 出口与并发水位预检
bin/agys --cli-egress-heal                             # 规则自愈（补齐 AI 规则与 QUIC REJECT，绝不换节点）
bin/agys --cli-create-ego-profile <ACC_ID>             # 为指定账号分配干净浏览器 Profile 并 1:1 绑定
bin/agys --cli-powertools-status                         # 检测 Agy Powertools 安装与协同冲突状态
bin/agys --cli-powertools-install                        # 一键安装 Agy Powertools 并自动协同优化
bin/agys --cli-powertools-optimize [--clean-cache]       # 一键关闭冲突开关（可选清理非运行大缓存）
bin/agys --cli-doctor                                  # 18+ 项本地环境全量体检
```

### 推荐搭配：Agy Powertools（外层隔离 + 内层增强）

- **职责互补**：**AGY Switch** 负责外层多账号物理隔离、防风控切号、Clash 出口容灾与浏览器门禁；**[Agy Powertools](https://github.com/WhiteBr1ck/agy-powertools)** 运行在 Antigravity 窗口内部，提供中文界面、上下文拆解、缓存命中诊断、会话分支与右侧进度概览。
- **一键安装与协同优化**：可在客户端「关于 / 设置」页或终端执行 `bin/agys --cli-powertools-install` / `--cli-powertools-optimize`，自动关闭 Powertools 中会与 AGY Switch 冲突的 4 个开关（`multiAccount`、`autoSwitchAccount`、`proxyEnabled`、`macAutoRelaunch`），并将动画限频至 30 FPS。

### 接力策略引擎（`relay_strategy.py`）

| 策略 | 语义 | 适用场景 |
|---|---|---|
| `balanced`（默认） | 跨家庭组 → 独享组优先 → G4 优先 → 余量高者 | 日常手动接力 |
| `most-quota` | 余量权重拉满，跨组仅作轻惩罚 | 快速切到最满血账号 |
| `consume-first` | 优先用「24h 内即将重置且余量 ≥40%」的号 | 周配额快过期，避免浪费 |
| `rotate` | 越久未用越靠前，均匀轮换 | 降低单号高频暴露 |

内置三道纯本地防抖护栏（**零网络请求**）：
1. **滞回（hysteresis，默认 10%）**：目标账号必须明显更空闲才建议主动切换，防止两号来回乒乓。
2. **切换冷却（默认 300s）**：限制连续空切频率，避免短时间多号暴露。
3. **观察期锁定（Watch Lock）**：支持对刚解封或敏感账号加锁（如 48h），自动移出候选池。

---

## 目录结构

```text
agy-switch/
├── build.sh                    # 版本核验 + 174 项单测 + 图标生成 + 编译签名 + 安装重启
├── server.py                   # Python 3 标准库核心引擎（文件锁、跨组选号、出口预检、18 项体检）
├── relay_strategy.py           # 纯本地四策略接力决策与三级配额估算引擎
├── browser_guard.py            # 浏览器多号混登审计、DoH/QUIC 检查与一键新建干净 Profile
├── clash_ledger.py             # mihomo 纯本地连接审计、VPS+ISP 双通道体检与防漏统计
├── fleet_telemetry.py          # 全池只读用量聚合、热力图与跨端遥测快照
├── scripts/
│   ├── egress_guard.py         # 出口规则守护、QUIC REJECT 注入与官方政策变更巡检
│   └── check_version_consistency.py  # 多锚点版本号一致性门禁
├── macos/
│   ├── make_icon.swift         # CoreGraphics 1024px Liquid Glass 视网膜图标生成器
│   └── Sources/                # 模块化 SwiftUI + AppKit 原生客户端源码
│       ├── Models.swift        # 数据契约与单一真相版本号
│       ├── DesignSystem.swift  # 设计令牌、主题持久化与家庭组视觉映射
│       ├── SwitchStore.swift   # 串行 CLI 队列与状态编排
│       ├── DashboardHeroBento.swift  # 总览舱 Bento 卡片
│       ├── BrowserAccountsView.swift # 浏览器隔离矩阵与一键新建 Profile
│       ├── AnalyticsView.swift # 全池用量看板与 16 周热力图
│       ├── GeminiViews.swift   # Gemini App 多槽位与交接视图
│       ├── Components.swift    # 账号卡片、分组编辑器与通用组件
│       ├── Views.swift         # 主视图、交接中心与 18 项体检页
│       └── main.swift          # 主窗口与顶部 NSMenu 实时快捷菜单
├── antigravity-plugin/assets/logo.svg  # 同款 Liquid Glass 矢量 Logo
├── tests/                      # 174 项零副作用隔离单元测试
├── docs/ANTI_RISK_AND_ROADMAP.md       # 多号防风控铁律、踩坑复盘与路线图
└── CHANGELOG.md                # 完整版本演进记录
```

---

## 快速构建与测试

```bash
# 运行全部 174 项隔离单元测试（macOS Python 3.9+，零第三方依赖）
/usr/bin/python3 -m unittest discover -s tests -v

# 仅跑质量门禁与 Swift 零警告类型检查（不重新安装）
./build.sh --check-only

# 一键生成 Liquid Glass 图标、编译签名并安装到 /Applications/AGY Switch.app
./build.sh
```

完整风控复盘与设计规范见 [docs/ANTI_RISK_AND_ROADMAP.md](docs/ANTI_RISK_AND_ROADMAP.md) 与 [CHANGELOG.md](CHANGELOG.md)。

---

## 持续学习与开源生态参考（9 个项目）

AGY Switch 会持续跟踪开源社区的优秀项目与新版本升级，不断学习、叠加、迭代并保持更新；同时严守底线——**绝不做云端 OAuth 轮询、第三方反代或客户端插件注入**。

| 仓库 | 仅借鉴的纯本地零风控实践 |
| :--- | :--- |
| [farion1231/cc-switch](https://github.com/farion1231/cc-switch) | 活跃热力图下钻、轻量托盘交互、关于页与版本更新提醒体验 |
| [jlcodes99/cockpit-tools](https://github.com/jlcodes99/cockpit-tools) | 账号级独立代理思路、周配额更早重置优先与多入口路径记忆 |
| [lbjlaq/Antigravity-Manager](https://github.com/lbjlaq/Antigravity-Manager) | 5H / 7D 双时间透镜与精确进程收敛退出编排 |
| [pingdotgg/t3code](https://github.com/pingdotgg/t3code) | Git Worktree 隔离与跨会话交接单（HANDOFF）接力联动 |
| [steipete/CodexBar](https://github.com/steipete/CodexBar) | macOS 原生菜单栏状态胶囊与零登录本地用量监控标杆 |
| [ryoppippi/ccusage](https://github.com/ryoppippi/ccusage) | 极轻量本地只读 CLI / Statusline 用量统计思路 |
| [BoyGR/antigravity-account-switcher](https://github.com/BoyGR/antigravity-account-switcher) | 聚合配额耗尽通知与一键切换最佳可用号体验 |
| [mttpla/aiusagebar](https://github.com/mttpla/aiusagebar) | 按套餐类型自适应展示 5h / 7d 窗口行 |
| [Duoasa/Liquid-Glass-Design-Spec](https://github.com/Duoasa/Liquid-Glass-Design-Spec) | macOS 26+ 原生 Liquid Glass 光学规范、色板与四态无障碍降级 |

> ⭐ **如果 AGY Switch 帮到了你，欢迎在右上角点个 Star，这对开源项目持续维护意义重大！**
