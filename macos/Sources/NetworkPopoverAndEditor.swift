import Cocoa
import SwiftUI

// MARK: - 结构化家庭组与角色编辑弹窗（免手敲方括号语法）
struct NoteEditorSheet: View {
    let title: String
    let onCancel: () -> Void
    let onSave: (String) -> Void

    @State private var selectedGroup: String
    @State private var isManager: Bool
    @State private var isSolo: Bool
    @State private var isFlagged: Bool
    @State private var customNote: String

    init(
        title: String,
        acc: AccountInfo,
        onCancel: @escaping () -> Void,
        onSave: @escaping (String) -> Void
    ) {
        self.title = title
        self.onCancel = onCancel
        self.onSave = onSave

        let clean = acc.displayCleanNote
            .replacingOccurrences(of: "⚠️待二次验证", with: "")
            .replacingOccurrences(of: "⚠️", with: "")
            .replacingOccurrences(of: "独享 · ", with: "")
            .replacingOccurrences(of: "独享 AI Pro", with: "")
            .replacingOccurrences(of: "独享AI Pro", with: "")
            .replacingOccurrences(of: "独享", with: "")
            .trimmingCharacters(in: .whitespaces)
        _selectedGroup = State(initialValue: acc.groupLetter)
        _isManager = State(initialValue: acc.isGroupManager)
        _isSolo = State(initialValue: acc.isExplicitSolo)
        _isFlagged = State(initialValue: acc.isFlagged)
        _customNote = State(initialValue: clean)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text(title).font(.system(size: 15, weight: .bold))

            VStack(alignment: .leading, spacing: 6) {
                Text("所属 Google 家庭组").font(.caption).foregroundColor(.secondary)
                Picker("", selection: $selectedGroup) {
                    Text("未分组").tag("")
                    ForEach(["A", "B", "C", "D", "E", "F"], id: \.self) { g in
                        Text("\(g) 组").tag(g)
                    }
                }
                .pickerStyle(.segmented)
            }

            if !selectedGroup.isEmpty {
                HStack(spacing: 16) {
                    Picker("组内角色", selection: $isManager) {
                        Text("★ 主账号 (管理员)").tag(true)
                        Text("成员 (子账号)").tag(false)
                    }
                    .pickerStyle(.segmented)
                }

                Toggle("标记为独享组（未与他人共享，切号最高优先级）", isOn: $isSolo)
                    .font(.system(size: 12))
            }

            Toggle("⚠️ 标记异常 / 待二次验证（自动接力时跳过此号）", isOn: $isFlagged)
                .font(.system(size: 12))
                .foregroundColor(isFlagged ? DS.brandOrange : .primary)

            VStack(alignment: .leading, spacing: 6) {
                Text("补充说明（可选，如绑定邮箱、剩余邀请名额）").font(.caption).foregroundColor(.secondary)
                TextField("例如：AI Pro 5TB · 余 3 名额", text: $customNote)
                    .textFieldStyle(.roundedBorder)
            }

            HStack {
                Button("清空全部标签") {
                    onSave("")
                }
                .font(.caption)
                .foregroundColor(.secondary)
                .buttonStyle(.plain)

                Spacer()
                Button("取消", action: onCancel)
                Button("保存") {
                    let composed = FamilyVisual.composeNote(
                        group: selectedGroup,
                        isManager: isManager,
                        isSolo: isSolo,
                        isFlagged: isFlagged,
                        note: customNote
                    )
                    onSave(composed)
                }
                .buttonStyle(PrimaryPillButtonStyle(compact: true))
            }
        }
        .padding(20)
        .frame(width: 440)
    }
}


// MARK: - 反重力代理哨兵 + Clash Verge 节点直控 Popover
struct NetworkSentinelPopover: View {
    @ObservedObject var store: SwitchStore
    @State private var selectedGroupName: String = ""

