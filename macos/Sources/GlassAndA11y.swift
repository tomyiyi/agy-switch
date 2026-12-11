import Cocoa
import SwiftUI

// MARK: - Liquid Glass 渐进增强层
//
// 设计原则：不做「推翻 Bento」的玻璃化改造，只在三处真正需要层级感的浮动表面使用材质：
//   1. 顶部工具栏的浮动操作按钮组
//   2. 菜单栏 popover 外壳
//   3. 账号卡被选中 / 正在运行时的强调描边
// macOS 26 以下自动回退到 .ultraThinMaterial，视觉降级但不塌陷。
//
// 之所以写成 ViewModifier 而不是直接调用 .glassEffect()：
// 全局只有这一处 #available 判断，其余视图调 .agyGlass() 即可，后续升级 SDK 只改这里。

/// 玻璃层级强度
enum AgyGlassLevel {
    /// 薄层：用于卡片内嵌的次级控件，几乎透明
    case subtle
    /// 常规：工具栏、浮动按钮组
    case regular
    /// 强调：popover 外壳、选中态
    case prominent
}

private struct AgyGlassModifier: ViewModifier {
    let level: AgyGlassLevel
    let cornerRadius: CGFloat
    let tint: Color?
    let interactive: Bool

    @ViewBuilder
    func body(content: Content) -> some View {
        let shape = RoundedRectangle(cornerRadius: cornerRadius, style: .continuous)
        if #available(macOS 26.0, *) {
            switch level {
            case .subtle:
                content.glassEffect(glassStyle(.clear, tint: tint, interactive: interactive), in: .rect(cornerRadius: cornerRadius))
            case .regular:
                content.glassEffect(glassStyle(.regular, tint: tint, interactive: interactive), in: .rect(cornerRadius: cornerRadius))
            case .prominent:
                content.glassEffect(glassStyle(.regular, tint: tint, interactive: interactive), in: .rect(cornerRadius: cornerRadius))
                    .overlay(shape.stroke(Theme.border.opacity(0.55), lineWidth: 0.8))
            }
        } else {
            content
                .background(.ultraThinMaterial, in: shape)
                .overlay(shape.stroke(Theme.border.opacity(0.7), lineWidth: 0.8))
        }
    }

    @available(macOS 26.0, *)
    private func glassStyle(_ base: Glass, tint: Color?, interactive: Bool) -> Glass {
        var g = base
        if let tint { g = g.tint(tint) }
        if interactive { g = g.interactive() }
        return g
    }
}

extension View {
    /// 给任意视图套一层自适应玻璃材质（macOS 26+ 真玻璃，以下回退 ultraThinMaterial）。
    func agyGlass(
        _ level: AgyGlassLevel = .regular,
        cornerRadius: CGFloat = Theme.cardRadius,
        tint: Color? = nil,
        interactive: Bool = false
    ) -> some View {
        modifier(AgyGlassModifier(level: level, cornerRadius: cornerRadius, tint: tint, interactive: interactive))
    }

    /// 浮动圆形/胶囊按钮的玻璃外壳（自带轻微高光）。
    func agyGlassControl(cornerRadius: CGFloat = 10, interactive: Bool = true) -> some View {
        agyGlass(.regular, cornerRadius: cornerRadius, interactive: interactive)
    }
}

// MARK: - 玻璃按钮样式（替代散落的自绘胶囊按钮）

struct AgyGlassButtonStyle: ButtonStyle {
    var prominent: Bool = false

    func makeBody(configuration: Configuration) -> some View {
        if #available(macOS 26.0, *) {
            if prominent {
                configuration.label.buttonStyle(.glassProminent)
            } else {
                configuration.label.buttonStyle(.glass)
            }
        } else {
            configuration.label
                .padding(.horizontal, 10)
                .padding(.vertical, 5)
                .background(
                    RoundedRectangle(cornerRadius: 8, style: .continuous)
                        .fill(prominent ? Theme.accent.opacity(configuration.isPressed ? 0.85 : 1.0) : Theme.subtleBg)
                )
                .foregroundStyle(prominent ? Color.white : Theme.textPrimary)
                .opacity(configuration.isPressed ? 0.9 : 1.0)
        }
    }
}

