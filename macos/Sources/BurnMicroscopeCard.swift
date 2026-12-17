import SwiftUI

// MARK: - 阶段 1 省额止血雷达卡（WBU 5 色归因 + 5h 回血预告 + Cache TTL 温热灯 + Eco-Code + 黄金 /compact + 无损交接切号）
struct BurnMicroscopeCard: View {
    @ObservedObject var store: SwitchStore
    @ObservedObject private var burnStore = QuotaBurnStore.shared
    let targetAccount: AccountInfo?

    private var activeAccountId: String {
        store.status?.accounts.first(where: { $0.running })?.id ?? ""
    }

    private func bucketColor(_ key: String) -> Color {
        switch key {
        case "cache_cliff": return Theme.statusErr
        case "tool_snowball": return Theme.statusWarn
        case "mcp_tax": return Theme.accent
        case "image_residency": return DS.brandPurple
        case "model_premium": return DS.brandTeal
        default: return Theme.textSecondary
        }
    }

    private func ttlColor(_ state: String) -> Color {
        switch state {
        case "warm": return Theme.statusOk
        case "expiring": return Theme.statusWarn
        case "cold": return Theme.statusErr
        default: return Theme.textSecondary
        }
    }

    private func compactColor(_ state: String) -> Color {
        switch state {
        case "urgent": return Theme.statusErr
        case "suggest": return Theme.statusWarn
        default: return Theme.accent
        }
    }

    var body: some View {
        BentoCard {
            VStack(alignment: .leading, spacing: 12) {
                headerRow
                if !burnStore.errorMessage.isEmpty {
                    errorBanner(burnStore.errorMessage)
                }
                if let p = burnStore.payload {
                    breakdownBar(p)
                    if let fg = p.mcp_mode?.full_guard, fg.should_remind_fallback {
                        fullModeFallbackBanner(
                            fg,
                            writeTarget: p.mcp_mode?.write_target ?? "",
                            writeAllowed: p.mcp_mode?.write_allowed ?? false
                        )
                    }
                    actionFooter(p)
                } else {
                    loadingOrEmptyRow
                }
                if !burnStore.statusFeedback.isEmpty {
                    Text(burnStore.statusFeedback)
                        .font(.system(size: 11, weight: .medium))
                        .foregroundStyle(Theme.statusOk)
                        .lineLimit(1)
                }
            }
        }
        .onAppear {
            if burnStore.payload == nil {
                burnStore.refresh(accountId: activeAccountId)
            }
        }
        .onChange(of: activeAccountId) { _, newId in
            burnStore.refresh(accountId: newId)
        }
    }

    // MARK: - 顶行：WBU 剩余 + 回血预告 + Cache TTL 温热灯
    private var headerRow: some View {
        HStack(alignment: .center, spacing: 10) {
            Image(systemName: "waveform.path.ecg")
                .font(.system(size: 14, weight: .semibold))
                .foregroundStyle(Theme.accent)

            VStack(alignment: .leading, spacing: 2) {
                HStack(spacing: 8) {
                    Text("WBU 省额显微镜")
                        .font(.system(size: 13.5, weight: .semibold))
                        .foregroundStyle(Theme.textPrimary)
                        .lineLimit(1)
                        .fixedSize(horizontal: true, vertical: false)

                    if let p = burnStore.payload {
                        let noLogs = (p.data_status == "no_logs")
                        Text(noLogs ? "近 5h 无日志" : String(format: "本地估余 %.0f%%", p.remain_pct_5h))
                            .font(.system(size: 11.5, weight: .semibold).monospacedDigit())
                            .foregroundStyle(noLogs ? Theme.textSecondary : (p.remain_pct_5h <= 20 ? Theme.statusErr : (p.remain_pct_5h <= 45 ? Theme.statusWarn : Theme.statusOk)))
                            .padding(.horizontal, 7)
                            .padding(.vertical, 2)
                            .background(Capsule().fill((noLogs ? Theme.textSecondary : (p.remain_pct_5h <= 20 ? Theme.statusErr : Theme.statusOk)).opacity(0.14)))
                            .lineLimit(1)
                            .fixedSize(horizontal: true, vertical: false)

                        cacheTTLPill(p.cache_ttl)
                    }
                }

                if let p = burnStore.payload {
                    Text(p.rolling_release.summary)
                        .font(.system(size: 11.5, weight: .medium).monospacedDigit())
                        .foregroundStyle(Theme.textSecondary)
                        .lineLimit(1)
                }
            }

            Spacer(minLength: 8)

            Button {
                burnStore.refresh(accountId: activeAccountId)
            } label: {
                HStack(spacing: 4) {
                    Image(systemName: "arrow.clockwise")
                        .font(.system(size: 11, weight: .semibold))
                    Text(burnStore.isLoading ? "扫描中…" : "刷新")
                        .font(.system(size: 11.5, weight: .medium))
                }
                .foregroundStyle(Theme.textSecondary)
                .padding(.horizontal, 9)
                .padding(.vertical, 5)
                .background(Capsule().fill(Theme.subtleBg))
                .lineLimit(1)
                .fixedSize(horizontal: true, vertical: false)
            }
            .buttonStyle(.plain)
            .disabled(burnStore.isLoading)
        }
    }

