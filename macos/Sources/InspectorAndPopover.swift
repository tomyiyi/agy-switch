import Cocoa
import SwiftUI

// MARK: - 右侧原生 Inspector 账号详情面板（Linear × OrbStack 风格，告别弹窗）
struct AccountInspectorView: View {
    @ObservedObject var store: SwitchStore
    let acc: AccountInfo
    var onClose: () -> Void

    @State private var editGroup: String = ""
    @State private var editIsManager: Bool = false
    @State private var editIsSolo: Bool = false
    @State private var editIsFlagged: Bool = false
    @State private var editNote: String = ""
    @State private var cal5h: Double = 80
    @State private var cal7d: Double = 95
    @State private var showDeleteConfirm: Bool = false

    private let groupOptions = ["", "A", "B", "C", "D", "E", "F"]
    private let tierOptions: [(id: String, title: String)] = [
        ("auto", "自动"),
        ("g4_neon", "G4 Neon"),
        ("g4_carbon", "G4 Carbon"),
        ("g4", "Gemini 4"),
        ("g38", "G3.8"),
    ]

    private func cockpitBadge(_ name: String, pct: Int, tint: Color) -> some View {
        HStack(spacing: 5) {
            Circle().fill(tint).frame(width: 6, height: 6)
            Text(name).font(.system(size: 10)).foregroundColor(.secondary)
            Spacer()
            Text("\(pct)%")
                .font(.system(size: 11, weight: .bold, design: .monospaced))
                .foregroundColor(pct <= 15 ? DS.brandRed : .primary)
        }
        .padding(.horizontal, 8)
        .padding(.vertical, 5)
        .background(RoundedRectangle(cornerRadius: 7, style: .continuous).fill(DS.insetBg))
    }

