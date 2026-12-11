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
   - **会话与视图升级**（`4430b70` / `791543f` / `6b547ee`）：`main` 曾展示为 `1-busmusbrw`（`v7.9.1` 已改为 `0-busmusbrw` 以消除与 `1-suyhghsum` 序号撞车）；总览页拆分为 **「待轮换 · 可立即接力」** 与 **「已用 · 休息 / 冷却中」** 双区隔，高亮展示 `用过 HH:MM → 退出 HH:MM · 用时 XhYm`，支持右键一键调配；内置每日 09:30 `--cli-doctor` 自动巡检。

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

---

## 八、2026-12-06 实战故障自检手册（v7.9.0 → v7.9.1）

### 1. 6 大高频问题 → 根因 → 自检方法 → 解决/已落地防线

| 现象 | 根因 | 自检方法 | 解决 / 已落地防线 |
| --- | --- | --- | --- |
| 哨兵报「受限/不可达」但节点有延迟 | 命中 `DIRTY_EXIT_IPS` 黑名单（`38.114.92.97` / `142.252.100.67` / `142.252.100.108`） | 看哨兵弹窗「出口 IP / 地区」右侧标签是否为 `风控脏IP` | 严禁使用脏 IP；`v7.9.0` 已在弹窗直接显示 `error_message` 拦截原因 |
| 机场显示可用但反重力卡死/用不了 | `CNIX 2.4TB` 21 个美区节点全撞 `142.252.100.67`（EGIHosting 机房 IP + 760–1358ms 丢包） | 用 `probe_cnix_clean.py` 实测出口 IP 与延迟 | 已将该 IP 加入 `DIRTY_EXIT_IPS`；切回 `BiuBiu` 双源分流或独享 VPS 过渡 |
| BiuBiu 30G 用完且冷连接偶发报红 | 住宅流量耗尽；VPS Hysteria2 首次 TLS 握手约 `5.5s`，超过旧版 `4.5s` 超时 | `probe_network_quality` 实测延迟与 `ip_type_label` | 临时走 `VPS-美国-LA-Hysteria2`（`107.150.27.20`，`独享VPS(过渡)`），超时放宽至 `8.0s`；固定 1–2 号，BiuBiu 重置后点回 `US 美国08 CenturyLink` |
| 顶栏误报橙色横幅 `main · 误绑 xxx` | `detect_running_instance()` 只扫命令行参数，未读隔离进程 `HOME` 环境变量 | 运行 `ps eww -p <pid> \| tr ' ' '\n' \| grep '^HOME='` | `v7.9.1` 已在 `detect_running_instance()` 读取 `ps eww` 环境变量 `HOME`，彻底根治误判 |
| 9 账号序号撞车、列表乱序、按钮被压扁 | `main` 与 `1-suyhghsum` 同为 `1-`；列表按 `hasGemini4` 劈成两段；列表行按钮未锁宽 | 打开账号池列表视图检查序号顺序与右侧按钮文字 | `v7.9.1` 将 `main` 改为 `0-busmusbrw`，列表严格自然序号升序（`0→1→3→4→5→6→7→8→10`），按钮加 `.fixedSize` |
| 点击切号没有生效 | 当前窗口处于活跃 Agent 回合，被「活跃对话保护」拦截防打断 | 查 `~/.agy-switch/state.json` 的 `switch_history` 与 `agy-who` | 等当前对话回合结束后再切号，不强杀正在生成的任务 |

### 2. 1 分钟一键自检命令清单

```bash
# 1. 全池 15 项防风控深度体检
HOME=/Users/tom /usr/bin/python3 /Users/tom/Desktop/workspace/agy-switch/server.py --cli-doctor

# 2. 核对终端作用域、桌面端运行实例与当前代理节点
HOME=/Users/tom /Users/tom/Desktop/workspace/agy-switch/bin/agy-who

# 3. 核验运行中 Antigravity 进程的真实 HOME 隔离目录
for p in $(pgrep -f "Antigravity.app/Contents/MacOS/Antigravity"); do echo "PID $p:"; ps eww -p "$p" | tr ' ' '\n' | grep '^HOME='; done

# 4. 核验当前 Clash 出口 IP 与 Antigravity 连通性
curl -sS -m 8 -x http://127.0.0.1:7897 https://ipinfo.io/json
```

---

## 九、2026-12-06 四大对标开源项目最新 Release 学习与下一阶段迭代清单