    private func cacheTTLPill(_ ttl: CacheTTLInfo) -> some View {
        let color = ttlColor(ttl.state)
        return HStack(spacing: 4) {
            Circle()
                .fill(color)
                .frame(width: 6, height: 6)
            Text(ttl.label)
                .font(.system(size: 11, weight: .medium).monospacedDigit())
                .foregroundStyle(color)
        }
        .padding(.horizontal, 7)
        .padding(.vertical, 2)
        .background(Capsule().fill(color.opacity(0.12)))
        .lineLimit(1)
        .fixedSize(horizontal: true, vertical: false)
    }

    // MARK: - 中部：5 色归因胶囊条 + 头号元凶
    private func breakdownBar(_ p: BurnMicroscopePayload) -> some View {
        let activeBuckets = p.buckets.filter { $0.wbu > 0 }
        return VStack(alignment: .leading, spacing: 7) {
            HStack(spacing: 6) {
                Text(p.top_culprit_summary)
                    .font(.system(size: 12, weight: .medium).monospacedDigit())
                    .foregroundStyle(Theme.textPrimary)
                    .lineLimit(1)
                Spacer(minLength: 6)
                if !p.activity.is_actively_working {
                    Text("离座静默防误报")
                        .font(.system(size: 10.5, weight: .medium))
                        .foregroundStyle(Theme.textSecondary)
                        .padding(.horizontal, 6)
                        .padding(.vertical, 2)
                        .background(Capsule().fill(Theme.subtleBg))
                        .lineLimit(1)
                        .fixedSize(horizontal: true, vertical: false)
                }
            }

            if !activeBuckets.isEmpty {
                GeometryReader { geo in
                    HStack(spacing: 2) {
                        ForEach(activeBuckets) { b in
                            let ratio = max(0.04, b.share_pct / 100.0)
                            RoundedRectangle(cornerRadius: 4, style: .continuous)
                                .fill(bucketColor(b.key))
                                .frame(width: max(8, geo.size.width * ratio - 2))
                                .help("\(b.label) \(String(format: "%.0f%%", b.share_pct)) · \(b.evidence)")
                        }
                    }
                }
                .frame(height: 8)

                HStack(spacing: 12) {
                    ForEach(activeBuckets.prefix(4)) { b in
                        HStack(spacing: 4) {
                            Circle()
                                .fill(bucketColor(b.key))
                                .frame(width: 6, height: 6)
                            Text("\(b.label) \(Int(round(b.share_pct)))%")
                                .font(.system(size: 11, weight: .medium).monospacedDigit())
                                .foregroundStyle(Theme.textSecondary)
                                .lineLimit(1)
                                .fixedSize(horizontal: true, vertical: false)
                        }
                    }
                    Spacer(minLength: 0)
                }
            }
        }
    }

