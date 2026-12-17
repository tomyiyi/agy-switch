import Cocoa
import SwiftUI

// MARK: - 3. 交接中心页
struct HandoffView: View {
    @ObservedObject var store: SwitchStore
    @State private var selectedPath: String = ""
    @State private var extraNote: String = ""

    var body: some View {
        let sessions = store.status?.sessions ?? []

        VStack(alignment: .leading, spacing: 14) {
            VStack(alignment: .leading, spacing: 10) {
                HStack {
                    Text("跨账号交接单 (HANDOFF_AUTO.md)")
                        .font(.headline)
                    Spacer()
                    Button("复制接力提示词") {
                        let prompt = store.status?.relay_prompt ?? "请先阅读 HANDOFF_AUTO.md，接力继续刚才未完成的工作。"
                        NSPasteboard.general.clearContents()
                        NSPasteboard.general.setString(prompt, forType: .string)
                        store.showToast("接力提示词已复制到剪贴板")
                    }
                    .buttonStyle(SubtlePillButtonStyle())
                }

                HStack {
                    Picker("来源会话", selection: $selectedPath) {
                        Text("自动选择最近活跃会话").tag("")
                        ForEach(sessions) { s in
                            Text("\(s.account_label) · \(s.time)").tag(s.path)
                        }
                    }
                    .frame(maxWidth: 380)
                    Spacer()
                    Button("生成交接单并复制接力词") {
                        store.saveHandoff(transcript: selectedPath, note: extraNote)
                    }
                    .buttonStyle(PrimaryPillButtonStyle(compact: true))
                    .disabled(store.isBusy)
                }
                TextField("可选：给下一个号的特别交代（例如：先完成 test_server.py 单测，不要改数据库）", text: $extraNote)
                    .textFieldStyle(.roundedBorder)

                if let gitRepos = store.status?.workspace_git?.repos, !gitRepos.isEmpty {
                    ScrollView(.horizontal, showsIndicators: false) {
                        HStack(spacing: 8) {
                            Image(systemName: "arrow.triangle.branch")
                                .font(.system(size: 10, weight: .bold))
                                .foregroundColor(DS.brandPurple)
                            ForEach(gitRepos) { r in
                                HStack(spacing: 4) {
                                    Text(r.name).font(.system(size: 10, weight: .semibold))
                                    Text(r.branch)
                                        .font(.system(size: 10, design: .monospaced))
                                        .foregroundColor(DS.brandBlue)
                                    if r.dirty > 0 {
                                        Text("*\(r.dirty)")
                                            .font(.system(size: 10, weight: .bold, design: .monospaced))
                                            .foregroundColor(DS.brandOrange)
                                    }
                                    if r.worktrees > 1 {
                                        Text("wt:\(r.worktrees)")
                                            .font(.system(size: 10, design: .monospaced))
                                            .foregroundColor(.secondary)
                                    }
                                }
                                .padding(.horizontal, 7)
                                .padding(.vertical, 3)
                                .background(Capsule().fill(Color.primary.opacity(0.055)))
                            }
                        }
                    }
                }
            }
            .padding(16)
            .background(RoundedRectangle(cornerRadius: 13).fill(DS.cardBg).shadow(color: .black.opacity(0.04), radius: 6, y: 2))
            .overlay(RoundedRectangle(cornerRadius: 13).stroke(DS.border, lineWidth: 1))

            HStack(spacing: 14) {
                VStack(alignment: .leading, spacing: 8) {
                    HStack {
                        Text("当前交接单预览").font(.subheadline.bold())
                        Spacer()
                        if let upd = store.status?.handoff_updated, !upd.isEmpty {
                            Text("更新于 \(upd)").font(.caption).foregroundColor(.secondary)
                        }
                    }
                    ScrollView {
                        if let preview = store.status?.handoff_preview, !preview.isEmpty {
                            MarkdownPreviewView(markdown: preview)
                        } else {
                            Text("尚未生成 HANDOFF_AUTO.md，点击上方按钮即可生成。")
                                .font(.system(size: 12))
                                .foregroundColor(.secondary)
                                .frame(maxWidth: .infinity, alignment: .leading)
                                .padding(14)
                        }
                    }
                    .background(RoundedRectangle(cornerRadius: 12).fill(DS.cardBg))
                    .overlay(RoundedRectangle(cornerRadius: 12).stroke(DS.border, lineWidth: 1))
                }
                .frame(maxWidth: .infinity)

                VStack(alignment: .leading, spacing: 8) {
                    HStack {
                        Text("历史归档").font(.subheadline.bold())
                        Spacer()
                        Text("最近 10 份").font(.caption).foregroundColor(.secondary)
                    }
                    ScrollView {
                        LazyVStack(spacing: 8) {
                            let hist = store.status?.handoff_history ?? []
                            if hist.isEmpty {
                                Text("暂无历史归档\n每次更新交接单时自动备份")
                                    .font(.caption)
                                    .foregroundColor(.secondary)
                                    .multilineTextAlignment(.center)
                                    .padding(.top, 28)
                            } else {
                                ForEach(hist) { item in
                                    HStack {
                                        VStack(alignment: .leading, spacing: 2) {
                                            Text(item.name)
                                                .font(.system(size: 11, weight: .semibold, design: .monospaced))
                                                .lineLimit(1)
                                            Text("\(item.time) · \(String(format: "%.1f", item.kb)) KB")
                                                .font(.system(size: 10))
                                                .foregroundColor(.secondary)
                                        }
                                        Spacer()
                                        Button("恢复") { store.restoreHandoff(item.name) }
                                            .controlSize(.small)
                                    }
                                    .padding(9)
                                    .background(RoundedRectangle(cornerRadius: 8).fill(DS.insetBg))
                                }
                            }
                        }
                        .padding(10)
                    }
                    .background(RoundedRectangle(cornerRadius: 12).fill(DS.cardBg))
                    .overlay(RoundedRectangle(cornerRadius: 12).stroke(DS.border, lineWidth: 1))
                }
                .frame(width: 275)
            }
        }
        .padding(20)
        .background(DS.canvasBg)
    }
}
