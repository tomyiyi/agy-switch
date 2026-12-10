import SwiftUI

// MARK: - Clash 双通道流量账本 Decodable 模型（对齐 clash_ledger.py --summary）

struct TrafficChannelItem: Decodable, Identifiable, Equatable {
    let key: String
    let label: String
    let upload_b: Int
    let download_b: Int
    let total_b: Int
    let total_mb: Double
    let share_pct: Double

    var id: String { key }
}

struct TrafficTopHostItem: Decodable, Identifiable, Equatable {
    let process: String
    let host: String
    let upload_mb: Double
    let download_mb: Double
    let total_mb: Double
    let route_type: String
    let hits: Int

    var id: String { "\(process)::\(host)::\(route_type)" }
    var isLeakSuspect: Bool { route_type == "leak_suspect" }
}

struct TrafficVpsStatus: Decodable, Equatable {
    let available: Bool
    let active_node: String
    let using_vps: Bool
    let alive: Bool
    let group_name: String
}

struct TrafficAlertItem: Decodable, Identifiable, Equatable {
    let id: Int
    let ts: Int
    let process: String
    let host: String
    let outbound: String
    let bytes_total: Int
    let mb_total: Double
    let reason: String
}

struct TrafficLedgerSummaryPayload: Decodable {
    let ok: Bool?
    let hours: Int
    let db_exists: Bool
    let collector_running: Bool
    let total_bytes: Int
    let total_mb: Double
    let channels: [TrafficChannelItem]
    let biubiu_top10: [TrafficTopHostItem]
    let vps_status: TrafficVpsStatus
    let recent_alerts: [TrafficAlertItem]
}

// MARK: - 两色调极简双栏流量账本卡片（左：MinimalDonutChart + VPS 状态，右：BiuBiu Top 10）

struct TrafficLedgerCard: View {
    let summary: TrafficLedgerSummaryPayload?
    let isLoading: Bool
    let onRefresh: () -> Void
    let onAddOffload: (String) -> Void

    private func formatMB(_ mb: Double) -> String {
        if mb >= 1024.0 {
            return String(format: "%.2f GB", mb / 1024.0)
        }
        if mb >= 10.0 {
            return String(format: "%.1f MB", mb)
        }
        return String(format: "%.2f MB", mb)
    }

    private func channelColor(for key: String) -> Color {
        switch key {
        case "ai_biubiu": return Theme.accent
        case "dl_vps": return Theme.statusOk
        case "direct": return Theme.textSecondary
        default: return Theme.statusWarn
        }
    }

    private func donutSegments(for data: TrafficLedgerSummaryPayload) -> [DonutSegment] {
        data.channels.map { ch in
            DonutSegment(
                id: ch.key,
                label: ch.label,
                value: max(0.0, ch.total_mb),
                color: channelColor(for: ch.key),
                formattedValue: formatMB(ch.total_mb)
            )
        }
    }

    var body: some View {
        BentoCard(compact: true) {
            VStack(alignment: .leading, spacing: 14) {
                headerRow

                if let data = summary {
                    HStack(alignment: .top, spacing: Theme.gridGap) {
                        leftChannelColumn(data)
                            .frame(maxWidth: .infinity)

                        Rectangle()
                            .fill(Theme.border)
                            .frame(width: 1)
                            .padding(.vertical, 4)

                        rightTopHostsColumn(data)
                            .frame(maxWidth: .infinity)
                    }
                } else if isLoading {
                    HStack(spacing: 8) {
                        ProgressView()
                            .controlSize(.small)
                        Text("正在只读读取本地 Clash 流量账本...")
                            .font(Theme.bodyFont)
                            .foregroundStyle(Theme.textSecondary)
                    }
                    .padding(.vertical, 24)
                } else {
                    Text("尚未采集到本地流量记录，点击右上角刷新或启动轻量采集守护。")
                        .font(Theme.bodyFont)
                        .foregroundStyle(Theme.textSecondary)
                        .padding(.vertical, 20)
                }
            }
        }
    }

