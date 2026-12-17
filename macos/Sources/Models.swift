import Cocoa
import SwiftUI

let APP_VERSION: String = (Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String) ?? "9.1.0"

enum ToastKind {
    case info, success, warning, error
}

struct CockpitQuotaInfo: Decodable {
    let updated_at: String
    /// 快照距今多少分钟（由后端按 updated_ts 计算）
    let updated_age_min: Int?
    let g4_neon_pct: Int?
    let g4_carbon_pct: Int?
    let g4_flash_pct: Int?
    let claude_pct: Int?
    let g4_reset_at: String?
    let g4_reset_in_min: Int?

    /// 超过 4 小时即视为过期——与 relay_strategy 的 QUOTA_STALE_SEC 口径一致。
    var isStale: Bool { (updated_age_min ?? 0) > 240 }

    /// 人读的过期时长：8 天前 / 3.2 小时前
    var stalenessText: String {
        let m = updated_age_min ?? 0
        if m >= 1440 { return "\(m / 1440) 天前" }
        if m >= 60 { return String(format: "%.1f 小时前", Double(m) / 60.0) }
        return "\(m) 分钟前"
    }
}

struct AccountInfo: Decodable, Identifiable {
    let id: String
    let label: String
    let email: String?
    let note: String
    let family_group: String?
    let is_manager: Bool?
    let solo_group: Bool?
    let explicit_solo: Bool?
    let flagged: Bool?
    let email_mismatch: Bool?
    let mismatch_hint: String?
    let clean_note: String?
    let recommend_reason: String?
    let logged_in: Bool
    let calibrated: Bool
    let remain_5h_pct: Int
    let remain_7d_pct: Int
    let app_exists: Bool
    let running: Bool
    let pid: Int
    let health: String
    let turns_5h: Int
    let turns_today: Int?
    let weighted_turns_5h: Double?
    let pool_turns_5h: [String: Int]?
    let quota_exhausted_signal: Bool?
    let assigned_to: String?
    let excluded_from_relay: Bool?
    let limit_5h: Int
    let reset_5h_min: Int
    let window_5h_start: String?
    let reset_5h_at: String?
    let active_min_5h: Int?
    let active_min_today: Int?
    let idle_hours: Double?
    let weekly_load_tier: String?
    let turns_7d: Int
    let limit_7d: Int
    let kb_7d: Double
    let latest_active: String
    let last_switch_in: String?
    let last_switch_out: String?
    let last_session_min: Int?
    let recency_tier: String?
    let recency_label: String?
    let last_used_ts: Int?
    let cooldown_remaining_min: Int
    let duplicate_of: String?
    let pace_5h: String?
    let pace_5h_label: String?
    let model_tier: String?
    let model_badge: String?
    let has_gemini4: Bool?
    let model_tier_source: String?
    let detected_models: [String]?
    let cockpit_quota: CockpitQuotaInfo?

