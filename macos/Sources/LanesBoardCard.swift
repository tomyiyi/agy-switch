import Cocoa
import SwiftUI
import CoreFoundation
import Darwin

// MARK: - 专题 Lane：本地监控与跨号文件名共享

struct LanesBoardCard: View {
    private struct LaneEntry: Identifiable, Sendable {
        let slug: String
        let name: String
        let brief: String
        let conversationID: String
        let outboxDir: String
        let sharing: Bool
        let runCount: Int

        var id: String { slug }
        var title: String { name.isEmpty ? slug : name }
    }

    private struct Preview: Equatable, Sendable {
        let names: [String]
        let blockedCount: Int
    }

    private struct LaneError: LocalizedError {
        let message: String
        var errorDescription: String? { message }
    }

    private enum Registry {
        static let key = "allow_cross_account_outbox_hint"
        static let home = URL(fileURLWithPath: NSHomeDirectory(), isDirectory: true)
        static let url = home.appendingPathComponent("Desktop/workspace/gemini-lanes/lanes.json")
        static let historyURL = home.appendingPathComponent(".agy-switch/bridge_history.jsonl")
        static let lockURL = home.appendingPathComponent(".agy-switch/gemini_bridge.lock")

        static func read() throws -> (Data, [String: Any], [String: Any]) {
            let values = try url.resourceValues(forKeys: [.isRegularFileKey, .isSymbolicLinkKey])
            guard values.isRegularFile == true, values.isSymbolicLink != true else {
                throw LaneError(message: "lanes.json 不是普通文件，或是软链接。已拒绝操作。")
            }
            let data = try Data(contentsOf: url)
            guard let root = try JSONSerialization.jsonObject(with: data) as? [String: Any],
                  let lanes = root["lanes"] as? [String: Any] else {
                throw LaneError(message: "lanes.json 缺少有效的 lanes 对象。")
            }
            return (data, root, lanes)
        }

        static func flag(_ lane: [String: Any]) throws -> Bool {
            guard let raw = lane[key] else { return false }
            guard let number = raw as? NSNumber, CFGetTypeID(number) == CFBooleanGetTypeID() else {
                throw LaneError(message: "共享开关不是 JSON 布尔值。请先修复配置。")
            }
            return number.boolValue
        }

        static func load() throws -> [LaneEntry] {
            let (_, _, entries) = try read()
            var counts: [String: Int] = [:]
            if let history = try? String(contentsOf: historyURL, encoding: .utf8) {
                for line in history.split(whereSeparator: \.isNewline) {
                    if let object = try? JSONSerialization.jsonObject(with: Data(line.utf8)),
                       let item = object as? [String: Any], let slug = item["lane"] as? String {
                        counts[slug, default: 0] += 1
                    }
                }
            }
            return try entries.map { slug, raw in
                guard let item = raw as? [String: Any] else {
                    throw LaneError(message: "存在不是 JSON 对象的专题配置。")
                }
                return LaneEntry(
                    slug: slug, name: item["name"] as? String ?? slug,
                    brief: item["brief"] as? String ?? "",
                    conversationID: item["conversation_id"] as? String ?? "",
                    outboxDir: item["outbox_dir"] as? String ?? "",
                    sharing: try flag(item), runCount: counts[slug] ?? 0
                )
            }.sorted {
                let order = $0.title.localizedStandardCompare($1.title)
                return order == .orderedSame ? $0.slug < $1.slug : order == .orderedAscending
            }
        }

