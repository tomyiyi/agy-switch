import SwiftUI

// MARK: - 极简双色甜甜圈环形图数据段（零第三方依赖）

struct DonutSegment: Identifiable {
    let id: String
    let label: String
    let value: Double
    let color: Color
    let formattedValue: String
}

// MARK: - 纯 SwiftUI Circle.trim 甜甜圈环形图

struct MinimalDonutChart: View {
    let segments: [DonutSegment]
    let centerValue: String
    let centerSubtitle: String
    var diameter: CGFloat = 132
    var ringWidth: CGFloat = 16

    private var totalValue: Double {
        segments.reduce(0.0) { $0 + max(0.0, $1.value) }
    }

    private var slices: [(segment: DonutSegment, start: CGFloat, end: CGFloat, pct: Int)] {
        let total = totalValue
        guard total > 0 else { return [] }
        var cursor: CGFloat = 0
        var result: [(DonutSegment, CGFloat, CGFloat, Int)] = []
        let gap: CGFloat = segments.filter { $0.value > 0 }.count > 1 ? 0.008 : 0
        for seg in segments where seg.value > 0 {
            let frac = CGFloat(seg.value / total)
            let start = cursor + gap / 2
            let end = max(start + 0.004, cursor + frac - gap / 2)
            let pct = Int(round((seg.value / total) * 100.0))
            result.append((seg, start, min(1.0, end), pct))
            cursor += frac
        }
        return result
    }

