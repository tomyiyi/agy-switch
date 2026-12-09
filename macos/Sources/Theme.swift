import Cocoa
import SwiftUI

// MARK: - AGY Switch v8.5 极简双色字体与 Bento 卡片设计系统
enum Theme {
    // 1. 表面与画布层级（95% 中性灰白 / 深空中性灰）
    static let canvasBg = dynamic(light: (0.973, 0.973, 0.980), dark: (0.055, 0.055, 0.067))   // #F8F8FA / #0E0E11
    static let sidebarBg = dynamic(light: (0.953, 0.953, 0.965), dark: (0.075, 0.075, 0.086))  // #F3F3F6 / #131316
    static let cardBg = dynamic(light: (1.000, 1.000, 1.000), dark: (0.102, 0.102, 0.122))     // #FFFFFF / #1A1A1F
    static let subtleBg = dynamic(light: (0.945, 0.945, 0.953), dark: (0.133, 0.133, 0.153))   // 胶囊 / 轨道底色
    static let border = dynamic(light: (0.898, 0.898, 0.898), dark: (0.184, 0.184, 0.176))     // #E5E5E5 / #2F2F2D
    static let shadowColor = dynamic(light: (0.0, 0.0, 0.0, 0.03), dark: (0.0, 0.0, 0.0, 0.22))

    // 2. 严格双色字体体系（全应用普通文本仅使用以下 2 种颜色）
    static let textPrimary = dynamic(light: (0.067, 0.067, 0.067), dark: (0.949, 0.949, 0.969))   // #111111 / #F2F2F7
    static let textSecondary = dynamic(light: (0.400, 0.400, 0.400), dark: (0.631, 0.631, 0.631)) // #666666 / #A1A1A1

    // 3. 克制状态点缀色（仅限 7px 状态圆点、细进度条、主操作按钮、选中图标与热力图）
    static let accent = Color(red: 0.231, green: 0.510, blue: 0.965)      // #3B82F6
    static let statusOk = Color(red: 0.063, green: 0.725, blue: 0.506)    // #10B981
    static let statusWarn = Color(red: 0.961, green: 0.620, blue: 0.043)  // #F59E0B
    static let statusErr = Color(red: 0.898, green: 0.282, blue: 0.302)   // #E5484D
    static let heatmapBase = Color(red: 0.247, green: 0.902, blue: 0.631) // #3FE6A1

    // 4. 统一几何与排版标尺
    static let cardRadius: CGFloat = 16
    static let cardPadding: CGFloat = 20
    static let compactPadding: CGFloat = 16
    static let sectionGap: CGFloat = 16
    static let gridGap: CGFloat = 12

    static let kpiNumberFont = Font.system(size: 26, weight: .semibold, design: .rounded).monospacedDigit()
    static let heroTitleFont = Font.system(size: 19, weight: .semibold, design: .rounded)
    static let cardTitleFont = Font.system(size: 13.5, weight: .semibold)
    static let bodyFont = Font.system(size: 13, weight: .regular)
    static let metaFont = Font.system(size: 11.5, weight: .regular)
    static let monoMetaFont = Font.system(size: 11, weight: .medium, design: .monospaced)

    private static func dynamic(
        light: (CGFloat, CGFloat, CGFloat),
        dark: (CGFloat, CGFloat, CGFloat)
    ) -> Color {
        dynamic(light: (light.0, light.1, light.2, 1.0), dark: (dark.0, dark.1, dark.2, 1.0))
    }

    private static func dynamic(
        light: (CGFloat, CGFloat, CGFloat, CGFloat),
        dark: (CGFloat, CGFloat, CGFloat, CGFloat)
    ) -> Color {
        Color(NSColor(name: nil) { appearance in
            let isDark = appearance.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua
            let c = isDark ? dark : light
            return NSColor(calibratedRed: c.0, green: c.1, blue: c.2, alpha: c.3)
        })
    }
}

// MARK: - 统一 Bento 卡片容器（纯白/深灰底 + 16px 圆角 + 1px 细描边 + 可选 2px 极细顶边线）
struct BentoCard<Content: View>: View {
    var topAccent: Color? = nil
    var compact: Bool = false
    @ViewBuilder let content: () -> Content

    var body: some View {
        let shape = RoundedRectangle(cornerRadius: Theme.cardRadius, style: .continuous)
        VStack(alignment: .leading, spacing: 0) {
            content()
        }
        .padding(compact ? Theme.compactPadding : Theme.cardPadding)
        .frame(maxWidth: .infinity, alignment: .topLeading)
        .background(Theme.cardBg)
        .overlay(alignment: .top) {
            if let accent = topAccent {
                Rectangle()
                    .fill(accent)
                    .frame(height: 2)
            }
        }
        .clipShape(shape)
        .overlay(shape.stroke(Theme.border, lineWidth: 1))
        .shadow(color: Theme.shadowColor, radius: 2, x: 0, y: 1)
    }
}

// MARK: - 极简状态点缀组件（7px 状态圆点 + 次灰状态词）
struct StatusDot: View {
    let color: Color
    let label: String
    var size: CGFloat = 7

    var body: some View {
        HStack(spacing: 6) {
            Circle()
                .fill(color)
                .frame(width: size, height: size)
            Text(label)
                .font(Theme.metaFont)
                .foregroundStyle(Theme.textSecondary)
                .lineLimit(1)
        }
    }
}
