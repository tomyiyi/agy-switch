import Cocoa
import SwiftUI

// MARK: - P2 跨账号全池历史对话全文检索
struct SearchView: View {
    @ObservedObject var store: SwitchStore
    @State private var queryText: String = ""

    private let quickTags = ["Clash 节点", "HANDOFF", "MCP", "风控", "SQLite", "报错"]

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            // 顶部标题与说明
            HStack(alignment: .center, spacing: 10) {
                VStack(alignment: .leading, spacing: 3) {
                    HStack(spacing: 8) {
                        Text("跨账号全池历史检索")
                            .font(.system(size: 20, weight: .bold))
                        Text("原生 FTS5 · 零风控")
                            .font(.system(size: 10.5, weight: .semibold))
                            .foregroundColor(DS.brandBlue)
                            .padding(.horizontal, 8)
                            .padding(.vertical, 2.5)
                            .background(Capsule().fill(DS.brandBlue.opacity(0.12)))
                    }
                    Text("只读检索全部隔离账号的历史对话与标题（空格分隔支持多词 AND 匹配），一键定位并抽成交接上下文")
                        .font(.system(size: 11.5))
                        .foregroundColor(.secondary)
                }
                Spacer()
            }

            // 搜索栏 + 账号筛选
            HStack(spacing: 10) {
                HStack(spacing: 8) {
                    Image(systemName: "magnifyingglass")
                        .font(.system(size: 13, weight: .semibold))
                        .foregroundColor(.secondary)
                    TextField("输入关键词（如：Clash 节点、报错信息、项目名）后按回车搜索...", text: $queryText)
                        .textFieldStyle(.plain)
                        .font(.system(size: 13))
                        .onSubmit {
                            store.runCrossAccountSearch(query: queryText)
                        }
                    if !queryText.isEmpty {
                        Button {
                            queryText = ""
                            store.runCrossAccountSearch(query: "")
                        } label: {
                            Image(systemName: "xmark.circle.fill")
                                .foregroundColor(.secondary)
                        }
                        .buttonStyle(.plain)
                    }
                }
                .padding(.horizontal, 12)
                .padding(.vertical, 8.5)
                .background(RoundedRectangle(cornerRadius: 10, style: .continuous).fill(DS.cardBg))
                .overlay(RoundedRectangle(cornerRadius: 10, style: .continuous).stroke(DS.border, lineWidth: 1))

                Menu {
                    Button("全部账号（全池去重）") {
                        store.runCrossAccountSearch(query: queryText, account: "")
                    }
                    if let accs = store.status?.accounts {
                        Divider()
                        ForEach(accs) { acc in
                            Button(acc.id) {
                                store.runCrossAccountSearch(query: queryText, account: acc.id)
                            }
                        }
                    }
                } label: {
                    HStack(spacing: 5) {
                        Image(systemName: "person.crop.circle")
                        Text(store.searchAccount.isEmpty ? "全池账号" : store.searchAccount)
                            .lineLimit(1)
                        Image(systemName: "chevron.down")
                            .font(.system(size: 9))
                    }
                    .font(.system(size: 12, weight: .semibold))
                    .padding(.horizontal, 11)
                    .padding(.vertical, 8.5)
                    .background(RoundedRectangle(cornerRadius: 10, style: .continuous).fill(DS.cardBg))
                    .overlay(RoundedRectangle(cornerRadius: 10, style: .continuous).stroke(DS.border, lineWidth: 1))
                }
                .menuStyle(.borderlessButton)
                .fixedSize()

                Button {
                    store.runCrossAccountSearch(query: queryText)
                } label: {
                    HStack(spacing: 5) {
                        if store.isSearching {
                            ProgressView().scaleEffect(0.6).frame(width: 14, height: 14)
                        } else {
                            Image(systemName: "magnifyingglass")
                        }
                        Text("搜索")
                    }
                    .font(.system(size: 12.5, weight: .semibold))
                    .foregroundColor(.white)
                    .padding(.horizontal, 16)
                    .padding(.vertical, 8.5)
                    .background(RoundedRectangle(cornerRadius: 10, style: .continuous).fill(DS.brandBlue))
                }
                .buttonStyle(.plain)
                .disabled(store.isSearching || queryText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
            }

            // 结果区域
            ScrollView {
                if store.isSearching {
                    VStack(spacing: 10) {
                        ProgressView()
                        Text("正在跨账号检索本地 FTS5 索引...")
                            .font(.system(size: 12.5))
                            .foregroundColor(.secondary)
                    }
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 70)
                } else if let payload = store.searchPayload {
                    VStack(alignment: .leading, spacing: 10) {
                        HStack(spacing: 8) {
                            Text("找到 \(payload.total_hits) 个相关会话（展示前 \(payload.results.count) 条）")
                                .font(.system(size: 12, weight: .semibold))
                            Text("· 已扫描 \(payload.scanned_accounts) 个账号库 · 耗时 \(payload.elapsed_ms)ms")
                                .font(.system(size: 11.5))
                                .foregroundColor(.secondary)
                            Spacer()
                        }

                        if payload.results.isEmpty {
                            VStack(spacing: 8) {
                                Image(systemName: "doc.text.magnifyingglass")
                                    .font(.system(size: 28))
                                    .foregroundColor(.secondary)
                                Text("未找到包含「\(payload.query)」的历史会话")
                                    .font(.system(size: 13, weight: .semibold))
                                Text("尝试缩短关键词或切换为「全池账号」")
                                    .font(.system(size: 11.5))
                                    .foregroundColor(.secondary)
                            }
                            .frame(maxWidth: .infinity)
                            .padding(.vertical, 60)
                        } else {
                            LazyVStack(spacing: 10) {
                                ForEach(payload.results) { item in
                                    resultCard(item)
                                }
                            }
                        }
                    }
                } else {
                    VStack(spacing: 14) {
                        Image(systemName: "magnifyingglass.circle.fill")
                            .font(.system(size: 38))
                            .foregroundColor(DS.brandBlue.opacity(0.75))
                        Text("记不清之前是在哪个账号里解决的？")
                            .font(.system(size: 14, weight: .bold))
                        Text("输入报错片段、功能名或项目名，秒级跨全部隔离账号定位历史会话")
                            .font(.system(size: 12))
                            .foregroundColor(.secondary)

                        HStack(spacing: 8) {
                            ForEach(quickTags, id: \.self) { tag in
                                Button {
                                    queryText = tag
                                    store.runCrossAccountSearch(query: tag)
                                } label: {
                                    Text(tag)
                                        .font(.system(size: 11.5, weight: .medium))
                                        .foregroundColor(DS.brandBlue)
                                        .padding(.horizontal, 10)
                                        .padding(.vertical, 5)
                                        .background(Capsule().fill(DS.brandBlue.opacity(0.1)))
                                }
                                .buttonStyle(.plain)
                            }
                        }
                        .padding(.top, 4)
                    }
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 70)
                }
            }
        }
        .padding(20)
        .background(DS.canvasBg)
    }

    private func resultCard(_ item: SearchResultItem) -> some View {
        let isRunning = (store.status?.running_id == item.account_id)
        let roleColor: Color = {
            switch item.match_role {
            case "用户": return DS.brandBlue
            case "AI": return DS.brandPurple
            default: return DS.brandTeal
            }
        }()

        return VStack(alignment: .leading, spacing: 8) {
            HStack(alignment: .center, spacing: 7) {
                Text(item.match_role)
                    .font(.system(size: 10, weight: .bold))
                    .foregroundColor(roleColor)
                    .padding(.horizontal, 6.5)
                    .padding(.vertical, 2)
                    .background(Capsule().fill(roleColor.opacity(0.13)))

                Text(item.title)
                    .font(.system(size: 13.5, weight: .bold))
                    .lineLimit(1)

                Spacer()

                Text(item.account_id)
                    .font(.system(size: 10.5, weight: .semibold))
                    .foregroundColor(isRunning ? .white : DS.brandBlue)
                    .padding(.horizontal, 7)
                    .padding(.vertical, 2)
                    .background(Capsule().fill(isRunning ? DS.brandBlue : DS.brandBlue.opacity(0.12)))

                if !item.workspace.isEmpty {
                    Text(item.workspace)
                        .font(.system(size: 10.5))
                        .foregroundColor(.secondary)
                        .padding(.horizontal, 6)
                        .padding(.vertical, 2)
                        .background(Capsule().fill(Color.primary.opacity(0.05)))
                }

                Text(item.updated_at)
                    .font(.system(size: 10.5, design: .monospaced))
                    .foregroundColor(.secondary)
            }

            if !item.snippet.isEmpty {
                Text(item.snippet)
                    .font(.system(size: 12))
                    .foregroundColor(.secondary)
                    .lineLimit(3)
                    .textSelection(.enabled)
                    .padding(.horizontal, 10)
                    .padding(.vertical, 7)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .background(RoundedRectangle(cornerRadius: 8, style: .continuous).fill(DS.insetBg))
            }

            HStack(spacing: 8) {
                Text("命中 \(item.match_chunks) 处 · ID \(String(item.conv_id.prefix(8)))")
                    .font(.system(size: 10.5, design: .monospaced))
                    .foregroundColor(.secondary)

                Spacer()

                Button {
                    let text = """
                    【跨账号历史参考上下文】
                    - 来源账号：\(item.account_id)（\(item.updated_at)）
                    - 会话标题：\(item.title)
                    - 工作区：\(item.workspace.isEmpty ? "未标注" : item.workspace)
                    - 命中片段（\(item.match_role)）：\(item.snippet)
                    """
                    NSPasteboard.general.clearContents()
                    NSPasteboard.general.setString(text, forType: .string)
                    store.showToast("已复制该会话交接参考上下文", kind: .success)
                } label: {
                    Label("复制上下文", systemImage: "doc.on.doc")
                        .font(.system(size: 11, weight: .semibold))
                }
                .buttonStyle(.bordered)
                .controlSize(.small)

                if !item.transcript_path.isEmpty {
                    Button {
                        store.saveHandoff(
                            transcript: item.transcript_path,
                            note: "从跨账号检索（\(item.account_id) · \(item.title)）抽取的交接上下文"
                        )
                    } label: {
                        Label("生成交接单", systemImage: "doc.text.fill")
                            .font(.system(size: 11, weight: .semibold))
                    }
                    .buttonStyle(.bordered)
                    .controlSize(.small)
                    .disabled(store.isBusy)
                }

                if !isRunning {
                    Button {
                        store.switchTo(item.account_id)
                    } label: {
                        Label("切到此号", systemImage: "arrow.triangle.2.circlepath")
                            .font(.system(size: 11, weight: .semibold))
                    }
                    .buttonStyle(.borderedProminent)
                    .tint(DS.brandBlue)
                    .controlSize(.small)
                    .disabled(store.isBusy)
                }
            }
        }
        .padding(13)
        .background(RoundedRectangle(cornerRadius: 12, style: .continuous).fill(DS.cardBg))
        .overlay(RoundedRectangle(cornerRadius: 12, style: .continuous).stroke(DS.border, lineWidth: 1))
    }
}
