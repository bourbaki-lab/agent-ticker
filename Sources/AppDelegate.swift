import AppKit
import ApplicationServices
import Carbon

final class AppDelegate: NSObject, NSApplicationDelegate, NSMenuDelegate {
    private var config = TickerConfig.load()
    private var statusItem: NSStatusItem!
    private let statusMenu = NSMenu()
    private let tickerCluster = TickerClusterController()
    private let settingsWindow = SettingsWindowController()
    private let feedBridge = FeedBridge()
    private let translator = ReasoningTranslator()
    private let hotkeys = HotkeyManager()
    private var lastStats = FeedStats(total: 0, active: 0, alerts: 0)
    private var lastRawFeedJSON: String?

    private static let openSettingsNotification = Notification.Name("io.github.agentticker.openSettings")

    private var launchAgentURL: URL {
        FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/LaunchAgents/io.github.agentticker.app.plist")
    }

    private var isLaunchAtLoginEnabled: Bool {
        FileManager.default.fileExists(atPath: launchAgentURL.path)
    }

    private var collectorScriptPath: String {
        if let res = Bundle.main.resourceURL?.appendingPathComponent("collector.py").path,
           FileManager.default.fileExists(atPath: res) {
            return res
        }
        return URL(fileURLWithPath: FileManager.default.currentDirectoryPath)
            .appendingPathComponent("Resources/collector.py").path
    }

    private var pythonExecutable: String {
        for path in ["/opt/homebrew/bin/python3", "/usr/local/bin/python3", "/usr/bin/python3"] {
            if FileManager.default.isExecutableFile(atPath: path) {
                return path
            }
        }
        return "/usr/bin/python3"
    }

