import Cocoa
import SwiftUI

// MARK: - 治理看板数据模型（对齐 --cli-governance-snapshot）

struct GovernanceSnapshotPayload: Codable {
    let ok: Bool
    let generated_at: String
    let audit_days: Int
    let burn: GovernanceBurnInfo
    let pool: GovernancePoolInfo
    let mcp_drift: GovernanceMcpDriftInfo
    let cli_manifest: GovernanceCliManifestInfo
    let mcp_profiles: GovernanceMcpProfilesInfo?
}

struct GovernanceMcpProfilesInfo: Codable {
    let ok: Bool
    let status: String
    let target: String
    let total_servers: Int?
    let enabled_count: Int?
    let disabled_count: Int?
    let current_est_tokens: Int?
    let active_profile_id: String?
    let has_backup: Bool?
    let affected_symlink_accounts: [String]?
    let profiles: [GovernanceMcpProfileItem]?
}

struct GovernanceMcpProfileItem: Codable, Identifiable {
    let id: String
    let name: String
    let subtitle: String
    let enabled_count: Int
    let disabled_count: Int
    let est_tokens: Int
    let est_saved_tokens: Int
    let is_active: Bool
}

struct GovernanceBurnInfo: Codable {
    let overall_light: String
    let active_red_count: Int
    let active_yellow_count: Int
    let peak_red_count: Int
    let max_context_tokens: Int
    let total_model_switches: Int
    let total_image_mentions: Int
    let top_sessions: [GovernanceSessionItem]
}

struct GovernanceSessionItem: Codable, Identifiable {
    let account_id: String
    let conversation_id: String
    let active_risk: String
    let historical_peak_risk: String
    let latest_context_tokens: Int
    let peak_context_tokens: Int
    let model_switch_count: Int
    let image_mentions: Int

    var id: String { "\(account_id)-\(conversation_id)-\(latest_context_tokens)-\(peak_context_tokens)" }
}

struct GovernancePoolInfo: Codable {
    let budget_tokens: Int
    let estimated_tokens: Int
    let usage_pct: Double
    let over_budget: Bool
    let over_safe_accounts_count: Int
    let skills_count: Int
    let mcp_servers_count: Int
    let mcp_tools_count: Int
}

struct GovernanceMcpDriftInfo: Codable {
    let total_accounts: Int
    let aligned_count: Int
    let drift_count: Int
    let empty_blocked_count: Int
    let symlink_ctrl_count: Int
    let parse_error_count: Int
    let accounts: [GovernanceAccountItem]
}

struct GovernanceAccountItem: Codable, Identifiable {
    let account_id: String
    let badge: String
    let mcp_status: String
    let is_symlink: Bool
    let server_count: Int
    let missing_count: Int
    let extra_count: Int
    let diff_count: Int
    let pool_used_tokens_est: Int

    var id: String { account_id }
}

struct GovernanceCliManifestInfo: Codable {
    let manifest_dir: String
    let marker_status: String
    let snapshot_id: String
    let generated_at: String
    let approved_verified: Bool
    let approved_check_status: String
    let brew_count: Int
    let npm_count: Int
    let uv_count: Int
    let standalone_count: Int

    var totalCount: Int { brew_count + npm_count + uv_count + standalone_count }
}

// MARK: - 爆额与资产治理看板（Operate Mode + 单层 BentoCard）

struct GovernanceView: View {
    @ObservedObject var store: SwitchStore

    private func fmtTokens(_ n: Int) -> String {
        if n >= 1000 {
            return String(format: "%.1fK", Double(n) / 1000.0)
        }
        return "\(n)"
    }

    private func lightColor(_ light: String) -> Color {
        switch light {
        case "red": return Theme.statusErr
        case "yellow": return Theme.statusWarn
        default: return Theme.statusOk
        }
    }

