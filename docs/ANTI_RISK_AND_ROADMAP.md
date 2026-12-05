# Antigravity 多号防风控铁律与 AGY Switch 迭代路线图

> 沉淀自 2026-12-04 实战复盘 + GitHub 社区（`VALIDATION_REQUIRED` / `TOS_VIOLATION` / macOS TUN）经验，作为 `agy-switch` 后续迭代的硬基线。

---

## 一、导致封控 / 验证的 4 个实测根因（已全部封死）

| 序号 | 根因 | 表现 | 已落地防线 |
| --- | --- | --- | --- |
| 1 | **脏 IP + 假多节点真单 IP** | 15 个美区节点全撞脏 IP `38.114.92.97`；5 个 Gemini 节点共用机房 IP `142.252.100.108` | Clash 清洗为 5 个干净美区节点；`server.py` v7.5.0 新增 `DIRTY_EXIT_IPS` 硬拦截 |
| 2 | **三地 IP 分裂 + 浏览器 DoH 偷渡** | Google 登录/资源/静态资源走不同国家节点，叠加 Tabbit 强制 `cloudflare-dns.com` | Clash 合并为唯一分组 `🚀 节点选择` + 屏蔽 QUIC (`UDP 443 REJECT`)；3 个浏览器全部 `DnsOverHttpsMode=off` |
| 3 | **Cockpit Tools 后台并发刷号 + 串号** | 每小时用旧版 UA (`antigravity/2.25.0`) 同 IP 并发刷 10 号，且与 AGY Switch 互相覆盖登录目录 | Cockpit Tools 全部 20 项 `*_auto_refresh_minutes = -1`、关闭托盘/WS/注入；`server.py` 新增 `cockpit_running` / `cockpit_auto_refresh_on` 哨兵 |
| 4 | **多号同窗（`/u/4/`）+ 未关付款资料** | 普通浏览器同时登 5 个 Gmail 触发真人活体自拍；代充未关 `pay.google.com` 报绑卡失败 | 强制单号单浏览器 / 无痕隔离；全部 7 个健康号退出家庭组转为完全独立号 |

---

## 二、为什么唯独不做「自动刷新额度」？（零风控安全红线）

- **高危根因**：自动刷新额度必须读取各账号 OAuth Token 并在后台轮询 Google / Antigravity 配额接口；同一出口 IP + 同一设备指纹在短时间内并发刷多个账号（例如 Cockpit Tools 用旧版 UA `antigravity/2.25.0` 定时轮询 10 号），会被 Google 风控判定为批量养号或非官方脚本，直接触发 `VALIDATION_REQUIRED` 或 `TOS_VIOLATION` 封控。
- **AGY Switch 的硬边界**：坚守 **100% 本地只读边界**——绝不碰 OAuth Token、绝不后台轮询 Google 配额接口，改用本地只读统计（5h/7d 轮次、Token 吞吐）+ 人工按需校准/静态快照；宁可少一个自动刷新按钮，也不拿账号池冒险。

---

## 三、GitHub 社区防风控铁律（长期遵守）

1. **严禁运行第三方反代/老旧封装**：绝不开 `Antigravity Tools`、`CLIProxyAPI` 等带非官方 UA 的反代网关；仅使用官方签名 `/Applications/Antigravity.app`（`EQHXZ8M8AV`）。
2. **严格单入口切号**：100% 只用 **AGY Switch** 切号（1 个隔离目录 = 1 个固定邮箱 + 1 个唯一 `installation_id` / `pb_uuid`），绝不在 Cockpit Tools 点切号。
3. **遇 403 立刻物理隔离**：一旦出现 `VALIDATION_REQUIRED` 或 `TOS_VIOLATION`，立刻移出活跃池与 Cockpit Tools，冷静 24h+ 后再走住宅 IP 单独登录；`TOS_VIOLATION` 仅提交一次官方申诉，不重复轰炸。
4. **验证 / 充值必走独立环境**：必须开全新无痕窗口或 1 对 1 隔离浏览器，关闭浏览器自带安全 DNS（DoH），且先在 `pay.google.com` 关闭旧付款资料。

---

## 四、已踩工程坑与解决记录（v7.4.0 → v7.5.2+）