        static func scan(_ path: String) throws -> Preview {
            let trimmed = path.trimmingCharacters(in: .whitespacesAndNewlines)
            guard trimmed.hasPrefix("/") else {
                throw LaneError(message: "专题没有有效的绝对 Outbox 路径。")
            }
            let dir = URL(fileURLWithPath: trimmed, isDirectory: true)
            guard try dir.resourceValues(forKeys: [.isDirectoryKey]).isDirectory == true else {
                throw LaneError(message: "Outbox 不是目录。")
            }
            let regex = try NSRegularExpression(
                pattern: #"(?i)(token|secret|passwd|password|cookie|key|auth|credential|台账|名单|身份证|手机|电话|@|\d{11})"#
            )
            let fm = FileManager.default
            let files = try fm.contentsOfDirectory(at: dir, includingPropertiesForKeys: nil, options: [])
            var blocked = 0
            var candidates: [(name: String, modified: Date, index: Int)] = []
            for (index, entry) in files.enumerated() {
                let name = entry.lastPathComponent
                // 与 Python Path.is_file() 一样，只计文件；软链接按其目标类型判断。
                let entryInfo = try entry.resourceValues(forKeys: [.isSymbolicLinkKey])
                let target = entryInfo.isSymbolicLink == true ? entry.resolvingSymlinksInPath() : entry
                let values: URLResourceValues
                do {
                    values = try target.resourceValues(forKeys: [.isRegularFileKey, .contentModificationDateKey])
                } catch let error as CocoaError where error.code == .fileReadNoSuchFile || error.code == .fileNoSuchFile {
                    continue
                }
                guard values.isRegularFile == true else { continue }
                let range = NSRange(name.startIndex..<name.endIndex, in: name)
                if name.hasPrefix(".") || regex.firstMatch(in: name, range: range) != nil {
                    blocked += 1
                    continue
                }
                guard let modified = values.contentModificationDate else {
                    throw LaneError(message: "无法读取文件修改时间，不能确认候选顺序。")
                }
                candidates.append((name, modified, index))
            }
            candidates.sort {
                $0.modified == $1.modified ? $0.index < $1.index : $0.modified > $1.modified
            }
            let recent = Array(candidates.prefix(3))
            // 文件系统和 Python 的枚举顺序不构成并列 mtime 的跨语言契约。
            if zip(recent, recent.dropFirst()).contains(where: { $0.0.modified == $0.1.modified }) ||
                (candidates.count > 3 && candidates[2].modified == candidates[3].modified) {
                throw LaneError(message: "候选文件修改时间并列，无法保证与发送端顺序一致。")
            }
            let names = recent.map(\.name)
            if names.contains(where: { $0.unicodeScalars.contains(where: CharacterSet.controlCharacters.contains) }) {
                throw LaneError(message: "候选文件名含控制字符，请先在本机改名再预览。")
            }
            return Preview(names: names, blockedCount: blocked)
        }

        static func update(_ lane: LaneEntry, enabled: Bool, approved: Preview?) throws {
            // 与 Gemini 派单共用 flock；其它 lanes.json 写入者也必须使用同一把锁。
            let lockFD = open(lockURL.path, O_RDWR | O_CREAT | O_NOFOLLOW | O_CLOEXEC, 0o600)
            guard lockFD >= 0 else { throw LaneError(message: "无法打开派单锁，未保存。") }
            defer { _ = close(lockFD) }
            guard flock(lockFD, LOCK_EX | LOCK_NB) == 0 else {
                throw LaneError(message: "Gemini 派单正在使用配置；请稍后重试。")
            }
            defer { _ = flock(lockFD, LOCK_UN) }

            let (before, original, originalLanes) = try read()
            guard var item = originalLanes[lane.slug] as? [String: Any] else {
                throw LaneError(message: "该专题已删除，未保存。")
            }
            let current = try flag(item)
            if enabled {
                guard !current, let approved, !approved.names.isEmpty,
                      (item["outbox_dir"] as? String) == lane.outboxDir,
                      try scan(lane.outboxDir) == approved else {
                    throw LaneError(message: "配置或候选已变化，未开启；请重新预览确认。")
                }
            } else if !current {
                return
            }

            var root = original
            var lanes = originalLanes
            item[key] = enabled
            if enabled, let approved {
                item["approved_cross_account_outbox_names"] = approved.names
            } else {
                item.removeValue(forKey: "approved_cross_account_outbox_names")
            }
            lanes[lane.slug] = item
            root["lanes"] = lanes
            let encoded = try JSONSerialization.data(withJSONObject: root, options: [.prettyPrinted, .sortedKeys])
            let fm = FileManager.default
            let tmp = url.deletingLastPathComponent().appendingPathComponent(".lanes-\(UUID().uuidString).tmp")
            let tempFD = open(tmp.path, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0o600)
            guard tempFD >= 0 else { throw LaneError(message: "无法创建私有临时文件，未保存。") }
            defer { try? fm.removeItem(at: tmp) }
            let handle = FileHandle(fileDescriptor: tempFD, closeOnDealloc: true)
            try handle.write(contentsOf: encoded)
            try handle.write(contentsOf: Data([10]))
            try handle.synchronize()
            try handle.close()
            let (latest, _, _) = try read()
            guard latest == before else {
                throw LaneError(message: "lanes.json 已被其他进程修改，未覆盖。")
            }
            _ = try fm.replaceItemAt(url, withItemAt: tmp, backupItemName: nil, options: [])
        }
    }