    // MARK: - Full 模式超 45 分钟回落守卫条
    private func fullModeFallbackBanner(_ guardInfo: FullGuardInfo, writeTarget: String, writeAllowed: Bool) -> some View {
        HStack(spacing: 10) {
            Image(systemName: "clock.badge.exclamationmark")
                .font(.system(size: 13, weight: .semibold))
                .foregroundStyle(Theme.statusWarn)
            Text(guardInfo.message ?? "Full 模式已开启 \(guardInfo.elapsed_min) 分钟，建议退回 Eco-Code")
                .font(.system(size: 11.5, weight: .medium).monospacedDigit())
                .foregroundStyle(Theme.textPrimary)
                .lineLimit(1)
            Spacer(minLength: 6)
            Button {
                if writeAllowed {
                    burnStore.applySemanticMode("eco-code", writeTarget: writeTarget, writeAllowed: true)
                } else {
                    store.navigate(to: .governance)
                }
            } label: {
                Text(writeAllowed ? "一键退回 Eco-Code" : "前往省额中心调整")
                    .font(.system(size: 11.5, weight: .semibold))
                    .foregroundStyle(.white)
                    .padding(.horizontal, 10)
                    .padding(.vertical, 5)
                    .background(Capsule().fill(Theme.statusWarn))
                    .lineLimit(1)
                    .fixedSize(horizontal: true, vertical: false)
            }
            .buttonStyle(.plain)
            .disabled(burnStore.isSwitchingMode)
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 8)
        .background(
            RoundedRectangle(cornerRadius: 10, style: .continuous)
                .fill(Theme.statusWarn.opacity(0.12))
                .overlay(
                    RoundedRectangle(cornerRadius: 10, style: .continuous)
                        .stroke(Theme.statusWarn.opacity(0.35), lineWidth: 0.5)
                )
        )
    }

    // MARK: - 底部操作栏：三段式作战模式 + 复制黄金 /compact + 无损交接切号
    private func actionFooter(_ p: BurnMicroscopePayload) -> some View {
        let currentMode = p.mcp_mode?.semantic_mode ?? "custom"
        let writeTarget = p.mcp_mode?.write_target ?? ""
        let writeAllowed = p.mcp_mode?.write_allowed ?? false
        let estK = Double(p.mcp_mode?.est_tokens_per_turn ?? 0) / 1000.0
        let compact = p.compact_inflection

        return ViewThatFits(in: .horizontal) {
            HStack(spacing: 10) {
                modePicker(currentMode: currentMode, writeTarget: writeTarget, writeAllowed: writeAllowed, estK: estK)
                Spacer(minLength: 8)
                hemostasisButtons(compact: compact)
            }
            VStack(alignment: .leading, spacing: 8) {
                modePicker(currentMode: currentMode, writeTarget: writeTarget, writeAllowed: writeAllowed, estK: estK)
                hemostasisButtons(compact: compact)
            }
        }
    }

    private func modePicker(currentMode: String, writeTarget: String, writeAllowed: Bool, estK: Double) -> some View {
        HStack(spacing: 6) {
            HStack(spacing: 2) {
                modeButton(id: "eco-code", title: "Eco-Code", currentMode: currentMode, writeTarget: writeTarget, writeAllowed: writeAllowed)
                modeButton(id: "dev", title: "Dev", currentMode: currentMode, writeTarget: writeTarget, writeAllowed: writeAllowed)
                modeButton(id: "full", title: "Full", currentMode: currentMode, writeTarget: writeTarget, writeAllowed: writeAllowed)
            }
            .padding(2)
            .background(Capsule().fill(Theme.subtleBg))

            Text(String(format: "底噪 %.1fK/轮%@", estK, writeAllowed ? "" : " · 主模板"))
                .font(.system(size: 11, weight: .medium).monospacedDigit())
                .foregroundStyle(estK <= 6.0 ? Theme.statusOk : Theme.textSecondary)
                .lineLimit(1)
                .fixedSize(horizontal: true, vertical: false)
        }
    }

