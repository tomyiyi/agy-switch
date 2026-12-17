import Cocoa
import SwiftUI

// MARK: - 4. 运行体检页（7 项巡检）
struct DoctorView: View {
    @ObservedObject var store: SwitchStore
    @State private var showDiagnosticDrawer: Bool = false

    var body: some View {
        let checks = store.doctor?.checks ?? []
        let okCount = checks.filter { $0.status == "ok" }.count

        VStack(alignment: .leading, spacing: 14) {
            HStack {
                VStack(alignment: .leading, spacing: 3) {
                    HStack(spacing: 8) {
                        Text("本地运行环境体检").font(.title3.bold())
                        if !checks.isEmpty {
                            Text("通过 \(okCount)/\(checks.count)")
                                .font(.caption.bold())
                                .foregroundColor(okCount == checks.count ? DS.brandGreen : DS.brandOrange)
                                .padding(.horizontal, 8).padding(.vertical, 2)
                                .background(Capsule().fill((okCount == checks.count ? DS.brandGreen : DS.brandOrange).opacity(0.12)))
                        }
                    }
                    Text(store.doctor != nil ? "最近检查：\(store.doctor!.checked_at)" : "点击右侧开始检查")
                        .font(.caption).foregroundColor(.secondary)
                }
                Spacer()
                Button(action: { store.syncSharedAssets() }) {
                    Label("对齐资产", systemImage: "square.stack.3d.up")
                }
                .buttonStyle(SubtlePillButtonStyle())
                .fixedSize(horizontal: true, vertical: false)
                .disabled(store.isBusy)
                .help("将主号与全部隔离号的 Skills、官方插件与 Rules 合流到单一主目录并全池软链共享")

                Button(action: { store.archiveOldSessions(days: 30) }) {
                    Label("归档30天", systemImage: "archivebox")
                }
                .buttonStyle(SubtlePillButtonStyle())
                .fixedSize(horizontal: true, vertical: false)
                .disabled(store.isBusy)
                .help("将超过 30 天的旧会话归档到 3TB")

                Button(action: { store.checkUpstreamReleases() }) {
                    Label(store.isCheckingUpstream ? "探测中" : "查新版", systemImage: "antenna.radiowaves.left.and.right")
                }
                .buttonStyle(SubtlePillButtonStyle())
                .fixedSize(horizontal: true, vertical: false)
                .disabled(store.isCheckingUpstream)
                .help("并发检查反重力生态上游仓库最新版本")

                Button(action: { store.auditCache() }) {
                    Label(store.isAuditingCache ? "扫描中" : "扫缓存", systemImage: "internaldrive")
                }
                .buttonStyle(SubtlePillButtonStyle())
                .fixedSize(horizontal: true, vertical: false)
                .disabled(store.isAuditingCache)
                .help("扫描全池 Brain / Browser / Electron 缓存体积")

                Button(action: { store.copyRedactedDiagnosticReport() }) {
                    Label("脱敏报告", systemImage: "doc.on.clipboard")
                }
                .buttonStyle(SubtlePillButtonStyle())
                .fixedSize(horizontal: true, vertical: false)
                .help("复制自动脱敏（隐藏邮箱与真实用户名路径）的 19 项体检 Markdown 诊断报告")

                Button("体检") { store.runDoctor() }
                    .buttonStyle(PrimaryPillButtonStyle(compact: true))
                    .fixedSize(horizontal: true, vertical: false)
                    .help("立即重新运行 19 项本地防风控体检")
            }

            ScrollView {
                LazyVStack(spacing: 10) {
                    // VPS + ISP 实时出口预检卡片（纯本地只读 mihomo，不换节点）
                    VStack(alignment: .leading, spacing: 8) {
                        HStack(spacing: 8) {
                            let eh = store.egressHealth
                            let isOk = eh?.ok ?? true
                            Circle()
                                .fill(eh == nil ? Color.secondary.opacity(0.4) : (isOk ? DS.brandGreen : DS.brandOrange))
                                .frame(width: 8, height: 8)
                            Text("VPS + ISP 出口预检与并发水位")
                                .font(.system(size: 12, weight: .semibold))
                            if let eh = eh {
                                Text(eh.ok ? "同源无泄漏" : "发现异常")
                                    .font(.system(size: 10, weight: .bold))
                                    .foregroundColor(eh.ok ? DS.brandGreen : DS.brandOrange)
                                    .padding(.horizontal, 7).padding(.vertical, 2)
                                    .background(Capsule().fill((eh.ok ? DS.brandGreen : DS.brandOrange).opacity(0.12)))
                            }
                            Spacer()
                            Button("刷新预检") { store.refreshEgressHealth(showFeedback: true) }
                                .buttonStyle(SubtlePillButtonStyle())
                                .fixedSize(horizontal: true, vertical: false)
                            Button(store.isHealingEgress ? "自愈中..." : "一键自愈") { store.runEgressHeal() }
                                .buttonStyle(SubtlePillButtonStyle())
                                .fixedSize(horizontal: true, vertical: false)
                                .disabled(store.isHealingEgress)
                                .help("注入最新 AI 分流规则并清理 DIRECT 泄漏（绝不自动换节点）")
                        }
                        if let eh = store.egressHealth {
                            Text(eh.summary)
                                .font(.system(size: 11))
                                .foregroundColor(.secondary)
                            HStack(spacing: 14) {
                                Text("主出口组：\(eh.egress_group.isEmpty ? "-" : eh.egress_group)")
                                Text("ISP 并发：\(eh.isp_connections)")
                                    .foregroundColor(eh.isp_connections >= 200 ? DS.brandOrange : .secondary)
                                Text("VPS 并发：\(eh.vps_connections)")
                                Text("直连：\(eh.direct_connections)")
                                Text("泄漏：\(eh.leaks.count)")
                                    .foregroundColor(eh.leaks.isEmpty ? DS.brandGreen : DS.brandOrange)
                            }
                            .font(.system(size: 10, design: .monospaced))
                            .foregroundColor(.secondary)
                        } else {
                            Text("点击「刷新预检」读取本地 Clash 出口节点、ISP/VPS 并发连接数与 DIRECT 泄漏状态")
                                .font(.system(size: 11))
                                .foregroundColor(.secondary)
                        }
                    }
                    .padding(12)
                    .background(RoundedRectangle(cornerRadius: 12).fill(DS.cardBg))
                    .overlay(RoundedRectangle(cornerRadius: 12).stroke(DS.border, lineWidth: 1))
                    .onAppear {
                        if store.egressHealth == nil {
                            store.refreshEgressHealth(showFeedback: false)
                        }
                    }

                    // 实时诊断抽屉（折叠卡片：展开挂载、收起自动触发 .onDisappear 取消流式子进程）
                    VStack(alignment: .leading, spacing: 10) {
                        HStack(spacing: 8) {
                            Image(systemName: "waveform.path.ecg")
                                .foregroundColor(DS.brandBlue)
                                .font(.system(size: 13, weight: .semibold))
                            VStack(alignment: .leading, spacing: 2) {
                                Text("实时诊断抽屉（只读流式自检）")
                                    .font(.system(size: 12, weight: .semibold))
                                Text("流式采集 20 项体检 / 出口同源 / 防风控审计日志，收起或切页自动中止子进程")
                                    .font(.system(size: 11))
                                    .foregroundColor(.secondary)
                            }
                            Spacer()
                            Button(showDiagnosticDrawer ? "收起抽屉" : "展开抽屉") {
                                withAnimation(.easeInOut(duration: 0.18)) {
                                    showDiagnosticDrawer.toggle()
                                }
                            }
                            .buttonStyle(SubtlePillButtonStyle())
                            .fixedSize(horizontal: true, vertical: false)
                        }
                        if showDiagnosticDrawer {
                            Divider()
                            DiagnosticDrawerView(scriptPath: store.serverScriptPath, bridge: store.engineBridge)
                                .frame(minHeight: 360, maxHeight: 420)
                                .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
                                .overlay(
                                    RoundedRectangle(cornerRadius: 10, style: .continuous)
                                        .stroke(DS.border.opacity(0.75), lineWidth: 1)
                                )
                        }
                    }
                    .padding(12)
                    .background(RoundedRectangle(cornerRadius: 12).fill(DS.cardBg))
                    .overlay(RoundedRectangle(cornerRadius: 12).stroke(DS.border, lineWidth: 1))

                    if !store.upstreamRepos.isEmpty {
                        VStack(alignment: .leading, spacing: 8) {
                            Text("反重力生态上游版本雷达（点击打开 Release 页）")
                                .font(.system(size: 11, weight: .semibold))
                                .foregroundColor(.secondary)
                            LazyVGrid(columns: [GridItem(.adaptive(minimum: 185), spacing: 8)], spacing: 8) {
                                ForEach(store.upstreamRepos) { r in
                                    Button {
                                        if let u = URL(string: r.url) { NSWorkspace.shared.open(u) }
                                    } label: {
                                        HStack {
                                            Text(r.name)
                                                .font(.system(size: 11, weight: .semibold))
                                                .foregroundColor(.primary)
                                            Spacer()
                                            Text(r.latest_tag)
                                                .font(.system(size: 10, weight: .bold, design: .monospaced))
                                                .foregroundColor(DS.brandBlue)
                                        }
                                        .padding(.horizontal, 10)
                                        .padding(.vertical, 7)
                                        .background(RoundedRectangle(cornerRadius: 8).fill(DS.insetBg))
                                    }
                                    .buttonStyle(.plain)
                                }
                            }
                        }
                        .padding(12)
                        .background(RoundedRectangle(cornerRadius: 12).fill(DS.cardBg))
                        .overlay(RoundedRectangle(cornerRadius: 12).stroke(DS.border, lineWidth: 1))
                    }

                    if let ca = store.cacheAudit {
                        VStack(alignment: .leading, spacing: 10) {
                            HStack {
                                Text("全池缓存体积雷达（\(ca.scanned_at) · 总计 \(String(format: "%.1f", ca.total_mb)) MB）")
                                    .font(.system(size: 11, weight: .semibold))
                                    .foregroundColor(.secondary)
                                Spacer()
                                Text("Brain \(String(format: "%.1f", ca.brain_mb))M · 浏览器 \(String(format: "%.1f", ca.browser_mb))M · 可清理 \(String(format: "%.1f", ca.cleanable_mb))M")
                                    .font(.system(size: 10, design: .monospaced))
                                    .foregroundColor(.secondary)
                                Button("一键安全清理") { store.cleanSafeCaches() }
                                    .buttonStyle(SubtlePillButtonStyle())
                                    .disabled(ca.cleanable_mb < 0.1 || store.isBusy)
                            }
                            ForEach(ca.top_items.prefix(6)) { item in
                                HStack(spacing: 8) {
                                    Text(item.account_id)
                                        .font(.system(size: 10, weight: .bold, design: .monospaced))
                                        .foregroundColor(DS.brandBlue)
                                        .frame(width: 96, alignment: .leading)
                                    Text(item.name)
                                        .font(.system(size: 11))
                                        .lineLimit(1)
                                    Spacer()
                                    if item.cleanable {
                                        Text("可清理")
                                            .font(.system(size: 10, weight: .semibold))
                                            .foregroundColor(DS.brandGreen)
                                            .padding(.horizontal, 6).padding(.vertical, 2)
                                            .background(Capsule().fill(DS.brandGreen.opacity(0.12)))
                                    }
                                    Text("\(String(format: "%.1f", item.mb)) MB")
                                        .font(.system(size: 11, weight: .semibold, design: .monospaced))
                                }
                                .padding(.horizontal, 8).padding(.vertical, 4)
                                .background(RoundedRectangle(cornerRadius: 6).fill(DS.insetBg))
                            }
                        }
                        .padding(12)
                        .background(RoundedRectangle(cornerRadius: 12).fill(DS.cardBg))
                        .overlay(RoundedRectangle(cornerRadius: 12).stroke(DS.border, lineWidth: 1))
                    }

                    ForEach(checks) { item in
                        let icon = item.status == "ok" ? "checkmark.circle.fill" : (item.status == "warn" ? "exclamationmark.triangle.fill" : "xmark.octagon.fill")
                        let color: Color = item.status == "ok" ? DS.brandGreen : (item.status == "warn" ? DS.brandOrange : DS.brandRed)
                        HStack(alignment: .top, spacing: 12) {
                            Image(systemName: icon).foregroundColor(color).font(.title3)
                            VStack(alignment: .leading, spacing: 3) {
                                Text(item.name).font(.system(size: 13, weight: .semibold))
                                Text(item.detail).font(.caption).foregroundColor(.secondary)
                            }
                            Spacer()
                        }
                        .padding(14)
                        .background(RoundedRectangle(cornerRadius: 12).fill(DS.cardBg).shadow(color: .black.opacity(0.03), radius: 4, y: 1))
                        .overlay(RoundedRectangle(cornerRadius: 12).stroke(color.opacity(0.25), lineWidth: 1))
                    }
                }
            }
        }
        .padding(20)
        .background(DS.canvasBg)
        .onAppear { store.runDoctor() }
    }
}
