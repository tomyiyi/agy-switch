<p align="center">
  <img src="antigravity-plugin/assets/logo.svg" width="112" height="112" alt="AGY Switch Liquid Glass Logo" />
</p>

<h1 align="center">AGY Switch</h1>

<p align="center">
  专为 <strong>macOS + Antigravity</strong> 打造的原生多账号隔离池管理与<strong>跨家庭组智能工作接力</strong>工具<br/>
  零第三方依赖（SwiftUI 原生桌面端 + Python 3 标准库后端）· 纯本地只读 · 严守零风控安全边界
</p>

<p align="center">
  <img src="https://img.shields.io/badge/version-v8.9.7-111827?style=flat-square" alt="Version" />
  <img src="https://img.shields.io/badge/platform-macOS%2014%2B-0071E3?style=flat-square" alt="Platform" />
  <img src="https://img.shields.io/badge/stack-SwiftUI%20%2B%20Python%203-10B981?style=flat-square" alt="Stack" />
  <img src="https://img.shields.io/badge/design-Liquid%20Glass-5C94FA?style=flat-square" alt="Liquid Glass" />
</p>

## 核心能力（v8.9.7）

- **全池本地只读用量看板 & 上下文健康度监控（零风控）**：
  - 只读解析全账号池 `transcript.jsonl` 与 `conversation_summaries.db`（带增量缓存与软链自动去重），展示真实 Token 吞吐、缓存命中率、短间隔异常掉缓存预警、等效 API 参考价（USD/CNY）、近 16 周活跃热力图、各账号排行及当前活跃会话的 Context 占用进度条。
- **跨账号全池历史对话全文检索（原生 FTS5）**：
  - 支持空格分隔多词 AND 检索全部隔离账号历史对话与标题，自动去重并精准归属原账号，一键「复制上下文」「生成交接单」或「切到此号」。
- **跨家庭组智能接力引擎**：
  - 自动识别 `A–F` 家庭组与独享状态；点击「一键跨组接力」自动遵循 **避开当前家庭组 → 独享组优先 → 5h/7d 最空闲优先**，自动跳过待二次验证/异常标记账号。
- **顶部菜单栏 `⚡` 原生快捷控制台**：
  - 无需切出编码窗口，点击菜单栏 `⚡` 即可查看当前运行账号、按 `⌘R` 一键跨组接力、指定满血号切换或一键生成交接单。
- **账号池（家庭组折叠 + 主子账号强视觉区分 + 三视图）**：
  - 按家庭组分区（支持折叠/展开），组内主账号自动置顶，采用 **顶部渐变色带 + 皇冠圆章 + 实心胶囊** 与成员子账号一眼区分；
  - 内置**结构化家庭组与角色编辑器**（免手敲标签语法），支持网格 / 紧凑 / 列表三视图切换与右键快捷菜单。
- **总览舱 & 交接中心 & 7 项运行体检**：
  - 首页支持多工作区一键下拉快切、最近接力轨迹展示与低余量通知提醒；
  - 交接中心自动提取最新会话 + `git status` 生成 `HANDOFF_AUTO.md`，内置 `.handoff_history/` 最近 10 份归档时间轴一键恢复；
  - 7 项本地环境体检（实例防冲突、启动器、Skills 软链、工作区、brain 日志隔离、家庭组与风控巡检、`agy-relay`）。
- **防风控哨兵与一键环境同步（v7.4 – v7.5.2+）**：
  - 脏出口 IP 硬拦截（`DIRTY_EXIT_IPS`）与 Cockpit Tools 冲突/后台轮询哨兵；
  - 全池 Orchestrator 模型统一同步（`--cli-sync-models`）与 Dock 单图标自动去重（`--cli-sync-dock`）；
  - Gemini App 多账号同步与智能接力候选池（支持无家庭组独立号各自成池与 `首选接力`）。

## 命令行入口与命名

命令行统一用短名 **`agys`**（`bin/agys`），不用 `agy-switch`：