    var groupLetter: String { (family_group ?? "").uppercased() }
    var isGroupManager: Bool { is_manager ?? false }
    var isSoloGroup: Bool { solo_group ?? false }
    var isExplicitSolo: Bool { explicit_solo ?? false }
    var isFlagged: Bool { flagged ?? false }
    var isEmailMismatch: Bool { email_mismatch ?? false }
    var displayMismatchHint: String { mismatch_hint ?? "" }
    var displayCleanNote: String { clean_note ?? note }
    var recommendTag: String { recommend_reason ?? "" }
    var displayEmail: String { (email ?? "").trimmingCharacters(in: .whitespacesAndNewlines) }
    var duplicateTarget: String { (duplicate_of ?? "").trimmingCharacters(in: .whitespacesAndNewlines) }
    var isDuplicate: Bool { !duplicateTarget.isEmpty }
    var assignedLabel: String { (assigned_to ?? "").trimmingCharacters(in: .whitespacesAndNewlines) }
    var isAssignedExternal: Bool { (excluded_from_relay ?? false) || !assignedLabel.isEmpty }
    var isAnomalous: Bool { !logged_in || isFlagged || isEmailMismatch || isDuplicate }
    var isRelayReady: Bool { logged_in && !running && health != "cooldown" && !isAnomalous && !isAssignedExternal }
    var hasGemini4: Bool { has_gemini4 ?? false }
    var modelTierCode: String { model_tier ?? "unknown" }
    var displayModelBadge: String { model_badge ?? "未探测" }
    var paceCode: String { pace_5h ?? "idle" }
    var paceLabel: String { pace_5h_label ?? "" }
    var displaySwitchIn: String { (last_switch_in ?? "").trimmingCharacters(in: .whitespacesAndNewlines) }
    var displaySwitchOut: String { (last_switch_out ?? "").trimmingCharacters(in: .whitespacesAndNewlines) }
    var sessionDurationMin: Int { last_session_min ?? 0 }
    var recencyTier: String {
        if let t = recency_tier, !t.isEmpty { return t }
        if !logged_in { return "unlogged" }
        if running { return "running" }
        if health == "cooldown" || cooldown_remaining_min > 0 { return "cooldown" }
        if turns_5h > 0 { return "recent_5h" }
        return "idle_ready"
    }
    var recencyBadgeText: String {
        let lbl = (recency_label ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        if !lbl.isEmpty { return lbl }
        switch recencyTier {
        case "unlogged": return "待登录"
        case "running": return "使用中"
        case "cooldown": return "冷却中"
        case "recent_5h": return "5h内用过"
        default: return "可用"
        }
    }
    var cleanModelTag: String {
        if hasGemini4 { return "G4" }
        if modelTierCode == "g38" { return "G3.8" }
        return ""
    }
    var estimatedResetMin: Int {
        if cooldown_remaining_min > 0 { return cooldown_remaining_min }
        if reset_5h_min > 0 { return reset_5h_min }
        if let ts = last_used_ts, ts > 0 {
            let rem = Int((Double(ts) + 5.0 * 3600.0 - Date().timeIntervalSince1970) / 60.0)
            if rem > 0 { return rem }
        }
        return 0
    }
    private static func formatETA(minutesFromNow mins: Int) -> String {
        let target = Date().addingTimeInterval(Double(max(1, mins)) * 60.0)
        let f = DateFormatter()
        f.dateFormat = "HH:mm"
        return f.string(from: target)
    }
    var activeMin5h: Int { active_min_5h ?? 0 }
    var activeMinToday: Int { active_min_today ?? 0 }
    var turnsToday: Int { turns_today ?? 0 }
    var window5hStart: String { (window_5h_start ?? "").trimmingCharacters(in: .whitespacesAndNewlines) }
    var reset5hAt: String { (reset_5h_at ?? "").trimmingCharacters(in: .whitespacesAndNewlines) }
    var idleHours: Double { idle_hours ?? 0 }
    var weeklyLoadTier: String {
        if let t = weekly_load_tier, !t.isEmpty { return t }
        if turns_7d >= 240 { return "heavy" }
        if turns_7d >= 120 { return "medium" }
        return "light"
    }
    var weeklyLoadShort: String {
        switch weeklyLoadTier {
        case "heavy": return "偏重"
        case "medium": return "中载"
        default: return "轻载"
        }
    }
    var idleSummaryText: String {
        if latest_active == "从未" { return "全新满血" }
        if idleHours >= 48 { return "已静置 \(Int(idleHours / 24))天" }
        if idleHours >= 1 { return "已静置 \(Int(idleHours))h" }
        return "刚刚恢复"
    }
    var recoveryHeadline: String {
        if !logged_in { return "待登录" }
        if running {
            if activeMin5h > 0 { return "使用中 · 近5h聊 \(activeMin5h)m" }
            if sessionDurationMin > 0 { return "使用中 · 已开 \(sessionDurationMin)m" }
            return "当前使用中"
        }
        if health == "cooldown" || cooldown_remaining_min > 0 {
            let m = max(1, cooldown_remaining_min)
            return "冷却中 · 约 \(m / 60)h\(m % 60)m"
        }
        if turns_5h > 0 || recencyTier == "recent_5h" {
            let m = estimatedResetMin
            return m > 0 ? "约 \(m / 60)h\(m % 60)m 满血" : "5h 内已用"
        }
        if turnsToday > 0 || recencyBadgeText.hasPrefix("今日用过") {
            return "已恢复 · 今日用过"
        }
        return "满血 · \(idleSummaryText)"
    }
    var recoverySubline: String {
        if !logged_in { return "需先登录" }
        if running {
            if !window5hStart.isEmpty && !reset5hAt.isEmpty {
                return "5h窗 \(window5hStart)起 · 预计 \(reset5hAt) 重置"
            }
            return turns_5h > 0 ? "近 5h 已跑 \(turns_5h) 轮" : "5h 窗口尚未开启"
        }
        if health == "cooldown" || cooldown_remaining_min > 0 {
            return "预计 \(Self.formatETA(minutesFromNow: cooldown_remaining_min)) 解除 · 上次 \(latest_active)"
        }
        if turns_5h > 0 || recencyTier == "recent_5h" {
            if !window5hStart.isEmpty && !reset5hAt.isEmpty {
                return "\(window5hStart)起聊\(max(1, activeMin5h))m · \(reset5hAt) 满血"
            }
            let m = estimatedResetMin
            return m > 0 ? "预计 \(Self.formatETA(minutesFromNow: m)) 满血" : "等待 5h 窗口重置"
        }
        if turnsToday > 0 || recencyBadgeText.hasPrefix("今日用过") {
            return "今日聊 \(max(1, activeMinToday))m · 7d \(weeklyLoadShort)"
        }
        return latest_active == "从未" ? "7d 轻载 · 推荐优先" : "上次 \(latest_active) · 7d \(weeklyLoadShort)"
    }
    var detectedModelsList: [String] { detected_models ?? [] }
    var shortTitle: String {
        if id == "main" && !displayEmail.isEmpty {
            let prefix = displayEmail.split(separator: "@").first.map(String.init) ?? ""
            if !prefix.isEmpty { return "0-\(prefix)" }
        }
        return label
    }
}

struct SessionInfo: Decodable, Identifiable {
    var id: String { path }
    let account_id: String
    let account_label: String
    let conv_id: String
    let path: String
    let time: String
}

struct HandoffHistItem: Decodable, Identifiable {
    var id: String { name }
    let name: String
    let kb: Double
    let time: String
}

struct SwitchRecord: Decodable, Identifiable {
    var id: String { "\(time)-\(from_id)-\(to_id)" }
    let time: String
    let from_id: String
    let to_id: String
    let from_group: String?
    let to_group: String?
    let cross_group: Bool?
    let reason: String?
}


struct ClashNodeCandidate: Decodable, Identifiable {
    var id: String { name }
    let name: String
    let delay_ms: Int
    let type: String?
    let selected: Bool
}

struct ClashGroupInfo: Decodable, Identifiable {
    var id: String { name }
    let name: String
    let active_node: String
    let delay_ms: Int
    let candidates: [ClashNodeCandidate]
}

struct ClashStatusInfo: Decodable {
    let available: Bool
    let active_group: String
    let active_node: String
    let delay_ms: Int
    let candidates: [ClashNodeCandidate]
    let groups: [ClashGroupInfo]?
}

struct NetworkStatusInfo: Decodable {
    let ok: Bool
    let exit_ip: String
    let country: String
    let region: String
    let org: String
    let isp: String?
    let ip_type: String?
    let ip_type_label: String?
    let latency_ms: Int
    let antigravity_ok: Bool
    let auth_ok: Bool
    let clean_for_antigravity: Bool
    let error_message: String
    let clash: ClashStatusInfo?

