import Cocoa
import Combine
import SwiftUI
import Carbon
import UserNotifications

// MARK: - 全局原生快捷键管理器 (Carbon RegisterEventHotKey)
final class GlobalHotKeyManager {
    static let shared = GlobalHotKeyManager()
    private var hotKeyRef: EventHotKeyRef?
    var onTrigger: (() -> Void)?

    private init() {
        var eventType = EventTypeSpec(eventClass: OSType(kEventClassKeyboard), eventKind: UInt32(kEventHotKeyPressed))
        InstallEventHandler(
            GetApplicationEventTarget(),
            { (_, _, _) -> OSStatus in
                DispatchQueue.main.async {
                    GlobalHotKeyManager.shared.onTrigger?()
                }
                return noErr
            },
            1,
            &eventType,
            nil,
            nil
        )
    }

    /// 注册快捷键 (默认 ⌃⌥A: keyCode 0, controlKey | optionKey)
    func register(keyCode: UInt32 = 0, modifiers: UInt32 = UInt32(controlKey | optionKey)) {
        if let ref = hotKeyRef {
            UnregisterEventHotKey(ref)
            hotKeyRef = nil
        }
        let hotKeyID = EventHotKeyID(signature: OSType(0x41475953), id: 1) // 'AGYS'
        RegisterEventHotKey(
            keyCode,
            modifiers,
            hotKeyID,
            GetApplicationEventTarget(),
            0,
            &hotKeyRef
        )
    }
}

// MARK: - HUD 悬浮窗口（支持焦点在搜索框时响应 ↑/↓/⌘1-5/Esc）
final class HUDWindow: NSPanel {
    var onMoveSelection: ((Int) -> Void)?
    var onQuickNumber: ((Int) -> Void)?
    var onEscape: (() -> Void)?

    init(contentRect: NSRect) {
        super.init(
            contentRect: contentRect,
            styleMask: [.nonactivatingPanel, .borderless],
            backing: .buffered,
            defer: false
        )
        self.isOpaque = false
        self.backgroundColor = .clear
        self.hasShadow = true
        self.level = .floating
        self.isMovableByWindowBackground = true
        self.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
    }

    override var canBecomeKey: Bool { true }

    override func cancelOperation(_ sender: Any?) {
        onEscape?()
        self.orderOut(sender)
    }

    override func sendEvent(_ event: NSEvent) {
        if event.type == .keyDown {
            let code = event.keyCode
            if code == 53 { // Esc
                onEscape?()
                self.orderOut(nil)
                return
            }
            if code == 126 { // Up Arrow
                onMoveSelection?(-1)
                return
            }
            if code == 125 { // Down Arrow
                onMoveSelection?(1)
                return
            }
            if event.modifierFlags.contains(.command),
               let chars = event.charactersIgnoringModifiers,
               let num = Int(chars), (1...5).contains(num) {
                onQuickNumber?(num - 1)
                return
            }
        }
        super.sendEvent(event)
    }
}

// MARK: - 主窗口根视图（v8.5 极简 6 栏可折叠双色侧栏）
struct MainRootView: View {
    @ObservedObject var store: SwitchStore
    @State private var tab: PrimaryNavTab = .dashboard
    @State private var showSettingsSheet: Bool = false
    @AppStorage("agy_sidebar_collapsed") private var sidebarCollapsed: Bool = false
    @State private var showToolbarNetworkPopover: Bool = false
    @State private var themeMode: String = ThemeManager.currentMode

    private var inspectedAccount: AccountInfo? {
        guard let id = store.inspectedAccountId else { return nil }
        return store.status?.accounts.first(where: { $0.id == id })
    }

    private var appVersion: String {
        Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String ?? APP_VERSION
    }

