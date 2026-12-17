import Cocoa
import SwiftUI

// MARK: - 2. 账号池页（家庭组分区折叠 + 主号强区分 + 结构化分组编辑器）
struct AccountsView: View {
    @ObservedObject var store: SwitchStore
    @State private var filter: String = "all"
    @State private var onlyGemini4: Bool = false
    @State private var layoutMode: String = UserDefaults.standard.string(forKey: "agy_layout") ?? "grid"
    @State private var groupByFamily: Bool = UserDefaults.standard.object(forKey: "agy_group_family") == nil ? true : UserDefaults.standard.bool(forKey: "agy_group_family")
    @State private var sinkUsedToday: Bool = UserDefaults.standard.object(forKey: "agy_sink_used_today") == nil ? true : UserDefaults.standard.bool(forKey: "agy_sink_used_today")
    @State private var collapsedGroups: Set<String> = []
    @State private var searchText: String = ""

    @State private var showAddSheet: Bool = false
    @State private var newAccId: String = ""
    @State private var newAccGroup: String = ""
    @State private var newAccIsManager: Bool = false
    @State private var newAccNote: String = ""
    @State private var launchAfterAdd: Bool = false

    @State private var editingNoteAcc: AccountInfo? = nil
    @State private var deletingAcc: AccountInfo? = nil
    @State private var showDeleteConfirm: Bool = false

    private func accountSortRank(_ acc: AccountInfo) -> Int {
        if acc.running { return 0 }
        let isReady = acc.logged_in && acc.health != "cooldown" && !acc.isAnomalous
        if isReady {
            if acc.id == "main" { return 1 }
            return acc.hasGemini4 ? 2 : 3
        }
        if acc.health == "cooldown" { return 4 }
        return 5
    }

    private func isWatchLocked(_ acc: AccountInfo) -> Bool {
        store.watchLocks[acc.id]?.isActiveNow == true
    }

    private func isUsedToday(_ acc: AccountInfo) -> Bool {
        acc.running || acc.health == "cooldown" || acc.recencyTier == "recent_5h" || acc.recencyBadgeText.hasPrefix("今日用过")
    }

    private func nextRelaySuggestions(_ items: [AccountInfo]) -> [AccountInfo] {
        let candidates = sortAccountsForDisplay(items.filter { $0.isRelayReady })
        let tier1 = candidates.filter { $0.hasGemini4 && !isUsedToday($0) }
        let tier2 = candidates.filter { $0.hasGemini4 && isUsedToday($0) && $0.recencyTier != "recent_5h" }
        let tier3 = candidates.filter { !$0.hasGemini4 && !isUsedToday($0) }
        return Array((tier1 + tier2 + tier3).prefix(2))
    }