- 生态里 `anglee0323/Antigravity-Tools-Lite` 的 CLI 命令名就是 `agy-switch`（`agy-switch quota`、`agy-switch current --target app|ide`），装到 PATH 上会撞名，`which agy-switch` 指向哪一方不确定。
- 产品名仍是 **AGY Switch**，只是可执行文件叫 `agys`。

```bash
bin/agys --cli-status                                  # 账号池状态
bin/agys --cli-relay-plan                              # 接力决策计划（候选排名 + 理由 + 是否建议切）
bin/agys --cli-relay-plan --relay-strategy consume-first --relay-pool gemini
bin/agys --cli-relay-plan --relay-emergency            # 容灾模式：豁免滞回与切换冷却
bin/agys --cli-doctor                                  # 本地环境体检
```

### 接力策略引擎（`relay_strategy.py`）

| 策略 | 语义 | 适用 |
|---|---|---|
| `balanced`（默认） | 跨家庭组 → 独享组优先 → G4 优先 → 余量高者 | 日常手动接力 |
| `most-quota` | 余量权重拉满，跨组仅作轻惩罚 | 想尽快拿到最多余额 |
| `consume-first` | 优先用「24h 内即将重置且余量 ≥40%」的号 | 周配额快过期，别浪费 |
| `rotate` | 越久未用越靠前，几乎不看余量 | 均匀分摊，避免总用同一个号 |

三个安全机制（**全部本地计算，零网络**）：

1. **滞回（hysteresis，默认 10 个百分点）**：主动切换时目标必须比当前明显更空闲，否则宁可不动，防止两个号来回乒乓。
2. **切换冷却（默认 300s）**：两次主动切换的最小间隔，避免短时间内连续暴露。
3. **未知即不动**：当前账号配额快照过期（>4h）时**不主动切换**。未知不等于耗尽，盲目切号会把「一次快照过期」变成一次真实的风控暴露；只有 `--relay-emergency`（当前账号确实报错）才允许切。

配额池按 **Gemini 池 / Claude 池** 分开判定（`--relay-pool gemini|claude|all`），同池多模型取最大已用值作保守估计。

## 安全边界与踩坑复盘

- **为什么唯独不做「自动刷新额度」？** 自动刷新额度需要读取 OAuth Token 并用同 IP / 同设备指纹并发轮询 Google 后端，极易触发 `VALIDATION_REQUIRED` / `TOS_VIOLATION` 封控。AGY Switch 坚守 **100% 本地只读边界**，绝不碰 Token 或后台刷接口。
- 完整 IP 冲突、DoH 偷渡、多号同窗等风控复盘与已解决工程坑见：[docs/ANTI_RISK_AND_ROADMAP.md](docs/ANTI_RISK_AND_ROADMAP.md)。

## 目录结构

```text
agy-switch/
├── build.sh                  # 一键生成视网膜图标、编译签名并安装到 /Applications
├── server.py                 # Python 3 标准库核心引擎（排他文件锁、跨组选号、安全切号、体检）
├── macos/
│   ├── make_icon.swift       # CoreGraphics 1024px 视网膜图标生成器
│   └── Sources/              # 模块化原生客户端源码
│       ├── Models.swift      # 数据契约与单一真相版本号
│       ├── DesignSystem.swift# 三层冷灰色板、主题持久化与家庭组视觉映射
│       ├── SwitchStore.swift # 串行 CLI 队列与状态编排
│       ├── Components.swift  # 账号卡片、紧凑卡、列表行与结构化分组编辑器
│       ├── Views.swift       # 六大业务页面视图
│       └── main.swift        # 主窗口与顶部 NSMenu 实时快捷菜单
├── tests/
│   └── test_server.py        # 零副作用隔离单元测试
├── AGENTS.md                 # 工程架构与 oil-dev 快测规范
├── docs/
│   └── ANTI_RISK_AND_ROADMAP.md  # 多号防风控铁律、踩坑复盘与路线图
└── CHANGELOG.md              # 版本演进记录
```

## 快速构建与测试

```bash
# 运行隔离单元测试
python3 -m unittest discover -s tests -v

# 一键构建并安装到 /Applications/AGY Switch.app
./build.sh
```
