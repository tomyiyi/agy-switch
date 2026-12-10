import SwiftUI

// MARK: - Browser Guard Decodable Models (对齐 server.py --cli-list-ego-profiles)

struct EgoProfileInfo: Decodable, Identifiable, Equatable {
    let browser: String?
    let browser_label: String?
    let dir_name: String
    let display_name: String
    let emails: [String]
    let email_count: Int
    let is_mixed: Bool
    let is_last_used: Bool?
    let active_time: Double?
    let bound_account_id: String?

    var id: String { dir_name }

    var boundAccountId: String {
        (bound_account_id ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
    }

    var primaryEmail: String {
        emails.first ?? ""
    }
}

struct WatchLockInfo: Decodable, Equatable {
    let until_ts: Double
    let hours: Double
    let reason: String
    let created_ts: Double?
    let remaining_seconds: Double?
    let remaining_hours: Double

    var isActiveNow: Bool {
        until_ts > Date().timeIntervalSince1970
    }

    var liveRemainingHours: Double {
        max(0.0, (until_ts - Date().timeIntervalSince1970) / 3600.0)
    }

    var shortRemainingText: String {
        let hrs = liveRemainingHours
        if hrs < 1.0 {
            let mins = max(1, Int((hrs * 60.0).rounded()))
            return "\(mins)m"
        }
        if hrs >= 10.0 {
            return "\(Int(hrs.rounded()))h"
        }
        return String(format: "%.1fh", hrs)
    }
}

struct EgoProfilesResponse: Decodable {
    let ok: Bool?
    let profiles: [EgoProfileInfo]
    let watch_locks: [String: WatchLockInfo]
}

// MARK: - 账号卡片防风控条（极简双色字体 + 专属 Ego 浏览器 1-to-1 + 48h 观察锁）

struct AccountBrowserGuardStrip: View {
    @ObservedObject var store: SwitchStore
    let accId: String

    private var boundProfile: EgoProfileInfo? {
        store.egoProfiles.first(where: { $0.boundAccountId == accId })
    }

    private var activeWatchLock: WatchLockInfo? {
        guard let lock = store.watchLocks[accId], lock.isActiveNow else { return nil }
        return lock
    }

    private var cleanAvailableProfiles: [EgoProfileInfo] {
        store.egoProfiles.filter { !$0.is_mixed }
    }

    private var mixedProfiles: [EgoProfileInfo] {
        store.egoProfiles.filter { $0.is_mixed }
    }

    var body: some View {
        HStack(spacing: 6) {
            if let lock = activeWatchLock {
                watchLockPill(lock)
            }

            if let prof = boundProfile {
                if prof.is_mixed {
                    mixedBoundBadge(prof)
                } else {
                    openBrowserButton(prof)
                }
            } else if activeWatchLock == nil {
                unboundHintLabel
            }

            Spacer(minLength: 4)

            guardActionMenu
        }
        .padding(.horizontal, 8)
        .padding(.vertical, 5)
        .background(
            RoundedRectangle(cornerRadius: 8, style: .continuous)
                .fill(Theme.subtleBg)
        )
        .overlay(
            RoundedRectangle(cornerRadius: 8, style: .continuous)
                .stroke(Theme.border.opacity(0.85), lineWidth: 0.75)
        )
    }

    private func watchLockPill(_ lock: WatchLockInfo) -> some View {
        Menu {
            if !lock.reason.isEmpty {
                Text("原因：\(lock.reason)")
            }
            Text("剩余：约 \(lock.shortRemainingText)")
            Divider()
            Button("解除观察锁") {
                store.setWatchLock(accId, hours: 0, reason: "")
            }
            Button("重置为 48h 观察锁") {
                store.setWatchLock(accId, hours: 48, reason: lock.reason.isEmpty ? "高敏操作保护期" : lock.reason)
            }
        } label: {
            HStack(spacing: 5) {
                Circle()
                    .fill(Theme.statusWarn)
                    .frame(width: 6.5, height: 6.5)
                Text("观察锁 剩余 \(lock.shortRemainingText)")
                    .font(Theme.metaFont)
                    .foregroundStyle(Theme.textPrimary)
                    .lineLimit(1)
            }
        }
        .menuStyle(.borderlessButton)
        .fixedSize(horizontal: true, vertical: false)
        .help(lock.reason.isEmpty ? "该账号处于高敏观察期，切号前将二次确认（点击可解除）" : "观察锁原因：\(lock.reason)")
    }

