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

// MARK: - 主窗口根视图
struct MainRootView: View {
    @ObservedObject var store: SwitchStore
    @State private var tab: SidebarTab = .dashboard
    @State private var showToolbarNetworkPopover: Bool = false
    @State private var themeMode: String = ThemeManager.currentMode

    private var isGeminiTab: Bool { tab == .gemini || tab == .geminiAccounts }

    private var inspectedAccount: AccountInfo? {
        guard let id = store.inspectedAccountId else { return nil }
        return store.status?.accounts.first(where: { $0.id == id })
    }

    var body: some View {
        NavigationSplitView {
            List(selection: $tab) {
                Section {
                    ForEach([SidebarTab.dashboard, .accounts, .analytics, .search, .handoff]) { item in
                        HStack(spacing: 6) {
                            Label {
                                Text(item.rawValue)
                                    .lineLimit(1)
                            } icon: {
                                Image(systemName: item.icon).foregroundColor(DS.brandBlue)
                            }
                            .font(.system(size: 13, weight: .medium))
                            Spacer(minLength: 4)
                            if item == .accounts, let cnt = store.status?.accounts.count, cnt > 0 {
                                Text("\(cnt)")
                                    .font(.system(size: 10, weight: .semibold, design: .monospaced))
                                    .foregroundColor(tab == item ? .white.opacity(0.9) : .secondary)
                                    .padding(.horizontal, 5.5)
                                    .padding(.vertical, 1)
                                    .background(Capsule().fill(tab == item ? Color.white.opacity(0.22) : Color.primary.opacity(0.06)))
                            }
                        }
                        .padding(.vertical, 1.5)
                        .tag(item)
                    }
                } header: {
                    HStack(spacing: 6) {
                        Text("AGY")
                            .font(.system(size: 9, weight: .heavy, design: .rounded))
                            .foregroundColor(.white)
                            .padding(.horizontal, 5)
                            .padding(.vertical, 1.5)
                            .background(RoundedRectangle(cornerRadius: 4, style: .continuous).fill(DS.brandBlue))
                        Text("反重力 · Antigravity")
                            .font(.system(size: 11, weight: .bold))
                            .foregroundColor(DS.brandBlue)
                            .lineLimit(1)
                        Spacer()
                        Circle()
                            .fill(store.status?.running_id.isEmpty == false ? DS.brandGreen : Color.gray.opacity(0.45))
                            .frame(width: 6, height: 6)
                    }
                    .padding(.top, 4)
                    .padding(.bottom, 3)
                }

                Section {
                    HStack(spacing: 6) {
                        Label {
                            Text("总览与接力")
                                .lineLimit(1)
                        } icon: {
                            Image(systemName: SidebarTab.gemini.icon).foregroundColor(DS.brandPurple)
                        }
                        .font(.system(size: 13, weight: .medium))
                        Spacer(minLength: 4)
                        if let slot = store.geminiStatus?.active_slot, !slot.isEmpty {
                            Text(slot)
                                .font(.system(size: 9.5, weight: .bold, design: .monospaced))
                                .foregroundColor(tab == .gemini ? .white.opacity(0.95) : DS.brandPurple)
                                .padding(.horizontal, 5.5)
                                .padding(.vertical, 1.5)
                                .background(Capsule().fill(tab == .gemini ? Color.white.opacity(0.24) : DS.brandPurple.opacity(0.14)))
                        }
                    }
                    .padding(.vertical, 1.5)
                    .tag(SidebarTab.gemini)

                    HStack(spacing: 6) {
                        Label {
                            Text("账号池")
                                .lineLimit(1)
                        } icon: {
                            Image(systemName: SidebarTab.geminiAccounts.icon).foregroundColor(DS.brandPurple)
                        }
                        .font(.system(size: 13, weight: .medium))
                        Spacer(minLength: 4)
                        if let cnt = store.geminiStatus?.accounts.count, cnt > 0 {
                            Text("\(cnt)")
                                .font(.system(size: 10, weight: .semibold, design: .monospaced))
                                .foregroundColor(tab == .geminiAccounts ? .white.opacity(0.9) : DS.brandPurple)
                                .padding(.horizontal, 5.5)
                                .padding(.vertical, 1)
                                .background(Capsule().fill(tab == .geminiAccounts ? Color.white.opacity(0.22) : DS.brandPurple.opacity(0.12)))
                        }
                    }
                    .padding(.vertical, 1.5)
                    .tag(SidebarTab.geminiAccounts)
                } header: {
                    HStack(spacing: 6) {
                        Text("GEM")
                            .font(.system(size: 9, weight: .heavy, design: .rounded))
                            .foregroundColor(.white)
                            .padding(.horizontal, 5)
                            .padding(.vertical, 1.5)
                            .background(RoundedRectangle(cornerRadius: 4, style: .continuous).fill(DS.brandPurple))
                        Text("Gemini App")
                            .font(.system(size: 11, weight: .bold))
                            .foregroundColor(DS.brandPurple)
                            .lineLimit(1)
                        Spacer()
                        Circle()
                            .fill(store.geminiStatus?.running_id.isEmpty == false ? DS.brandPurple : Color.gray.opacity(0.45))
                            .frame(width: 6, height: 6)
                    }
                    .padding(.top, 8)
                    .padding(.bottom, 3)
                }

                Section {
                    ForEach([SidebarTab.doctor, .settings, .about]) { item in
                        Label(item.rawValue, systemImage: item.icon)
                            .font(.system(size: 13, weight: .medium))
                            .padding(.vertical, 1.5)
                            .tag(item)
                    }
                } header: {
                    HStack(spacing: 5) {
                        Image(systemName: "gearshape.fill")
                            .font(.system(size: 9.5))
                        Text("系统工具")
                            .font(.system(size: 11, weight: .semibold))
                    }
                    .foregroundColor(.secondary)
                    .padding(.top, 8)
                    .padding(.bottom, 3)
                }
            }
            .listStyle(.sidebar)
            .navigationSplitViewColumnWidth(min: 206, ideal: 220, max: 250)
            .safeAreaInset(edge: .top) {
                VStack(spacing: 6) {
                    HStack(spacing: 4) {
                        Button {
                            if isGeminiTab { tab = .dashboard }
                        } label: {
                            HStack(spacing: 5) {
                                Circle()
                                    .fill(!isGeminiTab ? Color.white : DS.brandBlue)
                                    .frame(width: 6, height: 6)
                                Text("反重力")
                                    .font(.system(size: 11.5, weight: .bold))
                                    .lineLimit(1)
                            }
                            .frame(maxWidth: .infinity)
                            .padding(.vertical, 6)
                            .foregroundColor(!isGeminiTab ? .white : .primary)
                            .background(
                                RoundedRectangle(cornerRadius: 7, style: .continuous)
                                    .fill(!isGeminiTab ? DS.brandBlue : Color.clear)
                            )
                        }
                        .buttonStyle(.plain)

                        Button {
                            if !isGeminiTab { tab = .gemini }
                        } label: {
                            HStack(spacing: 5) {
                                Circle()
                                    .fill(isGeminiTab ? Color.white : DS.brandPurple)
                                    .frame(width: 6, height: 6)
                                Text("Gemini")
                                    .font(.system(size: 11.5, weight: .bold))
                                    .lineLimit(1)
                            }
                            .frame(maxWidth: .infinity)
                            .padding(.vertical, 6)
                            .foregroundColor(isGeminiTab ? .white : .primary)
                            .background(
                                RoundedRectangle(cornerRadius: 7, style: .continuous)
                                    .fill(isGeminiTab ? DS.brandPurple : Color.clear)
                            )
                        }
                        .buttonStyle(.plain)
                    }
                    .padding(3)
                    .background(RoundedRectangle(cornerRadius: 9, style: .continuous).fill(Color.primary.opacity(0.06)))
                    .padding(.horizontal, 10)
                    .padding(.top, 8)
                    Divider()
                }
            }
            .safeAreaInset(edge: .bottom) {
                VStack(alignment: .leading, spacing: 6) {
                    Divider()
                    Button {
                        tab = .dashboard
                    } label: {
                        HStack(spacing: 6) {
                            RoundedRectangle(cornerRadius: 2).fill(DS.brandBlue).frame(width: 3, height: 14)
                            Text("AGY")
                                .font(.system(size: 9.5, weight: .heavy, design: .rounded))
                                .foregroundColor(DS.brandBlue)
                                .fixedSize()
                            Text(store.status?.running_id.isEmpty == false ? store.status!.running_id : "未运行")
                                .font(.system(size: 11, weight: .semibold))
                                .foregroundColor(.primary)
                                .lineLimit(1)
                                .truncationMode(.tail)
                            Spacer(minLength: 2)
                        }
                        .padding(.horizontal, 8)
                        .padding(.vertical, 5.5)
                        .background(RoundedRectangle(cornerRadius: 7, style: .continuous).fill(DS.brandBlue.opacity(0.08)))
                    }
                    .buttonStyle(.plain)
                    .padding(.horizontal, 10)

                    Button {
                        tab = .gemini
                    } label: {
                        HStack(spacing: 6) {
                            RoundedRectangle(cornerRadius: 2).fill(DS.brandPurple).frame(width: 3, height: 14)
                            Text("GEM")
                                .font(.system(size: 9.5, weight: .heavy, design: .rounded))
                                .foregroundColor(DS.brandPurple)
                                .fixedSize()
                            let gRun = store.geminiStatus?.running_id ?? ""
                            let gSlot = store.geminiStatus?.active_slot ?? ""
                            Text(gRun.isEmpty ? "未运行" : (gSlot.isEmpty ? gRun : "\(gRun) · \(gSlot)"))
                                .font(.system(size: 11, weight: .semibold))
                                .foregroundColor(.primary)
                                .lineLimit(1)
                                .truncationMode(.tail)
                            Spacer(minLength: 2)
                        }
                        .padding(.horizontal, 8)
                        .padding(.vertical, 5.5)
                        .background(RoundedRectangle(cornerRadius: 7, style: .continuous).fill(DS.brandPurple.opacity(0.08)))
                    }
                    .buttonStyle(.plain)
                    .padding(.horizontal, 10)

                    // 亮 / 暗 / 跟随系统 快捷外观切换条（Raycast / Linear 风格）
                    HStack(spacing: 4) {
                        ForEach([("system", "circle.lefthalf.filled", "跟随系统"), ("light", "sun.max.fill", "亮色"), ("dark", "moon.stars.fill", "深色")], id: \.0) { mode, icon, tip in
                            let sel = themeMode == mode
                            Button {
                                themeMode = mode
                                ThemeManager.apply(mode)
                            } label: {
                                Image(systemName: icon)
                                    .font(.system(size: 10.5, weight: .semibold))
                                    .foregroundColor(sel ? .primary : .secondary)
                                    .frame(maxWidth: .infinity)
                                    .padding(.vertical, 4.5)
                                    .background(
                                        RoundedRectangle(cornerRadius: 6, style: .continuous)
                                            .fill(sel ? DS.cardBg : Color.clear)
                                    )
                            }
                            .buttonStyle(.plain)
                            .help(tip)
                        }
                    }
                    .padding(2.5)
                    .background(RoundedRectangle(cornerRadius: 8, style: .continuous).fill(Color.primary.opacity(0.06)))
                    .padding(.horizontal, 10)

                    HStack {
                        Spacer()
                        Text("AGY Switch v\(Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String ?? "7.4.0")")
                            .font(.system(size: 9.5, weight: .medium, design: .monospaced))
                            .foregroundColor(.secondary.opacity(0.75))
                        Spacer()
                    }
                    .padding(.bottom, 6)
                }
            }
        } detail: {
            ZStack(alignment: .bottom) {
                Group {
                    switch tab {
                    case .dashboard: DashboardView(store: store)
                    case .accounts: AccountsView(store: store)
                    case .analytics: AnalyticsView(store: store)
                    case .search: SearchView(store: store)
                    case .handoff: HandoffView(store: store)
                    case .gemini: GeminiAppView(store: store)
                    case .geminiAccounts: GeminiAccountsView(store: store)
                    case .doctor: DoctorView(store: store)
                    case .settings: SettingsView(store: store)
                    case .about: AboutView()
                    }
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)

                if !store.toast.isEmpty {
                    let toastColor: Color = {
                        switch store.toastKind {
                        case .success: return DS.brandGreen
                        case .warning: return DS.brandOrange
                        case .error: return DS.brandRed
                        case .info: return Color.black.opacity(0.84)
                        }
                    }()
                    let toastIcon: String = {
                        switch store.toastKind {
                        case .success: return "checkmark.circle.fill"
                        case .warning: return "exclamationmark.triangle.fill"
                        case .error: return "xmark.octagon.fill"
                        case .info: return "info.circle.fill"
                        }
                    }()
                    HStack(spacing: 7) {
                        Image(systemName: toastIcon).font(.system(size: 12))
                        Text(store.toast).font(.system(size: 12, weight: .semibold))
                    }
                    .foregroundColor(.white)
                    .padding(.horizontal, 16)
                    .padding(.vertical, 8.5)
                    .background(Capsule().fill(toastColor.opacity(0.92)))
                    .shadow(color: toastColor.opacity(0.28), radius: 10, y: 4)
                    .padding(.bottom, 18)
                    .transition(.move(edge: .bottom).combined(with: .opacity))
                }
            }
            .toolbar {
                ToolbarItemGroup(placement: .automatic) {
                    let accounts = store.status?.accounts ?? []
                    let readyCnt = accounts.filter { !$0.running && $0.logged_in && $0.health != "cooldown" && !$0.isFlagged }.count
                    HStack(spacing: 5) {
                        Circle().fill(DS.brandGreen).frame(width: 6, height: 6)
                        Text("可接力 \(readyCnt)/\(accounts.count)")
                            .font(.system(size: 11, weight: .semibold, design: .monospaced))
                            .foregroundColor(.secondary)
                    }
                    .padding(.horizontal, 7)
                    .padding(.vertical, 3)
                    .background(Capsule().fill(Color.primary.opacity(0.05)))

                    if let net = store.networkStatus ?? store.status?.network {
                        Button(action: { showToolbarNetworkPopover.toggle() }) {
                            HStack(spacing: 4) {
                                Circle()
                                    .fill(net.clean_for_antigravity ? DS.brandGreen : DS.brandRed)
                                    .frame(width: 6, height: 6)
                                Text(store.isProbingNetwork || store.isSwitchingClash ? "测活..." : net.badgeTitle)
                                    .font(.system(size: 11, weight: .semibold))
                                    .foregroundColor(net.clean_for_antigravity ? .primary : DS.brandRed)
                                    .lineLimit(1)
                            }
                        }
                        .help(net.helpDetail)
                        .popover(isPresented: $showToolbarNetworkPopover, arrowEdge: .bottom) {
                            NetworkSentinelPopover(store: store)
                        }
                    } else {
                        Button(action: { store.probeNetwork(showFeedback: true) }) {
                            Label("节点", systemImage: "globe")
                                .font(.system(size: 11))
                        }
                    }

                    let tbOnline = store.status?.tb3_online ?? false
                    HStack(spacing: 4) {
                        Circle()
                            .fill(tbOnline ? DS.brandGreen : Color.secondary.opacity(0.4))
                            .frame(width: 5.5, height: 5.5)
                        Text("3TB")
                            .font(.system(size: 10.5, weight: .medium))
                            .foregroundColor(.secondary)
                    }
                    .help(tbOnline ? "3TB 知识库母本在线" : "3TB 离线")

                    Button(action: {
                        store.refresh(showFeedback: true)
                        store.refreshAnalytics(showFeedback: false)
                    }) {
                        Image(systemName: "arrow.clockwise")
                    }
                    .help("刷新账号池与 512K 上下文")

                    Button(action: {
                        if store.inspectedAccountId != nil {
                            store.inspectedAccountId = nil
                        } else if let cur = store.status?.accounts.first(where: { $0.running }) ?? store.status?.accounts.first {
                            store.inspectedAccountId = cur.id
                        }
                    }) {
                        Image(systemName: "sidebar.right")
                    }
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
        .frame(minWidth: 780, minHeight: 580)
        .alert(item: $store.blockedSwitchAlert) { alertItem in
            Alert(
                title: Text(alertItem.title),
                message: Text(alertItem.message),
                primaryButton: .destructive(Text("仍要强制启动")) {
                    store.switchTo(alertItem.targetId, force: true)
                },
                secondaryButton: .cancel(Text(alertItem.cancelTitle))
            )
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

        // 1. 初始化顶部状态栏图标：左键弹出 Raycast 风格微面板，右键保留完整菜单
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

        switch menuBarMetric {
        case "minimal":
            button.title = "⚡"
        case "recovery_5h":
            let readyCnt = (store.status?.accounts ?? []).filter {
                !$0.running && $0.logged_in && $0.health != "cooldown" && $0.app_exists && !$0.isFlagged
            }.count
            let recTxt = activeAcc.recoveryHeadline.isEmpty ? "满血" : activeAcc.recoveryHeadline
            button.title = "\(icon) \(activeAcc.shortTitle) · \(recTxt) · 余\(readyCnt)"
        case "duration":
            let dur = activeAcc.sessionDurationMin
            let durTxt = dur >= 60 ? "\(dur / 60)h\(dur % 60)m" : "\(max(1, dur))m"
            button.title = "\(icon) \(activeAcc.shortTitle) · \(durTxt)"
        case "turns":
            let grp = activeAcc.groupLetter
            let tag = grp.isEmpty ? "" : " · \(grp)组"
            if activeAcc.calibrated {
                button.title = "\(icon) ⚡ \(activeAcc.remain_5h_pct)%\(tag)"
            } else {
                button.title = "\(icon) ⚡ \(activeAcc.turns_5h)轮\(tag)"
            }
        default: // "account_ready"
            let readyCnt = (store.status?.accounts ?? []).filter {
                !$0.running && $0.logged_in && $0.health != "cooldown" && $0.app_exists && !$0.isFlagged
            }.count
            button.title = "\(icon) \(activeAcc.shortTitle) · 余\(readyCnt)"
        }
    }

    private var lastLongSessionAlertKey: String = ""

    private func checkAndNotifyLongSession() {
        guard let g = store.status?.long_session_guard, g.should_warn else { return }
        let bucket = g.turns / 5
        let alertKey = "\(g.conv_id):\(bucket)"
        guard alertKey != lastLongSessionAlertKey else { return }
        lastLongSessionAlertKey = alertKey

        let content = UNMutableNotificationContent()
        content.title = "AGY Switch · 长对话提醒"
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
    }

    @objc private func menuQuickRelay() {
        store.switchTo("")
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

    @objc private func showMainWindow() {
        store.refresh()
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    @objc private func menuQuit() {
        NSApp.terminate(nil)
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