    @ViewBuilder
    private func renderPartitionedAccounts(_ items: [AccountInfo], activeGroupKey: String?, topRecId: String?) -> some View {
        let anomalous = items.filter { $0.isAnomalous }
        let normalItems = items.filter { !$0.isAnomalous }
        let watched = normalItems.filter { isWatchLocked($0) && !$0.running }.sorted { (a: AccountInfo, b: AccountInfo) -> Bool in
            let ra = store.watchLocks[a.id]?.until_ts ?? 0
            let rb = store.watchLocks[b.id]?.until_ts ?? 0
            if ra != rb { return ra < rb }
            return a.label.localizedStandardCompare(b.label) == .orderedAscending
        }
        let assigned = normalItems.filter { $0.isAssignedExternal && !$0.running }
        let activePool = normalItems.filter { (!isWatchLocked($0) && !$0.isAssignedExternal) || $0.running }
        let fresh = activePool.filter { !isUsedToday($0) }.sorted { a, b in
            if let top = topRecId {
                if a.id == top && b.id != top { return true }
                if b.id == top && a.id != top { return false }
            }
            if a.hasGemini4 != b.hasGemini4 { return a.hasGemini4 }
            if a.turns_7d != b.turns_7d { return a.turns_7d < b.turns_7d }
            return (a.last_used_ts ?? 0) < (b.last_used_ts ?? 0)
        }
        let usedToday = activePool.filter { isUsedToday($0) }.sorted { a, b in
            if a.running != b.running { return a.running }
            let aDone = (a.turns_5h == 0 && a.recencyTier != "recent_5h" && a.health != "cooldown" && a.cooldown_remaining_min == 0)
            let bDone = (b.turns_5h == 0 && b.recencyTier != "recent_5h" && b.health != "cooldown" && b.cooldown_remaining_min == 0)
            if aDone != bDone { return aDone }
            if a.estimatedResetMin != b.estimatedResetMin { return a.estimatedResetMin < b.estimatedResetMin }
            return a.label.localizedStandardCompare(b.label) == .orderedAscending
        }
        if sinkUsedToday && (!fresh.isEmpty || !usedToday.isEmpty || !assigned.isEmpty || !watched.isEmpty || !anomalous.isEmpty) && (
            (!fresh.isEmpty && !usedToday.isEmpty) || !assigned.isEmpty || !watched.isEmpty || !anomalous.isEmpty
        ) {
            VStack(alignment: .leading, spacing: 14) {
                if !fresh.isEmpty {
                    VStack(alignment: .leading, spacing: 8) {
                        Text("满血可切 · 按 7d 轻载优先 (\(fresh.count))")
                            .font(DS.fontSub)
                            .foregroundColor(.secondary)
                        renderAccounts(fresh, activeGroupKey: activeGroupKey, topRecId: topRecId)
                    }
                }
                if !usedToday.isEmpty {
                    VStack(alignment: .leading, spacing: 8) {
                        Text("使用中 / 5h 冷却中 · 按回血时间排序 (\(usedToday.count))")
                            .font(DS.fontSub)
                            .foregroundColor(.secondary)
                        renderAccounts(usedToday, activeGroupKey: activeGroupKey, topRecId: topRecId)
                    }
                }
                if !assigned.isEmpty {
                    VStack(alignment: .leading, spacing: 8) {
                        Text("外部专属 · 不参与本机接力 (\(assigned.count))")
                            .font(DS.fontSub)
                            .foregroundColor(Theme.statusWarn)
                        renderAccounts(assigned, activeGroupKey: activeGroupKey, topRecId: topRecId)
                    }
                }
                if !watched.isEmpty {
                    VStack(alignment: .leading, spacing: 8) {
                        Text("观察 / 待处理 (\(watched.count))")
                            .font(DS.fontSub)
                            .foregroundColor(Theme.statusWarn)
                        renderAccounts(watched, activeGroupKey: activeGroupKey, topRecId: topRecId)
                    }
                }
                if !anomalous.isEmpty {
                    VStack(alignment: .leading, spacing: 8) {
                        Text("异常 / 重复槽位 (\(anomalous.count))")
                            .font(DS.fontSub)
                            .foregroundColor(.secondary)
                        renderAccounts(anomalous, activeGroupKey: activeGroupKey, topRecId: topRecId)
                    }
                }
            }
        } else {
            renderAccounts(items, activeGroupKey: activeGroupKey, topRecId: topRecId)
        }
    }

    private func sortAccountsForDisplay(_ items: [AccountInfo]) -> [AccountInfo] {
        items.sorted { a, b in
            if a.id == "main" && b.id != "main" { return true }
            if b.id == "main" && a.id != "main" { return false }
            return a.label.localizedStandardCompare(b.label) == .orderedAscending
        }
    }

    private func buildSections(_ list: [AccountInfo]) -> [(key: String, tint: Color, isSoloSection: Bool, items: [AccountInfo])] {
        var bucket: [String: (tint: Color, items: [AccountInfo])] = [:]
        for acc in list {
            let fam = FamilyVisual.from(acc)
            var entry = bucket[fam.groupKey] ?? (tint: fam.tint, items: [])
            entry.items.append(acc)
            bucket[fam.groupKey] = entry
        }
        return bucket.map { (k, v) in
            let sortedItems = sortAccountsForDisplay(v.items)
            let isSolo = k != "未分组" && sortedItems.contains(where: { $0.isSoloGroup })
            return (key: k, tint: v.tint, isSoloSection: isSolo, items: sortedItems)
        }.sorted { a, b in
            if a.key == "未分组" { return false }
            if b.key == "未分组" { return true }
            if a.isSoloSection != b.isSoloSection { return a.isSoloSection }
            return a.key < b.key
        }
    }

