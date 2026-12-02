# AGY Switch DESIGN.md — Linear × OrbStack macOS 原生视觉宪法 (v6.0)

> 每次修改 AGY Switch UI 必须遵守本规范，并联动 `.agents/skills/swiftui-pro` 与 `.agents/skills/swiftui-expert`。

## 1. 色彩克制原则（90 / 10 法则）
- **90% 中性底座**：画布与卡片保持低饱和中性灰/深炭，杜绝“彩虹卡片病”。
  - Light：画布 `#F5F6F8`，卡片 `#FFFFFF`，极细边框 `black @ 7%`。
  - Dark：画布 `#111215`，卡片 `#181A1F`，极细边框 `white @ 8%`。
- **10% 焦点信号**：每张卡片最多保留 **1 个主状态色** + **1 个模型微点**：
  - 当前运行：`#2F6FED`（静谧蓝）
  - 跨组首选 / 满血：`#16A34A` / `#22C55E`（翡翠绿）
  - Gemini 4 标识：`#8B5CF6`（棱镜紫）
  - 冷却 / 耗尽 / 异常：`#EF4444`（警示红）
  - 配速偏紧 / G3.8 / 待验证：`#F59E0B`（琥珀橙）
- **次要信息降噪**：家庭组编号、独享标记、历史轮次、备注统一使用低饱和灰度胶囊（`primary @ 6%` 背景 + `.secondary` 文字），绝不抢主视觉。

## 2. 布局与信息密度（去套娃 + 原生融合）
- **原生 `.toolbar` 融合**：全局遥测（可接力数、Clash 节点哨兵、3TB 在线、工作区、刷新、Inspector 开关）放入 macOS 原生标题栏 `.toolbar`，禁止在标题栏下再叠一层假状态条。
- **卡片去套娃**：禁止在账号卡片内再嵌套多层灰底子卡片；改用 `等宽大数字 + 1px 细分割线 + 3pt 微缩进度条`，单卡高度控制在 `~145pt`，同一行所有卡片 `.frame(maxHeight: .infinity, alignment: .topLeading)` 严格等高对齐。
- **响应式防挤压**：工具栏按职责分两行，所有按钮/胶囊强制 `.fixedSize(horizontal: true, vertical: false)`，在 `760px` 并屏窄窗与 `1600px+` 全屏下均零重叠、零竖排、零裁字。
- **主从 Inspector 抽屉**：点选账号卡片直接在右侧 `.inspector` 面板完成模型版本切换、家庭组与备注编辑、5h/7d 余量校准，减少弹窗打断。

## 3. 工程质量与交付门禁
1. **系统 Python 3.9 强制跑测**：每次改动 `server.py` 必须用 `/usr/bin/python3 -m unittest discover -s tests -v`（而非仅用 Homebrew Python 3.14）验证通过。
2. **绝不静默吞错**：`SwitchStore` 所有 `JSONDecoder().decode` 必须捕获错误并暴露给界面状态栏/Toast，严禁 `try?` 吞错导致白屏。
3. **双态校验**：UI 改动必须支持 Light / Dark 双色外观，并在并屏窄窗与全屏宽窗下均无截断后交付。