    var body: some View {
        HStack(alignment: .center, spacing: 20) {
            ZStack {
                Circle()
                    .stroke(Theme.subtleBg, lineWidth: ringWidth)
                    .frame(width: diameter, height: diameter)

                ForEach(slices, id: \.segment.id) { item in
                    Circle()
                        .trim(from: item.start, to: item.end)
                        .stroke(
                            item.segment.color,
                            style: StrokeStyle(lineWidth: ringWidth, lineCap: .butt)
                        )
                        .frame(width: diameter, height: diameter)
                        .rotationEffect(.degrees(-90))
                }

                VStack(spacing: 2) {
                    Text(centerValue)
                        .font(.system(size: 17, weight: .semibold, design: .rounded).monospacedDigit())
                        .foregroundStyle(Theme.textPrimary)
                        .lineLimit(1)
                    Text(centerSubtitle)
                        .font(.system(size: 10.5, weight: .regular))
                        .foregroundStyle(Theme.textSecondary)
                        .lineLimit(1)
                }
                .frame(maxWidth: diameter - ringWidth * 2 - 8)
            }
            .frame(width: diameter + ringWidth, height: diameter + ringWidth)

            VStack(alignment: .leading, spacing: 8) {
                ForEach(segments) { seg in
                    let pct = totalValue > 0 ? Int(round((max(0.0, seg.value) / totalValue) * 100.0)) : 0
                    HStack(spacing: 8) {
                        Circle()
                            .fill(seg.color)
                            .frame(width: 7, height: 7)
                        Text(seg.label)
                            .font(Theme.metaFont)
                            .foregroundStyle(Theme.textPrimary)
                            .lineLimit(1)
                        Spacer(minLength: 8)
                        Text(seg.formattedValue)
                            .font(Theme.monoMetaFont)
                            .foregroundStyle(Theme.textSecondary)
                            .lineLimit(1)
                        Text("\(pct)%")
                            .font(Theme.monoMetaFont)
                            .foregroundStyle(Theme.textSecondary)
                            .frame(width: 34, alignment: .trailing)
                    }
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        }
    }
}

// MARK: - AiMaMi 风格底部双栏可视化：左侧账号横向排行条 + 右侧 4 类上下文/Token 甜甜圈

struct UsageDistributionSplitCard: View {
    let payload: AnalyticsPayload

    private var topAccounts: [AccountUsageStat] {
        Array(
            payload.by_account
                .sorted { $0.total_tokens > $1.total_tokens }
                .prefix(6)
        )
    }

    private var maxAccountTokens: Double {
        Double(max(1, topAccounts.first?.total_tokens ?? 1))
    }

    private var donutSpec: (title: String, subtitle: String, centerVal: String, centerSub: String, segments: [DonutSegment]) {
        if let ctx = payload.active_context {
            let r = max(0, ctx.rulesTok)
            let s = max(0, ctx.skillsTok)
            let c = max(0, ctx.chatTok)
            let t = max(0, ctx.toolTok)
            let sum = r + s + c + t
            if sum > 0 {
                return (
                    "上下文构成分布",
                    "当前活跃会话 · \(ctx.account_id)",
                    UsageFormat.tokens(sum),
                    "4 类成分",
                    [
                        DonutSegment(id: "rules", label: "规则", value: Double(r), color: Theme.accent, formattedValue: UsageFormat.tokens(r)),
                        DonutSegment(id: "skills", label: "技能", value: Double(s), color: Theme.statusOk, formattedValue: UsageFormat.tokens(s)),
                        DonutSegment(id: "chat", label: "对话", value: Double(c), color: Theme.statusWarn, formattedValue: UsageFormat.tokens(c)),
                        DonutSegment(id: "tools", label: "工具", value: Double(t), color: Theme.textSecondary, formattedValue: UsageFormat.tokens(t)),
                    ]
                )
            }
        }

        let s = payload.summary
        let total = max(1, s.total_tokens)
        return (
            "Token 构成分布",
            "近 \(payload.days == 0 ? "全部" : "\(payload.days) 天") 本地汇总",
            UsageFormat.tokens(s.total_tokens),
            "总 Token",
            [
                DonutSegment(id: "cache", label: "缓存命中", value: Double(s.cache_read_tokens), color: Theme.statusOk, formattedValue: UsageFormat.tokens(s.cache_read_tokens)),
                DonutSegment(id: "fresh", label: "新输入", value: Double(s.fresh_input_tokens), color: Theme.accent, formattedValue: UsageFormat.tokens(s.fresh_input_tokens)),
                DonutSegment(id: "output", label: "输出", value: Double(s.output_tokens), color: Theme.statusWarn, formattedValue: UsageFormat.tokens(s.output_tokens)),
                DonutSegment(id: "other", label: "其余", value: Double(max(0, total - s.cache_read_tokens - s.fresh_input_tokens - s.output_tokens)), color: Theme.textSecondary, formattedValue: UsageFormat.tokens(max(0, total - s.cache_read_tokens - s.fresh_input_tokens - s.output_tokens))),
            ]
        )
    }

    var body: some View {
        let spec = donutSpec
        HStack(alignment: .top, spacing: Theme.gridGap) {
            // 左侧：账号用量横向排行条
            BentoCard(compact: true) {
                VStack(alignment: .leading, spacing: 12) {
                    HStack {
                        Text("账号用量排行")
                            .font(Theme.cardTitleFont)
                            .foregroundStyle(Theme.textPrimary)
                        Spacer()
                        Text("Top \(topAccounts.count)")
                            .font(Theme.metaFont)
                            .foregroundStyle(Theme.textSecondary)
                    }

                    if topAccounts.isEmpty {
                        Text("暂无本地账号用量记录")
                            .font(Theme.bodyFont)
                            .foregroundStyle(Theme.textSecondary)
                            .padding(.vertical, 28)
                    } else {
                        VStack(spacing: 10) {
                            ForEach(Array(topAccounts.enumerated()), id: \.element.id) { idx, stat in
                                let ratio = min(1.0, max(0.03, Double(stat.total_tokens) / maxAccountTokens))
                                VStack(alignment: .leading, spacing: 4) {
                                    HStack(spacing: 6) {
                                        Text("\(idx + 1).")
                                            .font(Theme.monoMetaFont)
                                            .foregroundStyle(Theme.textSecondary)
                                            .frame(width: 18, alignment: .leading)
                                        Text(stat.account_id)
                                            .font(Theme.metaFont)
                                            .foregroundStyle(Theme.textPrimary)
                                            .lineLimit(1)
                                            .truncationMode(.middle)
                                        Spacer(minLength: 6)
                                        Text("\(UsageFormat.tokens(stat.total_tokens)) · \(stat.turns)轮")
                                            .font(Theme.monoMetaFont)
                                            .foregroundStyle(Theme.textSecondary)
                                            .lineLimit(1)
                                    }
                                    GeometryReader { geo in
                                        ZStack(alignment: .leading) {
                                            Capsule()
                                                .fill(Theme.subtleBg)
                                            Capsule()
                                                .fill(idx == 0 ? Theme.accent : Theme.statusOk.opacity(0.85))
                                                .frame(width: max(6, geo.size.width * CGFloat(ratio)))
                                        }
                                    }
                                    .frame(height: 6)
                                }
                            }
                        }
                    }
                }
            }
            .frame(maxWidth: .infinity)

            // 右侧：4 段甜甜圈环形图
            BentoCard(compact: true) {
                VStack(alignment: .leading, spacing: 12) {
                    HStack {
                        Text(spec.title)
                            .font(Theme.cardTitleFont)
                            .foregroundStyle(Theme.textPrimary)
                        Spacer()
                        Text(spec.subtitle)
                            .font(Theme.metaFont)
                            .foregroundStyle(Theme.textSecondary)
                            .lineLimit(1)
                    }

                    MinimalDonutChart(
                        segments: spec.segments,
                        centerValue: spec.centerVal,
                        centerSubtitle: spec.centerSub
                    )
                    .padding(.vertical, 4)
                }
            }
            .frame(maxWidth: .infinity)
        }
    }
}