    private func openBrowserButton(_ prof: EgoProfileInfo) -> some View {
        Button {
            store.openEgoProfile(accId)
        } label: {
            HStack(spacing: 5) {
                Circle()
                    .fill(Theme.statusOk)
                    .frame(width: 6.5, height: 6.5)
                Image(systemName: "safari")
                    .font(.system(size: 10.5, weight: .medium))
                    .foregroundStyle(Theme.textSecondary)
                Text(activeWatchLock == nil ? "打开专属浏览器 · \(prof.display_name)" : prof.display_name)
                    .font(Theme.metaFont)
                    .foregroundStyle(Theme.textPrimary)
                    .lineLimit(1)
                    .truncationMode(.tail)
            }
        }
        .buttonStyle(.plain)
        .disabled(store.isBusy)
        .help("启动独立 Ego 窗口：\(prof.display_name) (\(prof.dir_name))")
    }

    private func mixedBoundBadge(_ prof: EgoProfileInfo) -> some View {
        HStack(spacing: 5) {
            Circle()
                .fill(Theme.statusErr)
                .frame(width: 6.5, height: 6.5)
            Text("已绑混登壳 · \(prof.display_name) (\(prof.email_count)号)")
                .font(Theme.metaFont)
                .foregroundStyle(Theme.textPrimary)
                .lineLimit(1)
                .truncationMode(.tail)
        }
        .help("该 Ego Profile 检测到多号混登，请立即解绑并改绑独立单号 Profile")
    }

    private var unboundHintLabel: some View {
        HStack(spacing: 5) {
            Circle()
                .fill(Theme.textSecondary.opacity(0.45))
                .frame(width: 6, height: 6)
            Text("未绑专属浏览器")
                .font(Theme.metaFont)
                .foregroundStyle(Theme.textSecondary)
                .lineLimit(1)
        }
    }

    private var guardActionMenu: some View {
        Menu {
            if let prof = boundProfile, !prof.is_mixed {
                Button("打开专属浏览器（\(prof.display_name)）") {
                    store.openEgoProfile(accId)
                }
                Divider()
            }

            Menu(boundProfile == nil ? "绑定专属 Ego Profile" : "更换专属 Ego Profile") {
                if store.egoProfiles.isEmpty {
                    Text("未检测到本机 Ego Profile")
                } else {
                    ForEach(cleanAvailableProfiles) { prof in
                        let owner = prof.boundAccountId
                        let isSelf = (owner == accId)
                        let occupiedByOther = (!owner.isEmpty && !isSelf)
                        let emailSuffix = prof.primaryEmail.isEmpty ? "" : " · \(prof.primaryEmail)"
                        let title = isSelf
                            ? "✓ \(prof.display_name) (\(prof.dir_name))"
                            : (occupiedByOther
                                ? "\(prof.display_name)（已绑 \(owner)）"
                                : "\(prof.display_name) (\(prof.dir_name))\(emailSuffix)")

                        Button(title) {
                            store.bindEgoProfile(accId, profileDir: prof.dir_name)
                        }
                        .disabled(occupiedByOther || isSelf)
                    }

                    if !mixedProfiles.isEmpty {
                        Divider()
                        ForEach(mixedProfiles) { prof in
                            Button("⊘ \(prof.display_name)（\(prof.email_count)号混登 · 禁止绑定）") {}
                                .disabled(true)
                        }
                    }
                }

                if boundProfile != nil {
                    Divider()
                    Button("解绑当前 Ego Profile") {
                        store.bindEgoProfile(accId, profileDir: "")
                    }
                }

                Divider()
                Button("刷新 Ego Profile 列表") {
                    store.refreshBrowserGuard(showFeedback: true)
                }
            }

            Divider()

            if activeWatchLock != nil {
                Button("解除观察锁") {
                    store.setWatchLock(accId, hours: 0, reason: "")
                }
                Button("续期为 48h 观察锁") {
                    store.setWatchLock(accId, hours: 48, reason: "高敏操作保护期")
                }
            } else {
                Button("挂 48h 高敏观察锁") {
                    store.setWatchLock(accId, hours: 48, reason: "高敏操作保护期")
                }
                Button("挂 24h 观察锁") {
                    store.setWatchLock(accId, hours: 24, reason: "短期观察保护")
                }
            }
        } label: {
            Image(systemName: "shield.lefthalf.filled")
                .font(.system(size: 11, weight: .medium))
                .foregroundStyle(Theme.textSecondary)
        }
        .menuStyle(.borderlessButton)
        .fixedSize(horizontal: true, vertical: false)
        .help("专属浏览器绑定与 48h 观察锁设置")
    }
}