    private func syncFromAccount(_ a: AccountInfo) {
        let fam = FamilyVisual.from(a)
        editGroup = fam.letter
        editIsManager = fam.isManager
        editIsSolo = a.isExplicitSolo
        editIsFlagged = fam.isFlagged
        editNote = fam.cleanNote
        cal5h = Double(a.remain_5h_pct)
        cal7d = Double(a.remain_7d_pct)
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                // 顶部账号身份头
                HStack(alignment: .top, spacing: 8) {
                    VStack(alignment: .leading, spacing: 4) {
                        HStack(spacing: 6) {
                            Circle()
                                .fill(acc.running ? DS.brandBlue : (acc.health == "cooldown" ? DS.brandRed : (acc.logged_in ? DS.brandGreen : DS.brandOrange)))
                                .frame(width: 8, height: 8)
                            Text(acc.label)
                                .font(.system(size: 15, weight: .bold))
                                .lineLimit(1)
                        }
                        if !acc.displayEmail.isEmpty {
                            Text(acc.displayEmail)
                                .font(.system(size: 11, design: .monospaced))
                                .foregroundColor(.secondary)
                                .textSelection(.enabled)
                        }
                    }
                    Spacer()
                    Button(action: onClose) {
                        Image(systemName: "xmark")
                            .font(.system(size: 10, weight: .semibold))
                            .foregroundColor(.secondary)
                            .frame(width: 22, height: 22)
                            .background(Circle().fill(Color.primary.opacity(0.06)))
                    }
                    .buttonStyle(.plain)
                    .help("关闭详情栏")
                }

                // 主操作行
                HStack(spacing: 8) {
                    Button(acc.isAssignedExternal ? "本机已禁用" : (acc.running ? "↻ 重启客户端" : (!acc.logged_in ? "启动并登录" : "立即切换"))) {
                        store.switchTo(acc.id)
                    }
                    .buttonStyle(PrimaryPillButtonStyle(compact: true, tint: acc.isAssignedExternal ? .secondary : DS.brandBlue))
                    .disabled(acc.isAssignedExternal || !acc.app_exists || store.isBusy)
                    .help(acc.isAssignedExternal ? "该账号已设为「\(acc.assignedLabel)」，下方可恢复参与本机接力" : (acc.running ? "平滑重启当前账号（使新 MCP/配置立即生效，不计入切号频率）" : ""))

                    if acc.logged_in {
                        Button(acc.health == "cooldown" ? "解除冷却" : "冷却 5h") {
                            store.setCooldown(acc.id, hours: acc.health == "cooldown" ? 0 : 5)
                        }
                        .buttonStyle(SubtlePillButtonStyle())
                        .disabled(store.isBusy)
                    }
                    Spacer()
                }

                if acc.isEmailMismatch {
                    HStack(alignment: .top, spacing: 8) {
                        Image(systemName: "exclamationmark.triangle.fill")
                            .foregroundColor(DS.brandOrange)
                            .font(.system(size: 12))
                        Text("\(acc.displayMismatchHint.isEmpty ? "绑定邮箱错位" : acc.displayMismatchHint)：启动后请在客户端左下角点击退出登录，再登回对应邮箱，即可自动恢复可直接切状态。")
                            .font(.system(size: 11, weight: .medium))
                            .foregroundColor(.primary)
                    }
                    .padding(10)
                    .background(RoundedRectangle(cornerRadius: 8).fill(DS.brandOrange.opacity(0.12)))
                    .overlay(RoundedRectangle(cornerRadius: 8).stroke(DS.brandOrange.opacity(0.35), lineWidth: 1))
                }

                Divider()

                // 本地真实指标
                VStack(alignment: .leading, spacing: 8) {
                    Text("本地用量与配速")
                        .font(.system(size: 11, weight: .semibold))
                        .foregroundColor(.secondary)
                    HStack(spacing: 12) {
                        VStack(alignment: .leading, spacing: 2) {
                            Text("近 5 小时")
                                .font(.system(size: 10))
                                .foregroundColor(.secondary)
                            Text(acc.logged_in ? "\(acc.turns_5h) 轮" : "—")
                                .font(.system(size: 16, weight: .bold, design: .monospaced))
                            Text(acc.paceLabel.isEmpty ? "—" : acc.paceLabel)
                                .font(.system(size: 10, weight: .medium))
                                .foregroundColor(acc.paceCode == "exhaust" ? DS.brandRed : (acc.paceCode == "tight" ? DS.brandOrange : .secondary))
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)

                        Divider().frame(height: 36)

                        VStack(alignment: .leading, spacing: 2) {
                            Text("近 7 天累计")
                                .font(.system(size: 10))
                                .foregroundColor(.secondary)
                            Text(acc.logged_in ? "\(acc.turns_7d) 轮" : "—")
                                .font(.system(size: 16, weight: .bold, design: .monospaced))
                            Text("活跃 \(acc.latest_active)")
                                .font(.system(size: 10))
                                .foregroundColor(.secondary)
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)
                    }
                }

                // Cockpit Tools 本地配额同步快照（只读，零侵入）
                if let cq = acc.cockpit_quota {
                    Divider()
                    VStack(alignment: .leading, spacing: 7) {
                        HStack {
                            Text("Cockpit 配额快照")
                                .font(.system(size: 11, weight: .semibold))
                                .foregroundColor(.secondary)
                            Spacer()
                            if let rt = cq.g4_reset_at, !rt.isEmpty {
                                Text("重置 \(rt)")
                                    .font(.system(size: 10, weight: .semibold, design: .monospaced))
                                    .foregroundColor(DS.brandOrange)
                            }
                            Text(cq.updated_at)
                                .font(.system(size: 10, design: .monospaced))
                                .foregroundColor(.secondary)
                        }
                        if cq.isStale {
                            // 这不是故障：Cockpit 会主动刷 Google 配额，多账号连续刷必然触发
                            // 二次验证，所以常规形态就是关闭它。此处只做来源说明，不做告警。
                            VStack(alignment: .leading, spacing: 3) {
                                HStack(spacing: 4) {
                                    Image(systemName: "info.circle")
                                        .font(.system(size: 9))
                                    Text("以下为 \(cq.stalenessText)的 Cockpit 实测快照，仅供参照")
                                        .font(.system(size: 9.5))
                                }
                                .foregroundStyle(Theme.textSecondary)

                                HStack(spacing: 4) {
                                    Image(systemName: "function")
                                        .font(.system(size: 9))
                                    Text("排序与告警已改用本地轮次估算：5h 剩 \(acc.remain_5h_pct)% · 周剩 \(acc.remain_7d_pct)%（不联网、不碰 Token）")
                                        .font(.system(size: 9.5))
                                        .fixedSize(horizontal: false, vertical: true)
                                }
                                .foregroundStyle(Theme.accent)
                            }
                            .padding(.horizontal, 7)
                            .padding(.vertical, 5)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .background(RoundedRectangle(cornerRadius: 5, style: .continuous).fill(Theme.accent.opacity(0.07)))
                            .agyA11yCombine(
                                "配额来源说明",
                                value: "Cockpit 快照为 \(cq.stalenessText)，当前按本地轮次估算：5 小时窗口剩 \(acc.remain_5h_pct)%，周窗口剩 \(acc.remain_7d_pct)%"
                            )
                        }
                        LazyVGrid(columns: [GridItem(.flexible()), GridItem(.flexible())], spacing: 6) {
                            if let p = cq.g4_neon_pct {
                                cockpitBadge("G4 Neon", pct: p, tint: p <= 15 ? DS.brandRed : DS.brandPurple)
                            }
                            if let p = cq.g4_carbon_pct {
                                cockpitBadge("G4 Carbon", pct: p, tint: p <= 15 ? DS.brandRed : DS.brandPurple)
                            }
                            if let p = cq.claude_pct {
                                cockpitBadge("Claude", pct: p, tint: DS.brandBlue)
                            }
                            if let p = cq.g4_flash_pct {
                                cockpitBadge("G4 Flash", pct: p, tint: DS.brandOrange)
                            }
                        }
                    }
                }

                Divider()

                // 模型版本快切（Gemini 4 / G3.8）
                VStack(alignment: .leading, spacing: 8) {
                    HStack {
                        Text("模型版本标签")
                            .font(.system(size: 11, weight: .semibold))
                            .foregroundColor(.secondary)
                        Spacer()
                        Text(acc.model_tier_source == "manual" ? "手动锁定" : (acc.model_tier_source == "auto" ? "自动探测" : "未探测"))
                            .font(.system(size: 10))
                            .foregroundColor(.secondary)
                    }

                    LazyVGrid(columns: [GridItem(.adaptive(minimum: 74), spacing: 6)], spacing: 6) {
                        ForEach(tierOptions, id: \.id) { opt in
                            let isCurrent = (opt.id == "auto" && acc.model_tier_source != "manual")
                                || (opt.id == acc.modelTierCode && acc.model_tier_source == "manual")
                            let tint: Color = opt.id.hasPrefix("g4") ? DS.brandPurple : (opt.id == "g38" ? DS.brandOrange : .primary)
                            Button(opt.title) {
                                store.setModelTier(acc.id, tier: opt.id)
                            }
                            .font(.system(size: 10, weight: isCurrent ? .bold : .medium))
                            .foregroundColor(isCurrent ? .white : tint)
                            .frame(maxWidth: .infinity)
                            .padding(.vertical, 5)
                            .background(
                                RoundedRectangle(cornerRadius: 7, style: .continuous)
                                    .fill(isCurrent ? tint : Color.primary.opacity(0.05))
                            )
                            .buttonStyle(.plain)
                        }
                    }
                }

                Divider()

                // 家庭组与备注内联编辑
                VStack(alignment: .leading, spacing: 9) {
                    Text("家庭组与备注")
                        .font(.system(size: 11, weight: .semibold))
                        .foregroundColor(.secondary)

                    HStack(spacing: 4) {
                        ForEach(groupOptions, id: \.self) { g in
                            let sel = editGroup == g
                            Button(g.isEmpty ? "无" : g) { editGroup = g }
                                .font(.system(size: 11, weight: sel ? .bold : .medium))
                                .foregroundColor(sel ? .white : .primary)
                                .frame(maxWidth: .infinity)
                                .padding(.vertical, 4.5)
                                .background(
                                    RoundedRectangle(cornerRadius: 6, style: .continuous)
                                        .fill(sel ? DS.brandBlue : Color.primary.opacity(0.06))
                                )
                                .buttonStyle(.plain)
                        }
                    }

                    HStack(spacing: 10) {
                        Toggle("主账号", isOn: $editIsManager).toggleStyle(.checkbox).font(.system(size: 11))
                        Toggle("独享", isOn: $editIsSolo).toggleStyle(.checkbox).font(.system(size: 11))
                        Toggle("待验证", isOn: $editIsFlagged).toggleStyle(.checkbox).font(.system(size: 11))
                    }

                    TextField("补充备注（如 独享 AI Pro）", text: $editNote)
                        .textFieldStyle(.roundedBorder)
                        .font(.system(size: 11))

                    HStack {
                        Spacer()
                        Button("保存分组与备注") {
                            let composed = FamilyVisual.composeNote(
                                group: editGroup,
                                isManager: editIsManager,
                                isSolo: editIsSolo,
                                isFlagged: editIsFlagged,
                                note: editNote
                            )
                            store.updateNote(acc.id, note: composed)
                        }
                        .buttonStyle(SubtlePillButtonStyle())
                        .disabled(store.isBusy)
                    }
                }

                if acc.logged_in {
                    Divider()

                    // 专属用途 / 外部设备托管（移出本机接力池，防双机/Bot 撞车风控）
                    VStack(alignment: .leading, spacing: 6) {
                        HStack {
                            Text("本机接力池归属")
                                .font(.system(size: 11, weight: .semibold))
                                .foregroundColor(.secondary)
                            Spacer()
                            if acc.isAssignedExternal {
                                Text("🔒 \(acc.assignedLabel)")
                                    .font(.system(size: 10.5, weight: .semibold))
                                    .foregroundColor(DS.brandOrange)
                            } else {
                                Text("参与本机自动接力")
                                    .font(.system(size: 10.5))
                                    .foregroundColor(DS.brandGreen)
                            }
                        }
                        HStack(spacing: 6) {
                            ForEach([("", "参与接力"), ("本机禁用", "本机禁用"), ("黑苹果专用", "黑苹果"), ("Orca Bot 专用", "Orca Bot")], id: \.0) { val, title in
                                let isSel = acc.assignedLabel == val
                                Button(title) {
                                    store.setAccountAssignment(acc.id, label: val)
                                }
                                .font(.system(size: 10.5, weight: isSel ? .semibold : .medium))
                                .padding(.horizontal, 8)
                                .padding(.vertical, 4)
                                .background(
                                    Capsule()
                                        .fill(isSel ? (val.isEmpty ? DS.brandGreen.opacity(0.18) : DS.brandOrange.opacity(0.18)) : Color.primary.opacity(0.06))
                                )
                                .foregroundColor(isSel ? (val.isEmpty ? DS.brandGreen : DS.brandOrange) : .secondary)
                                .buttonStyle(.plain)
                                .disabled(store.isBusy)
                            }
                        }
                    }

                    Divider()

                    // 5h / 7d 余量校准滑块
                    VStack(alignment: .leading, spacing: 8) {
                        Text("余量校准（触发低余量通知）")
                            .font(.system(size: 11, weight: .semibold))
                            .foregroundColor(.secondary)
                        HStack {
                            Text("5h 剩余 \(Int(cal5h))%")
                                .font(.system(size: 11, design: .monospaced))
                                .frame(width: 82, alignment: .leading)
                            Slider(value: $cal5h, in: 0...100, step: 5)
                        }
                        HStack {
                            Text("7d 剩余 \(Int(cal7d))%")
                                .font(.system(size: 11, design: .monospaced))
                                .frame(width: 82, alignment: .leading)
                            Slider(value: $cal7d, in: 0...100, step: 5)
                        }
                        HStack {
                            Spacer()
                            Button("写入校准") {
                                store.calibrate(acc.id, pct5h: Int(cal5h), pct7d: Int(cal7d))
                            }
                            .buttonStyle(SubtlePillButtonStyle())
                            .disabled(store.isBusy)
                        }
                    }
                }

                if acc.id != "main" {
                    Divider()
                    HStack {
                        if !acc.displayEmail.isEmpty {
                            Button("复制邮箱") {
                                NSPasteboard.general.clearContents()
                                NSPasteboard.general.setString(acc.displayEmail, forType: .string)
                                store.showToast("已复制 \(acc.displayEmail)", kind: .info)
                            }
                            .buttonStyle(SubtlePillButtonStyle())
                        }
                        Spacer()
                        Button(role: .destructive) {
                            showDeleteConfirm = true
                        } label: {
                            Label("移入废纸篓", systemImage: "trash")
                                .font(.system(size: 11, weight: .medium))
                                .foregroundColor(DS.brandRed)
                        }
                        .buttonStyle(.plain)
                    }
                }
            }
            .padding(16)
        }
        .frame(minWidth: 270, idealWidth: 300, maxWidth: 340)
        .background(DS.cardBg)
        .onAppear { syncFromAccount(acc) }
        .onChange(of: acc.id) { _, _ in syncFromAccount(acc) }
        .alert("确认移入废纸篓？", isPresented: $showDeleteConfirm) {
            Button("取消", role: .cancel) {}
            Button("移入废纸篓", role: .destructive) {
                store.deleteAccount(acc.id)
                onClose()
            }
        } message: {
            Text("账号 \(acc.label) 的隔离目录与启动器将被安全移入废纸篓，随时可恢复。")
        }
    }
}

