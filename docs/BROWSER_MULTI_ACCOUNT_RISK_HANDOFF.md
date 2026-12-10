# 浏览器多号混登风控复盘与 AGY Switch 改造需求说明

> 记录时间：2026-12-10  
> 关联账号：`6-tomyi0705`（`tomyi0705@gmail.com`）  
> 用途：交接给专门负责 `agy-switch` 开发的项目/会话，用于补齐浏览器侧防风控缺口。

---

## 一、问题现象与实测事实

1. **现象**：2026-12-09 晚至 2026-12-10 早，`tomyi0705@gmail.com` 连续 2 次触发 Google 扫码 / 人机验证；在 Ego 浏览器打开 `https://myaccount.google.com/u/9/security` 正常，但点击进入敏感页 `device-activity` 时立即弹出 **「验证身份 → 证明您不是自动程序」**（`recaptcha` 挑战）。
2. **账号本身状态**：Google 安全检查显示「让您的账号安全无虞，没有给出任何操作建议」，无封禁或被盗告警；两步验证、2 个通行密钥、身份验证器、Google 提示、辅助手机、辅助邮箱、备用验证码（10 个可用）均正常。
3. **`agy-switch --cli-doctor` 实测（16/16 全绿）**：
   - 无第三方反代进程或残留目录，Antigravity.app 官方签名完整（`EQHXZ8M8AV`）
   - Cockpit Tools 轮询与高危开关全关，切号频率平稳（`10m: 0 / 1h: 0 / 24h: 0`）
   - Chrome / Tabbit / ego lite 均已关闭 DoH（`DnsOverHttpsMode = off`）
   - 出口 IP 干净（`179.255.132.251`，US Los Angeles），无 24h 出口 IP 碰撞，本地日志无异常信号

---

## 二、根因定位（`agy-switch` 当前防线唯一漏网缺口）

`agy-switch` 已完整封死 **Antigravity 客户端、代理节点、DoH、Cockpit** 侧风控，但**未覆盖浏览器侧的多号混登**：

1. **Ego 默认 Profile 严重混登**：
   - Ego 现有 10 个 Profile（`Profile 12` `榨男-主力`、`tomyi-1`、`tomyi-2`、`tang-1/2/3`、`1-busmusbrw`、`3-rewihbhsuh`、`10-sutftdywy`、`1-suyhghsum`）。
   - 但默认 Profile `榨男-主力`（`Profile 12`）内同时混登了 **10 个 Google 账号**（`authuser=0` 到 `authuser=9`，`tomyi0705` 排在第 10 个），共享同一浏览器指纹与出口 IP。
2. **叠加短期敏感安全操作（48h 高敏观察期）**：
   - `12-09 16:02`：使用备用验证码在新设备 `24129PN74G` 上登录
   - `12-09 16:29`：在 Mac OS 上重新生成备用验证码
   - `12-10 01:25`：在 Mac OS 上产生新的登录活动
3. **活跃设备会话偏多**：共 8 个会话（仅 Mac 就有 5 个会话），且账号开启了「通行密钥 + 尽可能跳过密码输入步骤」，二次核验时优先拉起扫码流程。

---

## 三、给 `agy-switch` 开发项目的 3 项改造需求

> 坚守既有红线：100% 本地只读边界，不引入任何第三方 OAuth 反代网关或后台自动刷额度。

### 需求 1：`--cli-doctor` 新增第 17 项「浏览器多号混登哨兵」
- **目标**：只读检测 Ego / Tabbit / Chrome 的 Profile 隔离合规性。
- **检测逻辑**：
  - 检查每个活跃反重力账号是否已绑定专属 Ego Profile（1 对 1，禁止共用 `榨男-主力` 等混登壳）。
  - 如检测到单一 Profile 关联或登录多个 Google 账号（或仍存在 `authuser > 0` 混登风险配置），在 `--cli-doctor` 输出 `warn` / `risk` 并指明具体 Profile 名称与整改建议。

### 需求 2：新增独立模块「浏览器账号管理」（3 浏览器分工 + 一键拉起防呆）
- **目标**：彻底不用人脑记“哪个号在哪个浏览器/哪个 Profile”，避免手滑混登。
- **3 浏览器固定分工基线**：
  - **Google Chrome** → 专职日常主力 1 号：**`djgarbage@gmail.com`（DJ GARBAGE）**（永远只登这 1 个号，不混登）。
  - **Tabbit Browser** → 专职日常主力 2 号（如 `tomyi0701@gmail.com` 或 `tomyi0702@gmail.com`，由用户在界面指定，永远只登这 1 个号）。
  - **ego lite** → 专职其余反重力/AI 账号池（含 `6-tomyi0705`），10 个 Profile 严格 **1 Profile = 1 账号**，彻底废弃 `榨男-主力`（`Profile 12`）10 号混登。
- **界面与交互实现**：
  - 在 `agy-switch` 导航中单独设立 **「浏览器账号管理」** 视图，以卡片/列表清晰展示 **Chrome / Tabbit / ego lite** 各自绑定的 Google 账号、Profile 目录名、隔离状态（绿灯=单号独占 / 黄红灯=混登预警）与 DoH/QUIC 状态。
  - 在「浏览器账号管理」和各账号卡片上均提供 **「打开专属浏览器」** 按钮（及 CLI 快捷命令如 `agy-open <编号>`），自动按绑定关系拉起对应浏览器与 `--profile-directory="<Profile>"`，确保窗口内永远只有 `authuser=0` 单一账号。
  - 建议支持读取/显示 Ego Profile 名称并提示用户将 Profile 重命名为与账号编号一致（如 `6-tomyi0705`）以做视觉防呆。

### 需求 3：账号级「48h 高敏观察期」冷却锁
- **目标**：防止刚做过敏感安全操作（改密、重置备用码、新设备登录、触发扫码）的账号在观察期内继续高频切号或换节点。
- **交互与实现**：
  - 支持在 `agy-switch` 手动标记（或由本地日志/记录辅助提醒）某账号进入 **48 小时观察期**，期间展示冷却标识，切号或打开敏感页前弹出确认提醒。

---

## 四、人工配合事项（立即执行）

1. **未来 24–48 小时内保持静默**：`tomyi0705` 不再改密、不重置备用码、不频繁退登或切节点。
2. **拆分 `榨男-主力`**：观察期过后，将 `榨男-主力` 中多余的 9 个 Google 账号退出，严格落实 **10 个 Ego Profile = 10 个独立账号**（或 3 主力号分拆至 Chrome / Tabbit / Ego 独立 Profile）。
3. **清理多余 Mac 会话**：观察期过后进入 `myaccount.google.com/device-activity` 踢掉不用的旧 Mac 会话。
