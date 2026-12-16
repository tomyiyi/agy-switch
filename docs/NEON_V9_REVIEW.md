1. 安全与风控红队审视（第三方 CLI 凭据软链）

可安全软链的白名单（必须精确到叶级子目录/单文件，严禁软链整个 ~/.config 或 ~/Library/Application Support）

⚬ GitHub CLI：~/.config/gh（仅同步 hosts.yml / config.yml；macOS 下 token 默认存系统 Keychain，软链该目录可补齐账号元信息与别名）。
⚬ Vercel CLI：~/Library/Application Support/com.vercel.cli（含 auth.json、config.json）。
⚬ Supabase CLI：~/.supabase、~/.config/supabase。
⚬ 可选扩展：~/.npmrc（单文件）、~/.wrangler、~/.fly、~/.railway（建议在 UI 里做独立复选框，默认全关）。

硬黑名单（写入第 19 项体检的强校验规则，触碰即红灯阻断）

⚬ Google / Antigravity / 浏览器核心：~/.gemini、~/.antigravity、~/.config/gcloud、~/Library/Application Support/Google、~/Library/Application Support/Antigravity、~/Library/Application Support/Chromium，以及路径中包含 brain、projects、credential-user-scope、Cookies、Local State、Web Data 的任意节点。
⚬ 系统级与高危身份目录：~/Library/Keychains、~/Library/Cookies、~/Library/Preferences 整目录、~/.ssh（易触发 0600/0700 权限报错与身份串用）、~/.aws（防误操作生产环境）、~/.gitconfig（防 commit 邮箱串号）。
⚬ 防逃逸校验：第 19 项体检应对每个隔离实例内所有 symlink 执行 os.path.realpath()，校验其真实目标只能单向指向真实 $REAL_HOME 下的白名单叶路径，严禁指向黑名单前缀或跨实例互链。

已有旧文件的安全合并与回滚机制

⚬ 全流程纳入 state.lock 排他锁。
⚬ 开启共享时：若真实 HOME 与隔离实例均已有配置，严禁直接覆盖或删除——先将隔离实例原目录原子重命名为 <name>.agy-backup.<ts>（移入实例私有备份目录），再建 symlink；若真实 HOME 为空而隔离实例有旧配置，则先迁移到真实 HOME 再建软链，避免把用户已登录的凭据链成空目录。
⚬ 关闭共享时：仅 os.unlink 移除软链，绝不动真实 HOME 原文件；若存在备份则提示可还原，并校验敏感目录权限保持 0700，防止 CLI 拒读。

2. 体验查漏补缺（改动极小、零风控、高爽感）

1. CLI 共享状态徽章 + 一键“脱离并保留副本”：在每个白名单 CLI 旁标注真实状态（已共享 / 仅本实例 / 未登录），关闭开关时提供「拷贝回本实例独立使用」选项，避免关闭后被迫重新登录。
2. 19 项体检「一键复制脱敏诊断报告」：在体检面板加一个按钮，将 19 项绿/红灯结果、版本号、CLI 软链状态导出为自动脱敏（隐藏真实用户名、邮箱、绝对路径）的 Markdown 文本。不到 50 行代码，既增强用户掌控感，又能大幅降低 v9.0 开源后在 GitHub Issue 的排障成本。

3. 开源发布 4 张核心展示图 + 1 句杀手级副标题

杀手级副标题（README / V2EX / 掘金通用）

零反代、零抽 Token 的原生 macOS 多账号物理隔离中枢——把 Antigravity 多号接力与 19 项防风控体检装进 Liquid Glass 仪表盘。

4 张核心展示图清单

1. Operate 模式全景主屏（Establish Craft）：展示 11 账号池卡片、5h/7d 本地轮次估算与 512K 上下文水晶瓶，一眼建立“纯原生 SwiftUI + macOS 26 Liquid Glass”的工业级质感，和套壳工具拉开代差。
2. 19 项防风控体检全绿面板（Build Trust）：重点露出「官方原版签名」「出口四级容灾哨兵」「浏览器多号混登哨兵」及 v9.0 新增的「第三方 CLI 白名单守卫」，直接击碎开发者最担心的封号疑虑。
3. 「资产与规则」治理页特写（Show v9.0 Value）：同框呈现 30 Plugins / 56 Skills 全池软链、MCP 场景 Profile 与默认关闭的「第三方 CLI 凭据共享（Opt-in）」开关，直观传达“强隔离但不折腾”。
4. 防风控边界一图流对比卡（Convert Readers）：白底极简左右对比——左侧标红“传统危险方案（云端反代 / 提取 refresh_token / 热切号）”，右侧标绿“AGY Switch（物理 HOME 隔离 + state.lock 原子切换 + 白名单叶级软链）”，最适合 README 首屏与阮一峰周刊/掘金传播。