    var badgeTitle: String {
        if !clean_for_antigravity {
            return country.isEmpty ? "⚠️ 节点异常" : "⚠️ \(country) 受限"
        }
        let loc = country.isEmpty ? "已连通" : country
        let ipTag = (ip_type == "residential") ? " · 住宅" : ((ip_type == "vps_dedicated") ? " · 独享VPS" : ((ip_type == "hosting") ? " · 机房" : ""))
        if let c = clash, c.available, !c.active_node.isEmpty {
            return "\(loc)\(ipTag) · \(c.active_node)"
        }
        return "\(loc)\(ipTag) · \(latency_ms)ms"
    }

    var helpDetail: String {
        if clean_for_antigravity {
            let ipPart = exit_ip.isEmpty ? "IP未知" : exit_ip
            let regPart = region.isEmpty ? (country.isEmpty ? "可用区域" : country) : region
            let typePart = (ip_type_label?.isEmpty == false) ? " · \(ip_type_label!)" : ""
            let nodePart = (clash?.available == true && !(clash?.active_node.isEmpty ?? true)) ? " · 节点: \(clash!.active_node)" : ""
            return "出口: \(ipPart) (\(regPart))\(typePart)\(nodePart) · 点击管理节点"
        }
        return error_message.isEmpty ? "当前节点处于不可用地区或鉴权失败 · 点击切换健康节点" : "\(error_message) · 点击切换健康节点"
    }
}

struct BlockedSwitchAlert: Identifiable {
    let id = UUID()
    let targetId: String
    let title: String
    let message: String
    let cancelTitle: String
    var allowForce: Bool = true
}

struct LongSessionGuard: Decodable {
    let should_warn: Bool
    let risk_level: String?
    let conv_id: String
    let turns: Int
    let context_tokens: Int
    let handoff_refreshed: Bool
    let reason: String