    @ViewBuilder
    private func renderAccounts(_ items: [AccountInfo], activeGroupKey: String?, topRecId: String?) -> some View {
        if layoutMode == "list" {
            LazyVStack(spacing: 8) {
                ForEach(items) { acc in
                    AccountListRow(
                        acc: acc,
                        isBusy: store.isBusy,
                        onSwitch: { store.switchTo(acc.id) },
                        onToggleCooldown: { store.setCooldown(acc.id, hours: acc.health == "cooldown" ? 0 : 5) },
                        onEditNote: { editingNoteAcc = acc },
                        onDelete: {
                            deletingAcc = acc
                            showDeleteConfirm = true
                        },
                        isTopRecommended: (acc.id == topRecId),
                        onExhaustAndSwitchNext: (acc.running && topRecId != nil && topRecId != acc.id)
                            ? { store.markExhaustedAndSwitch(from: acc.id, to: topRecId!) }
                            : nil,
                        guardStore: store
                    )
                }
            }
        } else if layoutMode == "compact" {
            LazyVGrid(columns: DS.compactGridColumns, spacing: 10) {
                ForEach(items) { acc in
                    CompactMiniAccountCard(
                        acc: acc,
                        isBusy: store.isBusy,
                        onSwitch: { store.switchTo(acc.id) },
                        onEditNote: { editingNoteAcc = acc },
                        onSetModelTier: { tier in store.setModelTier(acc.id, tier: tier) }
                    )
                }
            }
        } else {
            LazyVGrid(columns: DS.cardGridColumns, spacing: DS.gridSpacing) {
                ForEach(items) { acc in
                    CockpitStyleAccountCard(
                        acc: acc,
                        isBusy: store.isBusy,
                        activeGroupKey: activeGroupKey,
                        isTopRecommended: acc.id == topRecId,
                        isSelected: store.inspectedAccountId == acc.id,
                        onSelect: {
                            withAnimation(.easeOut(duration: 0.15)) {
                                store.inspectedAccountId = (store.inspectedAccountId == acc.id) ? nil : acc.id
                            }
                        },
                        onSwitch: { store.switchTo(acc.id) },
                        onToggleCooldown: { store.setCooldown(acc.id, hours: acc.health == "cooldown" ? 0 : 5) },
                        onEditNote: { store.inspectedAccountId = acc.id },
                        onDelete: {
                            deletingAcc = acc
                            showDeleteConfirm = true
                        },
                        onSetModelTier: { tier in store.setModelTier(acc.id, tier: tier) },
                        guardStore: store
                    )
                }
            }
        }
    }