    private func runHooksAction(_ action: String) -> [String: Any] {
        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: pythonExecutable)
        proc.arguments = [collectorScriptPath, "--hooks-action", action]
        let pipe = Pipe()
        proc.standardOutput = pipe
        proc.standardError = FileHandle.nullDevice
        do {
            try proc.run()
            let data = pipe.fileHandleForReading.readDataToEndOfFile()
            proc.waitUntilExit()
            if proc.terminationStatus == 0,
               let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any] {
                return obj
            }
        } catch {}
        return [:]
    }

    private var areApprovalHooksInstalled: Bool {
        (runHooksAction("status")["installed"] as? Bool) ?? false
    }

    private func setApprovalHooks(enabled: Bool) {
        _ = runHooksAction(enabled ? "install" : "uninstall")
    }

    private var l10n: L10n {
        L10n(code: config.effectiveLanguage)
    }

    private func currentFetchOptions() -> FeedFetchOptions {
        FeedFetchOptions(
            sources: config.enabledSources,
            lang: config.effectiveLanguage,
            reasoning: config.reasoningMode
        )
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        let openSettingsArg = CommandLine.arguments.contains("--settings")
        if forwardIfAlreadyRunning(openSettings: openSettingsArg) {
            NSApp.terminate(nil)
            return
        }

        DistributedNotificationCenter.default().addObserver(
            self,
            selector: #selector(openSettings),
            name: Self.openSettingsNotification,
            object: nil
        )

        tickerCluster.onToggleBlind = { [weak self] in self?.toggleBlindMode() }
        tickerCluster.onOpenAction = { [weak self] action in self?.handleItemAction(action) }
        tickerCluster.onContextMenu = { [weak self] in self?.showContextMenuAtCursor() }
        tickerCluster.onOpenSettings = { [weak self] in self?.openSettings() }

        settingsWindow.onRequestState = { [weak self] in self?.buildSettingsPayloadJSON() ?? "{}" }
        settingsWindow.onPatchConfig = { [weak self] patch in self?.applySettingsPatch(patch) }
        settingsWindow.onRefreshFeed = { [weak self] in self?.refreshNow() }
        settingsWindow.onDownloadTranslationPack = { [weak self] in self?.downloadTranslationPack() }

        translator.onStatusChanged = { [weak self] status in
            guard let self = self else { return }
            self.settingsWindow.pushState()
            if status == .installed && self.config.translateReasoning {
                self.repushLatestFeed()
            }
        }
        translator.onTranslationsUpdated = { [weak self] in
            self?.repushLatestFeed()
        }
        translator.refreshPackStatus()

        setupStatusBar()
        registerGlobalHotkeys()

        NotificationCenter.default.addObserver(
            self,
            selector: #selector(handleScreenChange),
            name: NSApplication.didChangeScreenParametersNotification,
            object: nil
        )

        tickerCluster.apply(config: config)

        feedBridge.onFeedUpdate = { [weak self] jsonStr, stats in
            guard let self = self else { return }
            self.lastRawFeedJSON = jsonStr
            self.lastStats = stats
            let displayJSON = self.translator.applyTranslations(
                toFeedJSON: jsonStr,
                enabled: self.config.translateReasoning,
                blindMode: self.config.blindMode,
                targetLang: self.config.effectiveLanguage
            )
            self.tickerCluster.pushFeed(jsonString: displayJSON)
            self.updateStatusIcon()
        }

        feedBridge.start(
            interval: config.pollInterval,
            options: currentFetchOptions(),
            pushPort: config.pushPort
        )

        if openSettingsArg {
            openSettings()
        }
    }

    func applicationWillTerminate(_ notification: Notification) {
        NotificationCenter.default.removeObserver(self)
        DistributedNotificationCenter.default().removeObserver(self)
        translator.shutdown()
        feedBridge.stop()
    }

    private func repushLatestFeed() {
        guard let raw = lastRawFeedJSON else { return }
        let displayJSON = translator.applyTranslations(
            toFeedJSON: raw,
            enabled: config.translateReasoning,
            blindMode: config.blindMode,
            targetLang: config.effectiveLanguage
        )
        tickerCluster.pushFeed(jsonString: displayJSON)
    }

    private func forwardIfAlreadyRunning(openSettings: Bool) -> Bool {
        let myPID = ProcessInfo.processInfo.processIdentifier
        let bundleId = Bundle.main.bundleIdentifier ?? "io.github.agentticker.app"
        let others = NSRunningApplication.runningApplications(withBundleIdentifier: bundleId)
            .filter { $0.processIdentifier != myPID }
        guard !others.isEmpty else { return false }
        if openSettings {
            DistributedNotificationCenter.default().postNotificationName(
                Self.openSettingsNotification,
                object: nil,
                userInfo: nil,
                deliverImmediately: true
            )
            return true
        }
        for app in others {
            app.terminate()
        }
        return false
    }

    // MARK: - Settings Payload & Patching

    private func buildSettingsPayloadJSON() -> String {
        let screens = NSScreen.screens.enumerated().map { (idx, sc) -> [String: Any] in
            return [
                "key": TickerClusterController.screenKey(for: sc, index: idx),
                "name": sc.localizedName,
                "x": Int(sc.frame.origin.x),
                "y": Int(sc.frame.origin.y),
                "w": Int(sc.frame.size.width),
                "h": Int(sc.frame.size.height),
                "isPrimary": idx == 0
            ]
        }
        let payload: [String: Any] = [
            "config": config.fullSettingsDict(
                launchAtLogin: isLaunchAtLoginEnabled,
                translationStatus: translator.packStatus.rawValue,
                approvalHooks: areApprovalHooksInstalled
            ),
            "screens": screens
        ]
        guard let data = try? JSONSerialization.data(withJSONObject: payload),
              let str = String(data: data, encoding: .utf8) else {
            return "{}"
        }
        return str
    }

    private func applySettingsPatch(_ patch: [String: Any]) {
        var needsRefresh = false
        if let raw = patch["language"] as? String, let lang = TickerLanguage(rawValue: raw) {
            if config.language != lang {
                config.language = lang
                needsRefresh = true
            }
        }
        if let raw = patch["theme"] as? String, let t = TickerTheme(rawValue: raw) {
            config.theme = t
        }
        if let raw = patch["position"] as? String, let p = TickerPosition(rawValue: raw) {
            config.position = p
        }
        if let raw = patch["heightPreset"] as? String, let hp = HeightPreset(rawValue: raw) {
            config.heightPreset = hp
        }
        if let v = patch["speed"] as? Double {
            config.speed = max(0.4, min(2.5, v))
        }
        if let v = patch["opacity"] as? Double {
            config.opacity = max(0.5, min(1.0, v))
        }
        if let v = patch["blindMode"] as? Bool {
            config.blindMode = v
        }
        if let v = patch["reasoningMode"] as? Bool {
            if config.reasoningMode != v {
                config.reasoningMode = v
                needsRefresh = true
            }
        }
        var shouldPromptDownload = false
        if let v = patch["translateReasoning"] as? Bool {
            if config.translateReasoning != v {
                config.translateReasoning = v
                if v && translator.packStatus == .needsDownload {
                    shouldPromptDownload = true
                }
            }
        }
        if let v = patch["clickThrough"] as? Bool {
            config.clickThrough = v
        }
        if let v = patch["visible"] as? Bool {
            config.visible = v
        }
        if let v = patch["inset"] as? Bool {
            config.inset = v
        }
        if let arr = patch["selectedScreens"] as? [String] {
            config.selectedScreens = arr
            config.screenName = arr.first
        }
        if let arr = patch["enabledSources"] as? [String] {
            let valid = Set(TickerConfig.validSources)
            let filtered = arr.filter { valid.contains($0) }
            if !filtered.isEmpty {
                config.enabledSources = filtered
                needsRefresh = true
            }
        }
        if let v = patch["launchAtLogin"] as? Bool {
            setLaunchAtLogin(enabled: v)
        }
        if let v = patch["approvalHooks"] as? Bool {
            setApprovalHooks(enabled: v)
            needsRefresh = true
        }

        if needsRefresh {
            lastRawFeedJSON = nil
        }
        saveAndApply()
        if !needsRefresh {
            repushLatestFeed()
        }
        if shouldPromptDownload {
            translator.requestLanguagePackDownload(
                anchorWindow: settingsWindow.currentWindow,
                langCode: config.effectiveLanguage
            )
        }
        if needsRefresh {
            feedBridge.refreshNow(options: currentFetchOptions())
        }
    }

    // MARK: - Status Bar & Icon

    private func setupStatusBar() {
        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        statusMenu.autoenablesItems = false
        statusMenu.delegate = self
        statusItem.menu = statusMenu
        updateStatusIcon()
    }

    private func updateStatusIcon() {
        guard let btn = statusItem?.button else { return }
        btn.image = makeStatusIcon(
            blind: config.blindMode,
            approval: lastStats.approvals > 0,
            active: lastStats.active > 0,
            alert: lastStats.alerts > 0
        )
        btn.imagePosition = .imageLeading
        if config.blindMode {
            btn.title = lastStats.approvals > 0 ? " 🔒✦" : " 🔒"
        } else if !config.visible {
            btn.title = " ◌"
        } else if lastStats.approvals > 0 {
            btn.title = " ✦\(lastStats.approvals)"
        } else if lastStats.active > 0 {
            btn.title = " \(lastStats.active)"
        } else {
            btn.title = ""
        }
        btn.toolTip = l10n.t(
            "Agent Ticker — ⌃⌥⌘B Blind · ⌃⌥⌘H Hide · ⌃⌥⌘T Click-Through",
            "Agent Ticker — ⌃⌥⌘B 블라인드 · ⌃⌥⌘H 숨김 · ⌃⌥⌘T 클릭통과"
        )
    }

    private func makeStatusIcon(blind: Bool, approval: Bool = false, active: Bool, alert: Bool) -> NSImage {
        let size = NSSize(width: 18, height: 14)
        let img = NSImage(size: size, flipped: false) { _ in
            let frameRect = NSRect(x: 0.75, y: 2.25, width: 16.5, height: 9.5)
            let path = NSBezierPath(roundedRect: frameRect, xRadius: 2.5, yRadius: 2.5)
            NSColor.black.withAlphaComponent(0.78).setFill()
            path.fill()

            let accent: NSColor
            if blind {
                accent = NSColor(calibratedRed: 0.78, green: 0.55, blue: 1.0, alpha: 1.0)
            } else if alert {
                accent = NSColor(calibratedRed: 1.0, green: 0.36, blue: 0.48, alpha: 1.0)
            } else if approval {
                accent = NSColor(calibratedRed: 1.0, green: 0.90, blue: 0.38, alpha: 1.0)
            } else if active {
                accent = NSColor(calibratedRed: 1.0, green: 0.78, blue: 0.25, alpha: 1.0)
            } else {
                accent = NSColor(calibratedRed: 0.45, green: 0.95, blue: 0.68, alpha: 1.0)
            }
            accent.setStroke()
            path.lineWidth = 1.2
            path.stroke()

            accent.setFill()
            for i in 0..<4 {
                let dotRect = NSRect(x: 3.2 + CGFloat(i) * 3.1, y: 5.9, width: 2.0, height: 2.0)
                NSBezierPath(ovalIn: dotRect).fill()
            }
            return true
        }
        img.isTemplate = false
        return img
    }

    // MARK: - Global Hotkeys

    private func registerGlobalHotkeys() {
        let mods = UInt32(controlKey | optionKey | cmdKey)
        hotkeys.register(id: 1, keyCode: UInt32(kVK_ANSI_B), modifiers: mods) { [weak self] in
            self?.toggleBlindMode()
        }
        hotkeys.register(id: 2, keyCode: UInt32(kVK_ANSI_H), modifiers: mods) { [weak self] in
            self?.toggleVisible()
        }
        hotkeys.register(id: 3, keyCode: UInt32(kVK_ANSI_T), modifiers: mods) { [weak self] in
            self?.toggleClickThrough()
        }
    }

    // MARK: - Menu Construction

    func menuWillOpen(_ menu: NSMenu) {
        if menu === statusMenu {
            populateMenu(menu)
        }
    }

    private func buildMainMenu() -> NSMenu {
        let menu = NSMenu()
        menu.autoenablesItems = false
        populateMenu(menu)
        return menu
    }

    private func populateMenu(_ menu: NSMenu) {
        menu.removeAllItems()
        let loc = l10n

        let approvalNote = lastStats.approvals > 0
            ? loc.t(" · ✦ Approval \(lastStats.approvals)", " · ✦ 승인대기 \(lastStats.approvals)건")
            : ""
        let statusLine = config.blindMode
            ? loc.t("🔒 Blind Mode ON\(approvalNote) · \(lastStats.total) items", "🔒 블라인드 모드 ON\(approvalNote) · 항목 \(lastStats.total)개")
            : loc.t("● Active \(lastStats.active)\(approvalNote) · Alerts \(lastStats.alerts) · Total \(lastStats.total)",
                    "● 실행 \(lastStats.active)\(approvalNote) · 경고 \(lastStats.alerts) · 총 \(lastStats.total)개")
        let header = NSMenuItem(title: statusLine, action: nil, keyEquivalent: "")
        header.isEnabled = false
        menu.addItem(header)
        menu.addItem(.separator())

        let settingsItem = NSMenuItem(
            title: loc.t("⚙ Open Settings (Monitors · Theme)…", "⚙ 설정 열기 (모니터 배치 · 테마)…"),
            action: #selector(openSettings),
            keyEquivalent: ","
        )
        settingsItem.target = self
        menu.addItem(settingsItem)

        menu.addItem(.separator())

        let visItem = NSMenuItem(
            title: config.visible ? loc.t("Hide Ticker", "전광판 숨기기") : loc.t("Show Ticker", "전광판 표시"),
            action: #selector(toggleVisible),
            keyEquivalent: "h"
        )
        visItem.keyEquivalentModifierMask = [.control, .option, .command]
        visItem.target = self
        menu.addItem(visItem)

        let blindItem = NSMenuItem(
            title: loc.t("Blind Mode (Privacy Shield)", "블라인드 모드 (보안 가림)"),
            action: #selector(toggleBlindMode),
            keyEquivalent: "b"
        )
        blindItem.keyEquivalentModifierMask = [.control, .option, .command]
        blindItem.state = config.blindMode ? .on : .off
        blindItem.target = self
        menu.addItem(blindItem)

        let reasonItem = NSMenuItem(
            title: loc.t("Live Reasoning Stream (💭)", "실시간 추론 중계 모드 (💭)"),
            action: #selector(toggleReasoningMode),
            keyEquivalent: ""
        )
        reasonItem.state = config.reasoningMode ? .on : .off
        reasonItem.target = self
        menu.addItem(reasonItem)

        let transSuffix: String
        switch translator.packStatus {
        case .installed:
            transSuffix = loc.t(" (On-Device Ready)", " (온디바이스 준비됨)")
        case .needsDownload:
            transSuffix = loc.t(" (Download Pack)", " (언어팩 필요)")
        case .downloading:
            transSuffix = loc.t(" (Downloading…)", " (다운로드 중…)")
        case .unsupportedOS:
            transSuffix = loc.t(" (macOS 15+)", " (macOS 15+ 필요)")
        case .checking, .unavailable:
            transSuffix = ""
        }
        let transItem = NSMenuItem(
            title: loc.t("Translate English Reasoning → KO", "영어 추론 자동 번역") + transSuffix,
            action: #selector(toggleTranslateReasoning),
            keyEquivalent: ""
        )
        transItem.state = config.translateReasoning ? .on : .off
        transItem.isEnabled = translator.packStatus != .unsupportedOS && translator.packStatus != .unavailable
        transItem.target = self
        menu.addItem(transItem)

        let ctItem = NSMenuItem(
            title: loc.t("Click-Through Mode", "클릭 통과 모드 (마우스 관통)"),
            action: #selector(toggleClickThrough),
            keyEquivalent: "t"
        )
        ctItem.keyEquivalentModifierMask = [.control, .option, .command]
        ctItem.state = config.clickThrough ? .on : .off
        ctItem.target = self
        menu.addItem(ctItem)

        menu.addItem(.separator())

        // Monitor quick switcher
        let scrMenu = NSMenu()
        let activeKeys = Set(tickerCluster.resolvedScreens(for: config).map { $0.key })
        for (idx, sc) in NSScreen.screens.enumerated() {
            let key = TickerClusterController.screenKey(for: sc, index: idx)
            let dim = "\(Int(sc.frame.width))×\(Int(sc.frame.height))"
            let suffix = idx == 0 ? loc.t(" · Primary", " · 메인") : ""
            let title = loc.t(
                "Display \(idx + 1): \(sc.localizedName) (\(dim)\(suffix))",
                "모니터 \(idx + 1): \(sc.localizedName) (\(dim)\(suffix))"
            )
            let item = NSMenuItem(title: title, action: #selector(selectSingleScreen(_:)), keyEquivalent: "")
            item.representedObject = key
            item.state = activeKeys.contains(key) ? .on : .off
            item.target = self
            scrMenu.addItem(item)
        }
        if NSScreen.screens.count > 1 {
            scrMenu.addItem(.separator())
            let allItem = NSMenuItem(
                title: loc.t("All \(NSScreen.screens.count) Displays", "모든 모니터에 동시 표시 (\(NSScreen.screens.count)대)"),
                action: #selector(selectAllScreens),
                keyEquivalent: ""
            )
            allItem.state = (activeKeys.count == NSScreen.screens.count) ? .on : .off
            allItem.target = self
            scrMenu.addItem(allItem)
        }
        let scrRoot = NSMenuItem(title: loc.t("Display", "모니터 빠른 전환"), action: nil, keyEquivalent: "")
        scrRoot.submenu = scrMenu
        menu.addItem(scrRoot)

        // Theme submenu
        let themeMenu = NSMenu()
        for t in TickerTheme.allCases {
            let item = NSMenuItem(title: loc.themeLabel(t), action: #selector(selectTheme(_:)), keyEquivalent: "")
            item.representedObject = t.rawValue
            item.state = (config.theme == t) ? .on : .off
            item.target = self
            themeMenu.addItem(item)
        }
        let themeRoot = NSMenuItem(title: loc.t("Style Theme", "스타일 테마"), action: nil, keyEquivalent: "")
        themeRoot.submenu = themeMenu
        menu.addItem(themeRoot)

        // Position submenu
        let posMenu = NSMenu()
        for p in TickerPosition.allCases {
            let item = NSMenuItem(title: loc.positionLabel(p), action: #selector(selectPosition(_:)), keyEquivalent: "")
            item.representedObject = p.rawValue
            item.state = (config.position == p) ? .on : .off
            item.target = self
            posMenu.addItem(item)
        }
        posMenu.addItem(.separator())
        let insetItem = NSMenuItem(title: loc.t("Floating Inset Margin", "모서리 여백 플로팅 바"), action: #selector(toggleInset), keyEquivalent: "")
        insetItem.state = config.inset ? .on : .off
        insetItem.target = self
        posMenu.addItem(insetItem)
        let posRoot = NSMenuItem(title: loc.t("Position", "화면 위치"), action: nil, keyEquivalent: "")
        posRoot.submenu = posMenu
        menu.addItem(posRoot)

        // Height / Font Size submenu
        let sizeMenu = NSMenu()
        for hp in HeightPreset.allCases {
            let item = NSMenuItem(title: loc.heightLabel(hp), action: #selector(selectSize(_:)), keyEquivalent: "")
            item.representedObject = hp.rawValue
            item.state = (config.heightPreset == hp) ? .on : .off
            item.target = self
            sizeMenu.addItem(item)
        }
        let sizeRoot = NSMenuItem(title: loc.t("Bar Height · Font Size", "바 높이 · 글자 크기"), action: nil, keyEquivalent: "")
        sizeRoot.submenu = sizeMenu
        menu.addItem(sizeRoot)

        // Speed submenu
        let spdMenu = NSMenu()
        let speedOpts: [(String, Double)] = [
            (loc.t("Slow (0.7x)", "느리게 (0.7x)"), 0.7),
            (loc.t("Normal (1.0x)", "보통 (1.0x)"), 1.0),
            (loc.t("Fast (1.4x)", "빠르게 (1.4x)"), 1.4),
            (loc.t("Turbo (1.8x)", "초고속 (1.8x)"), 1.8)
        ]
        for (label, val) in speedOpts {
            let item = NSMenuItem(title: label, action: #selector(selectSpeed(_:)), keyEquivalent: "")
            item.representedObject = val
            item.state = abs(config.speed - val) < 0.05 ? .on : .off
            item.target = self
            spdMenu.addItem(item)
        }
        let spdRoot = NSMenuItem(title: loc.t("Scroll Speed", "흐름 속도"), action: nil, keyEquivalent: "")
        spdRoot.submenu = spdMenu
        menu.addItem(spdRoot)

        // Sources submenu
        let srcMenu = NSMenu()
        for sid in TickerConfig.validSources {
            let item = NSMenuItem(title: loc.sourceLabel(sid), action: #selector(toggleSource(_:)), keyEquivalent: "")
            item.representedObject = sid
            item.state = config.enabledSources.contains(sid) ? .on : .off
            item.target = self
            srcMenu.addItem(item)
        }
        let srcRoot = NSMenuItem(title: loc.t("Sources", "표시 소스 필터"), action: nil, keyEquivalent: "")
        srcRoot.submenu = srcMenu
        menu.addItem(srcRoot)

        // Language submenu
        let langMenu = NSMenu()
        for l in TickerLanguage.allCases {
            let item = NSMenuItem(title: loc.languageLabel(l), action: #selector(selectLanguage(_:)), keyEquivalent: "")
            item.representedObject = l.rawValue
            item.state = (config.language == l) ? .on : .off
            item.target = self
            langMenu.addItem(item)
        }
        let langRoot = NSMenuItem(title: loc.t("Language (EN / KO)", "언어 (EN / KO)"), action: nil, keyEquivalent: "")
        langRoot.submenu = langMenu
        menu.addItem(langRoot)

        menu.addItem(.separator())

        let refreshItem = NSMenuItem(title: loc.t("Refresh Now", "지금 새로고침"), action: #selector(refreshNow), keyEquivalent: "r")
        refreshItem.target = self
        menu.addItem(refreshItem)

        let hooksItem = NSMenuItem(
            title: loc.t("Real-Time Approval Hooks (✦ Claude · Codex)", "실시간 승인 대기 훅 연동 (✦ Claude · Codex)"),
            action: #selector(toggleApprovalHooks),
            keyEquivalent: ""
        )
        hooksItem.state = areApprovalHooksInstalled ? .on : .off
        hooksItem.target = self
        menu.addItem(hooksItem)

        let autoStart = NSMenuItem(title: loc.t("Launch at Login", "로그인 시 자동 실행"), action: #selector(toggleLaunchAtLogin), keyEquivalent: "")
        autoStart.state = isLaunchAtLoginEnabled ? .on : .off
        autoStart.target = self
        menu.addItem(autoStart)

        menu.addItem(.separator())

        let quitItem = NSMenuItem(title: loc.t("Quit Agent Ticker", "Agent Ticker 종료"), action: #selector(quitApp), keyEquivalent: "q")
        quitItem.target = self
        menu.addItem(quitItem)
    }

    private func showContextMenuAtCursor() {
        let menu = buildMainMenu()
        let loc = NSEvent.mouseLocation
        menu.popUp(positioning: nil, at: loc, in: nil)
    }

    // MARK: - Actions

    private func saveAndApply() {
        config.save()
        feedBridge.updateOptions(currentFetchOptions())
        tickerCluster.apply(config: config)
        settingsWindow.updateTitle(l10n.t("Agent Ticker Settings", "Agent Ticker 설정"))
        settingsWindow.pushState()
        updateStatusIcon()
    }

    @objc private func openSettings() {
        translator.refreshPackStatus()
        settingsWindow.updateTitle(l10n.t("Agent Ticker Settings", "Agent Ticker 설정"))
        settingsWindow.show()
    }

    @objc private func toggleVisible() {
        config.visible.toggle()
        saveAndApply()
    }

    @objc private func toggleBlindMode() {
        config.blindMode.toggle()
        saveAndApply()
        repushLatestFeed()
    }

    @objc private func toggleReasoningMode() {
        config.reasoningMode.toggle()
        lastRawFeedJSON = nil
        saveAndApply()
        feedBridge.refreshNow(options: currentFetchOptions())
    }

    @objc private func toggleTranslateReasoning() {
        config.translateReasoning.toggle()
        saveAndApply()
        repushLatestFeed()
        if config.translateReasoning && translator.packStatus == .needsDownload {
            translator.requestLanguagePackDownload(
                anchorWindow: settingsWindow.currentWindow,
                langCode: config.effectiveLanguage
            )
        }
    }

    @objc private func downloadTranslationPack() {
        if !config.translateReasoning {
            config.translateReasoning = true
            saveAndApply()
        }
        translator.requestLanguagePackDownload(
            anchorWindow: settingsWindow.currentWindow,
            langCode: config.effectiveLanguage
        )
    }

    @objc private func toggleClickThrough() {
        config.clickThrough.toggle()
        saveAndApply()
    }

    @objc private func toggleInset() {
        config.inset.toggle()
        saveAndApply()
    }

    @objc private func selectTheme(_ sender: NSMenuItem) {
        guard let raw = sender.representedObject as? String,
              let theme = TickerTheme(rawValue: raw) else { return }
        config.theme = theme
        saveAndApply()
    }

    @objc private func selectPosition(_ sender: NSMenuItem) {
        guard let raw = sender.representedObject as? String,
              let pos = TickerPosition(rawValue: raw) else { return }
        config.position = pos
        saveAndApply()
    }

    @objc private func selectSingleScreen(_ sender: NSMenuItem) {
        guard let key = sender.representedObject as? String, !key.isEmpty else { return }
        config.selectedScreens = [key]
        config.screenName = key
        config.visible = true
        saveAndApply()
    }

    @objc private func selectAllScreens() {
        let keys = NSScreen.screens.enumerated().map { TickerClusterController.screenKey(for: $1, index: $0) }
        config.selectedScreens = keys
        config.visible = true
        saveAndApply()
    }

    @objc private func selectSize(_ sender: NSMenuItem) {
        guard let raw = sender.representedObject as? String,
              let preset = HeightPreset(rawValue: raw) else { return }
        config.heightPreset = preset
        saveAndApply()
    }

    @objc private func selectSpeed(_ sender: NSMenuItem) {
        guard let val = sender.representedObject as? Double else { return }
        config.speed = val
        saveAndApply()
    }

    @objc private func selectLanguage(_ sender: NSMenuItem) {
        guard let raw = sender.representedObject as? String,
              let lang = TickerLanguage(rawValue: raw) else { return }
        config.language = lang
        lastRawFeedJSON = nil
        saveAndApply()
        feedBridge.refreshNow(options: currentFetchOptions())
    }

    @objc private func toggleSource(_ sender: NSMenuItem) {
        guard let id = sender.representedObject as? String else { return }
        if let idx = config.enabledSources.firstIndex(of: id) {
            if config.enabledSources.count > 1 {
                config.enabledSources.remove(at: idx)
            }
        } else {
            config.enabledSources.append(id)
        }
        lastRawFeedJSON = nil
        saveAndApply()
        feedBridge.refreshNow(options: currentFetchOptions())
    }

    @objc private func refreshNow() {
        feedBridge.refreshNow(options: currentFetchOptions())
    }

    private func setLaunchAtLogin(enabled: Bool) {
        let fm = FileManager.default
        if !enabled {
            try? fm.removeItem(at: launchAgentURL)
        } else {
            guard let appExec = Bundle.main.executablePath else { return }
            let plistDict: [String: Any] = [
                "Label": "io.github.agentticker.app",
                "ProgramArguments": [appExec],
                "RunAtLoad": true,
                "KeepAlive": false
            ]
            try? fm.createDirectory(at: launchAgentURL.deletingLastPathComponent(), withIntermediateDirectories: true)
            if let data = try? PropertyListSerialization.data(fromPropertyList: plistDict, format: .xml, options: 0) {
                try? data.write(to: launchAgentURL, options: .atomic)
            }
        }
    }

    @objc private func toggleLaunchAtLogin() {
        setLaunchAtLogin(enabled: !isLaunchAtLoginEnabled)
        settingsWindow.pushState()
    }

    @objc private func toggleApprovalHooks() {
        setApprovalHooks(enabled: !areApprovalHooksInstalled)
        settingsWindow.pushState()
        feedBridge.refreshNow(options: currentFetchOptions())
    }

    @objc private func handleScreenChange() {
        tickerCluster.apply(config: config)
        settingsWindow.pushState()
    }

    @objc private func quitApp() {
        NSApplication.shared.terminate(nil)
    }

    private func isStrictUUID(_ value: String) -> Bool {
        let pattern = "^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
        return value.range(of: pattern, options: .regularExpression) != nil
    }

    private func bringAppToFront(_ app: NSRunningApplication) {
        if #available(macOS 14.0, *) {
            app.activate()
        } else {
            app.activate(options: [.activateIgnoringOtherApps])
        }
    }

    @discardableResult
    private func raiseMatchingWindow(for app: NSRunningApplication, hint: String) -> Bool {
        guard !hint.isEmpty, AXIsProcessTrusted() else { return false }
        let axApp = AXUIElementCreateApplication(app.processIdentifier)
        var windowsRef: CFTypeRef?
        let err = AXUIElementCopyAttributeValue(axApp, kAXWindowsAttribute as CFString, &windowsRef)
        guard err == .success, let windows = windowsRef as? [AXUIElement] else { return false }
        let needle = hint.lowercased()
        for win in windows {
            var titleRef: CFTypeRef?
            if AXUIElementCopyAttributeValue(win, kAXTitleAttribute as CFString, &titleRef) == .success,
               let title = titleRef as? String,
               title.lowercased().contains(needle) {
                AXUIElementPerformAction(win, kAXRaiseAction as CFString)
                bringAppToFront(app)
                return true
            }
        }
        return false
    }

    private func filterSafeAppNames(target: String, fallbacks: [String]) -> [String] {
        let allowedChars = CharacterSet.alphanumerics.union(CharacterSet(charactersIn: " -_."))
        func isSafeAppName(_ name: String) -> Bool {
            return !name.isEmpty
                && !name.contains("..")
                && !name.contains("/")
                && !name.contains("\\")
                && name.unicodeScalars.allSatisfy({ allowedChars.contains($0) })
        }
        return ([target] + fallbacks).filter(isSafeAppName)
    }

    @discardableResult
    private func activateRunningApp(target: String, fallbacks: [String], windowHint: String = "") -> Bool {
        let safeNames = filterSafeAppNames(target: target, fallbacks: fallbacks)
        guard !safeNames.isEmpty else { return false }

        let running = NSWorkspace.shared.runningApplications
        // 1. Prefer an already-running app with a window title matching the session hint
        if !windowHint.isEmpty {
            for name in safeNames {
                if let match = running.first(where: { app in
                    guard let loc = app.localizedName else { return false }
                    return loc.caseInsensitiveCompare(name) == .orderedSame
                        || loc.localizedCaseInsensitiveContains(name)
                }) {
                    if raiseMatchingWindow(for: match, hint: windowHint) {
                        return true
                    }
                }
            }
        }

        // 2. Activate first already-running matching app
        for name in safeNames {
            if let match = running.first(where: { app in
                guard let loc = app.localizedName else { return false }
                return loc.caseInsensitiveCompare(name) == .orderedSame
                    || loc.localizedCaseInsensitiveContains(name)
            }) {
                bringAppToFront(match)
                return true
            }
        }

        return false
    }

    private func activateAppOrFallbacks(target: String, fallbacks: [String], windowHint: String = "") {
        if activateRunningApp(target: target, fallbacks: fallbacks, windowHint: windowHint) {
            return
        }

        let safeNames = filterSafeAppNames(target: target, fallbacks: fallbacks)
        guard !safeNames.isEmpty else { return }

        // 3. Launch first installed app bundle in priority order
        for name in safeNames {
            let candidates = [
                "/Applications/\(name).app",
                "/System/Applications/Utilities/\(name).app",
                "/System/Applications/\(name).app",
                "\(FileManager.default.homeDirectoryForCurrentUser.path)/Applications/\(name).app"
            ]
            for path in candidates {
                if FileManager.default.fileExists(atPath: path) {
                    NSWorkspace.shared.openApplication(at: URL(fileURLWithPath: path), configuration: NSWorkspace.OpenConfiguration())
                    return
                }
            }
        }
    }

    private func handleItemAction(_ action: [String: Any]) {
        guard let type = action["type"] as? String else { return }

        if type == "session" {
            let provider = (action["provider"] as? String ?? "").lowercased()
            let surface = (action["surface"] as? String ?? "desktop").lowercased()
            let sessionId = action["sessionId"] as? String ?? ""
            let target = action["target"] as? String ?? ""
            let windowHint = action["windowHint"] as? String ?? ""
            let fallbacks = action["fallbacks"] as? [String] ?? []

            // CLI sessions prioritize an already-running terminal window before desktop deep-links
            if surface == "cli", !target.isEmpty {
                if activateRunningApp(target: target, fallbacks: fallbacks, windowHint: windowHint) {
                    return
                }
            }

            if isStrictUUID(sessionId) {
                var deepLink: URL?
                switch provider {
                case "codex":
                    deepLink = URL(string: "codex://threads/\(sessionId)")
                case "claude":
                    deepLink = URL(string: "claude://resume?session=\(sessionId)")
                default:
                    deepLink = nil
                }
                if let url = deepLink, NSWorkspace.shared.urlForApplication(toOpen: url) != nil {
                    NSWorkspace.shared.open(url)
                    return
                }
            }

            if !target.isEmpty {
                activateAppOrFallbacks(target: target, fallbacks: fallbacks, windowHint: windowHint)
            }
            return
        }

        guard let target = action["target"] as? String, !target.isEmpty else { return }

        if type == "url" {
            guard let url = URL(string: target),
                  let scheme = url.scheme?.lowercased(),
                  scheme == "http" || scheme == "https",
                  let host = url.host, !host.isEmpty else {
                return
            }
            NSWorkspace.shared.open(url)
            return
        }

        if type == "app" {
            let fallbacks = action["fallbacks"] as? [String] ?? []
            activateAppOrFallbacks(target: target, fallbacks: fallbacks)
        }
    }
}
