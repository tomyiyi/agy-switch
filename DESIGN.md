# AGY Switch 视觉宪法 (v8.9.8)

> 每次修改 AGY Switch UI 必须遵守本规范，并联动项目内 5 套设计/工程 Skill：
> - `.agents/skills/liquid-glass-design-spec`（macOS 26+ 原生 Liquid Glass 光学规范与 `tokens.json`）
> - `.agents/skills/impeccable`（**Operate** 模式克制美学、`craft-floor.md`、`/critique`、`/audit`、`/polish`）
> - `.agents/skills/ui-ux-pro-max`（10 级 UX 优先级、防截断/热区/对比度与高密度仪表盘规范）
> - `.agents/skills/swiftui-expert` & `.agents/skills/swiftui-pro`（SwiftUI 现代性能与布局）

## 1. 表面模式与视觉定位（Operate Mode + Liquid Glass）
- **核心模式 = `Operate`（高频效率工具）**：以秒级扫视可读性、确定性状态反馈、零视觉噪音为第一优先级；美感体现在**精密几何、克制玻璃、清晰层级**，而非装饰性特效。
- **光学四层分工（严禁「玻璃叠玻璃」）**：
  1. **画布底幕**：`LiquidAuroraCanvasBackground`（Dark `#0B0D15` 叠加克制 `brandBlue / cyan / violet` 微极光折射源；Light `#F6F7FA` 洁净浅灰）。
  2. **阅读卡片层（非玻璃）**：`BentoCard` 使用单层内嵌卡 + `0.5pt` 顶部受光渐隐发丝描边（`radius.xl = 16pt`，Apple `.continuous` 连续曲率），**禁止在卡片内嵌套多层灰底子卡，禁止在圆角卡顶部/左侧贴装饰性单边色条**。
  3. **交互玻璃层**：仅用于主/次胶囊按钮、侧栏选中态、浮动 Toast 等独立交互控件；macOS 26+ 使用原生 `.glassEffect(..., in: Capsule/RoundedRectangle)`（仅传入解析原生形状），相邻玻璃控件用 `GlassEffectContainer` 编组；原生 `.toolbar` 已自带系统玻璃外壳时，**内部绝不再套 `.agyGlassCapsule`**。
  4. **四态无障碍降级**：macOS 26+ 原生玻璃 → macOS 14–15 `.ultraThinMaterial` → 降低透明度实心高对比度 → 减弱动态锁死 `scale = 1.0`。

## 2. 收敛色板与排版标尺（对齐 `tokens.json`）
- **唯一语义色令牌（禁止散落硬编码 Hex）**：
  - 品牌蓝 / 焦点：`#5C94FA`（`Theme.accent`）
  - 正常 / 可接力 / 满血：`#4CDB90`（`Theme.statusOk`）
  - 预警 / 配速偏紧 / 待核验：`#FABE52`（`Theme.statusWarn`）
  - 阻断 / 混登 / 泄漏：`#FF7A75`（`Theme.statusErr`）
  - 极光辅色：`#AD8FFF`（紫罗兰）、`#52D1EB`（冰青）
- **排版与数字规范**：
  - 所有 KPI、配额百分比、倒计时、并发数强制 `.monospacedDigit()`，防数值跳动。
  - 控制高度收敛为 `20 / 28 / 36 / 44pt`；同心嵌套圆角满足 $R_{\text{inner}} = \max(0, R_{\text{outer}} - \text{inset})$。
  - 禁止用 Emoji 代替功能图标，统一使用 SF Symbols 或自绘矢量 SVG。

## 3. 布局防错位与 UX 硬红线（`impeccable` + `ui-ux-pro-max`）
- **同行卡片严格等高**：并排卡片使用 `HStack(alignment: .top)` + `.fixedSize(horizontal: false, vertical: true)` + `BentoCard(fillHeight: true)`，底部操作栏必须齐平。
- **零截断、零竖排折行**：所有胶囊按钮、状态圆点、菜单触发器强制 `.lineLimit(1)` + `.fixedSize(horizontal: true, vertical: false)`；侧栏宽度不低于 `198pt` 确保品牌名与栏目完整展示。
- **操作可预期 + 状态完整**：每个页面覆盖 Loading / Empty / Error / Busy 四态；错误提示同时说明「原因 + 一键恢复动作」。

## 4. 视觉与工程交付门禁（缺一不可）
1. **真窗口截图核验**：每次改动 SwiftUI 界面后，必须 `./build.sh` 编译安装并抓取运行中窗口的真实截图，按 `impeccable/reference/craft-floor.md` 逐项核查对齐、截断、对比度、Light/Dark 双态后再汇报。
2. **零警告与全量单测**：`/usr/bin/python3 -m unittest discover -s tests -v` 全绿 + `./build.sh` 0 错误 0 警告。
3. **绝不静默吞错**：`SwitchStore` 所有 `JSONDecoder().decode` 必须捕获错误并暴露给界面状态栏/Toast。
