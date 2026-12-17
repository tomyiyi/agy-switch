import Cocoa
import SwiftUI

// MARK: - 极简 HUD 悬浮切号面板 (Cockpit HUD v5.6 · 真·全键盘 + 即时搜索 + 零重复)

final class HUDController: ObservableObject {
    @Published var searchText: String = ""
    @Published var selectedIndex: Int = 0
    @Published var focusTrigger: UUID = UUID()

    func resetForOpen() {
        searchText = ""
        selectedIndex = 0
        focusTrigger = UUID()
    }

    func moveSelection(delta: Int, count: Int) {
        guard count > 0 else {
            selectedIndex = 0
            return
        }
        selectedIndex = (selectedIndex + delta + count) % count
    }
}

struct QuickSwitchHUDView: View {
    @ObservedObject var store: SwitchStore
    @ObservedObject var hud: HUDController
    var onDismiss: () -> Void

    @FocusState private var searchFocused: Bool
    @State private var showNetworkPopover: Bool = false

    private var allCandidates: [AccountInfo] {
        guard let s = store.status else { return [] }
        return s.accounts.filter { acc in
            acc.logged_in && !acc.running && acc.health != "cooldown" && acc.app_exists && !acc.isFlagged
        }
    }

    var displayItems: [AccountInfo] {
        let clean = hud.searchText.trimmingCharacters(in: .whitespaces)
        if clean.isEmpty {
            let rec = store.recommendedAccounts
            if !rec.isEmpty { return Array(rec.prefix(8)) }
            return Array(allCandidates.prefix(8))
        }
        let q = clean.lowercased()
        return Array(allCandidates.filter { acc in
            acc.label.lowercased().contains(q) ||
            acc.id.lowercased().contains(q) ||
            acc.displayEmail.lowercased().contains(q) ||
            acc.groupLetter.lowercased().contains(q) ||
            acc.note.lowercased().contains(q)
        }.prefix(8))
    }

    private func triggerSwitch(_ acc: AccountInfo, isTopAuto: Bool = false) {
        onDismiss()
        store.switchTo(isTopAuto ? "" : acc.id)
    }