// MARK: - Raycast 风格菜单栏微面板（512K 迷你液位条 + Top 3 一键跨组切号）
struct MenuBarPopoverView: View {
    @ObservedObject var store: SwitchStore
    var onOpenMain: () -> Void
    var onClosePopover: () -> Void

    private func ttlText(_ sec: Int) -> String {
        if sec <= 0 { return "缓存已冷" }
        let m = sec / 60
        let s = sec % 60
        return m > 0 ? "\(m)m\(String(format: "%02d", s))s" : "\(s)s"
    }

    var body: some View {
        let accounts = store.status?.accounts ?? []
        let activeAcc = accounts.first(where: { $0.running })
        let topRecs = Array(store.recommendedAccounts.prefix(3))
        let ctx = store.analytics?.active_context

        VStack(alignment: .leading, spacing: 11) {
            // 顶部当前账号 + G4 徽章
            HStack(spacing: 7) {
                Circle()
                    .fill(activeAcc != nil ? DS.brandBlue : .secondary)
                    .frame(width: 7.5, height: 7.5)
                Text(activeAcc?.shortTitle ?? "Antigravity 未运行")
                    .font(.system(size: 13, weight: .bold))
                    .lineLimit(1)
                if let a = activeAcc, a.hasGemini4 {
                    Text(a.displayModelBadge)
                        .font(.system(size: 10, weight: .bold))
                        .foregroundColor(DS.brandPurple)
                        .padding(.horizontal, 6)
                        .padding(.vertical, 1.5)
                        .background(Capsule().fill(DS.brandPurple.opacity(0.14)))
                }
                Spacer()
                Button(action: {
                    store.refresh(showFeedback: false)
                    store.refreshAnalytics(showFeedback: false)
                }) {
                    Image(systemName: "arrow.clockwise")
                        .font(.system(size: 11, weight: .semibold))
                        .foregroundColor(.secondary)
                }
                .buttonStyle(.plain)
            }

            // 阶段 2 轻量 4 行省额速控条（5h WBU + 回血倒计时 + Cache TTL + Eco/Dev/Full + 外包 Gemini）
            CompactMenuBarQuotaStrip(store: store)

            // 迷你 512K 四段上下文液位条
            if let ctx = ctx {
                let sumSeg = max(1, ctx.rulesTok + ctx.skillsTok + ctx.chatTok + ctx.toolTok)
                let fillRatio = min(1.0, max(0.03, Double(ctx.vialTotal) / Double(max(1, ctx.vialMax))))

                VStack(alignment: .leading, spacing: 5) {
                    HStack {
                        Text("512K 上下文 · \(UsageFormat.tokens(ctx.vialTotal)) (\(String(format: "%.1f%%", ctx.vialPct)))")
                            .font(.system(size: 10, weight: .semibold, design: .monospaced))
                        Spacer()
                        Text(ttlText(ctx.cacheTTLSec))
                            .font(.system(size: 10, weight: .semibold, design: .monospaced))
                            .foregroundColor(ctx.cacheTTLSec > 0 ? DS.brandGreen : .secondary)
                    }
                    GeometryReader { geo in
                        let fillW = max(6, geo.size.width * CGFloat(fillRatio))
                        let wR = fillW * CGFloat(Double(ctx.rulesTok) / Double(sumSeg))
                        let wS = fillW * CGFloat(Double(ctx.skillsTok) / Double(sumSeg))
                        let wC = fillW * CGFloat(Double(ctx.chatTok) / Double(sumSeg))
                        let wT = max(0, fillW - wR - wS - wC)
                        ZStack(alignment: .leading) {
                            Capsule().fill(Color.primary.opacity(0.08))
                            HStack(spacing: 0.5) {
                                if wR > 0.5 { Rectangle().fill(DS.brandPurple).frame(width: wR) }
                                if wS > 0.5 { Rectangle().fill(DS.brandTeal).frame(width: wS) }
                                if wC > 0.5 { Rectangle().fill(DS.brandBlue).frame(width: wC) }
                                if wT > 0.5 { Rectangle().fill(DS.brandOrange).frame(width: wT) }
                            }
                            .clipShape(Capsule())
                        }
                    }
                    .frame(height: 6)

                    HStack(spacing: 8) {
                        Text("规则 \(UsageFormat.tokens(ctx.rulesTok))").foregroundColor(DS.brandPurple)
                        Text("Skills \(UsageFormat.tokens(ctx.skillsTok))").foregroundColor(DS.brandTeal)
                        Text("对话 \(UsageFormat.tokens(ctx.chatTok))").foregroundColor(DS.brandBlue)
                        Text("工具 \(UsageFormat.tokens(ctx.toolTok))").foregroundColor(DS.brandOrange)
                    }
                    .font(.system(size: 10, design: .monospaced))
                }
                .padding(9)
                .background(RoundedRectangle(cornerRadius: 8, style: .continuous).fill(DS.insetBg))
            }

            // 跨组满血推荐 Top 3（1 秒切号）
            VStack(alignment: .leading, spacing: 5) {
                Text("跨组推荐接力")
                    .font(.system(size: 10, weight: .semibold))
                    .foregroundColor(.secondary)
                if topRecs.isEmpty {
                    Text("暂无可用接力账号")
                        .font(.system(size: 11))
                        .foregroundColor(.secondary)
                } else {
                    ForEach(topRecs) { rec in
                        Button {
                            onClosePopover()
                            store.switchTo(rec.id)
                        } label: {
                            HStack(spacing: 7) {
                                Circle()
                                    .fill(rec.hasGemini4 ? DS.brandPurple : DS.brandGreen)
                                    .frame(width: 6, height: 6)
                                Text(rec.label)
                                    .font(.system(size: 12, weight: .semibold))
                                    .foregroundColor(.primary)
                                    .lineLimit(1)
                                if rec.hasGemini4 {
                                    Text(rec.displayModelBadge)
                                        .font(.system(size: 9, weight: .semibold))
                                        .foregroundColor(DS.brandPurple)
                                }
                                Spacer()
                                Text("5h \(rec.turns_5h)轮")
                                    .font(.system(size: 10, design: .monospaced))
                                    .foregroundColor(.secondary)
                                Image(systemName: "arrow.right.circle.fill")
                                    .font(.system(size: 12))
                                    .foregroundColor(DS.brandBlue)
                            }
                            .padding(.horizontal, 8)
                            .padding(.vertical, 6)
                            .background(RoundedRectangle(cornerRadius: 7, style: .continuous).fill(Color.primary.opacity(0.04)))
                        }
                        .buttonStyle(.plain)
                    }
                }
            }

            Divider()

            // 底部快捷栏：节点状态 + 交接单 + 打开主窗口
            HStack(spacing: 8) {
                if let net = store.networkStatus ?? store.status?.network {
                    HStack(spacing: 4) {
                        Circle()
                            .fill(net.clean_for_antigravity ? DS.brandGreen : DS.brandRed)
                            .frame(width: 6, height: 6)
                        Text(net.badgeTitle)
                            .font(.system(size: 10, weight: .medium))
                            .foregroundColor(.secondary)
                            .lineLimit(1)
                    }
                }
                Spacer()
                Button("交接单") {
                    store.saveHandoff(transcript: "", note: "")
                }
                .buttonStyle(SubtlePillButtonStyle())
                .agyA11yLabel("生成交接单")
                .agyA11yHint("写入 HANDOFF_AUTO.md 并复制接力词到剪贴板")
                Button("控制台") {
                    onClosePopover()
                    onOpenMain()
                }
                .buttonStyle(PrimaryPillButtonStyle(compact: true))
            }
        }
        .padding(12)
        .frame(width: 320)
        .agyGlass(.prominent, cornerRadius: 14)
        .agyA11yLabel("AGY Switch 菜单栏控制台")
    }
}