- **v7.4.0** (`8a0408c`)：`main` 主号追加 `--remote-debugging-port=9229` 自动注入中文、全池 `Orchestrator/Executor` 统一同步（`sync_orchestrator_model_settings`）、移除 221 个冗余 `~/.agents/skills`。
- **v7.5.0** (`c59f433`)：`DIRTY_EXIT_IPS` 脏 IP 硬拦截 + Cockpit Tools 冲突/轮询哨兵。
- **v7.5.1** (`3706850`)：账号池「运行中 → 主号 → G4 可用 → Flash 可用 → 冷却」置顶排序、`可用` 强视觉区分、总览 Bento「智能接力候选池」、`ViewThatFits` 响应式防重叠工具栏。
- **v7.5.2** (`5b2e4ad`)：探测超时放宽至 `4.5s` 消除误报 `US 受限`、独立账号各自成池（不再误标 `共享·7号`）、无家庭组模式下自动显示 `首选接力`。
- **模型配置路径修复** (`5550c3d` / `9da97e9`)：修复 `sync_orchestrator_model_settings()` 写入 `.gemini/config/config.json -> userSettings` 并统一使用 `HOME` 常量，全池同步 `Gemini 4 Neon Medium (M533)` + `Gemini 4 Hydrogen Low (M527)` + `useAiCredits: false`。
- **Dock 双图标防误点修复** (`ed2b25b`)：隔离账号切号改由直接执行 `Contents/MacOS/launcher` 绕过 LaunchServices 写入 Recent Apps，并新增 `sync_dock_antigravity_icon()` 原地去重为单个 `/Applications/Antigravity.app`。
- **实战池隔离落地**：3 个风控号物理移入 `~/.antigravity_multi_instances_standby/`；9 个隔离 `.app` 启动器补齐 `"$@"` 透传工作区；7 个健康账号同步至 Gemini App。

---

- **v7.6.0**（已落地）：`--cli-doctor` 新增浏览器 DoH 防偷渡、Dock 单图标一致性、出口 IP 碰撞预警（24h 多号同 IP 检测）；用量看板统一 `B / M / K` 单位与热力图自适应裁剪空白周。

1. **P0 · 美国家宽 IP 分池绑定 & 真实出口碰撞检测**（待 BiuBiu 流量重置后落地）
   - 在 Clash 唯一分组纳管 6~8 个不同运营商的美国家宽节点（ATT / Verizon / COX / Frontier / WAVE / RCN）。
   - AGY Switch 为每个账号/组绑定独立节点时，实时探测并展示真实出口 IP，若两号共用同一出口或命中脏 IP 直接预警。
2. **P1 · 用量看板单位统一与热力图自适应**
   - 统一 `亿 / M` 单位格式，近 16 周热力图自动聚焦最近有数据的活跃周区间。
3. **P1 · Gemini App 原生多槽位直切**
   - 在 `Gemini App` 总览页直接展示 `native_slots`（`user1 / user2`）状态并支持一键切换与 7 号池同步状态校验。
4. **P2 · 定期防风控一键体检（`--cli-doctor` 扩展）**
   - 自动校验：3 个浏览器 `DnsOverHttpsMode == off`、Cockpit `auto_refresh_minutes == -1`、Clash 单组无 `URLTest`、10 实例 UUID 唯一性。


---

## 五、2026-12-05 全链路实战踩坑与配置基线（v7.6.1 → v7.6.4）

1. **AGY Switch + Cockpit Tools 9 号协同红线**：
   - 先在 **AGY Switch** 建立并隔离独立实例（`~/.antigravity_multi_instances/`），再按需把对应邮箱加进 **Cockpit Tools** 仅作手动刷新额度缓存使用。
   - **严禁在 Cockpit Tools 点切号/启动客户端**；关闭所有后台自动刷新（`*_auto_refresh_minutes = -1`），手动刷完额度立刻 `Cmd + Q` 退出 Cockpit Tools。
2. **Clash Verge 防风控硬规范（Mac & Windows 通用）**：
   - **统一清洗脚本**：仅保留 `🚀 节点选择` 单一策略组与 6 个干净美区节点，强制注入 `AND,((NETWORK,UDP),(DST-PORT,443)),REJECT` 屏蔽 QUIC 漏流量，同时保留国内高频服务（微信/腾讯/百度/字节/Apple）直连。
   - **避开假美区节点**：部分标注「美国东部」的节点实际出口落在加拿大 OVH 机房（`148.113.144.107`），切勿用于 Google 鉴权或敏感账号；同时注意多入口可能共用同一机房落地 IP（`142.252.100.108`），避免同 IP 并发切号。
   - **Windows 服务模式兜底**：若 `clash_verge_service` 报 `code 1001` 导致核心无法拉起，停用服务改用原生 Sidecar 模式即可稳定监听 `7897`。