    @State private var lanes: [LaneEntry] = []
    @State private var loadedAt: Date?
    @State private var selected: LaneEntry?
    @State private var issue: String?

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: Theme.sectionGap) {
                HStack {
                    Text("专题 Lane 并发通道（\(lanes.count)）")
                        .font(Theme.heroTitleFont)
                        .foregroundStyle(Theme.textPrimary)
                    Spacer()
                    if let loadedAt {
                        Text(loadedAt.formatted(date: .omitted, time: .standard))
                            .font(Theme.metaFont)
                            .foregroundStyle(Theme.textSecondary)
                    }
                    Button("刷新") { Task { await reload() } }
                        .buttonStyle(SubtlePillButtonStyle())
                }
                if let issue {
                    Label(issue, systemImage: "exclamationmark.triangle")
                        .font(Theme.metaFont)
                        .foregroundStyle(Theme.statusWarn)
                }
                if lanes.isEmpty && issue == nil {
                    BentoCard(compact: true) {
                        Text("暂无专题通道")
                            .font(Theme.cardTitleFont)
                            .foregroundStyle(Theme.textSecondary)
                    }
                }
                let columns = Array(repeating: GridItem(.flexible(), spacing: Theme.gridGap), count: 2)
                LazyVGrid(columns: columns, spacing: Theme.gridGap) {
                    ForEach(lanes) { lane in laneCard(lane) }
                }
            }
            .padding(Theme.cardPadding)
        }
        .background(Theme.canvasBg)
        .task { await reload() }
        .sheet(item: $selected) { lane in
            SharingSheet(lane: lane)
        }
        .onChange(of: selected?.id) { _, id in
            if id == nil { Task { await reload() } }
        }
    }

    private func laneCard(_ lane: LaneEntry) -> some View {
        BentoCard(compact: true) {
            VStack(alignment: .leading, spacing: 9) {
                HStack {
                    Text(lane.title).font(Theme.cardTitleFont).lineLimit(1)
                    Spacer()
                    StatusDot(color: lane.conversationID.isEmpty ? Theme.textSecondary : Theme.statusOk,
                              label: lane.conversationID.isEmpty ? "待绑定" : "已绑定对话")
                }
                Text(lane.brief.isEmpty ? "专题独立推进通道" : lane.brief)
                    .font(Theme.metaFont)
                    .foregroundStyle(Theme.textSecondary)
                    .lineLimit(2)
                Text("\(lane.slug) · 累计派单 \(lane.runCount) 次")
                    .font(Theme.monoMetaFont)
                    .foregroundStyle(Theme.textSecondary)
                StatusDot(color: lane.sharing ? Theme.statusWarn : Theme.textSecondary,
                          label: lane.sharing ? "跨号文件名共享已开启" : "跨号文件名共享已关闭")
                HStack {
                    Button(lane.sharing ? "管理共享" : "跨号共享") { selected = lane }
                        .buttonStyle(SubtlePillButtonStyle())
                    if lane.outboxDir.hasPrefix("/") {
                        Button("打开产物") {
                            NSWorkspace.shared.open(URL(fileURLWithPath: lane.outboxDir, isDirectory: true))
                        }
                        .buttonStyle(SubtlePillButtonStyle())
                    }
                }
            }
            .foregroundStyle(Theme.textPrimary)
        }
    }

    @MainActor
    private func reload() async {
        do {
            lanes = try await Task.detached(priority: .utility) { try Registry.load() }.value
            issue = nil
            loadedAt = Date()
        } catch {
            lanes = []
            issue = "专题读取失败：\(error.localizedDescription)"
        }
    }

    private struct SharingSheet: View {
        let lane: LaneEntry

        @Environment(\.dismiss) private var dismiss
        @State private var preview: Preview?
        @State private var confirmed = false
        @State private var scanning = false
        @State private var saving = false
        @State private var issue: String?
        @State private var showError = false

        var body: some View {
            VStack(alignment: .leading, spacing: 12) {
                Text("跨号共享 · \(lane.title)")
                    .font(Theme.heroTitleFont)
                Text("只共享文件名，不共享文件内容。开启后，新号接力会重新筛选最近文件；将来符合规则的新文件名也可能被发送。")
                    .font(Theme.metaFont)
                    .foregroundStyle(Theme.textSecondary)
                BentoCard(compact: true) {
                    VStack(alignment: .leading, spacing: 7) {
                        Text("即将跨号共享的最近 3 个安全文件名").font(Theme.cardTitleFont)
                        if scanning {
                            ProgressView("正在只读扫描…").controlSize(.small)
                        } else if let preview {
                            if preview.names.isEmpty {
                                Text("暂无安全产物").font(Theme.metaFont)
                            } else {
                                ForEach(Array(preview.names.enumerated()), id: \.offset) { entry in
                                    Text(verbatim: entry.element).font(Theme.monoMetaFont).textSelection(.enabled)
                                }
                            }
                            Text("已自动屏蔽的敏感／隐藏文件数：\(preview.blockedCount)")
                                .font(Theme.metaFont)
                                .foregroundStyle(Theme.textSecondary)
                        } else {
                            Text(issue ?? "尚未取得预览").font(Theme.metaFont)
                        }
                    }
                }
                if !lane.sharing {
                    Toggle("我已核对上述文件名，并同意仅在本专题持续共享符合规则的文件名", isOn: $confirmed)
                        .toggleStyle(.checkbox)
                        .disabled(preview?.names.isEmpty != false || scanning || saving)
                }
                HStack {
                    Button("重新扫描") { Task { await refresh() } }
                        .disabled(scanning || saving)
                    Spacer()
                    Button("不更改") { dismiss() }.keyboardShortcut(.cancelAction)
                        .disabled(saving)
                    if lane.sharing {
                        Button("关闭共享", role: .destructive) { save(false) }
                            .disabled(saving)
                    } else {
                        Button("确认开启") { save(true) }
                            .disabled(!confirmed || preview?.names.isEmpty != false || scanning || saving)
                    }
                }
            }
            .padding(20)
            .frame(minWidth: 460, idealWidth: 520)
            .foregroundStyle(Theme.textPrimary)
            .background(Theme.canvasBg)
            .interactiveDismissDisabled(saving)
            .task { await refresh() }
            .alert("共享设置未确认保存", isPresented: $showError) {
                Button("知道了", role: .cancel) {}
            } message: {
                Text(issue ?? "遇到未知错误，请刷新检查当前开关。")
            }
        }

        @MainActor
        private func refresh() async {
            guard !scanning, !saving else { return }
            scanning = true
            confirmed = false
            preview = nil
            issue = nil
            defer { scanning = false }
            let path = lane.outboxDir
            do {
                preview = try await Task.detached(priority: .utility) { try Registry.scan(path) }.value
            } catch {
                issue = "预览失败：\(error.localizedDescription)"
            }
        }

        @MainActor
        private func save(_ enabled: Bool) {
            guard !saving, !enabled || (confirmed && preview?.names.isEmpty == false && !scanning) else { return }
            let approved = preview
            let entry = lane
            saving = true
            Task {
                defer { saving = false }
                do {
                    try await Task.detached(priority: .utility) {
                        try Registry.update(entry, enabled: enabled, approved: approved)
                    }.value
                    dismiss()
                } catch {
                    confirmed = false
                    preview = nil
                    issue = error.localizedDescription
                    showError = true
                }
            }
        }
    }
}