    private func lightLabel(_ light: String) -> String {
        switch light {
        case "red": return "红灯 >150K"
        case "yellow": return "黄灯 >120K"
        default: return "绿灯健康"
        }
    }

    private func badgeInfo(_ badge: String) -> (String, Color) {
        switch badge {
        case "aligned": return ("已对齐", Theme.statusOk)
        case "symlink_ctrl": return ("对照软链", Theme.accent)
        case "drift": return ("存在漂移", Theme.statusWarn)
        case "empty_blocked": return ("0B 锁死", Theme.statusErr)
        case "parse_error": return ("解析异常", Theme.statusErr)
        default: return (badge, Theme.textSecondary)
        }
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: Theme.sectionGap) {
                headerBar

                if let err = store.governanceError, !err.isEmpty {
                    errorCard(err)
                }

                if store.isLoadingGovernance && store.governanceSnapshot == nil {
                    loadingCard
                } else if let snap = store.governanceSnapshot {
                    kpiRow(snap)
                    if let prof = snap.mcp_profiles, prof.ok, let items = prof.profiles, !items.isEmpty {
                        mcpProfilesCard(prof, items: items)
                    }
                    sessionsCard(snap)
                    accountsAndCliRow(snap)
                } else {
                    emptyCard
                }
            }
            .padding(Theme.cardPadding)
        }
        .background(Theme.canvasBg)
        .onAppear {
            if store.governanceSnapshot == nil && !store.isLoadingGovernance {
                store.fetchGovernanceSnapshot()
            }
        }
    }

    // MARK: - 顶栏操作区
    private var headerBar: some View {
        HStack(alignment: .center, spacing: 10) {
            VStack(alignment: .leading, spacing: 3) {
                Text("爆额红绿灯与跨端资产治理")
                    .font(.system(size: 16, weight: .semibold))
                    .foregroundStyle(Theme.textPrimary)
                Text("纯本地只读 · 120K/150K 爆额、20K 定制池、MCP 漂移与 CLI 清单")
                    .font(Theme.metaFont)
                    .foregroundStyle(Theme.textSecondary)
                    .lineLimit(1)
            }

            Spacer(minLength: 8)

            HStack(spacing: 4) {
                ForEach([1, 7], id: \.self) { d in
                    let active = store.governanceDays == d
                    Button(d == 1 ? "今日" : "近 7 天") {
                        store.governanceDays = d
                        store.fetchGovernanceSnapshot()
                    }
                    .font(.system(size: 12, weight: active ? .semibold : .regular))
                    .foregroundStyle(active ? Theme.textPrimary : Theme.textSecondary)
                    .padding(.horizontal, 10)
                    .padding(.vertical, 5)
                    .background(
                        RoundedRectangle(cornerRadius: 7, style: .continuous)
                            .fill(active ? Theme.cardBg : Color.clear)
                    )
                    .overlay(
                        RoundedRectangle(cornerRadius: 7, style: .continuous)
                            .stroke(active ? Theme.border : Color.clear, lineWidth: 1)
                    )
                    .buttonStyle(.plain)
                    .lineLimit(1)
                    .fixedSize(horizontal: true, vertical: false)
                }
            }
            .padding(3)
            .background(
                RoundedRectangle(cornerRadius: 9, style: .continuous)
                    .fill(Theme.subtleBg)
            )

            Button {
                store.exportCliManifests()
            } label: {
                Label(store.isExportingCliManifest ? "导出中…" : "刷新 CLI 清单", systemImage: "shippingbox")
                    .lineLimit(1)
                    .fixedSize(horizontal: true, vertical: false)
            }
            .buttonStyle(SubtlePillButtonStyle())
            .disabled(store.isExportingCliManifest || store.isLoadingGovernance)

            Button {
                store.fetchGovernanceSnapshot()
            } label: {
                Label(store.isLoadingGovernance ? "体检中…" : "立即体检", systemImage: "arrow.clockwise")
                    .lineLimit(1)
                    .fixedSize(horizontal: true, vertical: false)
            }
            .buttonStyle(PrimaryPillButtonStyle(compact: true, tint: Theme.accent))
            .disabled(store.isLoadingGovernance)
        }
    }

    // MARK: - 四列等高 KPI 卡片
    private func kpiRow(_ snap: GovernanceSnapshotPayload) -> some View {
        HStack(alignment: .top, spacing: Theme.gridGap) {
            BentoCard(compact: true, fillHeight: true) {
                VStack(alignment: .leading, spacing: 6) {
                    HStack(spacing: 6) {
                        Image(systemName: "flame.fill")
                            .font(.system(size: 12, weight: .semibold))
                            .foregroundStyle(lightColor(snap.burn.overall_light))
                        Text("会话爆额红绿灯")
                            .font(Theme.metaFont)
                            .foregroundStyle(Theme.textSecondary)
                            .lineLimit(1)
                    }
                    Text("\(snap.burn.active_red_count) 红 · \(snap.burn.active_yellow_count) 黄")
                        .font(.system(size: 20, weight: .semibold, design: .rounded))
                        .monospacedDigit()
                        .foregroundStyle(Theme.textPrimary)
                        .lineLimit(1)
                    Spacer(minLength: 0)
                    Text("峰值 \(fmtTokens(snap.burn.max_context_tokens)) · 切模 \(snap.burn.total_model_switches)")
                        .font(Theme.monoMetaFont)
                        .monospacedDigit()
                        .foregroundStyle(Theme.textSecondary)
                        .lineLimit(1)
                        .minimumScaleFactor(0.85)
                }
            }

            BentoCard(compact: true, fillHeight: true) {
                VStack(alignment: .leading, spacing: 6) {
                    HStack(spacing: 6) {
                        Image(systemName: "gauge.with.dots.needle.67percent")
                            .font(.system(size: 12, weight: .semibold))
                            .foregroundStyle(snap.pool.over_budget ? Theme.statusErr : (snap.pool.usage_pct >= 80 ? Theme.statusWarn : Theme.statusOk))
                        Text("20K 定制池水位")
                            .font(Theme.metaFont)
                            .foregroundStyle(Theme.textSecondary)
                            .lineLimit(1)
                    }
                    Text("\(fmtTokens(snap.pool.estimated_tokens)) / \(fmtTokens(snap.pool.budget_tokens))")
                        .font(.system(size: 20, weight: .semibold, design: .rounded))
                        .monospacedDigit()
                        .foregroundStyle(Theme.textPrimary)
                        .lineLimit(1)
                    Spacer(minLength: 0)
                    Text(String(format: "%.1f%% · %d Skills · %d 工具", snap.pool.usage_pct, snap.pool.skills_count, snap.pool.mcp_tools_count))
                        .font(Theme.monoMetaFont)
                        .monospacedDigit()
                        .foregroundStyle(Theme.textSecondary)
                        .lineLimit(1)
                        .minimumScaleFactor(0.85)
                }
            }

            BentoCard(compact: true, fillHeight: true) {
                VStack(alignment: .leading, spacing: 6) {
                    HStack(spacing: 6) {
                        Image(systemName: "server.rack")
                            .font(.system(size: 12, weight: .semibold))
                            .foregroundStyle(snap.mcp_drift.drift_count > 0 ? Theme.statusWarn : Theme.statusOk)
                        Text("多账号 MCP 状态")
                            .font(Theme.metaFont)
                            .foregroundStyle(Theme.textSecondary)
                            .lineLimit(1)
                    }
                    Text("\(snap.mcp_drift.drift_count) 漂移 · \(snap.mcp_drift.empty_blocked_count) 锁死")
                        .font(.system(size: 20, weight: .semibold, design: .rounded))
                        .monospacedDigit()
                        .foregroundStyle(Theme.textPrimary)
                        .lineLimit(1)
                    Spacer(minLength: 0)
                    Text("共 \(snap.mcp_drift.total_accounts) 号 · \(snap.mcp_drift.symlink_ctrl_count) 软链 · \(snap.mcp_drift.parse_error_count) 异常")
                        .font(Theme.monoMetaFont)
                        .monospacedDigit()
                        .foregroundStyle(Theme.textSecondary)
                        .lineLimit(1)
                        .minimumScaleFactor(0.85)
                }
            }

            BentoCard(compact: true, fillHeight: true) {
                VStack(alignment: .leading, spacing: 6) {
                    HStack(spacing: 6) {
                        Image(systemName: "checkmark.seal.fill")
                            .font(.system(size: 12, weight: .semibold))
                            .foregroundStyle(snap.cli_manifest.approved_verified ? Theme.statusOk : Theme.statusWarn)
                        Text("M5 ↔ 黑苹果 CLI")
                            .font(Theme.metaFont)
                            .foregroundStyle(Theme.textSecondary)
                            .lineLimit(1)
                    }
                    Text(snap.cli_manifest.approved_verified ? "已批准 (\(snap.cli_manifest.totalCount))" : "待定稿 (\(snap.cli_manifest.totalCount))")
                        .font(.system(size: 20, weight: .semibold, design: .rounded))
                        .monospacedDigit()
                        .foregroundStyle(Theme.textPrimary)
                        .lineLimit(1)
                    Spacer(minLength: 0)
                    Text("Brew \(snap.cli_manifest.brew_count) · npm \(snap.cli_manifest.npm_count) · uv \(snap.cli_manifest.uv_count)")
                        .font(Theme.monoMetaFont)
                        .monospacedDigit()
                        .foregroundStyle(Theme.textSecondary)
                        .lineLimit(1)
                }
            }
        }
        .fixedSize(horizontal: false, vertical: true)
    }

    // MARK: - 高危烧额会话列表
    private func sessionsCard(_ snap: GovernanceSnapshotPayload) -> some View {
        BentoCard {
            VStack(alignment: .leading, spacing: 12) {
                HStack(alignment: .center) {
                    Label("高危烧额会话 Top（120K 黄 / 150K 红）", systemImage: "exclamationmark.triangle.fill")
                        .font(Theme.cardTitleFont)
                        .foregroundStyle(Theme.textPrimary)
                    Spacer()
                    Text("大图提及 \(snap.burn.total_image_mentions) 次 · 建议超 120K 及时 /compact")
                        .font(Theme.metaFont)
                        .monospacedDigit()
                        .foregroundStyle(Theme.textSecondary)
                        .lineLimit(1)
                }

                if snap.burn.top_sessions.isEmpty {
                    Text("当前时间窗口内未检测到高危烧额会话，上下文水位健康。")
                        .font(Theme.metaFont)
                        .foregroundStyle(Theme.textSecondary)
                } else {
                    VStack(spacing: 0) {
                        ForEach(Array(snap.burn.top_sessions.enumerated()), id: \.element.id) { idx, item in
                            HStack(spacing: 12) {
                                StatusDot(color: lightColor(item.active_risk), label: lightLabel(item.active_risk))
                                    .frame(width: 96, alignment: .leading)

                                Text(item.account_id)
                                    .font(Theme.monoMetaFont)
                                    .foregroundStyle(Theme.textPrimary)
                                    .lineLimit(1)
                                    .frame(width: 148, alignment: .leading)

                                Text(item.conversation_id.isEmpty ? "—" : item.conversation_id)
                                    .font(Theme.monoMetaFont)
                                    .foregroundStyle(Theme.textSecondary)
                                    .lineLimit(1)
                                    .frame(width: 78, alignment: .leading)

                                Spacer(minLength: 4)

                                Text("当前 \(fmtTokens(item.latest_context_tokens))")
                                    .font(Theme.monoMetaFont)
                                    .monospacedDigit()
                                    .foregroundStyle(Theme.textPrimary)
                                    .frame(width: 92, alignment: .trailing)

                                Text("峰值 \(fmtTokens(item.peak_context_tokens))")
                                    .font(Theme.monoMetaFont)
                                    .monospacedDigit()
                                    .foregroundStyle(Theme.textSecondary)
                                    .frame(width: 92, alignment: .trailing)

                                Text("切模 \(item.model_switch_count) · 图 \(item.image_mentions)")
                                    .font(Theme.monoMetaFont)
                                    .monospacedDigit()
                                    .foregroundStyle(item.model_switch_count > 0 || item.image_mentions > 0 ? Theme.statusWarn : Theme.textSecondary)
                                    .frame(width: 112, alignment: .trailing)
                            }
                            .padding(.vertical, 7)

                            if idx < snap.burn.top_sessions.count - 1 {
                                Divider().opacity(0.45)
                            }
                        }
                    }
                }
            }
        }
    }

    // MARK: - 下方等高双卡：全账号 MCP 状态 + M5↔黑苹果 CLI 清单
    private func accountsAndCliRow(_ snap: GovernanceSnapshotPayload) -> some View {
        HStack(alignment: .top, spacing: Theme.gridGap) {
            BentoCard(fillHeight: true) {
                VStack(alignment: .leading, spacing: 10) {
                    HStack {
                        Label("全账号 MCP 漂移与隔离总表", systemImage: "square.stack.3d.up")
                            .font(Theme.cardTitleFont)
                            .foregroundStyle(Theme.textPrimary)
                        Spacer()
                        Text("主模板 \(snap.pool.mcp_servers_count) 项")
                            .font(Theme.monoMetaFont)
                            .monospacedDigit()
                            .foregroundStyle(Theme.textSecondary)
                    }

                    VStack(spacing: 0) {
                        ForEach(Array(snap.mcp_drift.accounts.enumerated()), id: \.element.id) { idx, acc in
                            let info = badgeInfo(acc.badge)
                            HStack(spacing: 8) {
                                Text(acc.account_id)
                                    .font(Theme.monoMetaFont)
                                    .foregroundStyle(Theme.textPrimary)
                                    .lineLimit(1)
                                Spacer(minLength: 4)
                                Text("\(acc.server_count) MCP")
                                    .font(Theme.monoMetaFont)
                                    .monospacedDigit()
                                    .foregroundStyle(Theme.textSecondary)
                                    .frame(width: 58, alignment: .trailing)
                                if acc.missing_count > 0 {
                                    Text("缺 \(acc.missing_count)")
                                        .font(Theme.monoMetaFont)
                                        .monospacedDigit()
                                        .foregroundStyle(Theme.statusWarn)
                                        .frame(width: 42, alignment: .trailing)
                                } else {
                                    Text("—")
                                        .font(Theme.monoMetaFont)
                                        .foregroundStyle(Theme.textSecondary)
                                        .frame(width: 42, alignment: .trailing)
                                }
                                StatusDot(color: info.1, label: info.0)
                                    .frame(width: 78, alignment: .trailing)
                            }
                            .padding(.vertical, 6)

                            if idx < snap.mcp_drift.accounts.count - 1 {
                                Divider().opacity(0.45)
                            }
                        }
                    }
                }
            }
            .frame(maxWidth: .infinity)

            BentoCard(fillHeight: true) {
                VStack(alignment: .leading, spacing: 12) {
                    HStack {
                        Label("M5 ↔ 黑苹果 CLI 清单状态", systemImage: "laptopcomputer.and.iphone")
                            .font(Theme.cardTitleFont)
                            .foregroundStyle(Theme.textPrimary)
                        Spacer()
                        StatusDot(
                            color: snap.cli_manifest.approved_verified ? Theme.statusOk : Theme.statusWarn,
                            label: snap.cli_manifest.approved_verified ? "已验签" : "草案"
                        )
                    }

                    VStack(alignment: .leading, spacing: 8) {
                        manifestMetaRow("批次快照", snap.cli_manifest.snapshot_id.isEmpty ? "未导出" : snap.cli_manifest.snapshot_id)
                        manifestMetaRow("校验状态", snap.cli_manifest.approved_check_status)
                        manifestMetaRow("Homebrew 通用", "\(snap.cli_manifest.brew_count) 项")
                        manifestMetaRow("npm 全局包", "\(snap.cli_manifest.npm_count) 项")
                        manifestMetaRow("uv 工具链", "\(snap.cli_manifest.uv_count) 项")
                        manifestMetaRow("官方独立 CLI", "\(snap.cli_manifest.standalone_count) 项（绝不含 Codex）")
                    }

                    Spacer(minLength: 8)

                    HStack(spacing: 8) {
                        Button {
                            let url = URL(fileURLWithPath: snap.cli_manifest.manifest_dir)
                            NSWorkspace.shared.open(url)
                        } label: {
                            Label("打开清单目录", systemImage: "folder")
                                .lineLimit(1)
                                .fixedSize(horizontal: true, vertical: false)
                        }
                        .buttonStyle(SubtlePillButtonStyle())

                        Spacer(minLength: 0)

                        Text("更新于 \(snap.generated_at.prefix(19))")
                            .font(Theme.monoMetaFont)
                            .monospacedDigit()
                            .foregroundStyle(Theme.textSecondary)
                            .lineLimit(1)
                    }
                }
            }
            .frame(width: 330)
        }
        .fixedSize(horizontal: false, vertical: true)
    }

    private func manifestMetaRow(_ key: String, _ val: String) -> some View {
        HStack {
            Text(key)
                .font(Theme.metaFont)
                .foregroundStyle(Theme.textSecondary)
            Spacer(minLength: 8)
            Text(val)
                .font(Theme.monoMetaFont)
                .monospacedDigit()
                .foregroundStyle(Theme.textPrimary)
                .lineLimit(1)
        }
    }

    // MARK: - 场景化 MCP Profile 切换（仅改 disabled 开关 + 0600 原子快照）
    private func mcpProfilesCard(_ info: GovernanceMcpProfilesInfo, items: [GovernanceMcpProfileItem]) -> some View {
        BentoCard {
            VStack(alignment: .leading, spacing: 12) {
                HStack(alignment: .center, spacing: 8) {
                    let symlinkNote: String = {
                        let syms = info.affected_symlink_accounts ?? []
                        return syms.isEmpty ? "主配置 · 重启生效" : "主配置 · 联动 \(syms.joined(separator: ",")) 软链 · 重启生效"
                    }()
                    Label("场景化 MCP Profile 切换（\(symlinkNote)）", systemImage: "slider.horizontal.3")
                        .font(Theme.cardTitleFont)
                        .foregroundStyle(Theme.textPrimary)
                        .lineLimit(1)
                        .minimumScaleFactor(0.9)

                    Spacer(minLength: 8)

                    Text("当前启用 \(info.enabled_count ?? 0)/\(info.total_servers ?? 0) · 约 \(fmtTokens(info.current_est_tokens ?? 0))/轮")
                        .font(Theme.monoMetaFont)
                        .monospacedDigit()
                        .foregroundStyle(Theme.textSecondary)
                        .lineLimit(1)

                    if info.has_backup == true {
                        Button {
                            store.restoreLastMcpProfile()
                        } label: {
                            Label("恢复快照", systemImage: "arrow.uturn.backward")
                                .lineLimit(1)
                                .fixedSize(horizontal: true, vertical: false)
                        }
                        .buttonStyle(SubtlePillButtonStyle())
                        .disabled(store.isApplyingMcpProfile)
                    }
                }

                HStack(alignment: .top, spacing: Theme.gridGap) {
                    ForEach(items) { item in
                        Button {
                            store.applyMcpProfile(item.id)
                        } label: {
                            VStack(alignment: .leading, spacing: 6) {
                                HStack(spacing: 4) {
                                    Text(item.name)
                                        .font(.system(size: 13, weight: .semibold))
                                        .foregroundStyle(Theme.textPrimary)
                                        .lineLimit(1)
                                    Spacer(minLength: 2)
                                    if item.is_active {
                                        Circle()
                                            .fill(Theme.statusOk)
                                            .frame(width: 7, height: 7)
                                    }
                                }

                                Text("\(item.enabled_count) 启 · \(item.disabled_count) 关")
                                    .font(Theme.monoMetaFont)
                                    .monospacedDigit()
                                    .foregroundStyle(Theme.textSecondary)
                                    .lineLimit(1)

                                Spacer(minLength: 0)

                                Group {
                                    if item.is_active {
                                        Text("当前已激活")
                                            .foregroundStyle(Theme.statusOk)
                                    } else if item.est_saved_tokens > 0 {
                                        Text("省 \(fmtTokens(item.est_saved_tokens))/轮")
                                            .foregroundStyle(Theme.accent)
                                    } else if item.est_saved_tokens < 0 {
                                        Text("增 \(fmtTokens(-item.est_saved_tokens))/轮")
                                            .foregroundStyle(Theme.statusWarn)
                                    } else {
                                        Text("等量切换")
                                            .foregroundStyle(Theme.textSecondary)
                                    }
                                }
                                .font(.system(size: 11, weight: .medium, design: .monospaced))
                                .monospacedDigit()
                                .lineLimit(1)
                                .minimumScaleFactor(0.85)
                            }
                            .padding(10)
                            .frame(maxWidth: .infinity, minHeight: 74, alignment: .topLeading)
                            .background(
                                RoundedRectangle(cornerRadius: 10, style: .continuous)
                                    .fill(item.is_active ? Theme.accent.opacity(0.08) : Theme.subtleBg)
                            )
                            .overlay(
                                RoundedRectangle(cornerRadius: 10, style: .continuous)
                                    .stroke(item.is_active ? Theme.accent.opacity(0.6) : Theme.border.opacity(0.7), lineWidth: item.is_active ? 1.5 : 1)
                            )
                        }
                        .buttonStyle(.plain)
                        .disabled(store.isApplyingMcpProfile)
                        .help(item.subtitle)
                    }
                }
            }
        }
    }

    // MARK: - Loading / Empty / Error 完整状态
    private var loadingCard: some View {
        BentoCard {
            HStack(spacing: 10) {
                ProgressView().controlSize(.small)
                Text("正在扫描多账号爆额会话、20K 定制池与 CLI 清单状态…")
                    .font(Theme.metaFont)
                    .foregroundStyle(Theme.textSecondary)
            }
            .padding(.vertical, 8)
        }
    }

    private var emptyCard: some View {
        BentoCard {
            HStack {
                Text("尚未加载治理体检快照。")
                    .font(Theme.metaFont)
                    .foregroundStyle(Theme.textSecondary)
                Spacer()
                Button("立即体检") {
                    store.fetchGovernanceSnapshot()
                }
                .buttonStyle(PrimaryPillButtonStyle(compact: true, tint: Theme.accent))
            }
        }
    }

    private func errorCard(_ message: String) -> some View {
        BentoCard {
            HStack(spacing: 10) {
                Image(systemName: "exclamationmark.octagon.fill")
                    .foregroundStyle(Theme.statusErr)
                Text(message)
                    .font(Theme.metaFont)
                    .foregroundStyle(Theme.textPrimary)
                Spacer()
                Button("重试") {
                    store.fetchGovernanceSnapshot()
                }
                .buttonStyle(SubtlePillButtonStyle())
            }
        }
    }
}