    var body: some View {
        let all = store.status?.accounts ?? []
        let activeAcc = all.first(where: { $0.running })
        let activeGroupKey = activeAcc.map { FamilyVisual.from($0).groupKey }
        let topRecId = store.topRecommendedAccount?.id
        let filtered = sortAccountsForDisplay(all.filter { acc in
            let matchFilter = (filter == "all")
                || (filter == "fresh" && !isUsedToday(acc) && !isWatchLocked(acc) && !acc.isAssignedExternal && !acc.isAnomalous)
                || (filter == "used" && isUsedToday(acc) && !isWatchLocked(acc) && !acc.isAssignedExternal && !acc.isAnomalous)
                || (filter == "assigned" && acc.isAssignedExternal)
                || (filter == "watch" && isWatchLocked(acc))
                || (filter == "pending" && (acc.isAnomalous || acc.health == "cooldown"))
            let matchG4 = !onlyGemini4 || acc.hasGemini4
            let q = searchText.trimmingCharacters(in: .whitespaces)
            let matchSearch = q.isEmpty
                || acc.label.localizedCaseInsensitiveContains(q)
                || acc.displayEmail.localizedCaseInsensitiveContains(q)
                || acc.groupLetter.localizedCaseInsensitiveContains(q)
                || acc.note.localizedCaseInsensitiveContains(q)
                || acc.displayModelBadge.localizedCaseInsensitiveContains(q)
            return matchFilter && matchG4 && matchSearch
        })
        let sections = buildSections(filtered)

        VStack(alignment: .leading, spacing: 12) {
            // 响应式双行工具栏：全屏舒展、并屏窄窗绝不挤压成竖条或裁字
            VStack(alignment: .leading, spacing: 9) {
                // 第 1 行：搜索框 + 全局操作
                HStack(spacing: 8) {
                    TextField("搜索账号名、邮箱、家庭组或 G4...", text: $searchText)
                        .textFieldStyle(.roundedBorder)
                        .frame(minWidth: 160, maxWidth: 280)

                    Spacer(minLength: 8)

                    if all.contains(where: { $0.health == "cooldown" }) {
                        Button("解除冷却") { store.clearAllCooldowns() }
                            .buttonStyle(SubtlePillButtonStyle())
                            .fixedSize(horizontal: true, vertical: false)
                    }

                    Button(action: { store.refresh(showFeedback: true) }) {
                        Label("刷新", systemImage: "arrow.clockwise")
                    }
                    .buttonStyle(SubtlePillButtonStyle())
                    .fixedSize(horizontal: true, vertical: false)

                    Button(action: {
                        newAccId = ""
                        newAccGroup = ""
                        newAccIsManager = false
                        newAccNote = ""
                        launchAfterAdd = false
                        showAddSheet = true
                    }) {
                        Label("添加账号", systemImage: "plus")
                    }
                    .buttonStyle(PrimaryPillButtonStyle(compact: true))
                    .fixedSize(horizontal: true, vertical: false)
                }

                // 第 2 行：自适应状态筛选 + G4 专属过滤 + 分组/布局视图控制（窄窗自动换行绝不重叠）
                let g4Count = all.filter { $0.hasGemini4 && !$0.isDuplicate }.count
                let assignedCount = all.filter { $0.isAssignedExternal }.count
                let watchCount = all.filter { isWatchLocked($0) }.count
                let pendingCount = all.filter { $0.isAnomalous || $0.health == "cooldown" }.count
                let statusPicker = Picker("", selection: $filter) {
                    Text("全部 (\(all.count))").tag("all")
                    Text("满血可切 (\(all.filter { !isUsedToday($0) && !isWatchLocked($0) && !$0.isAssignedExternal && !$0.isAnomalous }.count))").tag("fresh")
                    Text("已用 (\(all.filter { isUsedToday($0) && !isWatchLocked($0) && !$0.isAssignedExternal && !$0.isAnomalous }.count))").tag("used")
                    if assignedCount > 0 {
                        Text("专属 (\(assignedCount))").tag("assigned")
                    }
                    if watchCount > 0 {
                        Text("观察 (\(watchCount))").tag("watch")
                    }
                    if pendingCount > 0 {
                        Text("异常 (\(pendingCount))").tag("pending")
                    }
                }
                .pickerStyle(.segmented)
                .fixedSize(horizontal: true, vertical: false)

                let g4ToggleBtn = Button(action: { onlyGemini4.toggle() }) {
                    HStack(spacing: 4) {
                        Image(systemName: "sparkles")
                            .font(.system(size: 11, weight: .semibold))
                        Text("仅看 G4 (\(g4Count))")
                            .font(DS.fontSub)
                    }
                    .foregroundColor(onlyGemini4 ? DS.brandBlue : .primary)
                    .padding(.horizontal, 10)
                    .padding(.vertical, 5)
                    .background(
                        Capsule()
                            .fill(onlyGemini4 ? DS.brandBlue.opacity(0.10) : DS.cardBg)
                            .overlay(Capsule().stroke(onlyGemini4 ? DS.brandBlue.opacity(0.35) : DS.border, lineWidth: 1))
                    )
                }
                .buttonStyle(.plain)
                .fixedSize(horizontal: true, vertical: false)
                .help("只显示已升级 Gemini 4 的账号（可在卡片右键手动标记 G4 / G3.8）")

                let rightControls = HStack(spacing: 8) {
                    Button(action: {
                        sinkUsedToday.toggle()
                        UserDefaults.standard.set(sinkUsedToday, forKey: "agy_sink_used_today")
                    }) {
                        HStack(spacing: 4) {
                            Image(systemName: "arrow.down.to.line")
                                .font(.system(size: 11, weight: .semibold))
                            Text("已用沉底")
                                .font(DS.fontSub)
                        }
                        .foregroundColor(sinkUsedToday ? DS.brandBlue : .primary)
                        .padding(.horizontal, 10)
                        .padding(.vertical, 5)
                        .background(
                            Capsule()
                                .fill(sinkUsedToday ? DS.brandBlue.opacity(0.10) : DS.cardBg)
                                .overlay(Capsule().stroke(sinkUsedToday ? DS.brandBlue.opacity(0.35) : DS.border, lineWidth: 1))
                        )
                    }
                    .buttonStyle(.plain)
                    .fixedSize(horizontal: true, vertical: false)
                    .help("开启后将今日已用/使用中的账号沉底分区，组内仍按序号排列")

                    Button(action: {
                        groupByFamily.toggle()
                        UserDefaults.standard.set(groupByFamily, forKey: "agy_group_family")
                    }) {
                        HStack(spacing: 4) {
                            Image(systemName: groupByFamily ? "rectangle.3.group.fill" : "square.grid.2x2")
                                .font(.system(size: 11))
                            Text(groupByFamily ? "按家庭组" : "平铺")
                                .font(.system(size: 11, weight: .semibold))
                        }
                        .foregroundColor(groupByFamily ? DS.brandBlue : .primary)
                        .padding(.horizontal, 10)
                        .padding(.vertical, 5)
                        .background(
                            Capsule()
                                .fill(groupByFamily ? DS.brandBlue.opacity(0.12) : DS.cardBg)
                                .overlay(Capsule().stroke(groupByFamily ? DS.brandBlue.opacity(0.35) : DS.border, lineWidth: 1))
                        )
                    }
                    .buttonStyle(.plain)
                    .fixedSize(horizontal: true, vertical: false)

                    Picker("", selection: $layoutMode) {
                        Image(systemName: "square.grid.2x2").tag("grid")
                        Image(systemName: "square.grid.3x3").tag("compact")
                        Image(systemName: "list.bullet").tag("list")
                    }
                    .pickerStyle(.segmented)
                    .frame(width: 96)
                    .fixedSize(horizontal: true, vertical: false)
                    .onChange(of: layoutMode) { _, newVal in
                        UserDefaults.standard.set(newVal, forKey: "agy_layout")
                    }
                }

                ViewThatFits(in: .horizontal) {
                    HStack(spacing: 10) {
                        statusPicker
                        g4ToggleBtn
                        Spacer(minLength: 8)
                        rightControls
                    }
                    VStack(alignment: .leading, spacing: 8) {
                        HStack(spacing: 10) {
                            statusPicker
                            Spacer(minLength: 4)
                        }
                        HStack(spacing: 8) {
                            g4ToggleBtn
                            Spacer(minLength: 6)
                            rightControls
                        }
                    }
                }
            }
            .padding(.horizontal, DS.pagePadding)
            .padding(.top, 14)

            ScrollView {
                if groupByFamily && sections.contains(where: { $0.key != "未分组" }) {
                    VStack(alignment: .leading, spacing: 18) {
                        ForEach(sections, id: \.key) { sec in
                            let loggedCount = sec.items.filter { $0.logged_in }.count
                            let isCurrentGroup = sec.key != "未分组" && sec.key == activeGroupKey
                            let isCollapsed = collapsedGroups.contains(sec.key)
                            let subtitle = sec.isSoloSection
                                ? "独享 AI Pro · 跨组切号首选"
                                : (isCurrentGroup ? "当前运行所在组 · 切号建议避开" : "已登录 \(loggedCount)/\(sec.items.count)")

                            VStack(alignment: .leading, spacing: 10) {
                                Button(action: {
                                    if isCollapsed { collapsedGroups.remove(sec.key) } else { collapsedGroups.insert(sec.key) }
                                }) {
                                    HStack(spacing: 8) {
                                        Image(systemName: isCollapsed ? "chevron.right" : "chevron.down")
                                            .font(.system(size: 10, weight: .bold))
                                            .foregroundColor(.secondary)
                                            .frame(width: 12)
                                        RoundedRectangle(cornerRadius: 2.5)
                                            .fill(sec.tint)
                                            .frame(width: 4, height: 15)
                                        Text(sec.key)
                                            .font(.system(size: 13, weight: .bold))
                                            .foregroundColor(.primary)
                                        Text("\(sec.items.count) 个账号")
                                            .font(.system(size: 11, weight: .medium))
                                            .foregroundColor(.secondary)
                                            .padding(.horizontal, 7)
                                            .padding(.vertical, 2)
                                            .background(Capsule().fill(Color.primary.opacity(0.05)))
                                        Text(subtitle)
                                            .font(.system(size: 11, weight: (isCurrentGroup || sec.isSoloSection) ? .semibold : .regular))
                                            .foregroundColor(sec.isSoloSection ? DS.brandGreen : (isCurrentGroup ? DS.brandOrange : .secondary))
                                        Spacer()
                                    }
                                    .padding(.horizontal, 2)
                                    .contentShape(Rectangle())
                                }
                                .buttonStyle(.plain)

                                if !isCollapsed {
                                    renderPartitionedAccounts(sec.items, activeGroupKey: activeGroupKey, topRecId: topRecId)
                                }
                            }
                        }
                    }
                    .padding(.horizontal, 20)
                    .padding(.bottom, 24)
                } else {
                    renderPartitionedAccounts(filtered, activeGroupKey: activeGroupKey, topRecId: topRecId)
                        .padding(.horizontal, 20)
                        .padding(.bottom, 24)
                }
            }
        }
        .background(DS.canvasBg)
        .sheet(isPresented: $showAddSheet) {
            VStack(alignment: .leading, spacing: 14) {
                Text("添加新的隔离账号").font(.title3.bold())
                Text("自动创建独立 HOME 目录、软链全部共享 Skills 与桌面 .app 启动器，创建后走官方 Google 登录一次即可。")
                    .font(.caption).foregroundColor(.secondary)

                TextField("账号标识（如 11-myaccount）", text: $newAccId).textFieldStyle(.roundedBorder)

                VStack(alignment: .leading, spacing: 6) {
                    Text("所属 Google 家庭组（可选）").font(.caption).foregroundColor(.secondary)
                    Picker("", selection: $newAccGroup) {
                        Text("未分组").tag("")
                        ForEach(["A", "B", "C", "D", "E", "F"], id: \.self) { g in
                            Text("\(g) 组").tag(g)
                        }
                    }
                    .pickerStyle(.segmented)
                }

                if !newAccGroup.isEmpty {
                    Picker("组内角色", selection: $newAccIsManager) {
                        Text("★ 主账号 (管理员)").tag(true)
                        Text("成员 (子账号)").tag(false)
                    }
                    .pickerStyle(.segmented)
                }

                TextField("补充说明（可选，如 绑定邮箱 / 独享）", text: $newAccNote).textFieldStyle(.roundedBorder)
                Toggle("创建后立即切换到此号并打开登录", isOn: $launchAfterAdd).font(.callout)

                HStack {
                    Spacer()
                    Button("取消") { showAddSheet = false }
                    Button("确认创建") {
                        let idClean = newAccId.trimmingCharacters(in: .whitespaces)
                        if !idClean.isEmpty {
                            let composed = FamilyVisual.composeNote(
                                group: newAccGroup,
                                isManager: newAccIsManager,
                                isSolo: false,
                                isFlagged: false,
                                note: newAccNote
                            )
                            store.addAccount(id: idClean, note: composed, launchNow: launchAfterAdd)
                            showAddSheet = false
                        }
                    }
                    .buttonStyle(PrimaryPillButtonStyle(compact: true))
                    .disabled(newAccId.trimmingCharacters(in: .whitespaces).isEmpty)
                }
            }
            .padding(20)
            .frame(width: 440)
        }
        .sheet(item: $editingNoteAcc) { acc in
            NoteEditorSheet(
                title: "设置家庭组与备注：\(acc.label)",
                acc: acc,
                onCancel: { editingNoteAcc = nil },
                onSave: { newNote in
                    store.updateNote(acc.id, note: newNote)
                    editingNoteAcc = nil
                }
            )
        }
        .alert("确认删除账号？", isPresented: $showDeleteConfirm, presenting: deletingAcc) { target in
            Button("取消", role: .cancel) { deletingAcc = nil }
            Button("移入废纸篓", role: .destructive) {
                store.deleteAccount(target.id)
                deletingAcc = nil
            }
        } message: { target in
            Text("将把 \(target.label) 的隔离目录和桌面启动器安全移入废纸篓，随时可恢复。")
        }
    }
}