    var body: some View {
        HStack(spacing: 0) {
            collapsibleSidebar
                .frame(width: sidebarCollapsed ? 56 : 198)
                .background(.ultraThinMaterial)
                .background(Theme.sidebarBg)
                .animation(.easeInOut(duration: 0.18), value: sidebarCollapsed)

            Rectangle()
                .fill(Theme.hairline)
                .frame(width: 0.5)

            detailContent
                .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
        .background(LiquidAuroraCanvasBackground())
        .frame(minWidth: 780, minHeight: 580)
        .alert(item: $store.blockedSwitchAlert) { alertItem in
            if alertItem.allowForce {
                return Alert(
                    title: Text(alertItem.title),
                    message: Text(alertItem.message),
                    primaryButton: .destructive(Text("仍要强制启动")) {
                        store.switchTo(alertItem.targetId, force: true)
                    },
                    secondaryButton: .cancel(Text(alertItem.cancelTitle))
                )
            } else {
                return Alert(
                    title: Text(alertItem.title),
                    message: Text(alertItem.message),
                    dismissButton: .default(Text(alertItem.cancelTitle))
                )
            }
        }
    }

    // MARK: - 极简 6 栏可折叠侧栏（无蓝/紫分区头，严格双色文字）
    private var collapsibleSidebar: some View {
        VStack(alignment: .leading, spacing: 0) {
            // 顶部品牌头像徽章 + 一键折叠/展开按钮
            HStack(spacing: 9) {
                Button {
                    withAnimation(.easeInOut(duration: 0.18)) {
                        sidebarCollapsed.toggle()
                    }
                } label: {
                    Image(nsImage: NSApp.applicationIconImage)
                        .resizable()
                        .interpolation(.high)
                        .frame(width: 36, height: 36)
                        .shadow(color: Theme.accent.opacity(0.25), radius: 6, y: 2)
                }
                .buttonStyle(.plain)
                .help(sidebarCollapsed ? "AGY Switch v\(appVersion)（点击展开侧栏）" : "点击折叠为图标栏")

                if !sidebarCollapsed {
                    VStack(alignment: .leading, spacing: 1) {
                        Text("AGY Switch")
                            .font(.system(size: 13, weight: .semibold))
                            .foregroundStyle(Theme.textPrimary)
                            .lineLimit(1)
                        Text("v\(appVersion)")
                            .font(Theme.monoMetaFont)
                            .foregroundStyle(Theme.textSecondary)
                            .lineLimit(1)
                    }
                    Spacer(minLength: 2)
                    Button {
                        withAnimation(.easeInOut(duration: 0.18)) {
                            sidebarCollapsed = true
                        }
                    } label: {
                        Image(systemName: "sidebar.left")
                            .font(.system(size: 12, weight: .medium))
                            .foregroundStyle(Theme.textSecondary)
                            .frame(width: 24, height: 24)
                            .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .help("折叠为极窄图标栏")
                }
            }
            .frame(maxWidth: .infinity, alignment: sidebarCollapsed ? .center : .leading)
            .padding(.horizontal, sidebarCollapsed ? 0 : 12)
            .padding(.top, 14)
            .padding(.bottom, 12)

            // 3 个极简主导航（驾驶舱 / 省额中心 / 账号与安全）
            VStack(spacing: 4) {
                ForEach(PrimaryNavTab.allCases) { item in
                    let isActive = (tab == item)
                    let doctorErrCount = (store.doctor?.checks ?? []).filter { $0.status == "error" }.count
                    Button {
                        tab = item
                    } label: {
                        HStack(spacing: 10) {
                            Image(systemName: item.icon)
                                .font(.system(size: 14, weight: isActive ? .semibold : .regular))
                                .foregroundStyle(isActive ? Theme.accent : Theme.textSecondary)
                                .frame(width: 20, alignment: .center)
                                .overlay(alignment: .topTrailing) {
                                    if item == .governance && (store.governanceSnapshot?.burn.active_red_count ?? 0) > 0 {
                                        Circle()
                                            .fill(Theme.statusErr)
                                            .frame(width: 6, height: 6)
                                            .overlay(Circle().stroke(Theme.canvasBg, lineWidth: 1))
                                            .offset(x: 2, y: -2)
                                    } else if item == .accounts && doctorErrCount > 0 {
                                        Circle()
                                            .fill(Theme.statusErr)
                                            .frame(width: 6, height: 6)
                                            .overlay(Circle().stroke(Theme.canvasBg, lineWidth: 1))
                                            .offset(x: 2, y: -2)
                                    }
                                }

                            if !sidebarCollapsed {
                                Text(item.rawValue)
                                    .font(.system(size: 13, weight: isActive ? .semibold : .regular))
                                    .foregroundStyle(isActive ? Theme.textPrimary : Theme.textSecondary)
                                    .lineLimit(1)
                                Spacer(minLength: 0)
                            }
                        }
                        .frame(maxWidth: .infinity, alignment: sidebarCollapsed ? .center : .leading)
                        .padding(.horizontal, sidebarCollapsed ? 0 : 10)
                        .padding(.vertical, 8)
                        .background {
                            if isActive {
                                Color.clear
                                    .agyGlass(.regular, cornerRadius: 10, tint: Theme.accent.opacity(0.14), interactive: true)
                            }
                        }
                        .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .help(item.rawValue)
                }
            }
            .padding(.horizontal, sidebarCollapsed ? 8 : 10)

            Spacer(minLength: 8)

            Rectangle()
                .fill(Theme.hairline)
                .frame(height: 0.5)
                .padding(.horizontal, 10)

            // 底部设置与关于（⌘,）+ 极简外观切换 + 版本号
            VStack(spacing: 8) {
                Button {
                    showSettingsSheet = true
                } label: {
                    HStack(spacing: 8) {
                        Image(systemName: "gearshape")
                            .font(.system(size: 12.5, weight: .medium))
                            .foregroundStyle(Theme.textSecondary)
                            .overlay(alignment: .topTrailing) {
                                if store.hasNewAppRelease {
                                    Circle()
                                        .fill(Theme.statusOk)
                                        .frame(width: 6, height: 6)
                                        .offset(x: 2, y: -2)
                                }
                            }
                        if !sidebarCollapsed {
                            Text("设置与关于")
                                .font(.system(size: 12, weight: .medium))
                                .foregroundStyle(Theme.textSecondary)
                                .lineLimit(1)
                            Spacer(minLength: 0)
                            Text("⌘,")
                                .font(.system(size: 10.5, weight: .medium).monospacedDigit())
                                .foregroundStyle(Theme.textSecondary.opacity(0.75))
                        }
                    }
                    .frame(maxWidth: .infinity, alignment: sidebarCollapsed ? .center : .leading)
                    .padding(.horizontal, sidebarCollapsed ? 0 : 9)
                    .padding(.vertical, 6)
                    .background(
                        RoundedRectangle(cornerRadius: 8, style: .continuous)
                            .fill(Theme.subtleBg)
                    )
                }
                .buttonStyle(.plain)
                .keyboardShortcut(",", modifiers: .command)
                .help("系统设置与关于 (⌘,)")

                if sidebarCollapsed {
                    Button {
                        let next = themeMode == "dark" ? "light" : "dark"
                        themeMode = next
                        ThemeManager.apply(next)
                    } label: {
                        Image(systemName: themeMode == "dark" ? "moon.fill" : "sun.max.fill")
                            .font(.system(size: 13, weight: .medium))
                            .foregroundStyle(Theme.textSecondary)
                            .frame(width: 34, height: 30)
                            .background(
                                RoundedRectangle(cornerRadius: 7, style: .continuous)
                                    .fill(Theme.subtleBg)
                            )
                    }
                    .buttonStyle(.plain)
                    .help("切换浅色 / 深色主题")
                } else {
                    HStack(spacing: 3) {
                        ForEach([
                            ("system", "circle.lefthalf.filled", "跟随系统"),
                            ("light", "sun.max", "浅色"),
                            ("dark", "moon", "深色"),
                        ], id: \.0) { mode, icon, tip in
                            let sel = (themeMode == mode)
                            Button {
                                themeMode = mode
                                ThemeManager.apply(mode)
                            } label: {
                                Image(systemName: icon)
                                    .font(.system(size: 11, weight: .medium))
                                    .foregroundStyle(sel ? Theme.textPrimary : Theme.textSecondary)
                                    .frame(maxWidth: .infinity)
                                    .padding(.vertical, 5)
                                    .background(
                                        RoundedRectangle(cornerRadius: 6, style: .continuous)
                                            .fill(sel ? Theme.cardBg : Color.clear)
                                    )
                            }
                            .buttonStyle(.plain)
                            .help(tip)
                        }
                    }
                    .padding(3)
                    .background(
                        RoundedRectangle(cornerRadius: 8, style: .continuous)
                            .fill(Theme.subtleBg)
                    )
                }

                // 退出 / 强制退出按钮（aligned with Liquid-Glass-Design-Spec sidebar quit control）
                if sidebarCollapsed {
                    Button {
                        if NSEvent.modifierFlags.contains(.option) {
                            exit(0)
                        } else {
                            NSApp.terminate(nil)
                        }
                    } label: {
                        Image(systemName: "power")
                            .font(.system(size: 12, weight: .semibold))
                            .foregroundStyle(Theme.statusErr)
                            .frame(width: 34, height: 30)
                            .background(
                                RoundedRectangle(cornerRadius: 8, style: .continuous)
                                    .fill(Theme.statusErr.opacity(0.10))
                            )
                            .overlay(
                                RoundedRectangle(cornerRadius: 8, style: .continuous)
                                    .stroke(Theme.statusErr.opacity(0.24), lineWidth: 0.5)
                            )
                    }
                    .buttonStyle(.plain)
                    .help("退出 AGY Switch（按住 ⌥ Option 点击强制退出）")
                    .contextMenu {
                        Button("退出 AGY Switch") { NSApp.terminate(nil) }
                        Button("强制退出（立即终止）") { exit(0) }
                    }
                } else {
                    HStack(spacing: 6) {
                        Button {
                            NSApp.terminate(nil)
                        } label: {
                            HStack(spacing: 4) {
                                Image(systemName: "power")
                                    .font(.system(size: 11, weight: .semibold))
                                Text("退出")
                                    .font(.system(size: 11.5, weight: .medium))
                                    .lineLimit(1)
                            }
                            .foregroundStyle(Theme.textSecondary)
                            .frame(maxWidth: .infinity)
                            .frame(height: 28)
                            .background(
                                RoundedRectangle(cornerRadius: 8, style: .continuous)
                                    .fill(Theme.subtleBg)
                            )
                            .overlay(
                                RoundedRectangle(cornerRadius: 8, style: .continuous)
                                    .stroke(Theme.border, lineWidth: 0.5)
                            )
                        }
                        .buttonStyle(.plain)
                        .help("正常退出 AGY Switch (⌘Q)")

                        Button {
                            exit(0)
                        } label: {
                            HStack(spacing: 4) {
                                Image(systemName: "xmark.octagon.fill")
                                    .font(.system(size: 11, weight: .semibold))
                                Text("强制退出")
                                    .font(.system(size: 11.5, weight: .semibold))
                                    .lineLimit(1)
                            }
                            .foregroundStyle(Theme.statusErr)
                            .frame(maxWidth: .infinity)
                            .frame(height: 28)
                            .background(
                                RoundedRectangle(cornerRadius: 8, style: .continuous)
                                    .fill(Theme.statusErr.opacity(0.10))
                            )
                            .overlay(
                                RoundedRectangle(cornerRadius: 8, style: .continuous)
                                    .stroke(Theme.statusErr.opacity(0.25), lineWidth: 0.5)
                            )
                        }
                        .buttonStyle(.plain)
                        .help("立即强制终止 AGY Switch 进程（不等待后台任务，⌥⌘Q）")
                    }
                }
            }
            .padding(.horizontal, sidebarCollapsed ? 8 : 10)
            .padding(.vertical, 10)
        }
    }

    // MARK: - 右侧主内容区 + 极简顶栏与悬浮 Toast
    private var detailContent: some View {
        ZStack(alignment: .bottom) {
            Group {
                switch tab {
                case .dashboard:
                    DashboardView(store: store)
                case .governance:
                    GovernanceHubView(store: store)
                case .accounts:
                    AccountsHubView(store: store)
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .sheet(isPresented: $showSettingsSheet) {
                VStack(spacing: 0) {
                    HStack {
                        Text("AGY Switch 设置与关于")
                            .font(.system(size: 14, weight: .semibold))
                        Spacer()
                        Button("完成") {
                            showSettingsSheet = false
                        }
                        .keyboardShortcut(.escape, modifiers: [])
                    }
                    .padding(.horizontal, 18)
                    .padding(.vertical, 12)
                    .background(Theme.canvasBg)
                    Divider()
                    SettingsHubView(store: store)
                }
                .frame(minWidth: 780, minHeight: 560)
            }
            .onChange(of: store.requestedNavTab) { _, targetTab in
                if let t = targetTab {
                    tab = t
                    store.requestedNavTab = nil
                }
            }

            if !store.toast.isEmpty {
                let toastDotColor: Color = {
                    switch store.toastKind {
                    case .success: return Theme.statusOk
                    case .warning: return Theme.statusWarn
                    case .error: return Theme.statusErr
                    case .info: return Theme.accent
                    }
                }()
                HStack(spacing: 8) {
                    Circle()
                        .fill(toastDotColor)
                        .frame(width: 7, height: 7)
                        .shadow(color: toastDotColor.opacity(0.65), radius: 3)
                    Text(store.toast)
                        .font(.system(size: 12, weight: .medium))
                        .foregroundStyle(Theme.textPrimary)
                }
                .padding(.horizontal, 16)
                .padding(.vertical, 9)
                .agyGlassCapsule(tint: nil, interactive: false, clear: false)
                .shadow(color: Color.black.opacity(0.18), radius: 12, y: 4)
                .padding(.bottom, 18)
                .transition(.move(edge: .bottom).combined(with: .opacity))
            }
        }
        .toolbar {
            ToolbarItemGroup(placement: .principal) {
                let accounts = store.status?.accounts ?? []
                let effectiveAccounts = accounts.filter { !$0.isDuplicate }
                let readyCnt = effectiveAccounts.filter { $0.isRelayReady }.count

                StatusDot(color: Theme.statusOk, label: "\(readyCnt)/\(effectiveAccounts.count)", size: 6)
                    .padding(.horizontal, 6)
                    .fixedSize(horizontal: true, vertical: false)
                    .agyA11yCombine("可接力账号 \(readyCnt) / 共 \(effectiveAccounts.count)")
                    .help("当前可接力账号 \(readyCnt) / \(effectiveAccounts.count)")

                if let net = store.networkStatus ?? store.status?.network {
                    Button(action: { showToolbarNetworkPopover.toggle() }) {
                        HStack(spacing: 5) {
                            Circle()
                                .fill(net.clean_for_antigravity ? Theme.statusOk : Theme.statusErr)
                                .frame(width: 6, height: 6)
                            Text(store.isProbingNetwork || store.isSwitchingClash ? "测活中" : net.badgeTitle)
                                .font(Theme.metaFont)
                                .foregroundStyle(Theme.textPrimary)
                                .lineLimit(1)
                                .truncationMode(.tail)
                        }
                        .frame(maxWidth: 320, alignment: .leading)
                    }
                    .help(net.helpDetail)
                    .popover(isPresented: $showToolbarNetworkPopover, arrowEdge: .bottom) {
                        NetworkSentinelPopover(store: store)
                    }
                }
            }

            ToolbarItemGroup(placement: .primaryAction) {
                let hasDoctorAlert = (store.doctor?.checks.contains { $0.status != "ok" } ?? false)
                    || (store.browserMatrix?.browsers.contains { $0.mixed_count > 0 } ?? false)

                Button {
                    store.refresh(showFeedback: true)
                    store.refreshAnalytics(showFeedback: false)
                    store.refreshBrowserMatrix(showFeedback: false)
                } label: {
                    Image(systemName: "arrow.clockwise")
                        .font(.system(size: 13, weight: .medium))
                        .foregroundStyle(Theme.textSecondary)
                }
                .keyboardShortcut(AgyShortcut.refresh)
                .agyA11yLabel("刷新全部")
                .agyA11yHint("重新读取账号池、用量分析与浏览器账号矩阵")
                .help("刷新全部（账号池 / 用量 / 浏览器矩阵）")

                Button {
                    store.saveHandoff(transcript: "", note: "")
                } label: {
                    Image(systemName: "doc.text")
                        .font(.system(size: 13, weight: .medium))
                        .foregroundStyle(Theme.textSecondary)
                }
                .keyboardShortcut(AgyShortcut.handoff)
                .agyA11yLabel("生成交接单")
                .agyA11yHint("提取最新会话与 git 状态写入 HANDOFF_AUTO.md 并复制接力词")
                .help("一键生成交接单 (HANDOFF_AUTO.md)")

                Button {
                    tab = .accounts
                    store.runDoctor()
                } label: {
                    ZStack(alignment: .topTrailing) {
                        Image(systemName: "bell")
                            .font(.system(size: 13, weight: .medium))
                            .foregroundStyle(Theme.textSecondary)
                        if hasDoctorAlert {
                            Circle()
                                .fill(Theme.statusErr)
                                .frame(width: 6, height: 6)
                                .offset(x: 2, y: -2)
                        }
                    }
                }
                .keyboardShortcut(AgyShortcut.doctor)
                .agyA11yLabel(hasDoctorAlert ? "体检有预警" : "体检正常")
                .agyA11yHint("前往健康页运行防风控体检")
                .help(hasDoctorAlert ? "防风控体检存在预警/混登项（点击前往处理）" : "防风控体检正常")

                Button {
                    let dir = URL(fileURLWithPath: NSHomeDirectory()).appendingPathComponent(".agy-switch")
                    NSWorkspace.shared.open(dir)
                } label: {
                    Image(systemName: "folder")
                        .font(.system(size: 13, weight: .medium))
                        .foregroundStyle(Theme.textSecondary)
                }
                .help("打开 ~/.agy-switch 本地数据目录")

                Button {
                    if let url = URL(string: "https://github.com/tomyiyi/agy-switch") {
                        NSWorkspace.shared.open(url)
                    }
                } label: {
                    Image(systemName: "arrow.up.right.square")
                        .font(.system(size: 13, weight: .medium))
                        .foregroundStyle(Theme.textSecondary)
                }
                .help("打开 GitHub 仓库")

                Button {
                    if store.inspectedAccountId != nil {
                        store.inspectedAccountId = nil
                    } else if let cur = store.status?.accounts.first(where: { $0.running }) ?? store.status?.accounts.first {
                        store.inspectedAccountId = cur.id
                    }
                } label: {
                    Image(systemName: "sidebar.right")
                        .font(.system(size: 13, weight: .medium))
                        .foregroundStyle(Theme.textSecondary)
                }
                .keyboardShortcut("i", modifiers: [.command, .shift])
                .agyA11yLabel("账号详情栏")
                .agyA11yHint("显示或隐藏右侧详情面板")
                .help("显示/隐藏右侧账号详情栏")
            }
        }
        .inspector(isPresented: Binding(
            get: { inspectedAccount != nil },
            set: { if !$0 { store.inspectedAccountId = nil } }
        )) {
            if let acc = inspectedAccount {
                AccountInspectorView(store: store, acc: acc) {
                    store.inspectedAccountId = nil
                }
            }
        }
    }
}

// MARK: - App 委托与菜单事件
final class AppDelegate: NSObject, NSApplicationDelegate, NSMenuDelegate {
    private var window: NSWindow!
    private var hudWindow: HUDWindow?
    private let hudController = HUDController()
    private var statusItem: NSStatusItem!
    private let statusMenu = NSMenu()
    private let statusPopover = NSPopover()
    private let store = SwitchStore()
    private var cancellables = Set<AnyCancellable>()
    private var lastCooldownIds: Set<String>? = nil

    func applicationDidFinishLaunching(_ notification: Notification) {
        ThemeManager.applySavedTheme()

        // 1. 初始化顶部状态栏图标：左键弹出微面板，右键保留完整菜单
        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        statusItem.button?.title = "⚡"
        statusItem.button?.target = self
        statusItem.button?.action = #selector(handleStatusItemClick(_:))
        statusItem.button?.sendAction(on: [.leftMouseUp, .rightMouseUp])
        statusMenu.delegate = self

        statusPopover.behavior = .transient
        statusPopover.contentViewController = NSHostingController(
            rootView: MenuBarPopoverView(
                store: store,
                onOpenMain: { [weak self] in self?.showMainWindow() },
                onClosePopover: { [weak self] in self?.statusPopover.performClose(nil) }
            )
        )

        store.$status
            .receive(on: DispatchQueue.main)
            .sink { [weak self] _ in
                self?.updateStatusIndicator()
                self?.checkAndNotifyRecoveredAccounts()
                self?.checkAndNotifyLongSession()
            }
            .store(in: &cancellables)
        updateStatusIndicator()

        // 2. 初始化主窗口
        let rootView = MainRootView(store: store)
        window = NSWindow(
            contentRect: NSRect(x: 0, y: 0, width: 1040, height: 670),
            styleMask: [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView],
            backing: .buffered,
            defer: false
        )
        window.title = "AGY Switch"
        window.titleVisibility = .hidden
        window.titlebarAppearsTransparent = true
        window.toolbarStyle = .unified
        window.center()
        window.contentView = NSHostingView(rootView: rootView)
        window.isReleasedWhenClosed = false
        ensureWindowOnVisibleScreen(window)
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)

        // 3. 初始化极简 HUD 切号面板（与视图尺寸 460×430 严格一致）
        setupHUDWindow()

        // 4. 注册全局快捷键 ⌃⌥A (Control + Option + A)
        GlobalHotKeyManager.shared.onTrigger = { [weak self] in
            self?.toggleHUD()
        }
        GlobalHotKeyManager.shared.register(keyCode: 0, modifiers: UInt32(controlKey | optionKey))
    }

    private func hudCurrentItems() -> [AccountInfo] {
        guard let s = store.status else { return [] }
        let all = s.accounts.filter { $0.logged_in && !$0.running && $0.health != "cooldown" && $0.app_exists && !$0.isFlagged }
        let clean = hudController.searchText.trimmingCharacters(in: .whitespaces)
        if clean.isEmpty {
            let rec = store.recommendedAccounts
            return Array((rec.isEmpty ? all : rec).prefix(8))
        }
        let q = clean.lowercased()
        return Array(all.filter {
            $0.label.lowercased().contains(q) ||
            $0.id.lowercased().contains(q) ||
            $0.displayEmail.lowercased().contains(q) ||
            $0.groupLetter.lowercased().contains(q) ||
            $0.note.lowercased().contains(q)
        }.prefix(8))
    }

    private func setupHUDWindow() {
        let hudView = QuickSwitchHUDView(store: store, hud: hudController, onDismiss: { [weak self] in
            self?.hudWindow?.orderOut(nil)
        })
        let panel = HUDWindow(contentRect: NSRect(x: 0, y: 0, width: 460, height: 430))
        panel.contentView = NSHostingView(rootView: hudView)
        panel.onMoveSelection = { [weak self] delta in
            guard let self = self else { return }
            let count = self.hudCurrentItems().count
            self.hudController.moveSelection(delta: delta, count: count)
        }
        panel.onQuickNumber = { [weak self] idx in
            guard let self = self else { return }
            let items = self.hudCurrentItems()
            guard idx >= 0 && idx < items.count else { return }
            self.hudWindow?.orderOut(nil)
            let isTopAuto = self.hudController.searchText.trimmingCharacters(in: .whitespaces).isEmpty && idx == 0
            self.store.switchTo(isTopAuto ? "" : items[idx].id)
        }
        self.hudWindow = panel
    }

    @objc private func handleStatusItemClick(_ sender: Any?) {
        guard let event = NSApp.currentEvent, let btn = statusItem.button else { return }
        if event.type == .rightMouseUp {
            statusPopover.performClose(nil)
            statusItem.menu = statusMenu
            btn.performClick(nil)
            statusItem.menu = nil
        } else {
            if statusPopover.isShown {
                statusPopover.performClose(sender)
            } else {
                store.refreshAnalytics(showFeedback: false)
                statusPopover.show(relativeTo: btn.bounds, of: btn, preferredEdge: .minY)
                NSApp.activate(ignoringOtherApps: true)
            }
        }
    }

    @objc private func toggleHUD() {
        guard let panel = hudWindow else { return }
        if panel.isVisible {
            panel.orderOut(nil)
        } else {
            hudController.resetForOpen()
            store.refresh(showFeedback: false)
            store.probeNetwork(showFeedback: false)
            panel.center()
            panel.makeKeyAndOrderFront(nil)
            NSApp.activate(ignoringOtherApps: true)
        }
    }

    private var menuBarMetric: String {
        get { UserDefaults.standard.string(forKey: "agy_menubar_metric") ?? "account_ready" }
        set { UserDefaults.standard.set(newValue, forKey: "agy_menubar_metric") }
    }

    private func updateStatusIndicator() {
        guard let button = statusItem.button else { return }
        let runningId = store.status?.running_id ?? ""
        guard !runningId.isEmpty, let activeAcc = store.status?.accounts.first(where: { a in a.running }) else {
            button.title = "⚡"
            return
        }

        let icon: String = {
            if activeAcc.calibrated {
                let pct = activeAcc.remain_5h_pct
                return pct >= 60 ? "🟢" : (pct >= 20 ? "🟡" : "🔴")
            }
            let turns = activeAcc.turns_5h
            return turns < 100 ? "🟢" : (turns < 160 ? "🟡" : "🔴")
        }()

        let burnBadge: String = {
            guard let g = store.status?.long_session_guard, g.context_tokens > 0 else { return "" }
            let k = g.context_tokens / 1000
            switch g.effectiveRiskLevel {
            case "red": return " · 🔥\(k)K"
            case "yellow": return " · ⚠️\(k)K"
            default: return ""
            }
        }()

        switch menuBarMetric {
        case "minimal":
            button.title = burnBadge.isEmpty ? "⚡" : "⚡\(burnBadge)"
        case "recovery_5h":
            let readyCnt = (store.status?.accounts ?? []).filter {
                !$0.running && $0.logged_in && $0.health != "cooldown" && $0.app_exists && !$0.isFlagged
            }.count
            let recTxt = activeAcc.recoveryHeadline.isEmpty ? "满血" : activeAcc.recoveryHeadline
            button.title = "\(icon) \(activeAcc.shortTitle) · \(recTxt) · 余\(readyCnt)\(burnBadge)"
        case "duration":
            let dur = activeAcc.sessionDurationMin
            let durTxt = dur >= 60 ? "\(dur / 60)h\(dur % 60)m" : "\(max(1, dur))m"
            button.title = "\(icon) \(activeAcc.shortTitle) · \(durTxt)\(burnBadge)"
        case "turns":
            let grp = activeAcc.groupLetter
            let tag = grp.isEmpty ? "" : " · \(grp)组"
            if activeAcc.calibrated {
                button.title = "\(icon) ⚡ \(activeAcc.remain_5h_pct)%\(tag)\(burnBadge)"
            } else {
                button.title = "\(icon) ⚡ \(activeAcc.turns_5h)轮\(tag)\(burnBadge)"
            }
        default: // "account_ready"
            let readyCnt = (store.status?.accounts ?? []).filter {
                !$0.running && $0.logged_in && $0.health != "cooldown" && $0.app_exists && !$0.isFlagged
            }.count
            button.title = "\(icon) \(activeAcc.shortTitle) · 余\(readyCnt)\(burnBadge)"
        }
    }

    private var lastLongSessionAlertKey: String = ""

    private func checkAndNotifyLongSession() {
        guard let g = store.status?.long_session_guard, g.should_warn else { return }
        let level = g.effectiveRiskLevel
        let bucket = g.turns / 5
        let alertKey = "\(g.conv_id):\(level):\(bucket)"
        guard alertKey != lastLongSessionAlertKey else { return }
        lastLongSessionAlertKey = alertKey

        let content = UNMutableNotificationContent()
        content.title = level == "red" ? "AGY Switch · 上下文爆额红灯" : (level == "yellow" ? "AGY Switch · 上下文 120K 预警" : "AGY Switch · 长对话提醒")
        content.body = "当前对话（\(g.reason)），已自动备好 HANDOFF_AUTO.md，建议输入 /compact 或新开会话说「继续」。"
        content.sound = .default
        let req = UNNotificationRequest(identifier: "agy-switch-long-session", content: content, trigger: nil)
        let center = UNUserNotificationCenter.current()
        center.requestAuthorization(options: [.alert, .sound]) { granted, _ in
            guard granted else { return }
            center.add(req, withCompletionHandler: nil)
        }
    }

    private func checkAndNotifyRecoveredAccounts() {
        guard let accounts = store.status?.accounts else { return }
        let currentCooldown = Set(accounts.filter { $0.health == "cooldown" }.map { $0.id })
        guard let previous = lastCooldownIds else {
            lastCooldownIds = currentCooldown
            return
        }
        let recovered = accounts.filter {
            previous.contains($0.id) && $0.health != "cooldown" && $0.logged_in && !$0.isFlagged
        }
        lastCooldownIds = currentCooldown
        guard !recovered.isEmpty else { return }

        let names = recovered.prefix(3).map { $0.label }.joined(separator: "、")
        let suffix = recovered.count > 3 ? " 等 \(recovered.count) 个账号" : ""
        let content = UNMutableNotificationContent()
        content.title = "AGY Switch · 账号冷却恢复"
        content.body = "\(names)\(suffix) 已恢复可用，可随时接力。"
        content.sound = .default
        let req = UNNotificationRequest(identifier: "agy-switch-recovery-aggregate", content: content, trigger: nil)
        let center = UNUserNotificationCenter.current()
        center.requestAuthorization(options: [.alert, .sound]) { granted, _ in
            guard granted else { return }
            center.add(req, withCompletionHandler: nil)
        }
    }

    // 每次点开顶部 ⚡ 菜单时动态构建最新账号池快照
    func menuWillOpen(_ menu: NSMenu) {
        menu.removeAllItems()

        let activeId = store.status?.running_id ?? ""
        let activeAcc = store.status?.accounts.first(where: { $0.running })
        let activeTag = activeAcc.map { a -> String in
            let g = a.groupLetter
            let base = g.isEmpty ? a.label : "\(a.label) (\(g)组)"
            return a.displayEmail.isEmpty ? base : "\(base) · \(a.displayEmail)"
        } ?? (activeId.isEmpty ? "无运行实例" : activeId)

        let headerItem = NSMenuItem(title: "⚡ Antigravity 正在使用：\(activeTag)", action: nil, keyEquivalent: "")
        headerItem.isEnabled = false
        menu.addItem(headerItem)

        if let g = store.status?.long_session_guard, g.context_tokens > 0 {
            let k = g.context_tokens / 1000
            let burnLine: String = {
                switch g.effectiveRiskLevel {
                case "red": return "🔥 活跃会话上下文：\(k)K（红灯 >150K · 建议 /compact）"
                case "yellow": return "⚠️ 活跃会话上下文：\(k)K（黄灯 >120K · 建议 /compact）"
                default: return "🟢 活跃会话上下文：\(k)K（健康）"
                }
            }()
            let burnItem = NSMenuItem(title: burnLine, action: nil, keyEquivalent: "")
            burnItem.isEnabled = false
            menu.addItem(burnItem)

            if g.effectiveRiskLevel == "red" || g.effectiveRiskLevel == "yellow" {
                let triageHandoff = NSMenuItem(
                    title: "🛟 [止血] 为当前 \(k)K 会话生成交接卡",
                    action: #selector(menuTriageHandoff),
                    keyEquivalent: ""
                )
                triageHandoff.target = self
                menu.addItem(triageHandoff)

                let openGov = NSMenuItem(
                    title: "🔥 打开防爆与资产驾驶舱",
                    action: #selector(menuOpenGovernance),
                    keyEquivalent: ""
                )
                openGov.target = self
                menu.addItem(openGov)
            }
        }

        let geminiActiveAcc = store.geminiStatus?.accounts.first(where: { $0.running })
        let geminiNativeSlot = store.geminiStatus?.active_slot ?? ""
        let geminiActiveEmail = store.geminiStatus?.native_slot_details?.first(where: { $0.slot == geminiNativeSlot })?.email ?? ""
        let geminiSlotDisplay = geminiActiveEmail.isEmpty ? geminiNativeSlot : "\(geminiActiveEmail) (\(geminiNativeSlot))"
        let geminiActiveTag: String = {
            if let g = geminiActiveAcc {
                if g.id == "main", !geminiNativeSlot.isEmpty {
                    return geminiActiveEmail.isEmpty ? "\(g.label) (\(geminiNativeSlot))" : geminiSlotDisplay
                }
                return g.label
            }
            if !geminiNativeSlot.isEmpty {
                return "未启动（上次 \(geminiSlotDisplay)）"
            }
            return "未启动"
        }()
        let geminiHeaderItem = NSMenuItem(title: "✨ Gemini App 正在使用：\(geminiActiveTag)", action: nil, keyEquivalent: "")
        geminiHeaderItem.isEnabled = false
        menu.addItem(geminiHeaderItem)

        if let top = store.topRecommendedAccount {
            let reason = top.recommendTag.isEmpty ? "跨组首选" : top.recommendTag
            let quickItem = NSMenuItem(
                title: "⚡ 一键接力 → \(top.label) [\(reason)]",
                action: #selector(menuQuickRelay),
                keyEquivalent: "r"
            )
            quickItem.target = self
            menu.addItem(quickItem)

            if let curId = store.status?.running_id, !curId.isEmpty {
                let exhaustItem = NSMenuItem(
                    title: "🪫 标记 \(curId) 已限额并接力 → \(top.label)",
                    action: #selector(menuMarkExhaustedAndRelay),
                    keyEquivalent: ""
                )
                exhaustItem.target = self
                menu.addItem(exhaustItem)
            }
        } else {
            let emptyItem = NSMenuItem(title: "暂无可接力的已登录账号", action: nil, keyEquivalent: "")
            emptyItem.isEnabled = false
            menu.addItem(emptyItem)
        }

        let hudItem = NSMenuItem(title: "呼出极简切号浮窗 (⌃⌥A)", action: #selector(toggleHUD), keyEquivalent: "")
        hudItem.target = self
        menu.addItem(hudItem)

        let metricParent = NSMenuItem(title: "📊 状态栏显示指标", action: nil, keyEquivalent: "")
        let metricSub = NSMenu()
        let metricChoices: [(String, String)] = [
            ("account_ready", "当前账号 + 待轮换数 (默认)"),
            ("recovery_5h", "5h 恢复倒计时 + 待轮换数"),
            ("duration", "当前账号 + 已跑时长"),
            ("turns", "5h 剩余百分比 / 轮次"),
            ("minimal", "极简图标 (⚡)"),
        ]
        for (key, label) in metricChoices {
            let mi = NSMenuItem(title: label, action: #selector(menuSelectBarMetric(_:)), keyEquivalent: "")
            mi.target = self
            mi.representedObject = key
            mi.state = (menuBarMetric == key) ? .on : .off
            metricSub.addItem(mi)
        }
        metricParent.submenu = metricSub
        menu.addItem(metricParent)

        if let net = store.networkStatus ?? store.status?.network {
            let netItem = NSMenuItem(title: "节点状态：\(net.badgeTitle)（点击重测）", action: #selector(menuProbeNetwork), keyEquivalent: "")
            netItem.target = self
            menu.addItem(netItem)
        }

        if let clash = store.clashStatus ?? store.status?.clash, clash.available {
            let clashParent = NSMenuItem(title: "🌐 切换 Clash 节点 (\(clash.active_node))", action: nil, keyEquivalent: "")
            let subMenu = NSMenu()

            let autoItem = NSMenuItem(title: "✨ 自动优选最快健康节点", action: #selector(menuClashAutoSelect(_:)), keyEquivalent: "")
            autoItem.target = self
            autoItem.representedObject = clash.active_group
            subMenu.addItem(autoItem)
            subMenu.addItem(NSMenuItem.separator())

            for cand in clash.candidates {
                let latTxt = cand.delay_ms > 0 ? " (\(cand.delay_ms)ms)" : ""
                let nodeItem = NSMenuItem(title: "\(cand.name)\(latTxt)", action: #selector(menuClashSwitchNode(_:)), keyEquivalent: "")
                nodeItem.target = self
                nodeItem.state = cand.selected ? .on : .off
                nodeItem.representedObject = [clash.active_group, cand.name]
                subMenu.addItem(nodeItem)
            }
            clashParent.submenu = subMenu
            menu.addItem(clashParent)
        }

        menu.addItem(NSMenuItem.separator())

        let candidates = store.recommendedAccounts.prefix(8)
        if !candidates.isEmpty {
            let subHeader = NSMenuItem(title: "指定切换到可用账号：", action: nil, keyEquivalent: "")
            subHeader.isEnabled = false
            menu.addItem(subHeader)

            for acc in candidates {
                let grp = acc.groupLetter.isEmpty ? "未分组" : "\(acc.groupLetter)组\(acc.isGroupManager ? "·主" : "")"
                let item = NSMenuItem(
                    title: "  \(acc.label)  (\(grp) · 5h \(acc.turns_5h)轮)",
                    action: #selector(menuSwitchAccount(_:)),
                    keyEquivalent: ""
                )
                item.target = self
                item.representedObject = acc.id
                menu.addItem(item)
            }
            menu.addItem(NSMenuItem.separator())
        }

        if let gAccounts = store.geminiStatus?.accounts, !gAccounts.isEmpty {
            let gHeader = NSMenuItem(title: "✨ Gemini App 账号切换：", action: nil, keyEquivalent: "")
            gHeader.isEnabled = false
            menu.addItem(gHeader)
            for gAcc in gAccounts.prefix(8) {
                let badge = gAcc.running ? " ● 正在使用" : (gAcc.logged_in ? " · 就绪备用" : " · 待登录")
                let gItem = NSMenuItem(
                    title: "  \(gAcc.label)\(badge)",
                    action: #selector(menuSwitchGeminiAccount(_:)),
                    keyEquivalent: ""
                )
                gItem.target = self
                gItem.representedObject = gAcc.id
                menu.addItem(gItem)
            }
            menu.addItem(NSMenuItem.separator())
        }

        let handoffItem = NSMenuItem(title: "生成 HANDOFF_AUTO.md 并复制接力词", action: #selector(menuSaveHandoff), keyEquivalent: "h")
        handoffItem.target = self
        menu.addItem(handoffItem)

        let openItem = NSMenuItem(title: "打开 AGY Switch 主窗口", action: #selector(showMainWindow), keyEquivalent: "o")
        openItem.target = self
        menu.addItem(openItem)

        let refreshItem = NSMenuItem(title: "刷新状态", action: #selector(menuRefresh), keyEquivalent: "")
        refreshItem.target = self
        menu.addItem(refreshItem)

        menu.addItem(NSMenuItem.separator())

        let quitItem = NSMenuItem(title: "退出 AGY Switch", action: #selector(menuQuit), keyEquivalent: "q")
        quitItem.target = self
        menu.addItem(quitItem)

        let forceQuitItem = NSMenuItem(title: "强制退出 AGY Switch", action: #selector(menuForceQuit), keyEquivalent: "q")
        forceQuitItem.keyEquivalentModifierMask = [.command, .option]
        forceQuitItem.target = self
        menu.addItem(forceQuitItem)
    }

    @objc private func menuQuickRelay() {
        store.switchTo("")
    }

    @objc private func menuMarkExhaustedAndRelay() {
        if let curId = store.status?.running_id, !curId.isEmpty {
            store.markExhaustedAndRelay(curId, autoSwitch: true)
        }
    }

    @objc private func menuSelectBarMetric(_ sender: NSMenuItem) {
        if let key = sender.representedObject as? String {
            menuBarMetric = key
            updateStatusIndicator()
        }
    }

    @objc private func menuSwitchAccount(_ sender: NSMenuItem) {
        if let targetId = sender.representedObject as? String {
            store.switchTo(targetId)
        }
    }

    @objc private func menuSwitchGeminiAccount(_ sender: NSMenuItem) {
        if let targetId = sender.representedObject as? String {
            store.switchGeminiTo(targetId)
        }
    }

    @objc private func menuSaveHandoff() {
        store.saveHandoff(transcript: "", note: "")
    }

    @objc private func menuTriageHandoff() {
        store.saveHandoff(transcript: "", note: "上下文高烧止血交接")
    }

    @objc private func menuOpenGovernance() {
        showMainWindow()
        store.navigate(to: .governance)
    }

    @objc private func menuProbeNetwork() {
        store.probeNetwork(showFeedback: true)
    }

    @objc private func menuClashAutoSelect(_ sender: NSMenuItem) {
        let group = (sender.representedObject as? String) ?? ""
        store.clashAutoSelect(group: group)
    }

    @objc private func menuClashSwitchNode(_ sender: NSMenuItem) {
        if let pair = sender.representedObject as? [String], pair.count == 2 {
            store.clashSwitchNode(group: pair[0], node: pair[1])
        }
    }

    @objc private func menuRefresh() {
        store.refresh(showFeedback: true)
        store.probeNetwork(showFeedback: false)
    }

    /// 多屏拔线窗口边界自愈（源自 Antigravity-Manager lightweight.rs）：确保窗口至少有 80x80 位于可见屏幕内
    private func ensureWindowOnVisibleScreen(_ targetWindow: NSWindow) {
        let screens = NSScreen.screens
        guard !screens.isEmpty else { return }
        let frame = targetWindow.frame
        let isVisible = screens.contains { screen in
            let inter = screen.visibleFrame.intersection(frame)
            return !inter.isNull && inter.width >= 80 && inter.height >= 80
        }
        if !isVisible, let mainVisible = (NSScreen.main ?? screens.first)?.visibleFrame {
            let w = min(frame.width, mainVisible.width)
            let h = min(frame.height, mainVisible.height)
            let x = mainVisible.midX - w / 2.0
            let y = mainVisible.midY - h / 2.0
            targetWindow.setFrame(NSRect(x: x, y: y, width: w, height: h), display: true)
        }
    }

    @objc private func showMainWindow() {
        store.refresh()
        if store.governanceSnapshot == nil && !store.isLoadingGovernance {
            store.fetchGovernanceSnapshot()
        }
        ensureWindowOnVisibleScreen(window)
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    @objc private func menuQuit() {
        NSApp.terminate(nil)
    }

    @objc private func menuForceQuit() {
        exit(0)
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        if !flag {
            showMainWindow()
        }
        return true
    }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(.regular)
app.run()