    var body: some View {
        let items = displayItems
        let safeIndex = items.isEmpty ? 0 : min(max(0, hud.selectedIndex), items.count - 1)

        VStack(spacing: 0) {
            // 顶栏：Liquid Glass AppIcon + 当前运行账号 + 真实邮箱 + 快捷键提示
            HStack(spacing: 9) {
                let activeId = store.status?.running_id ?? ""
                let activeAcc = store.status?.accounts.first(where: { a in a.running })
                let pct = activeAcc?.remain_5h_pct ?? 100

                ZStack(alignment: .bottomTrailing) {
                    Image(nsImage: NSApp.applicationIconImage)
                        .resizable()
                        .interpolation(.high)
                        .frame(width: 24, height: 24)
                    Circle()
                        .fill(activeId.isEmpty ? Color.gray : (pct >= 60 ? Theme.statusOk : (pct >= 20 ? Theme.statusWarn : Theme.statusErr)))
                        .frame(width: 8, height: 8)
                        .overlay(Circle().stroke(Theme.canvasBg, lineWidth: 1.5))
                        .offset(x: 2, y: 2)
                }

                VStack(alignment: .leading, spacing: 1) {
                    let activeTag = activeAcc.map { a -> String in
                        let g = a.groupLetter
                        return g.isEmpty ? a.label : "\(a.label) (\(g)组\(a.isGroupManager ? "·主" : ""))"
                    } ?? (activeId.isEmpty ? "无运行实例" : activeId)

                    Text("当前：\(activeTag)")
                        .font(.system(size: 13, weight: .semibold))
                        .foregroundColor(.primary)
                        .lineLimit(1)
                        .truncationMode(.tail)

                    if let email = activeAcc?.displayEmail, !email.isEmpty {
                        Text(email)
                            .font(.system(size: 10, design: .monospaced))
                            .foregroundColor(.secondary)
                            .lineLimit(1)
                            .truncationMode(.middle)
                    }
                }

                Spacer(minLength: 6)

                Text("↑↓ 选 · ↩ 切 · ⌘1-5 · Esc")
                    .font(.system(size: 10, weight: .medium))
                    .foregroundColor(.secondary)
                    .lineLimit(1)
                    .padding(.horizontal, 7)
                    .padding(.vertical, 3)
                    .background(RoundedRectangle(cornerRadius: 5).fill(Color.primary.opacity(0.06)))
            }
            .padding(.horizontal, 16)
            .padding(.vertical, 11)
            .background(Color.primary.opacity(0.03))

            Rectangle()
                .fill(Theme.hairline)
                .frame(height: 0.5)

            // 即时搜索框（呼出自动聚焦，输入回车直切当前选中项）
            HStack(spacing: 8) {
                Image(systemName: "magnifyingglass")
                    .font(.system(size: 12))
                    .foregroundColor(.secondary)

                TextField("搜索账号、邮箱、组别 (A/B/C/D) 或备注...", text: $hud.searchText)
                    .textFieldStyle(.plain)
                    .font(.system(size: 13))
                    .focused($searchFocused)
                    .onChange(of: hud.searchText) {
                        hud.selectedIndex = 0
                    }
                    .onSubmit {
                        if !items.isEmpty {
                            let target = items[safeIndex]
                            let isTopAuto = hud.searchText.trimmingCharacters(in: .whitespaces).isEmpty && safeIndex == 0
                            triggerSwitch(target, isTopAuto: isTopAuto)
                        }
                    }

                if !hud.searchText.isEmpty {
                    Button(action: { hud.searchText = "" }) {
                        Image(systemName: "xmark.circle.fill")
                            .font(.system(size: 12))
                            .foregroundColor(.secondary)
                    }
                    .buttonStyle(.plain)
                }
            }
            .padding(.horizontal, 14)
            .padding(.vertical, 9)
            .background(Color.primary.opacity(0.02))

            Divider()

            // 合并候选列表（第 0 项即为跨组首选黄金高亮，消除重复卡片）
            if items.isEmpty {
                VStack(spacing: 6) {
                    Image(systemName: "tray")
                        .font(.system(size: 20))
                        .foregroundColor(.secondary)
                    Text("未找到匹配的就绪账号")
                        .font(.system(size: 12))
                        .foregroundColor(.secondary)
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
                .padding(.vertical, 36)
            } else {
                ScrollViewReader { proxy in
                    ScrollView {
                        VStack(spacing: 6) {
                            ForEach(Array(items.enumerated()), id: \.element.id) { index, acc in
                                let fam = FamilyVisual.from(acc)
                                let isSelected = (index == safeIndex)
                                let isTopHero = (index == 0 && hud.searchText.trimmingCharacters(in: .whitespaces).isEmpty)

                                Button(action: {
                                    triggerSwitch(acc, isTopAuto: isTopHero)
                                }) {
                                    HStack(spacing: 10) {
                                        if isTopHero {
                                            ZStack {
                                                Circle()
                                                    .fill(LinearGradient(colors: [DS.brandBlue, Color.indigo], startPoint: .topLeading, endPoint: .bottomTrailing))
                                                    .frame(width: 28, height: 28)
                                                Image(systemName: "bolt.fill")
                                                    .font(.system(size: 12, weight: .bold))
                                                    .foregroundColor(.white)
                                            }
                                        } else {
                                            Text(index < 5 ? "⌘\(index + 1)" : "·")
                                                .font(.system(size: 10, weight: .bold, design: .monospaced))
                                                .foregroundColor(isSelected ? DS.brandBlue : .secondary)
                                                .frame(width: 26, height: 20)
                                                .background(RoundedRectangle(cornerRadius: 5).fill(isSelected ? DS.brandBlue.opacity(0.14) : Color.primary.opacity(0.06)))
                                        }

                                        VStack(alignment: .leading, spacing: 2) {
                                            HStack(spacing: 5) {
                                                Circle().fill(fam.tint).frame(width: 7, height: 7)
                                                Text(acc.label)
                                                    .font(.system(size: isTopHero ? 13 : 12.5, weight: isTopHero || isSelected ? .bold : .medium))
                                                    .foregroundColor(.primary)
                                                    .lineLimit(1)
                                                if fam.isManager {
                                                    Image(systemName: "crown.fill")
                                                        .font(.system(size: 10))
                                                        .foregroundColor(.orange)
                                                }
                                                if !fam.shortBadge.isEmpty {
                                                    Text(fam.shortBadge)
                                                        .font(.system(size: 10, weight: .semibold))
                                                        .foregroundColor(fam.tint)
                                                        .padding(.horizontal, 5)
                                                        .padding(.vertical, 1)
                                                        .background(Capsule().fill(fam.tint.opacity(0.13)))
                                                }
                                                if isTopHero {
                                                    Text("跨组首选")
                                                        .font(.system(size: 10, weight: .bold))
                                                        .foregroundColor(.white)
                                                        .padding(.horizontal, 6)
                                                        .padding(.vertical, 1.5)
                                                        .background(Capsule().fill(DS.brandBlue))
                                                }
                                            }

                                            let subtitle = !acc.displayEmail.isEmpty
                                                ? acc.displayEmail
                                                : (acc.recommendTag.isEmpty ? fam.cleanNote : acc.recommendTag)
                                            if !subtitle.isEmpty {
                                                Text(subtitle)
                                                    .font(.system(size: 10, design: !acc.displayEmail.isEmpty ? .monospaced : .default))
                                                    .foregroundColor(.secondary)
                                                    .lineLimit(1)
                                                    .truncationMode(.middle)
                                            }
                                        }

                                        Spacer(minLength: 6)

                                        VStack(alignment: .trailing, spacing: 2) {
                                            Text("5h \(acc.turns_5h)轮")
                                                .font(.system(size: 10, weight: .medium))
                                                .foregroundColor(acc.turns_5h == 0 ? DS.brandGreen : .secondary)
                                            if isSelected {
                                                Text("↩ 接力")
                                                    .font(.system(size: 10, weight: .bold))
                                                    .foregroundColor(DS.brandBlue)
                                            }
                                        }
                                    }
                                    .padding(.horizontal, 11)
                                    .padding(.vertical, isTopHero ? 9 : 7)
                                    .background(
                                        RoundedRectangle(cornerRadius: 9)
                                            .fill(isSelected ? DS.brandBlue.opacity(0.11) : (isTopHero ? DS.brandBlue.opacity(0.05) : Color.primary.opacity(0.03)))
                                    )
                                    .overlay(
                                        RoundedRectangle(cornerRadius: 9)
                                            .stroke(isSelected ? DS.brandBlue.opacity(0.6) : (isTopHero ? DS.brandBlue.opacity(0.25) : Color.clear), lineWidth: isSelected ? 1.4 : 1)
                                    )
                                }
                                .buttonStyle(.plain)
                                .id(acc.id)
                                .onHover { hovering in
                                    if hovering { hud.selectedIndex = index }
                                }
                            }
                        }
                        .padding(.horizontal, 12)
                        .padding(.vertical, 10)
                    }
                    .onChange(of: hud.selectedIndex) {
                        if !items.isEmpty {
                            withAnimation(.easeOut(duration: 0.1)) {
                                proxy.scrollTo(items[safeIndex].id, anchor: .center)
                            }
                        }
                    }
                }
            }

            Rectangle()
                .fill(Theme.hairline)
                .frame(height: 0.5)

            // 底部操作栏：复制接力词 + 3TB 状态 + 可点击重测的节点哨兵 + 完整控制台
            HStack(spacing: 8) {
                Button(action: {
                    onDismiss()
                    store.saveHandoff(transcript: "", note: "")
                }) {
                    Label("复制接力词", systemImage: "doc.on.clipboard")
                        .font(.system(size: 11))
                }
                .buttonStyle(.plain)

                Button(action: {
                    QuotaBurnStore.shared.copyCompactPrompt()
                    onDismiss()
                }) {
                    Label("/compact", systemImage: "scissors")
                        .font(.system(size: 11))
                        .foregroundColor(DS.brandBlue)
                }
                .buttonStyle(.plain)

                let tbOnline = store.status?.tb3_online ?? false
                HStack(spacing: 4) {
                    Circle()
                        .fill(tbOnline ? DS.brandGreen : Color.secondary.opacity(0.4))
                        .frame(width: 6, height: 6)
                    Text(tbOnline ? "3TB" : "3TB离线")
                        .font(.system(size: 10, weight: .medium))
                        .foregroundColor(tbOnline ? DS.brandGreen : .secondary)
                }
                .padding(.horizontal, 6)
                .padding(.vertical, 2)
                .background(Capsule().fill(Color.primary.opacity(0.05)))

                if let net = store.networkStatus ?? store.status?.network {
                    Button(action: { showNetworkPopover.toggle() }) {
                        HStack(spacing: 4) {
                            Circle()
                                .fill(net.clean_for_antigravity ? DS.brandGreen : Color.red)
                                .frame(width: 6, height: 6)
                            Text(store.isProbingNetwork || store.isSwitchingClash ? "测活中..." : net.badgeTitle)
                                .font(.system(size: 10, weight: .medium))
                                .foregroundColor(net.clean_for_antigravity ? DS.brandGreen : .red)
                                .lineLimit(1)
                        }
                        .padding(.horizontal, 6)
                        .padding(.vertical, 2)
                        .background(Capsule().fill(net.clean_for_antigravity ? Color.green.opacity(0.08) : Color.red.opacity(0.12)))
                    }
                    .buttonStyle(.plain)
                    .help(net.helpDetail)
                    .popover(isPresented: $showNetworkPopover, arrowEdge: .top) {
                        NetworkSentinelPopover(store: store)
                    }
                }

                Spacer()

                Button(action: {
                    onDismiss()
                    NSApp.activate(ignoringOtherApps: true)
                    NSApp.windows.first(where: { w in !(w is HUDWindow) })?.makeKeyAndOrderFront(nil)
                }) {
                    Text("控制台 ↗")
                        .font(.system(size: 11, weight: .medium))
                        .foregroundColor(DS.brandBlue)
                }
                .buttonStyle(.plain)
            }
            .padding(.horizontal, 14)
            .padding(.vertical, 9)
            .background(Color.primary.opacity(0.02))
        }
        .frame(width: 460, height: 430)
        .background(LiquidAuroraCanvasBackground())
        .agyGlass(.prominent, cornerRadius: 22, tint: nil, interactive: false)
        .clipShape(RoundedRectangle(cornerRadius: 22, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 22, style: .continuous)
                .stroke(
                    LinearGradient(
                        colors: [Color.white.opacity(0.32), Color.white.opacity(0.10), Color.white.opacity(0.04)],
                        startPoint: .top,
                        endPoint: .bottom
                    ),
                    lineWidth: 0.75
                )
        )
        .shadow(color: .black.opacity(0.34), radius: 28, x: 0, y: 12)
        .onAppear {
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.05) {
                searchFocused = true
            }
        }
        .onChange(of: hud.focusTrigger) {
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.05) {
                searchFocused = true
            }
        }
    }
}