3. **浏览器与多端隔离规范**：
   - **Mac + Windows 全浏览器锁死**：Chrome / Edge / Tabbit / ego lite 统一写入 `DnsOverHttpsMode = off` 与 `QuicAllowed = 0`。
   - **独立 Profile 对应**：`ego lite` 精简为 10 个独立 Profile 按编号对应，不保留重复旧壳；macOS 与 Windows 加密机制不同（钥匙串 vs DPAPI），绝不跨系统强搬 Cookie，避免触发 Session 劫持风控。
4. **第三方体验卡 / 代充防风控红线**：
   - Google 按账号 UID 记录试用与家庭组资格，历史领过试用或 24 小时内高频绑卡失败会锁定支付通道并触发严重安全警报；若提交过密码/备用码，事后务必立即修改登录密码并刷新 8 位备用码。
5. **v7.6.1 → v7.6.4 已落地工程修复**：
   - **工作区与左侧栏同步**（`7497af9` / `29f7d2c`）：切号自动同步 `.gemini/config/projects/*.json`（保留独立 sidecar）及 `app_storage.json` 的 `projectsGroupBy="project"` 与 `projectsOrder`。
   - **会话与视图升级**（`4430b70` / `791543f` / `6b547ee`）：`main` 统一展示为 `1-busmusbrw`；总览页拆分为 **「待轮换 · 可立即接力」** 与 **「已用 · 休息 / 冷却中」** 双区隔，高亮展示 `用过 HH:MM → 退出 HH:MM · 用时 XhYm`，支持右键一键调配；内置每日 09:30 `--cli-doctor` 自动巡检。

---

## 六、坚决不学的 Cockpit 高危雷区与全场景防风控红线

1. **坚决不学的 3 个 Cockpit 高危功能（已纳入 `--cli-doctor` 自动扫描拦截）**：
   - **无重启热切号（`antigravity_dual_switch_no_restart_enabled`）**：热覆盖运行中客户端的登录态，极易串号或损坏 `state.vscdb`。
   - **定时 / 启动自动唤醒（`antigravity_startup_wakeup_enabled`）**：脚本批量给休眠号发假请求，属于典型非人类自动化特征，极易触发自拍验证。
   - **桌面额度胶囊注入（`antigravity_desktop_quota_capsule_enabled`）**：向官方签名客户端注入代码，破坏官方原版签名隔离。
2. **多账号、多地区与多端全场景防风控红线**：
   - **禁止短时高频连切**：不要 10 分钟内连续空切多个号，按实际工作消耗节奏轮换。
   - **地区与家庭组统一**：全池走独立号（不碰收紧后的家庭组）；切换前确保节点出口与账号归属区一致，避开假美区节点与脏 IP。
   - **浏览器与跨端隔离**：Mac + Windows 全浏览器锁死 `DnsOverHttpsMode = off` + `QuicAllowed = 0`；不跨系统强搬 Cookie；第三方体验卡勿在 24h 内反复绑卡，用后必改密码与备用码。

---

## 七、四大参考开源项目跟踪边界（每周日 10:00 自动巡检）

| 仓库 | 仅借鉴（纯本地零风控） | 坚决拒绝（高危雷区） |
| --- | --- | --- |
| `farion1231/cc-switch` | 热力图单日下钻、纯托盘轻量模式、本地加密备份 | OAuth 反向代理 |
| `jlcodes99/cockpit-tools` | 账号级独立代理绑定、Desktop/IDE/CLI 多入口路径记忆 | 热切号、启动唤醒、桌面胶囊注入、后台刷额度 |
| `lbjlaq/Antigravity-Manager` | 5H/7D 双视角透镜、按 `--user-data-dir` 精确进程收敛 | 多协议反代网关、自动轮询/油门模式 |
| `pingdotgg/t3code` | 交接中心联动 Git Worktree 分支状态、跨线程交接 | 非多号防风控隔离架构 |
