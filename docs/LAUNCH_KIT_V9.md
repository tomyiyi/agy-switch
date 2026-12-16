# AGY Switch v9.0.0 — 开源首发宣发套件（Launch Kit）

## 一句话杀手级副标题（GitHub / V2EX / 掘金 / 阮一峰周刊）
> **零反代、零抽 Token 的原生 macOS 多账号物理隔离中枢——把 Antigravity 多号接力与 19 项防风控体检装进 Liquid Glass 仪表盘。**

## v9.0.0 核心发布亮点
1. **19 项本地防风控体检（新增第 19 项：第三方 CLI 白名单防逃逸守卫）**：
   - 新增纯第三方开发者 CLI（`GitHub CLI` / `Vercel CLI` / `Supabase CLI`）可选共享（Opt-in，默认全隔离），严格叶级软链 + `state.lock` 排他锁 + 已有配置原子备份迁移；
   - 第 19 项体检通过 `os.path.realpath()` 强校验硬黑名单（严禁软链 Google / Antigravity / Chromium / Keychain / `.ssh` / `.aws` / `.gitconfig` 及跨实例互链）。
2. **一键复制脱敏诊断报告**：体检页新增「脱敏报告」按钮，自动隐藏真实用户名、邮箱与绝对路径，一键导出 19 项体检 Markdown 便于开源 Issue 排障。
3. **坚持防风控零红线**：100% 纯本地文件与进程编排，绝不提取 Google `refresh_token`、绝不做云端 OAuth 轮询、绝不热切号、绝不向官方客户端注入插件。

## 4 张核心展示图拍摄清单（Light / Dark 双态）
1. **Operate 模式全景主屏（Establish Craft）**：展示多账号池卡片、5h/7d 本地轮次估算与 512K 上下文水晶瓶，建立纯原生 SwiftUI + macOS Liquid Glass 代差质感。
2. **19 项防风控体检全绿面板（Build Trust）**：重点展示「官方原版签名」「出口四级容灾哨兵」「浏览器多号混登哨兵」与「第三方 CLI 白名单防逃逸守卫」。
3. **「资产与规则」治理页特写（Show v9.0 Value）**：同框展示 Skills / Plugins 全池统一、MCP 场景 Profile 治理与默认关闭的第三方 CLI 可选共享。
4. **防风控边界一图流对比卡（Convert Readers）**：左侧标红「传统危险方案（云端反代 / 提取 refresh_token / 热切号）」，右侧标绿「AGY Switch（物理 HOME 隔离 + state.lock 原子切换 + 白名单叶级软链）」。
