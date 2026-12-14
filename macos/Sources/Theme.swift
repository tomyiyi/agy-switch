import Cocoa
import SwiftUI

// MARK: - AGY Switch Liquid Glass Design System (aligned with Duoasa/Liquid-Glass-Design-Spec tokens.json)
enum Theme {
    // 1. 表面与画布层级（暗色微极光黑曜石底幕 / 浅色原生半透画布）
    static let canvasBg = dynamic(light: (0.965, 0.969, 0.980), dark: (0.043, 0.051, 0.082))   // #F6F7FA / #0B0D15
    static let sidebarBg = dynamic(light: (0.945, 0.952, 0.968, 0.72), dark: (0.062, 0.072, 0.115, 0.64))
    static let cardBg = dynamic(light: (1.000, 1.000, 1.000, 0.88), dark: (0.075, 0.088, 0.138, 0.72))
    static let subtleBg = dynamic(light: (0.925, 0.933, 0.952, 0.85), dark: (0.000, 0.000, 0.000, 0.26)) // darkSurface.insetCard / statusPill
    static let border = dynamic(light: (0.860, 0.875, 0.905, 0.75), dark: (1.000, 1.000, 1.000, 0.09))   // darkBorder.cardSubtle
    static let hairline = dynamic(light: (0.000, 0.000, 0.000, 0.08), dark: (1.000, 1.000, 1.000, 0.07)) // darkBorder.hairlineDivider
    static let shadowColor = dynamic(light: (0.04, 0.08, 0.18, 0.05), dark: (0.0, 0.0, 0.0, 0.32))

    // 2. 双色墨水体系（tokens.json darkInk）
    static let textPrimary = dynamic(light: (0.067, 0.075, 0.095, 1.0), dark: (1.000, 1.000, 1.000, 0.96))   // #111318 / white 0.96
    static let textSecondary = dynamic(light: (0.380, 0.400, 0.440, 1.0), dark: (1.000, 1.000, 1.000, 0.62)) // #616670 / white 0.62

    // 3. 收敛品牌与语义色（tokens.json color.accent）
    static let accent = Color(red: 0.36, green: 0.58, blue: 0.98)       // #5C94FA Brand Blue
    static let statusOk = Color(red: 0.30, green: 0.86, blue: 0.56)     // #4CDB90 Luminous Emerald
    static let statusWarn = Color(red: 0.98, green: 0.75, blue: 0.32)   // #FABE52 Amber
    static let statusErr = Color(red: 1.00, green: 0.48, blue: 0.46)    // #FF7A75 Coral
    static let auroraViolet = Color(red: 0.68, green: 0.56, blue: 1.00) // #AD8FFF Violet
    static let auroraCyan = Color(red: 0.32, green: 0.82, blue: 0.92)   // #52D1EB Ice Cyan
    static let heatmapBase = Color(red: 0.30, green: 0.86, blue: 0.56)  // #4CDB90

    // 4. 同心几何与排版标尺（tokens.json radius & typography）
    static let cardRadius: CGFloat = 16       // radius.xl
    static let innerRadius: CGFloat = 10      // radius.sm (concentric)
    static let cardPadding: CGFloat = 20
    static let compactPadding: CGFloat = 16
    static let sectionGap: CGFloat = 16
    static let gridGap: CGFloat = 12

    static let kpiNumberFont = Font.system(size: 26, weight: .semibold, design: .rounded).monospacedDigit()
    static let heroTitleFont = Font.system(size: 19, weight: .semibold, design: .rounded)
    static let cardTitleFont = Font.system(size: 13, weight: .semibold)
    static let bodyFont = Font.system(size: 13, weight: .regular)
    static let metaFont = Font.system(size: 11, weight: .medium)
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

// MARK: - 暗色微极光背景画布（为上层 Liquid Glass 控件提供克制的光学折射源）
struct LiquidAuroraCanvasBackground: View {
    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.accessibilityReduceTransparency) private var reduceTransparency