// MARK: - 可访问性快捷层
//
// 现状：全仓 accessibilityLabel 命中数为 0，VoiceOver 用户打开是一片空白。
// 这里不逐个视图硬编码，而是提供三个语义化入口，让核心控件一行接上：
//   .agyA11yLabel("跨组接力")
//   .agyA11yValue("当前余量 12%")
//   .agyA11yHint("按回车切开到下一个家庭组")
//
// 同时提供一个「装饰性元素默认隐藏」的工具，避免 VoiceOver 念出一堆无意义的圆点和分隔线。

extension View {
    func agyA11yLabel(_ text: String) -> some View {
        accessibilityLabel(Text(text))
    }

    func agyA11yValue(_ text: String) -> some View {
        accessibilityValue(Text(text))
    }

    func agyA11yHint(_ text: String) -> some View {
        accessibilityHint(Text(text))
    }

    /// 纯装饰（分隔线、背景圆点、渐变条）对辅助技术隐藏。
    func agyA11yDecorative() -> some View {
        accessibilityHidden(true)
    }

    /// 把一组子元素合并成一个可读整体，例如「账号卡」应该被念成一句话而不是 12 个碎片。
    func agyA11yCombine(_ label: String, value: String? = nil, hint: String? = nil) -> some View {
        self
            .accessibilityElement(children: .combine)
            .accessibilityLabel(Text(label))
            .modifier(OptionalA11yValue(value: value))
            .modifier(OptionalA11yHint(hint: hint))
    }
}

private struct OptionalA11yValue: ViewModifier {
    let value: String?
    @ViewBuilder
    func body(content: Content) -> some View {
        if let value { content.accessibilityValue(Text(value)) } else { content }
    }
}

private struct OptionalA11yHint: ViewModifier {
    let hint: String?
    @ViewBuilder
    func body(content: Content) -> some View {
        if let hint { content.accessibilityHint(Text(hint)) } else { content }
    }
}

// MARK: - 键盘快捷键约定
//
// README 宣称菜单栏可用 ⌘R，但 SwiftUI 层此前 0 处 keyboardShortcut。
// 这里集中定义，避免各视图各写一套数字：
enum AgyShortcut {
    /// 跨组接力（⌘R）
    static let relay = KeyboardShortcut("r", modifiers: .command)
    /// 全池检索（⌘F）
    static let search = KeyboardShortcut("f", modifiers: .command)
    /// 刷新状态（⌘⇧R，避免与接力冲突）
    static let refresh = KeyboardShortcut("r", modifiers: [.command, .shift])
    /// 生成交接单（⌘H）
    static let handoff = KeyboardShortcut("h", modifiers: .command)
    /// 打开体检（⌘D）
    static let doctor = KeyboardShortcut("d", modifiers: .command)
    /// 1–9 直切第 N 个可用账号
    static func switchAccount(_ index: Int) -> KeyboardShortcut? {
        guard index >= 1, index <= 9 else { return nil }
        return KeyboardShortcut(KeyEquivalent(Character("\(index)")), modifiers: .command)
    }
}

// MARK: - 数字滚动与状态切换的统一动效
//
// 现状：10587 行代码只有 12 处动画，切号、刷新、卡片进出一律瞬切。
// 这里只给「数值变化」和「状态点颜色变化」两处加动效，克制且低开销。

extension View {
    /// 给数值文本加滚动过渡（KPI、余量、Token 数）。
    func agyNumericTransition() -> some View {
        contentTransition(.numericText())
    }

    /// 状态圆点颜色变化时做平滑过渡。
    func agyStatusAnimation(_ value: some Equatable) -> some View {
        animation(.easeInOut(duration: 0.22), value: value)
    }
}

/// 骨架屏占位（加载中不显示转圈，而是展示结构）
struct AgySkeleton: View {
    var width: CGFloat? = nil
    var height: CGFloat = 12

    @State private var shimmer = false

    var body: some View {
        RoundedRectangle(cornerRadius: height / 2, style: .continuous)
            .fill(Theme.subtleBg)
            .frame(width: width, height: height)
            .overlay(
                LinearGradient(
                    colors: [.clear, Theme.textSecondary.opacity(0.12), .clear],
                    startPoint: .leading,
                    endPoint: .trailing
                )
                .offset(x: shimmer ? 120 : -120)
            )
            .clipShape(RoundedRectangle(cornerRadius: height / 2, style: .continuous))
            .onAppear {
                withAnimation(.linear(duration: 1.1).repeatForever(autoreverses: false)) {
                    shimmer = true
                }
            }
            .agyA11yDecorative()
    }
}