    var effectiveRiskLevel: String {
        if let rl = risk_level, !rl.isEmpty { return rl }
        if context_tokens >= 150_000 { return "red" }
        if context_tokens >= 120_000 { return "yellow" }
        return "green"
    }
}

/// 接力决策计划（由 relay_strategy.py 计算，纯本地只读，零网络）
struct RelayPlan: Decodable {
    let strategy: String?
    let pool: String?
    let emergency: Bool?
    let should_switch: Bool?
    let blocked_reason: String?
    let reason: String?
    let running_label: String?
    let delta_remain_pct: Double?
    let reason_lines: [String]?

    /// 给 UI 一句话结论
    var headline: String { reason ?? "" }
    var isBlocked: Bool { !(blocked_reason ?? "").isEmpty }
    /// 是否建议切号（缺字段时按「不建议」处理，宁可不折腾）
    var wantsSwitch: Bool { should_switch ?? false }
}

struct StatusPayload: Decodable {
    let version: String?
    let relay_prompt: String?
    let workspace: String
    let workspaces: [String]?
    let running_id: String
    let recommended_ids: [String]?
    let accounts: [AccountInfo]
    let sessions: [SessionInfo]
    let warn_5h_limit: Int
    let warn_7d_limit: Int
    let handoff_preview: String
    let handoff_updated: String
    let handoff_history: [HandoffHistItem]?
    let last_switch: String?
    let switch_history: [SwitchRecord]?
    let auto_paste: Bool?
    let zh_ui_enabled: Bool?
    let group_nodes: [String: String]?
    let account_nodes: [String: String]?
    let workspace_git: WorkspaceGitInfo?
    let workspace_groups: [String: String]?
    let sync_agy_cli: Bool?
    let family_pools: [FamilyPoolInfo]?
    let tb3_online: Bool?
    let tb3_mount: String?
    let network: NetworkStatusInfo?
    let clash: ClashStatusInfo?
    let long_session_guard: LongSessionGuard?
    let relay_plan: RelayPlan?
}

struct WorkspaceGitRepoInfo: Decodable, Identifiable {
    var id: String { name + ":" + branch }
    let name: String
    let branch: String
    let dirty: Int
    let worktrees: Int
}

struct WorkspaceGitInfo: Decodable {
    let is_repo: Bool
    let repos: [WorkspaceGitRepoInfo]
}

struct UpstreamRepoInfo: Decodable, Identifiable {
    var id: String { repo }
    let repo: String
    let name: String
    let latest_tag: String
    let url: String
}

struct UpstreamPayload: Decodable {
    let checked_at: String
    let repos: [UpstreamRepoInfo]
}

struct CacheAuditItem: Decodable, Identifiable {
    var id: String { path }
    let account_id: String
    let category: String
    let name: String
    let path: String
    let mb: Double
    let age_days: Int
    let cleanable: Bool
}

struct CacheAuditPayload: Decodable {
    let scanned_at: String
    let total_mb: Double
    let brain_mb: Double
    let browser_mb: Double
    let electron_cache_mb: Double
    let cleanable_mb: Double
    let top_items: [CacheAuditItem]
}

struct FamilyPoolInfo: Decodable, Identifiable {
    var id: String { group }
    let group: String
    let has_gemini4: Bool
    let g4_pct: Int?
    let flash_pct: Int?
    let reset_at: String
    let reset_in_min: Int
    let member_count: Int
    let members: [String]
    let primary_account_id: String
    let has_running: Bool
    let is_shared_pool: Bool
    let needs_relogin_count: Int
}

struct DoctorCheck: Decodable, Identifiable {
    var id: String { name }
    let name: String
    let status: String
    let detail: String
}

struct DoctorPayload: Decodable {
    let checked_at: String
    let checks: [DoctorCheck]
}

struct GeminiAppMeta: Decodable {
    let installed: Bool
    let app_path: String
    let executable: String
    let bundle_id: String
    let name: String
    let version: String
    let runtime: String
    let supports_user_data_dir: Bool

