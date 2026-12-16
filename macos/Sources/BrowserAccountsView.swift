import SwiftUI

// MARK: - 3 浏览器分工矩阵 Decodable 模型（对齐 server.py --cli-browser-matrix）

struct BrowserPolicyStatus: Decodable, Equatable {
    let doh_mode: String
    let doh_ok: Bool
    let quic_allowed: String
    let quic_ok: Bool
}

struct BrowserDivisionInfo: Decodable, Identifiable, Equatable {
    let browser: String
    let label: String
    let role_title: String
    let role_desc: String
    let installed: Bool
    let assigned_account: String
    let default_profile_dir: String
    let status: String
    let status_text: String
    let mixed_count: Int
    let profile_count: Int
    let policy: BrowserPolicyStatus
    let profiles: [EgoProfileInfo]

    var id: String { browser }
}

struct BrowserMatrixPayload: Decodable {
    let ok: Bool?
    let tabbit_account: String
    let browsers: [BrowserDivisionInfo]
    let watch_locks: [String: WatchLockInfo]
}

// MARK: - 一级栏目：浏览器账号（Chrome / Tabbit / ego lite 物理隔离分工 + 1 对 1 控制台）

struct BrowserAccountsView: View {
    @ObservedObject var store: SwitchStore
    @State private var egoFilter: EgoPoolFilter = .all

    private enum EgoPoolFilter: String, CaseIterable, Identifiable {
        case all = "全部"
        case clean = "干净单号"
        case mixed = "混登预警"
        case bound = "已绑定"
        var id: String { rawValue }
    }

    private var matrix: BrowserMatrixPayload? {
        store.browserMatrix
    }

    private var browsers: [BrowserDivisionInfo] {
        matrix?.browsers ?? []
    }

    private var egoDivision: BrowserDivisionInfo? {
        browsers.first(where: { $0.browser == "ego" })
    }

    private var egoProfiles: [EgoProfileInfo] {
        if let div = egoDivision, !div.profiles.isEmpty {
            return div.profiles
        }
        return store.egoProfiles
    }

    private var filteredEgoProfiles: [EgoProfileInfo] {
        switch egoFilter {
        case .all:
            return egoProfiles
        case .clean:
            return egoProfiles.filter { !$0.is_mixed }
        case .mixed:
            return egoProfiles.filter { $0.is_mixed }
        case .bound:
            return egoProfiles.filter { !$0.boundAccountId.isEmpty }
        }
    }

    private var tabbitCandidateEmails: [String] {
        var seen = Set<String>()
        var result: [String] = []
        let add: (String) -> Void = { raw in
            let cleaned = raw.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
            guard !cleaned.isEmpty, cleaned.contains("@") else { return }
            if !seen.contains(cleaned) {
                seen.insert(cleaned)
                result.append(cleaned)
            }
        }
        for acc in store.status?.accounts ?? [] {
            add(acc.displayEmail)
        }
        for div in browsers {
            for prof in div.profiles {
                for email in prof.emails {
                    add(email)
                }
            }
        }
        return result.sorted()
    }

    private func statusColor(for status: String) -> Color {
        switch status {
        case "ok": return Theme.statusOk
        case "error": return Theme.statusErr
        default: return Theme.statusWarn
        }
    }