| 对标项目 & 最新版本 | 值得借鉴（纯本地零风控） | 坚决拒绝（高危雷区） |
| --- | --- | --- |
| `farion1231/cc-switch` (`v4.0.48`, 2026-12-04) | **代理离线容错区分**：区分 Clash 未运行/端口未监听与远端节点超时，避免代理退出后误判全红 | 应用内 OAuth 托管 / 反向代理路由 |
| `jlcodes99/cockpit-tools` (`v1.5.9`, 2026-12-05) | **切号/启动前出口国家与代理硬检查**；**总览常用功能模块可按需开关** | 后台静默刷新配额、OAuth 集中托管 |
| `lbjlaq/Antigravity-Manager` (`v5.0.5`, 2026-12-03) | **macOS Keychain 防静默弹窗加固**；单行工具栏对齐与自适应进度条打磨 | `TextScheduler` 多号并发/RPM 反代网关 |
| `pingdotgg/t3code` (`v0.1.14`, 2026-12-05) | **自然数字排序**（`v7.9.1` 已落地）；**交接中心多 Worktree 状态联动与归档预览** | 非多号防风控隔离架构 |

### 下一阶段迭代路线图（P0 → P2）
1. **P0 · 切号前置出口守卫 & 代理离线识别**（借鉴 `cockpit-tools v1.5.9` + `cc-switch v4.0.48`）：切号/启动前自动校验当前出口国家、是否命中 `DIRTY_EXIT_IPS`、以及 Clash 端口是否存活，区分「Clash 未启动」与「节点超时」。
2. **P1 · 总览模块按需折叠与 Keychain 静默加固**（借鉴 `cockpit-tools v1.5.9` + `Antigravity-Manager v5.0.5`）：支持在通用设置开关总览卡片模块，排查隔离实例 Keychain 弹窗提示。
3. **P2 · 交接中心 Worktree 联动增强**（借鉴 `t3code v0.1.14`）：在交接中心展示各 Worktree 分支状态与最近交接归档预览。

---

## 10. 24×7 零风控监控体系（v7.9.2 + VPS Gatus）
- **VPS `Gatus`（`http://100.94.96.1:8088`）**：新增 2 条 30 分钟低频匿名探针（无 Cookie/Token）：`Google Auth 匿名连通 (204)` 与 `Antigravity 通道匿名连通 (200)`，M5 零常驻进程开销。
- **匿名挑战检测（`probe_network_quality`）**：识别 `HTTP 429`/`403` 与 `sorry.google.com` 重定向，命中即拦截启动。
- **本地日志被动风控雷达（`scan_instance_risk_signals`）**：`--cli-doctor` 第 16 项只读扫描当前实例近 30 分钟日志末尾，零网络请求捕获 `invalid_grant` / `PERMISSION_DENIED` / `account_suspended` / `sorry.google.com`。
- **VPS 单出口 24h 账号数护盾（`check_vps_shared_ip_cap`）**：独享 VPS 过渡期 24h 内已用 ≥2 个账号时，切第 3 个新号前弹窗提醒（支持「仍要强制启动」）。

## 11. 2026-12-12 出口容灾三级制与防关联漂移铁律（当日基线，链路已于同日升级，见第 12 节）

> **状态说明（务必先读）**：本节记录的是当日上午的三级制结论，**链路表已于同日升级为第 12 节的四级容灾**。本节保留下来的价值是「防关联漂移铁律」与「Google 官方口径」，**配置时请以第 12.2 节的链路表为准**。下表已同步修正为升级后语义，避免下游按旧表误配。


**背景**：biubiu 美区节点仅走 38.55.99.192:2096 单端口，实测被中间设备间歇性 RST（一波一波发作）。此前美区全灭时 AI 全落 VPS 机房 IP，长期有机房 IP 风控隐患。

**Google 官方口径（2026-11-29 官方博客）**：账号级封禁查的是盗号/滥用信号，与 Gemini/Antigravity 用哪国节点无关；违反服务政策只封该服务且先警告，账号数据不删、短信验证可恢复。→「美区账号 + 香港出口」本身不是封号因子。

**社区风控实测（2026-12 批量封号复盘）**：真正触发因子 = 登录 IP 国家频繁横跳、公共/共享廉价 IP、指纹重复、支付异常、滥用调用。独享住宅 IP + 单账号单设备不沾。

**唯一真风险 = 账号关联地区漂移**：Google 按近一年常用登录地自动调整账号关联地区，频繁跨国切换或长期固定他国 IP 会触发「账户关联地区被修改」；关联漂到香港会殃及 ChatGPT（OpenAI 不支持香港）与支付资料。官方论坛有账号因多次改区被持续标记的实锤案例。

**生效规则（写入 AGENTS.md 硬红线 #4 与 clash_ledger 体检第 18 项）**：

| 通道 | 容灾链路（升级后） | 说明 |
|---|---|---|
| ChatGPT / Codex | 美区住宅 → CNIX美国×8 | OpenAI 不支持香港，禁配港节点；**VPS 已剔除**（OpenAI 对 HostPapa 机房 IP 稳定重置 TLS，见 12.1） |
| Gemini / Antigravity | 美区住宅 → CNIX美国 → 香港家宽 → VPS | ♻️ 美港自动组四级；香港与 VPS 仅容灾兜底 |
| 下载/大流量 | VPS（📦 组）→ CNIX | 永不占 biubiu 30GB 共享额度 |

