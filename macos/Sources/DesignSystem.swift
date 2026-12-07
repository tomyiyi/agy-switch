import Cocoa
import SwiftUI

// MARK: - Linear × OrbStack 双态精密中性色板（90% 中性 + 10% 焦点）
enum DS {
    static let canvasBg = Color(NSColor(name: nil) { appearance in
        appearance.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua
            ? NSColor(calibratedRed: 0.067, green: 0.071, blue: 0.082, alpha: 1) // #111215
            : NSColor(calibratedRed: 0.961, green: 0.965, blue: 0.973, alpha: 1) // #F5F6F8
    })
    static let cardBg = Color(NSColor(name: nil) { appearance in
        appearance.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua
            ? NSColor(calibratedRed: 0.094, green: 0.102, blue: 0.122, alpha: 1) // #181A1F
            : NSColor.white
    })
    static let insetBg = Color(NSColor(name: nil) { appearance in
        appearance.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua
            ? NSColor(calibratedRed: 0.118, green: 0.125, blue: 0.149, alpha: 1) // #1E2026
            : NSColor(calibratedRed: 0.945, green: 0.950, blue: 0.962, alpha: 1)
    })
    static let border = Color(NSColor(name: nil) { appearance in
        appearance.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua
            ? NSColor.white.withAlphaComponent(0.085)
            : NSColor.black.withAlphaComponent(0.075)
    })
    static let brandBlue = Color(red: 0.184, green: 0.435, blue: 0.929)   // #2F6FED
    static let brandGreen = Color(red: 0.086, green: 0.639, blue: 0.290)  // #16A34A
    static let brandOrange = Color(red: 0.961, green: 0.620, blue: 0.043) // #F59E0B
    static let brandRed = Color(red: 0.937, green: 0.267, blue: 0.267)    // #EF4444
    static let brandPurple = Color(red: 0.545, green: 0.361, blue: 0.965) // #8B5CF6
    static let brandTeal = Color(red: 0.055, green: 0.647, blue: 0.690)
    static let brandPink = Color(red: 0.86, green: 0.30, blue: 0.56)

    // 统一响应式布局规范（缩放/并屏/全屏一致）
    static let pagePadding: CGFloat = 20
    static let sectionSpacing: CGFloat = 16
    static let cardRadius: CGFloat = 14
    static let gridSpacing: CGFloat = 12
    static let cardGridColumns: [GridItem] = [GridItem(.adaptive(minimum: 260, maximum: 360), spacing: 12)]
    static let compactGridColumns: [GridItem] = [GridItem(.adaptive(minimum: 190, maximum: 250), spacing: 10)]

    // 统一 3 档字号规范（消除碎片化小数点字号）
    static let fontTitle = Font.system(size: 13, weight: .semibold)
    static let fontBody = Font.system(size: 13, weight: .medium)
    static let fontSub = Font.system(size: 12, weight: .medium)
    static let fontCaption = Font.system(size: 11, weight: .regular)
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
        default: return .secondary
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
            tint: .secondary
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

// MARK: - 通用胶囊按钮样式
struct PrimaryPillButtonStyle: ButtonStyle {
    var compact: Bool = false
    var tint: Color = DS.brandBlue
    @Environment(\.isEnabled) private var isEnabled

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(compact ? .system(size: 11.5, weight: .semibold) : .system(size: 13, weight: .semibold))
            .foregroundColor(.white)
            .padding(.horizontal, compact ? 11 : 16)
            .padding(.vertical, compact ? 5 : 8)
            .background(
                Capsule()
                    .fill(isEnabled ? tint.opacity(configuration.isPressed ? 0.8 : 1.0) : Color.gray.opacity(0.30))
            )
    }
}

struct SubtlePillButtonStyle: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.system(size: 12, weight: .medium))
            .foregroundColor(.primary)
            .padding(.horizontal, 12)
            .padding(.vertical, 6)
            .background(
                Capsule()
                    .fill(DS.cardBg.opacity(configuration.isPressed ? 0.72 : 1.0))
                    .overlay(Capsule().stroke(DS.border, lineWidth: 1))
            )
    }
}