    private func browserIcon(for key: String) -> String {
        switch key {
        case "chrome": return "globe"
        case "tabbit": return "macwindow"
        default: return "shield.lefthalf.filled"
        }
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: Theme.sectionGap) {
                headerBar
                divisionOverviewGrid
                egoPoolSection
            }
            .padding(Theme.cardPadding)
        }
        .background(Theme.canvasBg)
        .onAppear {
            store.refreshBrowserMatrix(showFeedback: false)
        }
    }

    // MARK: - 顶栏
    private var headerBar: some View {
        HStack(alignment: .center, spacing: 12) {
            VStack(alignment: .leading, spacing: 3) {
                Text("浏览器账号")
                    .font(Theme.heroTitleFont)
                    .foregroundStyle(Theme.textPrimary)
                Text("3 浏览器物理隔离分工 · 单号独占防关联（仅只读 JSON 元数据，零 Cookie 触碰）")
                    .font(Theme.metaFont)
                    .foregroundStyle(Theme.textSecondary)
            }
            Spacer(minLength: 8)
            Button {
                store.refreshBrowserMatrix(showFeedback: true)
            } label: {
                HStack(spacing: 6) {
                    Image(systemName: "arrow.clockwise")
                        .font(.system(size: 11, weight: .medium))
                    Text("刷新矩阵")
                        .font(Theme.metaFont)
                }
                .foregroundStyle(Theme.textPrimary)
                .padding(.horizontal, 12)
                .padding(.vertical, 6)
                .background(
                    RoundedRectangle(cornerRadius: 8, style: .continuous)
                        .fill(Theme.cardBg)
                )
                .overlay(
                    RoundedRectangle(cornerRadius: 8, style: .continuous)
                        .stroke(Theme.border, lineWidth: 1)
                )
            }
            .buttonStyle(.plain)
            .disabled(store.isBusy)
        }
    }

    // MARK: - 顶部 3 张浏览器分工总览卡（严格等高顶对齐）
    private var divisionOverviewGrid: some View {
        Group {
            if browsers.isEmpty {
                BentoCard(compact: true) {
                    Text("正在读取 Chrome / Tabbit / ego lite 本地配置...")
                        .font(Theme.bodyFont)
                        .foregroundStyle(Theme.textSecondary)
                }
            } else {
                HStack(alignment: .top, spacing: Theme.gridGap) {
                    ForEach(browsers) { div in
                        browserDivisionCard(div)
                            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .top)
                    }
                }
                .fixedSize(horizontal: false, vertical: true)
            }
        }
    }

    private func browserDivisionCard(_ div: BrowserDivisionInfo) -> some View {
        let dotColor = statusColor(for: div.status)
        return BentoCard(topAccent: dotColor, compact: true, fillHeight: true) {
            VStack(alignment: .leading, spacing: 10) {
                HStack(alignment: .center, spacing: 8) {
                    Image(systemName: browserIcon(for: div.browser))
                        .font(.system(size: 14, weight: .medium))
                        .foregroundStyle(Theme.textPrimary)
                        .frame(width: 24, height: 24)
                        .background(
                            RoundedRectangle(cornerRadius: 7, style: .continuous)
                                .fill(Theme.subtleBg)
                        )
                    VStack(alignment: .leading, spacing: 1) {
                        Text(div.label)
                            .font(Theme.cardTitleFont)
                            .foregroundStyle(Theme.textPrimary)
                            .lineLimit(1)
                            .minimumScaleFactor(0.85)
                        Text(div.role_title)
                            .font(Theme.metaFont)
                            .foregroundStyle(Theme.textSecondary)
                            .lineLimit(1)
                            .minimumScaleFactor(0.85)
                    }
                    Spacer(minLength: 4)
                    StatusDot(color: dotColor, label: div.status_text, size: 6)
                        .fixedSize(horizontal: true, vertical: false)
                }

                // 绑定账号展示区
                VStack(alignment: .leading, spacing: 5) {
                    Text(div.role_desc)
                        .font(Theme.metaFont)
                        .foregroundStyle(Theme.textSecondary)
                        .lineLimit(2)
                        .fixedSize(horizontal: false, vertical: true)

                    HStack(spacing: 6) {
                        Text(div.assigned_account.isEmpty ? "尚未指定主力 2 号" : div.assigned_account)
                            .font(Theme.monoMetaFont)
                            .foregroundStyle(div.assigned_account.isEmpty ? Theme.textSecondary : Theme.textPrimary)
                            .lineLimit(1)
                            .truncationMode(.middle)
                        Spacer(minLength: 4)
                        Text("\(div.profile_count) 个 Profile")
                            .font(Theme.metaFont)
                            .foregroundStyle(Theme.textSecondary)
                            .fixedSize(horizontal: true, vertical: false)
                    }
                    .padding(.horizontal, 8)
                    .padding(.vertical, 5)
                    .background(
                        RoundedRectangle(cornerRadius: 7, style: .continuous)
                            .fill(Theme.subtleBg)
                    )
                }

                // DoH / QUIC 策略状态行（不放混登角标，避免挤压 DoH/QUIC 截断）
                HStack(spacing: 10) {
                    StatusDot(
                        color: div.policy.doh_ok ? Theme.statusOk : Theme.statusErr,
                        label: div.policy.doh_ok ? "DoH: off" : "DoH: \(div.policy.doh_mode)",
                        size: 6
                    )
                    .fixedSize(horizontal: true, vertical: false)
                    StatusDot(
                        color: div.policy.quic_ok ? Theme.statusOk : Theme.statusWarn,
                        label: div.policy.quic_ok ? "QUIC: off" : "QUIC: \(div.policy.quic_allowed)",
                        size: 6
                    )
                    .fixedSize(horizontal: true, vertical: false)
                    Spacer(minLength: 0)
                }

                Spacer(minLength: 2)

                Rectangle()
                    .fill(Theme.hairline)
                    .frame(height: 0.5)

                // 操作按钮行（单行不折行，底边三卡严格齐平）
                HStack(spacing: 6) {
                    if div.browser == "chrome" {
                        openBrowserPill(title: "打开 Chrome", browser: "chrome", profileDir: div.default_profile_dir)
                            .disabled(!div.installed || store.isBusy)
                        Spacer(minLength: 0)
                    } else if div.browser == "tabbit" {
                        openBrowserPill(title: "打开 Tabbit", browser: "tabbit", profileDir: div.default_profile_dir)
                            .disabled(!div.installed || store.isBusy)
                        Spacer(minLength: 4)
                        tabbitAccountPickerMenu(currentEmail: matrix?.tabbit_account ?? "")
                    } else {
                        let cleanCount = max(0, div.profile_count - div.mixed_count)
                        Text("单号 \(cleanCount) · 混登 \(div.mixed_count)")
                            .font(Theme.metaFont.monospacedDigit())
                            .foregroundStyle(div.mixed_count > 0 ? Theme.statusErr : Theme.textSecondary)
                            .lineLimit(1)
                            .fixedSize(horizontal: true, vertical: false)
                        Spacer(minLength: 4)
                        Button("定位列表 ↓") {
                            egoFilter = div.mixed_count > 0 ? .mixed : .all
                        }
                        .font(Theme.metaFont)
                        .foregroundStyle(Theme.textPrimary)
                        .buttonStyle(.plain)
                        .fixedSize(horizontal: true, vertical: false)
                    }
                }
                .frame(minHeight: 26)
            }
        }
    }

    private func openBrowserPill(title: String, browser: String, profileDir: String) -> some View {
        Button {
            store.openBrowserProfile(browser: browser, profileDir: profileDir)
        } label: {
            HStack(spacing: 4) {
                Image(systemName: "arrow.up.forward.app")
                    .font(.system(size: 10.5, weight: .medium))
                Text(title)
                    .font(Theme.metaFont)
                    .lineLimit(1)
            }
            .foregroundStyle(Theme.textPrimary)
            .padding(.horizontal, 9)
            .padding(.vertical, 5)
            .background(
                RoundedRectangle(cornerRadius: 7, style: .continuous)
                    .fill(Theme.subtleBg)
            )
            .overlay(
                RoundedRectangle(cornerRadius: 7, style: .continuous)
                    .stroke(Theme.border, lineWidth: 0.5)
            )
            .fixedSize(horizontal: true, vertical: false)
        }
        .buttonStyle(.plain)
    }

    private func tabbitAccountPickerMenu(currentEmail: String) -> some View {
        Menu {
            if tabbitCandidateEmails.isEmpty {
                Text("暂无可选邮箱（请先登录 AGY 账号）")
            } else {
                ForEach(tabbitCandidateEmails, id: \.self) { email in
                    let isSel = (email.lowercased() == currentEmail.lowercased())
                    Button(isSel ? "✓ \(email)" : email) {
                        store.bindTabbitAccount(email)
                    }
                }
            }
            if !currentEmail.isEmpty {
                Divider()
                Button("清除 Tabbit 绑定") {
                    store.bindTabbitAccount("")
                }
            }
        } label: {
            HStack(spacing: 3) {
                Text(currentEmail.isEmpty ? "选主力 2 号" : "换主力 2 号")
                    .font(Theme.metaFont)
                    .foregroundStyle(Theme.textSecondary)
                    .lineLimit(1)
                Image(systemName: "chevron.down")
                    .font(.system(size: 9, weight: .medium))
                    .foregroundStyle(Theme.textSecondary)
            }
        }
        .menuStyle(.borderlessButton)
        .fixedSize(horizontal: true, vertical: false)
    }

    // MARK: - 下方：ego lite 账号池 1 对 1 隔离表
    private var egoPoolSection: some View {
        BentoCard {
            VStack(alignment: .leading, spacing: 12) {
                HStack(alignment: .center, spacing: 10) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text("ego lite 账号池 1 对 1 隔离表")
                            .font(Theme.cardTitleFont)
                            .foregroundStyle(Theme.textPrimary)
                        Text("防呆提示：建议在 ego lite 中将各单号 Profile 重命名为与 AGY 账号编号一致；混登壳（如 榨男-主力）禁止绑定。")
                            .font(Theme.metaFont)
                            .foregroundStyle(Theme.textSecondary)
                    }
                    Spacer(minLength: 8)
                    Menu {
                        let accounts = store.status?.accounts ?? []
                        if accounts.isEmpty {
                            Text("暂无可选 AGY 账号")
                        } else {
                            ForEach(accounts) { acc in
                                Button("为 \(acc.id) 新建干净 Profile 并绑定") {
                                    store.createCleanEgoProfile(acc.id)
                                }
                            }
                        }
                    } label: {
                        HStack(spacing: 4) {
                            Image(systemName: "plus.circle")
                                .font(.system(size: 11, weight: .semibold))
                            Text("新建干净 Profile")
                                .font(Theme.metaFont)
                        }
                        .foregroundStyle(Theme.textPrimary)
                        .padding(.horizontal, 9)
                        .padding(.vertical, 5)
                        .background(
                            RoundedRectangle(cornerRadius: 7, style: .continuous)
                                .fill(Theme.cardBg)
                        )
                        .overlay(
                            RoundedRectangle(cornerRadius: 7, style: .continuous)
                                .stroke(Theme.border, lineWidth: 1)
                        )
                    }
                    .menuStyle(.borderlessButton)
                    .fixedSize(horizontal: true, vertical: false)
                    .disabled(store.isBusy)
                    .help("自动创建全新独立 Ego Profile 目录并 1:1 绑定到指定账号")

                    HStack(spacing: 4) {
                        ForEach(EgoPoolFilter.allCases) { item in
                            let selected = (egoFilter == item)
                            Button {
                                egoFilter = item
                            } label: {
                                Text(item.rawValue)
                                    .font(Theme.metaFont)
                                    .foregroundStyle(selected ? Theme.textPrimary : Theme.textSecondary)
                                    .padding(.horizontal, 9)
                                    .padding(.vertical, 4)
                                    .background(
                                        RoundedRectangle(cornerRadius: 6, style: .continuous)
                                            .fill(selected ? Theme.cardBg : Color.clear)
                                    )
                            }
                            .buttonStyle(.plain)
                        }
                    }
                    .padding(3)
                    .background(
                        RoundedRectangle(cornerRadius: 8, style: .continuous)
                            .fill(Theme.subtleBg)
                    )
                }

                Rectangle()
                    .fill(Theme.border)
                    .frame(height: 1)

                if filteredEgoProfiles.isEmpty {
                    Text("当前筛选条件下无 ego lite Profile")
                        .font(Theme.bodyFont)
                        .foregroundStyle(Theme.textSecondary)
                        .padding(.vertical, 12)
                } else {
                    VStack(spacing: 8) {
                        ForEach(filteredEgoProfiles) { prof in
                            egoProfileRow(prof)
                        }
                    }
                }
            }
        }
    }

    private func egoProfileRow(_ prof: EgoProfileInfo) -> some View {
        let boundId = prof.boundAccountId
        let watchLock: WatchLockInfo? = {
            guard !boundId.isEmpty else { return nil }
            let lock = matrix?.watch_locks[boundId] ?? store.watchLocks[boundId]
            return (lock?.isActiveNow == true) ? lock : nil
        }()
        let dotColor: Color = prof.is_mixed
            ? Theme.statusErr
            : (boundId.isEmpty ? Theme.textSecondary.opacity(0.45) : Theme.statusOk)
        let needsRenameHint = !boundId.isEmpty && prof.display_name != boundId

        return HStack(alignment: .center, spacing: 12) {
            // 左列：Profile 状态点 + 名称 + 目录名
            HStack(spacing: 8) {
                Circle()
                    .fill(dotColor)
                    .frame(width: 7, height: 7)
                VStack(alignment: .leading, spacing: 2) {
                    HStack(spacing: 6) {
                        Text(prof.display_name)
                            .font(.system(size: 13, weight: .semibold))
                            .foregroundStyle(Theme.textPrimary)
                            .lineLimit(1)
                        Text(prof.dir_name)
                            .font(Theme.monoMetaFont)
                            .foregroundStyle(Theme.textSecondary)
                            .padding(.horizontal, 6)
                            .padding(.vertical, 1.5)
                            .background(
                                RoundedRectangle(cornerRadius: 5, style: .continuous)
                                    .fill(Theme.subtleBg)
                            )
                        if needsRenameHint {
                            Text("建议改名: \(boundId)")
                                .font(Theme.metaFont)
                                .foregroundStyle(Theme.textSecondary)
                                .padding(.horizontal, 6)
                                .padding(.vertical, 1.5)
                                .background(
                                    RoundedRectangle(cornerRadius: 5, style: .continuous)
                                        .stroke(Theme.border, lineWidth: 1)
                                )
                        }
                    }

                    if prof.is_mixed {
                        Text("混登预警：检测到 \(prof.email_count) 个账号（\(prof.emails.prefix(3).joined(separator: ", "))\(prof.email_count > 3 ? " 等" : "")）")
                            .font(Theme.metaFont)
                            .foregroundStyle(Theme.textSecondary)
                            .lineLimit(1)
                            .truncationMode(.tail)
                    } else if prof.primaryEmail.isEmpty && !boundId.isEmpty {
                        let boundEmail = store.status?.accounts.first(where: { $0.id == boundId })?.displayEmail ?? boundId
                        Text("干净新窗口 · 首次打开请仅登录 \(boundEmail)（严禁混登）")
                            .font(Theme.metaFont)
                            .foregroundStyle(Theme.accent)
                            .lineLimit(1)
                            .truncationMode(.middle)
                    } else {
                        Text(prof.primaryEmail.isEmpty ? "未检测到已登录 Google 账号" : prof.primaryEmail)
                            .font(Theme.monoMetaFont)
                            .foregroundStyle(Theme.textSecondary)
                            .lineLimit(1)
                            .truncationMode(.middle)
                    }
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)

            // 中列：绑定 AGY 账号 + 48h 观察锁状态
            HStack(spacing: 8) {
                if let lock = watchLock {
                    StatusDot(color: Theme.statusWarn, label: "观察锁 \(lock.shortRemainingText)", size: 6.5)
                }
                if !boundId.isEmpty {
                    Text("已绑 \(boundId)")
                        .font(Theme.monoMetaFont)
                        .foregroundStyle(Theme.textPrimary)
                        .padding(.horizontal, 8)
                        .padding(.vertical, 3)
                        .background(
                            RoundedRectangle(cornerRadius: 6, style: .continuous)
                                .fill(Theme.subtleBg)
                        )
                } else if !prof.is_mixed {
                    Text("未绑定")
                        .font(Theme.metaFont)
                        .foregroundStyle(Theme.textSecondary)
                }
            }

            // 右列：打开专属浏览器 + 绑定/解绑菜单
            HStack(spacing: 8) {
                if prof.is_mixed {
                    Text("混登禁止绑定")
                        .font(Theme.metaFont)
                        .foregroundStyle(Theme.textSecondary)
                        .padding(.horizontal, 9)
                        .padding(.vertical, 5)
                        .background(
                            RoundedRectangle(cornerRadius: 7, style: .continuous)
                                .fill(Theme.subtleBg)
                        )
                } else {
                    openBrowserPill(title: "打开专属浏览器", browser: "ego", profileDir: prof.dir_name)
                        .disabled(store.isBusy)

                    egoBindAccountMenu(prof: prof, boundId: boundId)
                }
            }
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 10)
        .background(
            RoundedRectangle(cornerRadius: 10, style: .continuous)
                .fill(Theme.canvasBg.opacity(0.65))
        )
        .overlay(
            RoundedRectangle(cornerRadius: 10, style: .continuous)
                .stroke(Theme.border, lineWidth: 0.75)
        )
    }

    private func egoBindAccountMenu(prof: EgoProfileInfo, boundId: String) -> some View {
        let accounts = store.status?.accounts ?? []
        return Menu {
            if !boundId.isEmpty {
                Button("解绑当前账号（\(boundId)）") {
                    store.bindEgoProfile(boundId, profileDir: "")
                }
                Divider()
            }
            if accounts.isEmpty {
                Text("暂无可选 AGY 账号")
            } else {
                ForEach(accounts) { acc in
                    let isSelf = (acc.id == boundId)
                    let emailTag = acc.displayEmail.isEmpty ? "" : " · \(acc.displayEmail)"
                    Button(isSelf ? "✓ \(acc.id)\(emailTag)" : "绑定到 \(acc.id)\(emailTag)") {
                        store.bindEgoProfile(acc.id, profileDir: prof.dir_name)
                    }
                    .disabled(isSelf)
                }
            }
        } label: {
            Image(systemName: "link")
                .font(.system(size: 11, weight: .medium))
                .foregroundStyle(Theme.textSecondary)
                .frame(width: 28, height: 26)
                .background(
                    RoundedRectangle(cornerRadius: 7, style: .continuous)
                        .fill(Theme.cardBg)
                )
                .overlay(
                    RoundedRectangle(cornerRadius: 7, style: .continuous)
                        .stroke(Theme.border, lineWidth: 1)
                )
        }
        .menuStyle(.borderlessButton)
        .fixedSize(horizontal: true, vertical: false)
        .help("绑定或解绑 AGY 账号")
    }
}