    private func modeButton(id: String, title: String, currentMode: String, writeTarget: String, writeAllowed: Bool) -> some View {
        let isActive = currentMode == id
        return Button {
            if writeAllowed {
                burnStore.applySemanticMode(id, writeTarget: writeTarget, writeAllowed: true)
            } else {
                burnStore.applySemanticMode(id, writeTarget: "", writeAllowed: false)
                store.navigate(to: .governance)
            }
        } label: {
            Text(title)
                .font(.system(size: 11, weight: isActive ? .semibold : .medium))
                .foregroundStyle(isActive ? .white : Theme.textSecondary)
                .padding(.horizontal, 9)
                .padding(.vertical, 4)
                .background(Capsule().fill(isActive ? Theme.accent : Color.clear))
                .lineLimit(1)
                .fixedSize(horizontal: true, vertical: false)
        }
        .buttonStyle(.plain)
        .disabled(burnStore.isSwitchingMode)
    }

    private func hemostasisButtons(compact: CompactInflectionInfo?) -> some View {
        let cState = compact?.state ?? "hold"
        let cColor = compactColor(cState)
        let compactTitle = cState == "urgent" ? "立刻 /compact" : (cState == "suggest" ? "黄金 /compact" : "复制 /compact")

        return HStack(spacing: 8) {
            Button {
                burnStore.copyCompactPrompt()
            } label: {
                HStack(spacing: 4) {
                    Image(systemName: "scissors")
                        .font(.system(size: 11, weight: .semibold))
                    Text(compactTitle)
                        .font(.system(size: 11.5, weight: .semibold))
                }
                .foregroundStyle(cColor)
                .padding(.horizontal, 10)
                .padding(.vertical, 6)
                .background(Capsule().fill(cColor.opacity(0.14)))
                .lineLimit(1)
                .fixedSize(horizontal: true, vertical: false)
            }
            .buttonStyle(.plain)
            .help(compact?.headline ?? "复制结构化压缩指令")

            Button {
                let toId = targetAccount?.id ?? ""
                burnStore.prepareSmartHandoff(accountId: activeAccountId, toAccount: toId) { ok, _ in
                    if ok, let target = targetAccount {
                        store.switchTo(target.id)
                    }
                }
            } label: {
                HStack(spacing: 4) {
                    Image(systemName: "arrow.triangle.swap")
                        .font(.system(size: 11, weight: .semibold))
                    Text(burnStore.isPreparingHandoff ? "生成交接…" : "交接并切号")
                        .font(.system(size: 11.5, weight: .semibold))
                }
                .foregroundStyle(.white)
                .padding(.horizontal, 11)
                .padding(.vertical, 6)
                .background(Capsule().fill(Theme.accent))
                .lineLimit(1)
                .fixedSize(horizontal: true, vertical: false)
            }
            .buttonStyle(.plain)
            .disabled(burnStore.isPreparingHandoff || store.isBusy)
        }
    }

    private func errorBanner(_ msg: String) -> some View {
        HStack(spacing: 6) {
            Image(systemName: "exclamationmark.triangle.fill")
                .font(.system(size: 11))
                .foregroundStyle(Theme.statusErr)
            Text(msg)
                .font(.system(size: 11, weight: .medium))
                .foregroundStyle(Theme.statusErr)
                .lineLimit(2)
        }
    }

    private var loadingOrEmptyRow: some View {
        HStack(spacing: 8) {
            if burnStore.isLoading {
                ProgressView()
                    .controlSize(.small)
                Text("正在本地流式分析 5h WBU 烧额归因…")
                    .font(.system(size: 12))
                    .foregroundStyle(Theme.textSecondary)
            } else {
                Text("点击右上角「刷新」生成纯本地 5h 烧额归因与回血倒计时")
                    .font(.system(size: 12))
                    .foregroundStyle(Theme.textSecondary)
            }
        }
    }
}
