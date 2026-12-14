import Cocoa
import SwiftUI

// MARK: - 向后兼容桥接层（底色/卡片/边框/文本色统一指向 Theme，零破坏既有视图）
enum DS {
    static let canvasBg = Theme.canvasBg
    static let cardBg = Theme.cardBg
    static let insetBg = Theme.subtleBg
    static let border = Theme.border
    static let textPrimary = Theme.textPrimary
    static let textSecondary = Theme.textSecondary

    static let brandBlue = Theme.accent
    static let brandGreen = Theme.statusOk
    static let brandOrange = Theme.statusWarn
    static let brandRed = Theme.statusErr
    static let brandPurple = Color(red: 0.545, green: 0.361, blue: 0.965) // #8B5CF6
    static let brandTeal = Color(red: 0.055, green: 0.647, blue: 0.690)
    static let brandPink = Color(red: 0.86, green: 0.30, blue: 0.56)

    // 统一响应式布局规范（缩放/并屏/全屏一致）
    static let pagePadding: CGFloat = Theme.cardPadding
    static let sectionSpacing: CGFloat = Theme.sectionGap
    static let cardRadius: CGFloat = Theme.cardRadius
    static let gridSpacing: CGFloat = Theme.gridGap
    static let cardGridColumns: [GridItem] = [GridItem(.adaptive(minimum: 260, maximum: 360), spacing: 12)]
    static let compactGridColumns: [GridItem] = [GridItem(.adaptive(minimum: 190, maximum: 250), spacing: 10)]

    // 统一字号规范
    static let fontTitle = Theme.cardTitleFont
    static let fontBody = Font.system(size: 13, weight: .medium)
    static let fontSub = Font.system(size: 12, weight: .medium)
    static let fontCaption = Theme.metaFont
}

// MARK: - 外观主题持久化与启动同步
enum ThemeManager {
    static let key = "agy_theme"

    static var currentMode: String {
        UserDefaults.standard.string(forKey: key) ?? "system"
    }

    static func apply(_ mode: String) {
        UserDefaults.standard.set(mode, forKey: key)
        switch mode {
        case "light":
            NSApp.appearance = NSAppearance(named: .aqua)
        case "dark":
            NSApp.appearance = NSAppearance(named: .darkAqua)
        default:
            NSApp.appearance = nil
        }
    }

    static func applySavedTheme() {
        apply(currentMode)
    }
}

// MARK: - 家庭组视觉映射（A-F 全覆盖 + 动态独享识别）
struct FamilyVisual {
    let groupKey: String      // "家庭组 A" .. "家庭组 F" / "未分组"
    let shortBadge: String    // "A组" .. "F组" / ""
    let letter: String        // "A" .. "F" / ""
    let isManager: Bool
    let isSolo: Bool
    let isFlagged: Bool
    let cleanNote: String
    let tint: Color

    static func color(for letter: String) -> Color {
        switch letter.uppercased() {
        case "A": return DS.brandPurple
        case "B": return DS.brandBlue
        case "C": return DS.brandOrange
        case "D": return DS.brandGreen
        case "E": return DS.brandTeal
        case "F": return DS.brandPink
        default: return Theme.textSecondary
        }
    }

    static func from(_ acc: AccountInfo) -> FamilyVisual {
        let g = acc.groupLetter
        if !g.isEmpty {
            return FamilyVisual(
                groupKey: "家庭组 \(g)",
                shortBadge: "\(g)组",
                letter: g,
                isManager: acc.isGroupManager,
                isSolo: acc.isSoloGroup,
                isFlagged: acc.isFlagged,
                cleanNote: acc.displayCleanNote,
                tint: color(for: g)
            )
        }
        return FamilyVisual(
            groupKey: "未分组",
            shortBadge: "",
            letter: "",
            isManager: false,
            isSolo: false,
            isFlagged: acc.isFlagged,
            cleanNote: acc.displayCleanNote,
            tint: Theme.textSecondary
        )
    }

    static func composeNote(group: String, isManager: Bool, isSolo: Bool, isFlagged: Bool, note: String) -> String {
        var body = note.trimmingCharacters(in: .whitespacesAndNewlines)
        if isSolo && !body.contains("独享") {
            body = body.isEmpty ? "独享 AI Pro" : "独享 · \(body)"
        }
        if isFlagged && !body.contains("⚠️") {
            body = body.isEmpty ? "⚠️待二次验证" : "⚠️ \(body)"
        }
        let g = group.trimmingCharacters(in: .whitespacesAndNewlines).uppercased()
        if g.isEmpty {
            return body
        }
        let role = isManager ? "主" : "子"
        return body.isEmpty ? "[家庭组\(g)-\(role)]" : "[家庭组\(g)-\(role)] \(body)"
    }
}

// MARK: - Liquid Glass 通用胶囊按钮样式（macOS 26+ 原生 .glassEffect + 四态降级）
struct PrimaryPillButtonStyle: ButtonStyle {
    var compact: Bool = false
    var tint: Color = Theme.accent
    @Environment(\.isEnabled) private var isEnabled
    @Environment(\.accessibilityReduceTransparency) private var reduceTransparency
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    func makeBody(configuration: Configuration) -> some View {
        let labelInk: Color = (tint == Theme.statusWarn)
            ? Color(red: 0.10, green: 0.08, blue: 0.02)
            : .white
        let baseLabel = configuration.label
            .font(compact ? .system(size: 11, weight: .semibold) : .system(size: 13, weight: .semibold))
            .foregroundStyle(labelInk)
            .padding(.horizontal, compact ? 12 : 16)
            .padding(.vertical, compact ? 5 : 8)

        Group {
            if !reduceTransparency, #available(macOS 26.0, *) {
                baseLabel
                    .glassEffect(
                        .regular
                            .tint(isEnabled ? tint.opacity(configuration.isPressed ? 0.72 : 0.88) : Color.gray.opacity(0.32))
                            .interactive(isEnabled),
                        in: Capsule(style: .continuous)
                    )
            } else {
                baseLabel
                    .background(
                        Capsule(style: .continuous)
                            .fill(isEnabled ? tint.opacity(configuration.isPressed ? 0.8 : 1.0) : Color.gray.opacity(0.30))
                    )
            }
        }
        .scaleEffect(reduceMotion ? 1.0 : (configuration.isPressed ? 0.985 : 1.0))
        .animation(reduceMotion ? nil : .easeOut(duration: 0.09), value: configuration.isPressed)
    }
}

struct SubtlePillButtonStyle: ButtonStyle {
    @Environment(\.accessibilityReduceTransparency) private var reduceTransparency
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    func makeBody(configuration: Configuration) -> some View {
        let baseLabel = configuration.label
            .font(.system(size: 12, weight: .medium))
            .foregroundStyle(Theme.textPrimary)
            .padding(.horizontal, 12)
            .padding(.vertical, 6)

        Group {
            if !reduceTransparency, #available(macOS 26.0, *) {
                baseLabel
                    .glassEffect(
                        .regular.interactive(),
                        in: Capsule(style: .continuous)
                    )
            } else {
                baseLabel
                    .background(
                        Capsule(style: .continuous)
                            .fill(Theme.cardBg.opacity(configuration.isPressed ? 0.72 : 1.0))
                            .overlay(Capsule(style: .continuous).stroke(Theme.border, lineWidth: 0.5))
                    )
            }
        }
        .scaleEffect(reduceMotion ? 1.0 : (configuration.isPressed ? 0.985 : 1.0))
        .animation(reduceMotion ? nil : .easeOut(duration: 0.09), value: configuration.isPressed)
    }
}