    var runtimeBadge: String {
        switch runtime {
        case "electron": return "Electron · --user-data-dir 隔离"
        case "chromium": return "Chromium · --user-data-dir 隔离"
        case "native": return "原生 macOS · HOME 沙箱隔离"
        default: return "未检测到 Gemini.app"
        }
    }
}

struct GeminiAccountInfo: Decodable, Identifiable {
    let id: String
    let label: String
    let note: String
    let app_path: String
    let app_exists: Bool
    let logged_in: Bool
    let running: Bool
    let pid: Int
    let runtime: String
    let workspace: String
}

struct GeminiTaskItem: Decodable, Identifiable {
    let id: String
    let path: String
    let updated_at: String
    let files: [String]
}

struct GeminiNativeSlotDetail: Decodable, Identifiable {
    var id: String { slot }
    let slot: String
    let email: String?
    let tier: String?
    let active: Bool?
    let agy_id: String?
    let note: String?
    let cooling: Bool?
    let cooldown_remaining_min: Int?
    let cooldown_until: String?
    let slot_reset: Bool?
    let stale_email: String?
}

struct GeminiUnlinkedAccount: Decodable, Identifiable {
    let id: String
    let label: String
    let email: String
    let tier: String?
    let note: String?
}

struct GeminiStatusPayload: Decodable {
    let app: GeminiAppMeta
    let running_id: String
    let workspace: String
    let accounts: [GeminiAccountInfo]
    let native_slots: [String]?
    let active_slot: String?
    let native_slot_details: [GeminiNativeSlotDetail]?
    let unlinked_agy_accounts: [GeminiUnlinkedAccount]?
    let recent_tasks: [GeminiTaskItem]?
    let handoff_updated: String?
}

struct AnalyticsSummary: Decodable {
    let requests: Int
    let turns: Int
    let sessions: Int
    let input_tokens: Int
    let fresh_input_tokens: Int
    let cache_read_tokens: Int
    let output_tokens: Int
    let total_tokens: Int
    let cache_hit_rate: Double
    let compactions: Int
    let errors: Int
    let cache_drops: Int
    let cost_usd: Double
    let cost_cny: Double
}

struct AccountUsageStat: Decodable, Identifiable {
    var id: String { account_id }
    let account_id: String
    let requests: Int
    let turns: Int
    let sessions: Int
    let input_tokens: Int
    let fresh_input_tokens: Int
    let cache_read_tokens: Int
    let output_tokens: Int
    let total_tokens: Int
    let cache_hit_rate: Double
    let compactions: Int
    let errors: Int
    let cache_drops: Int
    let cost_usd: Double
    let cost_cny: Double
    let last_active: String
}

struct HeatmapDay: Decodable, Identifiable {
    var id: String { date }
    let date: String
    let weekday: Int
    let requests: Int
    let total_tokens: Int
    let cost_usd: Double
    let level: Int
}

struct SessionUsageItem: Decodable, Identifiable {
    var id: String { "\(account_id)::\(conv_id)" }
    let conv_id: String
    let account_id: String
    let title: String
    let workspace: String
    let requests: Int
    let turns: Int
    let input_tokens: Int
    let cache_read_tokens: Int
    let output_tokens: Int
    let total_tokens: Int
    let cache_hit_rate: Double
    let context_tokens: Int
    let compactions: Int
    let cache_drops: Int
    let errors: Int
    let cost_usd: Double
    let updated_at: String
}

struct ActiveContextInfo: Decodable {
    let account_id: String
    let conv_id: String
    let title: String
    let workspace: String
    let context_tokens: Int
    let max_context_tokens: Int
    let usage_pct: Double
    let cache_hit_rate: Double
    let compactions: Int
    let cache_drops: Int
    let updated_at: String
    let alert_level: String
    let rules_tokens: Int?
    let skills_tokens: Int?
    let skills_count: Int?
    let chat_tokens: Int?
    let tool_tokens: Int?
    let vial_total_tokens: Int?
    let vial_max_tokens: Int?
    let vial_pct: Double?
    let cache_ttl_sec: Int?

