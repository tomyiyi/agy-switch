import Cocoa
import SwiftUI

// MARK: - 5. 通用设置页（零废弃 API 警告 + 自定义低余量预警阈值）
struct SettingsView: View {
    @ObservedObject var store: SwitchStore
    @State private var workspace: String = ""
    @State private var limit5h: Int = 200
    @State private var limit7d: Int = 1000
    @State private var themeMode: String = ThemeManager.currentMode

    var body: some View {
        Form {
            Section("外观与提醒") {
                Picker("明暗主题", selection: $themeMode) {
                    Text("跟随系统").tag("system")
                    Text("浅色").tag("light")
                    Text("深色").tag("dark")
                }
                .pickerStyle(.segmented)
                .onChange(of: themeMode) { _, newVal in
                    ThemeManager.apply(newVal)
                }

                Stepper(
                    "校准余量低于 \(store.lowQuotaThreshold)% 时通知提醒",
                    value: Binding(
                        get: { store.lowQuotaThreshold },
                        set: { store.setLowQuotaThreshold($0) }
                    ),
                    in: 5...50,
                    step: 5
                )
            }

            Section("常用接力工作区（多项目一键切换）") {
                ForEach(store.status?.workspaces ?? [workspace], id: \.self) { wsPath in
                    HStack {
                        Text(wsPath)
                            .font(.system(size: 12, design: .monospaced))
                            .lineLimit(1)
                        if wsPath == store.status?.workspace {
                            Text("当前")
                                .font(.caption2.bold())
                                .foregroundColor(DS.brandBlue)
                                .padding(.horizontal, 6).padding(.vertical, 2)
                                .background(Capsule().fill(DS.brandBlue.opacity(0.12)))
                        }
                        Spacer()
                        if wsPath != store.status?.workspace {
                            Button("设为当前") {
                                workspace = wsPath
                                store.manageWorkspace("use", path: wsPath)
                            }
                            .controlSize(.small)
                        }
                        Button(action: { NSWorkspace.shared.open(URL(fileURLWithPath: wsPath)) }) {
                            Image(systemName: "folder")
                        }
                        .buttonStyle(.plain)
                        if (store.status?.workspaces?.count ?? 1) > 1 {
                            Button(action: { store.manageWorkspace("remove", path: wsPath) }) {
                                Image(systemName: "trash").foregroundColor(.secondary)
                            }
                            .buttonStyle(.plain)
                        }
                    }
                }
                Button("+ 添加常用工作区目录...") {
                    let panel = NSOpenPanel()
                    panel.canChooseFiles = false
                    panel.canChooseDirectories = true
                    panel.allowsMultipleSelection = false
                    if panel.runModal() == .OK, let url = panel.url {
                        workspace = url.path
                        store.manageWorkspace("add", path: url.path)
                    }
                }
            }

            Section("本地轮数参考线") {
                Stepper("5 小时窗口参考：\(limit5h) 轮", value: $limit5h, in: 20...500, step: 10)
                Stepper("7 天周参考：\(limit7d) 轮", value: $limit7d, in: 100...3000, step: 50)
            }

            Section("系统集成与自动化") {
                Toggle("登录 macOS 时自动启动 AGY Switch", isOn: Binding(
                    get: { store.autoStartEnabled },
                    set: { store.setAutoStart($0) }
                ))
                Toggle("切号后自动粘贴接力词（仅焦点确为 Antigravity 时触发）", isOn: Binding(
                    get: { store.autoPasteEnabled },
                    set: { store.setAutoPaste($0) }
                ))
                HStack {
                    Toggle("Antigravity 免改包简体中文（不破坏官方自动更新）", isOn: Binding(
                        get: { store.zhUIEnabled },
                        set: { store.setZhUI($0) }
                    ))
                    Spacer()
                    Button("立即生效") { store.applyZhUINow() }
                        .buttonStyle(SubtlePillButtonStyle())
                }
                HStack {
                    VStack(alignment: .leading, spacing: 2) {
                        Text("Agy Powertools 窗口内增强")
                        Text(store.powertoolsStatus?.summary ?? "与 AGY Switch 外层隔离互补，支持一键安装与协同优化")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                            .lineLimit(1)
                    }
                    Spacer()
                    if store.powertoolsStatus?.installed == true {
                        Button(store.isOptimizingPowertools ? "优化中..." : "一键优化") {
                            store.optimizePowertools(cleanCache: false)
                        }
                        .buttonStyle(SubtlePillButtonStyle())
                        .disabled(store.isOptimizingPowertools)
                    } else {
                        Button(store.isInstallingPowertools ? "安装中..." : "一键安装") {
                            store.installPowertools()
                        }
                        .buttonStyle(SubtlePillButtonStyle())
                        .disabled(store.isInstallingPowertools)
                    }
                }
            }

            Section("家庭组专属 Clash 代理节点（切号自动切换防关联）") {
                let nodes = store.clashStatus?.candidates.map(\.name) ?? []
                let groupNodes = store.status?.group_nodes ?? [:]
                ForEach(["A", "B", "C", "D", "E", "F"], id: \.self) { grp in
                    Picker("家庭组 \(grp)", selection: Binding(
                        get: { groupNodes[grp] ?? "" },
                        set: { store.setGroupNode(grp, node: $0) }
                    )) {
                        Text("不绑定（保持当前节点）").tag("")
                        ForEach(nodes, id: \.self) { n in
                            Text(n).tag(n)
                        }
                    }
                }
            }

            Section("终端 agy CLI 与项目首选家庭组") {
                Toggle("切号时自动同步终端 agy CLI 凭证作用域", isOn: Binding(
                    get: { store.syncAgyCliEnabled },
                    set: { store.setSyncAgyCli($0) }
                ))
                let wsList = store.status?.workspaces ?? [workspace]
                let wsGroups = store.status?.workspace_groups ?? [:]
                ForEach(wsList, id: \.self) { wsPath in
                    let shortName = (wsPath as NSString).lastPathComponent
                    Picker("项目 \(shortName)", selection: Binding(
                        get: { wsGroups[wsPath] ?? "" },
                        set: { store.setWorkspaceGroup(wsPath, group: $0) }
                    )) {
                        Text("不限（自动跨组）").tag("")
                        ForEach(["A", "B", "C", "D", "E", "F"], id: \.self) { g in
                            Text("优先 \(g) 组").tag(g)
                        }
                    }
                }
            }

            HStack {
                Spacer()
                Button("保存设置") {
                    store.saveConfig(workspace: workspace, limit5h: limit5h, limit7d: limit7d)
                }
                .buttonStyle(PrimaryPillButtonStyle(compact: true))
            }
        }
        .formStyle(.grouped)
        .padding(12)
        .background(DS.canvasBg)
        .onAppear {
            store.fetchAutoStart()
            store.fetchPowertoolsStatus()
            if let s = store.status {
                workspace = s.workspace
                limit5h = s.warn_5h_limit
                limit7d = s.warn_7d_limit
            }
        }
    }
}