    var body: some View {
        ZStack {
            Theme.canvasBg

            if !reduceTransparency {
                let isDark = (colorScheme == .dark)
                // Top-left Brand Blue / Ice Cyan subtle aurora
                RadialGradient(
                    colors: [
                        Theme.auroraCyan.opacity(isDark ? 0.14 : 0.08),
                        Theme.accent.opacity(isDark ? 0.08 : 0.04),
                        .clear
                    ],
                    center: .topLeading,
                    startRadius: 20,
                    endRadius: 560
                )

                // Bottom-right Violet subtle aurora
                RadialGradient(
                    colors: [
                        Theme.auroraViolet.opacity(isDark ? 0.12 : 0.06),
                        Theme.accent.opacity(isDark ? 0.05 : 0.02),
                        .clear
                    ],
                    center: .bottomTrailing,
                    startRadius: 20,
                    endRadius: 520
                )

                // Top-center soft emerald/cyan specular wash
                RadialGradient(
                    colors: [
                        Theme.statusOk.opacity(isDark ? 0.06 : 0.03),
                        .clear
                    ],
                    center: UnitPoint(x: 0.55, y: 0.05),
                    startRadius: 10,
                    endRadius: 420
                )
            }
        }
        .ignoresSafeArea()
        .allowsHitTesting(false)
    }
}

// MARK: - 统一单层 Bento 内嵌卡（禁止玻璃叠玻璃，遵循 0.5pt 顶部受光发丝描边）
struct BentoCard<Content: View>: View {
    var topAccent: Color? = nil
    var compact: Bool = false
    var fillHeight: Bool = false
    @ViewBuilder let content: () -> Content
    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.colorSchemeContrast) private var contrast

    var body: some View {
        let shape = RoundedRectangle(cornerRadius: Theme.cardRadius, style: .continuous)
        let strokeWidth: CGFloat = (contrast == .increased) ? 1.0 : 0.5
        VStack(alignment: .leading, spacing: 0) {
            content()
        }
        .padding(compact ? Theme.compactPadding : Theme.cardPadding)
        .frame(maxWidth: .infinity, maxHeight: fillHeight ? .infinity : nil, alignment: .topLeading)
        .background {
            ZStack(alignment: .top) {
                Theme.cardBg
                if let accent = topAccent {
                    RadialGradient(
                        colors: [
                            accent.opacity(colorScheme == .dark ? 0.08 : 0.035),
                            .clear
                        ],
                        center: .top,
                        startRadius: 4,
                        endRadius: 160
                    )
                    .allowsHitTesting(false)
                }
            }
        }
        .clipShape(shape)
        .overlay(
            shape.stroke(
                LinearGradient(
                    colors: colorScheme == .dark
                        ? [Color.white.opacity(contrast == .increased ? 0.36 : 0.18), Color.white.opacity(0.06), Color.white.opacity(0.03)]
                        : [Color.black.opacity(0.06), Color.black.opacity(0.10)],
                    startPoint: .top,
                    endPoint: .bottom
                ),
                lineWidth: strokeWidth
            )
        )
        .shadow(color: Theme.shadowColor, radius: 6, x: 0, y: 2)
    }
}

// MARK: - 语义状态圆点（暗色带柔光晕，浅色保持锐利无脏边）
struct StatusDot: View {
    let color: Color
    let label: String
    var size: CGFloat = 7
    @Environment(\.colorScheme) private var colorScheme

    var body: some View {
        HStack(spacing: 6) {
            Circle()
                .fill(color)
                .frame(width: size, height: size)
                .shadow(color: colorScheme == .dark ? color.opacity(0.55) : .clear, radius: colorScheme == .dark ? 3 : 0, x: 0, y: 0)
            Text(label)
                .font(Theme.metaFont.monospacedDigit())
                .foregroundStyle(Theme.textSecondary)
                .lineLimit(1)
        }
    }
}