    var body: some View {
        let net = store.networkStatus ?? store.status?.network
        let clash = store.clashStatus ?? net?.clash ?? store.status?.clash
        let allGroups = clash?.groups ?? []
        let activeGroupObj: ClashGroupInfo? = {
            if !selectedGroupName.isEmpty, let g = allGroups.first(where: { $0.name == selectedGroupName }) {
                return g
            }
            return allGroups.first
        }()
        let targetGroupName = activeGroupObj?.name ?? (clash?.active_group ?? "")
        let currentNodeName = activeGroupObj?.active_node ?? (clash?.active_node ?? "")
        let candidates = activeGroupObj?.candidates ?? (clash?.candidates ?? [])

        VStack(alignment: .leading, spacing: 12) {
            HStack(spacing: 8) {
                Circle()
                    .fill((net?.clean_for_antigravity ?? false) ? DS.brandGreen : DS.brandRed)
                    .frame(width: 8, height: 8)
                Text("代理节点哨兵")
                    .font(.system(size: 13, weight: .bold))
                Spacer()
                Button(action: { store.probeNetwork(showFeedback: true) }) {
                    HStack(spacing: 4) {
                        if store.isProbingNetwork {
                            ProgressView().controlSize(.mini)
                        } else {
                            Image(systemName: "arrow.clockwise").font(.system(size: 10))
                        }
                        Text(store.isProbingNetwork ? "测活中" : "重测出口")
                            .font(.system(size: 11, weight: .medium))
                    }
                }
                .buttonStyle(SubtlePillButtonStyle())
                .disabled(store.isProbingNetwork || store.isSwitchingClash)
            }

            if let n = net {
                VStack(alignment: .leading, spacing: 5) {
                    HStack {
                        Text("出口 IP / 地区")
                            .font(.system(size: 11))
                            .foregroundColor(.secondary)
                        Spacer()
                        let typeSuffix = (n.ip_type_label?.isEmpty == false) ? " · \(n.ip_type_label!)" : ""
                        Text("\(n.exit_ip.isEmpty ? "未知" : n.exit_ip) · \(n.country.isEmpty ? "—" : n.country)\(typeSuffix)")
                            .font(.system(size: 11, weight: .semibold, design: .monospaced))
                    }
                    HStack {
                        Text("Antigravity 通道")
                            .font(.system(size: 11))
                            .foregroundColor(.secondary)
                        Spacer()
                        Text(n.clean_for_antigravity ? "畅通 (\(n.latency_ms)ms)" : (n.error_message.isEmpty ? "异常" : "受限/不可达"))
                            .font(.system(size: 11, weight: .semibold))
                            .foregroundColor(n.clean_for_antigravity ? DS.brandGreen : DS.brandRed)
                    }
                    if !n.clean_for_antigravity && !n.error_message.isEmpty {
                        Text(n.error_message)
                            .font(.system(size: 10))
                            .foregroundColor(DS.brandRed)
                            .fixedSize(horizontal: false, vertical: true)
                    } else if n.clean_for_antigravity && n.ip_type == "vps_dedicated" {
                        Text("独享 VPS 过渡模式：建议固定 1–2 个号，BiuBiu 重置后切回住宅 IP")
                            .font(.system(size: 10))
                            .foregroundColor(.orange)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
                .padding(10)
                .background(RoundedRectangle(cornerRadius: 9).fill(DS.insetBg))
            }

            if let c = clash, c.available {
                Divider()

                if allGroups.count > 1 {
                    ScrollView(.horizontal, showsIndicators: false) {
                        HStack(spacing: 6) {
                            ForEach(allGroups) { grp in
                                let isGrpSelected = (grp.name == targetGroupName)
                                Button(action: { selectedGroupName = grp.name }) {
                                    Text(grp.name)
                                        .font(.system(size: 11, weight: isGrpSelected ? .bold : .medium))
                                        .foregroundColor(isGrpSelected ? .white : .secondary)
                                        .padding(.horizontal, 9)
                                        .padding(.vertical, 4)
                                        .background(Capsule().fill(isGrpSelected ? DS.brandBlue : Color.primary.opacity(0.06)))
                                }
                                .buttonStyle(.plain)
                            }
                        }
                    }
                }

                HStack {
                    VStack(alignment: .leading, spacing: 2) {
                        Text("Clash · \(targetGroupName)")
                            .font(.system(size: 11, weight: .semibold))
                            .foregroundColor(.secondary)
                        Text("当前：\(currentNodeName)")
                            .font(.system(size: 12, weight: .bold))
                            .lineLimit(1)
                    }
                    Spacer()
                    Button(action: { store.clashAutoSelect(group: targetGroupName) }) {
                        HStack(spacing: 4) {
                            if store.isSwitchingClash {
                                ProgressView().controlSize(.mini)
                            } else {
                                Image(systemName: "wand.and.stars").font(.system(size: 10))
                            }
                            Text(store.isSwitchingClash ? "优选中..." : "全组优选")
                        }
                    }
                    .buttonStyle(PrimaryPillButtonStyle(compact: true, tint: DS.brandBlue))
                    .disabled(store.isSwitchingClash)
                }

                if !candidates.isEmpty {
                    ScrollView {
                        VStack(spacing: 5) {
                            ForEach(candidates) { item in
                                Button(action: {
                                    if !item.selected {
                                        store.clashSwitchNode(group: targetGroupName, node: item.name)
                                    }
                                }) {
                                    HStack(spacing: 8) {
                                        Image(systemName: item.selected ? "checkmark.circle.fill" : "circle")
                                            .font(.system(size: 12))
                                            .foregroundColor(item.selected ? DS.brandGreen : .secondary.opacity(0.55))
                                        Text(item.name)
                                            .font(.system(size: 12, weight: item.selected ? .bold : .regular))
                                            .foregroundColor(.primary)
                                            .lineLimit(1)
                                            .truncationMode(.tail)
                                        Spacer()
                                        if item.selected {
                                            Text("使用中")
                                                .font(.system(size: 10, weight: .bold))
                                                .foregroundColor(DS.brandGreen)
                                                .padding(.horizontal, 6)
                                                .padding(.vertical, 2)
                                                .background(Capsule().fill(DS.brandGreen.opacity(0.14)))
                                        }
                                        if item.delay_ms > 0 {
                                            Text("\(item.delay_ms)ms")
                                                .font(.system(size: 10, weight: .medium, design: .monospaced))
                                                .foregroundColor(item.delay_ms < 220 ? DS.brandGreen : DS.brandOrange)
                                        } else if item.delay_ms < 0 {
                                            Text("点击切换")
                                                .font(.system(size: 10))
                                                .foregroundColor(.secondary.opacity(0.7))
                                        }
                                    }
                                    .padding(.horizontal, 9)
                                    .padding(.vertical, 6.5)
                                    .frame(maxWidth: .infinity, alignment: .leading)
                                    .contentShape(Rectangle())
                                    .background(
                                        RoundedRectangle(cornerRadius: 8)
                                            .fill(item.selected ? DS.brandGreen.opacity(0.11) : DS.insetBg.opacity(0.65))
                                    )
                                    .overlay(
                                        RoundedRectangle(cornerRadius: 8)
                                            .stroke(item.selected ? DS.brandGreen.opacity(0.55) : Color.clear, lineWidth: 1.2)
                                    )
                                }
                                .buttonStyle(.plain)
                                .disabled(store.isSwitchingClash)
                            }
                        }
                    }
                    .frame(maxHeight: 210)
                }
            } else {
                Text("未检测到本地 Clash Verge 控制通道，仅显示公网出口探测。")
                    .font(.system(size: 11))
                    .foregroundColor(.secondary)
            }
        }
        .padding(14)
        .frame(width: 350)
    }
}

// MARK: - 轻量交接单 Markdown 渲染（零第三方依赖，提升长文档可读性）
struct MarkdownPreviewView: View {
    let markdown: String

    var body: some View {
        let lines = markdown.components(separatedBy: "\n")
        VStack(alignment: .leading, spacing: 5) {
            ForEach(Array(lines.enumerated()), id: \.offset) { _, line in
                let trimmed = line.trimmingCharacters(in: .whitespaces)
                if trimmed.hasPrefix("# ") {
                    Text(String(trimmed.dropFirst(2)))
                        .font(.system(size: 15, weight: .bold))
                        .padding(.top, 4)
                } else if trimmed.hasPrefix("## ") {
                    Text(String(trimmed.dropFirst(3)))
                        .font(.system(size: 13, weight: .bold))
                        .foregroundColor(DS.brandBlue)
                        .padding(.top, 6)
                } else if trimmed.hasPrefix("### ") {
                    Text(String(trimmed.dropFirst(4)))
                        .font(.system(size: 12, weight: .semibold))
                        .padding(.top, 3)
                } else if trimmed == "---" || trimmed == "***" {
                    Divider().padding(.vertical, 3)
                } else if trimmed.hasPrefix("- ") || trimmed.hasPrefix("* ") {
                    HStack(alignment: .top, spacing: 6) {
                        Text("•").foregroundColor(DS.brandBlue).font(.system(size: 12, weight: .bold))
                        Text(String(trimmed.dropFirst(2)))
                            .font(.system(size: 12))
                            .fixedSize(horizontal: false, vertical: true)
                    }
                } else if trimmed.hasPrefix("> ") {
                    Text(String(trimmed.dropFirst(2)))
                        .font(.system(size: 11))
                        .foregroundColor(.secondary)
                        .padding(.leading, 8)
                        .overlay(Rectangle().fill(DS.brandBlue.opacity(0.4)).frame(width: 2), alignment: .leading)
                } else if !trimmed.isEmpty {
                    Text(line)
                        .font(.system(size: 12))
                        .fixedSize(horizontal: false, vertical: true)
                } else {
                    Spacer().frame(height: 3)
                }
            }
        }
        .textSelection(.enabled)
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(14)
    }
}