- **美国住宅是唯一主锚点**：保证大部分在线时长在美国出口，压住账号关联地区。
- **香港只许做兜底梯队**：2096 被掐期间临时接管 Google AI 属合法容灾；严禁在「美港自动」手动长期固定香港节点。
- **告警分级**（clash_ledger.audit_clash_dual_channel_health）：美港自动落香港 → warn（预期降级）；落 VPS → error（住宅梯队全灭，立即处理）；BiuBiu 落非美区非 VPS → warn。
- **落地实现**：清洗订阅脚本 `sG3asWH5EQOT.js`（港节点从订阅动态提取，参数随刷新自动更新）；实测三服务（ChatGPT/Gemini/Antigravity）在美区全灭窗口期零中断。

**遗留根治项**：2096 单端口抗干扰差，唯一根治是 biubiu 官方为美区更换端口（已建议联系客服）；若香港接管时长占比持续上升，应增加第二条美国住宅线路。

## 12. 2026-12-12 四级容灾升级：CNIX 梯队 + OpenAI 对 VPS 的敌意实测（当前生效基线）

### 12.1 当日实测结论

| 项 | 结论 | 证据 |
|---|---|---|
| biubiu 美区(2096) | 僵尸化：TLS 握手拖到 6s、间歇 RST，测速时活时死 | mihomo 全组测速 6000ms 边缘值 ↔ 真实流量 SSL_ERROR_SYSCALL |
| OpenAI 对 VPS 机房 IP | **稳定重置 TLS**（非间歇），ChatGPT 链彻底禁配 VPS | 经 VPS chatgpt.com 8/8 全灭（200 一次为旧连接残留）；Google 系同 IP 全 200 |
| CNIX 出口跑 ChatGPT | 完全可用 | sing-box 直测 5/5 + mihomo 强制单节点 12/12 全 200 |
| CNIX 美区节点稳定性 | 22 个 anytls 节点 8 轮实测 21 个 ≥7/8 通过 | `us01.accuhearts.com`（名「美国」）0/8 全灭淘汰；优选 = 5 个「IPv6双栈 Gemini」标注 + 3 个低抖动备用（E06/E20/E12） |

### 12.2 容灾链路（升级后，写入 AGENTS.md 硬红线 #4）

| 通道 | 容灾链路 | 分组 | 说明 |
|---|---|---|---|
| ChatGPT / Codex | 美区住宅 → CNIX美国×8 | ♻️ 美区自动 (url-test) | **VPS 彻底剔除**（OpenAI 敌意）；OpenAI 不支持香港，禁配港节点 |
| Gemini / Antigravity | 美区住宅 → 香港家宽 → CNIX美国×8 → VPS | ♻️ 美港自动 (url-test) | Google 系对 VPS 无敌意，VPS 保留为最后梯队 |
| 下载/大流量 | VPS + CNIX | 📦 组 (fallback) | 永不占 biubiu 30GB 共享额度 |

### 12.3 自动组语义铁律（定稿）：fallback + timeout 2000，禁用 url-test

- **url-test 按「延迟最低」选节点是反模式**：VPS(184ms) 略快于 CNIX(190~280ms) 时会抢走出口，Google agent 长连接跑在机房 IP 上被终止（Agent execution terminated）——梯队必须按「住宅优先」而非延迟。
- **fallback 按顺序取第一个活节点 = 梯队优先级语义**；biubiu 僵尸节点 TLS 握手 6s 过不了 `timeout: 2000` 测速线，不会横跳（2026-12-12 双向实测）。
- 重新激活订阅后有约 1 个检测周期的收敛期，期间须清空旧连接（`DELETE /connections`）再验收，否则 URLTest 时代的残留链路会误导判断。

### 12.4 规则面增补

- 国内直连补齐 `weibo.com / weibo.cn / sinaimg.cn`（此前漏到兜底组）。
- 运行时规则分布（274 条）：AI 分流 19 → 美港自动；国内直连 122（含 GeoIP CN）；下载组 101；MATCH → 下载组。

### 12.5 告警分级（clash_ledger.audit_clash_dual_channel_health v2）

| 落点 | 美区自动(ChatGPT) | 美港自动(Gemini) |
|---|---|---|
| 美区住宅 | ok（主锚点） | ok（主锚点） |
| 香港家宽 | —（ChatGPT 禁港） | warn（预期降级，防漂移提示） |
| CNIX 机房 IP | warn（预期降级） | warn（预期降级） |
| VPS | **error**（链路配错，OpenAI 必拒） | **error**（住宅+CNIX 全灭） |