    var rulesTok: Int { rules_tokens ?? 0 }
    var skillsTok: Int { skills_tokens ?? 0 }
    var skillsCnt: Int { skills_count ?? 0 }
    var chatTok: Int { chat_tokens ?? 0 }
    var toolTok: Int { tool_tokens ?? 0 }
    var vialTotal: Int { vial_total_tokens ?? context_tokens }
    var vialMax: Int { vial_max_tokens ?? 512_000 }
    var vialPct: Double { vial_pct ?? usage_pct }
    var cacheTTLSec: Int { cache_ttl_sec ?? 0 }
}

struct AnalyticsPayload: Decodable {
    let days: Int
    let account_filter: String
    let generated_at: String
    let elapsed_ms: Int
    let shared_deduped_count: Int
    let usd_to_cny: Double
    let summary: AnalyticsSummary
    let by_account: [AccountUsageStat]
    let heatmap: [HeatmapDay]
    let recent_sessions: [SessionUsageItem]
    let active_context: ActiveContextInfo?
}

struct SearchResultItem: Decodable, Identifiable {
    var id: String { "\(account_id)::\(conv_id)" }
    let conv_id: String
    let account_id: String
    let title: String
    let workspace: String
    let match_role: String
    let snippet: String
    let match_chunks: Int
    let transcript_path: String
    let updated_at: String
}

struct SearchPayload: Decodable {
    let query: String
    let account_filter: String
    let elapsed_ms: Int
    let scanned_accounts: Int
    let total_hits: Int
    let results: [SearchResultItem]
}

enum SidebarTab: String, CaseIterable, Identifiable {
    case dashboard = "总览"
    case accounts = "账号池"
    case analytics = "用量看板"
    case search = "全池检索"
    case handoff = "交接中心"
    case gemini = "总览与接力"
    case geminiAccounts = "账号池 "
    case doctor = "运行体检"
    case settings = "通用设置"
    case about = "关于"

    var id: String { rawValue }
    var icon: String {
        switch self {
        case .dashboard: return "square.grid.2x2.fill"
        case .accounts: return "person.2.fill"
        case .analytics: return "chart.bar.xaxis"
        case .search: return "magnifyingglass"
        case .handoff: return "doc.text.fill"
        case .gemini: return "sparkles"
        case .geminiAccounts: return "person.2.fill"
        case .doctor: return "stethoscope"
        case .settings: return "slider.horizontal.3"
        case .about: return "info.circle.fill"
        }
    }
}

struct EgressHealthPayload: Codable {
    let ok: Bool
    let clash_online: Bool
    let egress_group: String
    let egress_node: String
    let total_connections: Int
    let isp_connections: Int
    let vps_connections: Int
    let direct_connections: Int
    let leaks: [String]
    let split_nodes: [String]
    let summary: String
}

struct PowertoolsConflictItem: Codable, Identifiable {
    var id: String { account_id }
    let account_id: String
    let keys: [String]
}

struct PowertoolsStatusPayload: Codable {
    let installed: Bool
    let version: String
    let enabled_in_config: Bool
    let total_instances: Int
    let enabled_instances: Int
    let conflict_count: Int
    let conflicts: [PowertoolsConflictItem]
    let needs_optimize: Bool
    let optimizable_items: [String]
    let cache_bytes: Int
    let cache_mb: Double
    let repo_url: String
    let summary: String
}