    private var headerRow: some View {
        HStack(alignment: .center, spacing: 10) {
            VStack(alignment: .leading, spacing: 2) {
                Text("Clash 双通道流量账本")
                    .font(Theme.cardTitleFont)
                    .foregroundStyle(Theme.textPrimary)
                Text(summary.map { "近 \($0.hours)h 本地只读统计 · 绝不自动切 AI 节点" } ?? "纯本地 Unix Socket 只读采集")
                    .font(Theme.metaFont)
                    .foregroundStyle(Theme.textSecondary)
            }

            Spacer(minLength: 8)

            if let data = summary {
                let vps = data.vps_status
                let vpsColor: Color = vps.using_vps && vps.alive
                    ? Theme.statusOk
                    : (vps.available ? Theme.statusWarn : Theme.statusErr)
                let vpsLabel: String = vps.using_vps && vps.alive
                    ? "VPS-LA 在线"
                    : (vps.available ? "回退: \(vps.active_node.isEmpty ? "CNIX" : vps.active_node)" : "Clash 未连")

                StatusDot(color: vpsColor, label: vpsLabel, size: 6.5)
                    .padding(.horizontal, 8)
                    .padding(.vertical, 3)
                    .background(Capsule().fill(Theme.subtleBg))

                if !data.recent_alerts.isEmpty {
                    StatusDot(color: Theme.statusWarn, label: "漏网 \(data.recent_alerts.count)", size: 6.5)
                        .padding(.horizontal, 8)
                        .padding(.vertical, 3)
                        .background(Capsule().fill(Theme.subtleBg))
                }
            }

            Button(action: onRefresh) {
                Image(systemName: "arrow.clockwise")
                    .font(.system(size: 12.5, weight: .medium))
                    .foregroundStyle(Theme.textSecondary)
                    .frame(width: 26, height: 26)
                    .background(
                        RoundedRectangle(cornerRadius: 7, style: .continuous)
                            .fill(Theme.subtleBg)
                    )
            }
            .buttonStyle(.plain)
            .disabled(isLoading)
            .help("刷新本地流量账本")
        }
    }

    private func leftChannelColumn(_ data: TrafficLedgerSummaryPayload) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Text("三通道流量占比")
                    .font(Theme.metaFont)
                    .foregroundStyle(Theme.textSecondary)
                Spacer()
                StatusDot(
                    color: data.collector_running ? Theme.statusOk : Theme.textSecondary.opacity(0.45),
                    label: data.collector_running ? "采集守护运行中" : "按需只读快照",
                    size: 6
                )
            }

            if data.total_bytes > 0 {
                MinimalDonutChart(
                    segments: donutSegments(for: data),
                    centerValue: formatMB(data.total_mb),
                    centerSubtitle: "近 \(data.hours)h 总计",
                    diameter: 120,
                    ringWidth: 14
                )
            } else {
                Text("当前时间窗口内暂无已记录流量")
                    .font(Theme.bodyFont)
                    .foregroundStyle(Theme.textSecondary)
                    .padding(.vertical, 36)
            }
        }
    }

    private func rightTopHostsColumn(_ data: TrafficLedgerSummaryPayload) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                Text("BiuBiu 消耗 Top 10（进程 × 域名）")
                    .font(Theme.metaFont)
                    .foregroundStyle(Theme.textSecondary)
                Spacer()
                Text("↑ / ↓")
                    .font(Theme.monoMetaFont)
                    .foregroundStyle(Theme.textSecondary)
            }

            if data.biubiu_top10.isEmpty {
                Text("近 \(data.hours)h 无 BiuBiu 通道流量记录")
                    .font(Theme.bodyFont)
                    .foregroundStyle(Theme.textSecondary)
                    .padding(.vertical, 36)
            } else {
                VStack(spacing: 6) {
                    ForEach(data.biubiu_top10) { item in
                        HStack(spacing: 8) {
                            Circle()
                                .fill(item.isLeakSuspect ? Theme.statusWarn : Theme.statusOk)
                                .frame(width: 6.5, height: 6.5)

                            VStack(alignment: .leading, spacing: 1) {
                                Text(item.host)
                                    .font(Theme.metaFont)
                                    .foregroundStyle(Theme.textPrimary)
                                    .lineLimit(1)
                                    .truncationMode(.middle)
                                Text(item.process)
                                    .font(.system(size: 10.5, weight: .regular))
                                    .foregroundStyle(Theme.textSecondary)
                                    .lineLimit(1)
                                    .truncationMode(.tail)
                            }
                            .frame(maxWidth: .infinity, alignment: .leading)

                            Text("\(formatMB(item.upload_mb)) / \(formatMB(item.download_mb))")
                                .font(Theme.monoMetaFont)
                                .foregroundStyle(Theme.textSecondary)
                                .lineLimit(1)

                            if item.isLeakSuspect {
                                Button {
                                    onAddOffload(item.host)
                                } label: {
                                    Image(systemName: "arrow.triangle.branch")
                                        .font(.system(size: 11, weight: .medium))
                                        .foregroundStyle(Theme.textPrimary)
                                        .frame(width: 24, height: 22)
                                        .background(
                                            RoundedRectangle(cornerRadius: 6, style: .continuous)
                                                .fill(Theme.subtleBg)
                                        )
                                }
                                .buttonStyle(.plain)
                                .help("将非 AI 漏网域名 \(item.host) 追加至 VPS 大流量分流脚本")
                            }
                        }
                        .padding(.horizontal, 8)
                        .padding(.vertical, 5)
                        .background(
                            RoundedRectangle(cornerRadius: 7, style: .continuous)
                                .fill(Theme.canvasBg.opacity(0.6))
                        )
                    }
                }
            }
        }
    }
}
