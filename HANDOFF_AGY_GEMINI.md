# HANDOFF — AGY Switch + Gemini App 双端协同与账号池（2026-12-09 18:39）

- **工作目录**：`/Users/tom/Desktop/workspace/agy-switch`
- **当前运行账号**：`6-tomyi0705`（`tomyi0705@gmail.com`，5h **100%** / Weekly **100%** 双满血主力，PID `96801`）
- **当前网络节点**：`US 美国02 CN2 [x1]`（`179.255.132.251`，1x 省流；1.5x 住宅节点仅作急救/验证用）

## 一、今日已完成项与账号池最新实况（Cockpit `18:23` 5h/Weekly 双维度实测）
1. **AGY Switch v8.0.0 升级并同步部署**：
   - 单测 **79/79 PASS**，`./build.sh` 0 错误 0 警告，`/Applications/AGY Switch.app` 已同步重启（含 Cockpit SQLite 同步 + Gemini MCP/目录书签同步）。
2. **全池账号最新状态（8 PRO + 1 FREE，按接力优先级排序）**：
   - **① 首选满血主力**：`6-tomyi0705`（5h **100%** / Weekly **100%**，全池最满）。
   - **② 次选主力**：`5-tomyi0703`（5h **100%** / Weekly **47%**）、`9-busmusbrw`（5h **100%** 已重置 / Weekly **32%**）。
   - **③ 5h 已满但周额见底（应急用）**：`3-rewihbhsuh`（5h **100%** / Weekly **19%**）、`0/7-tomyi0702`（5h **98%** / Weekly **14%**，重复槽位）。
   - **④ 5h 冷却中（今晚上线）**：`1-suyhghsum`（当前，5h **14%** / Weekly **78%**，3h52m 后满血回主力）、`8-tomyi0701`（5h **0%** / Weekly **26%**，2h32m 后恢复）、`10-sutftdywy`（5h **5%** / Weekly **11%**，1h05m 后恢复）。
   - **⑤ FREE 免费号**：`4-djgarbage77`（暂无 PRO 配额数据）。
3. **Gemini macOS App（`com.google.GeminiMacOS`）零勾目录穿透实测通过**：
   - 主库 `~/Library/Application Support/com.google.GeminiMacOS/Data/custom-local-mcp-servers.store` 已写入两个全局本地 MCP：
     - `desktop-commander` → `/opt/homebrew/lib/node_modules/@wonderwhy-er/desktop-commander/dist/index.js`
     - `agy-fast` → `/Users/tom/.gemini/config/plugins/agy-fast/dist/mcp-server.mjs`
   - 实测在 Gemini 主窗口（无需勾选那 9 个文件夹）通过 `desktop-commander` 直接跑通 `orca --version`（`1.4.296`）并列出 3TB `/Volumes/100.124.49.41` 全部 30 个一级目录。
4. **Meta Muse 规则实锤**：
   - 空白新 Facebook / IG 过不了 `muse.ai` 年龄验证（`@suyhghsum2026` 因昨天新号高频自动化 + 5sim 虚拟号被永久停用）。后续冲 Muse 走 **`Use a credit card`** 预授权或半年以上老 IG 号，不再养空白新号。

## 二、下个新对话直接续做的待办（零 Google 风控前提）
1. ~~AGY Switch 槽位命名与交接单防覆盖收口~~（已于 12-09 21:40 全部落地并推送至 `origin/main` 最新 commit `057ee95`）：
   - `adce0b9`：分项目交接单 `.handoff_projects/<slug>_*.md` + `.handoff_history/` 覆写前归档、`pick_best_candidates` 跳过 `duplicate_of` 重复槽位（`7-tomyi0702` 已排除推荐）+ UI 撞车提醒、回写 `agy-sync-armor` 条件钩子；
   - `057ee95`：按 `account_config` 精准过滤 Gemini 原生在册槽位（`user1`=`djgarbage77` FREE、`user2`=`sutftdywyalkshdhsa` PRO、`user5`=`busmusbrw` PRO 正在使用），菜单栏直显邮箱，面板新增「尚未接入 Gemini App（6 个 PRO）」对照卡片；单测 **82/82 PASS**，`./build.sh` 0 错 0 警并已重启 `/Applications/AGY Switch.app`。
   - **Gemini App 精选技能库已建好**：`/Users/tom/.gemini/gemini_app_skills`（12 个本地主力 Skill 软链 + 5 个 Google 官方 `google-gemini/gemini-skills`），`/Users/tom/.gemini/GEMINI.md` 已追加降弹窗与分项目防覆盖规则。
2. **（按需）Muse 首号闭环**：在 Codex App Dot 右侧 `Confirm your age` 点 `Use a credit card` 完成验证进入 Muse 主工作区。
