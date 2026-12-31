import AppKit
import WebKit

final class WeakScriptMessageHandler: NSObject, WKScriptMessageHandler {
    weak var target: WKScriptMessageHandler?

    init(_ target: WKScriptMessageHandler) {
        self.target = target
    }

    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        target?.userContentController(userContentController, didReceive: message)
    }
}

final class TickerFloatingPanel: NSPanel {
    override var canBecomeKey: Bool { false }
    override var canBecomeMain: Bool { false }
}

final class FirstMouseWebView: WKWebView {
    override func acceptsFirstMouse(for event: NSEvent?) -> Bool {
        return true
    }
}

final class TickerHostView: NSView {
    var onMouseExited: (() -> Void)?
    private var trackingArea: NSTrackingArea?

    override func updateTrackingAreas() {
        super.updateTrackingAreas()
        if let existing = trackingArea {
            removeTrackingArea(existing)
        }
        let area = NSTrackingArea(
            rect: .zero,
            options: [.mouseEnteredAndExited, .activeAlways, .inVisibleRect],
            owner: self,
            userInfo: nil
        )
        addTrackingArea(area)
        trackingArea = area
    }

    override func mouseExited(with event: NSEvent) {
        super.mouseExited(with: event)
        onMouseExited?()
    }
}

final class TickerWindowController: NSObject, WKScriptMessageHandler, WKNavigationDelegate {
    let panel: TickerFloatingPanel
    let hostView: TickerHostView
    let webView: WKWebView

    private var isWebReady = false
    private var latestConfigJSON: String?
    private var latestFeedJSON: String?
    private var appActivationObserver: NSObjectProtocol?

    var onToggleBlind: (() -> Void)?
    var onOpenAction: (([String: Any]) -> Void)?
    var onAckItem: ((String, String, String) -> Void)?
    var onContextMenu: (() -> Void)?
    var onOpenSettings: (() -> Void)?

    override init() {
        let initialFrame = NSRect(x: 0, y: 0, width: 1200, height: 34)
        panel = TickerFloatingPanel(
            contentRect: initialFrame,
            styleMask: [.borderless, .nonactivatingPanel],
            backing: .buffered,
            defer: false
        )
        panel.isFloatingPanel = true
        panel.becomesKeyOnlyIfNeeded = true
        panel.hidesOnDeactivate = false
        panel.level = .statusBar
        panel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary, .ignoresCycle]
        panel.isOpaque = false
        panel.backgroundColor = .clear
        panel.hasShadow = true
        panel.isMovable = false

        let wkConfig = WKWebViewConfiguration()
        let ucc = WKUserContentController()
        wkConfig.userContentController = ucc
        wkConfig.preferences.setValue(false, forKey: "developerExtrasEnabled")

        hostView = TickerHostView(frame: NSRect(origin: .zero, size: initialFrame.size))
        hostView.autoresizingMask = [.width, .height]

        webView = FirstMouseWebView(frame: NSRect(origin: .zero, size: initialFrame.size), configuration: wkConfig)
        webView.autoresizingMask = [.width, .height]
        webView.setValue(false, forKey: "drawsBackground")

        super.init()

        ucc.add(WeakScriptMessageHandler(self), name: "tickerAction")
        webView.navigationDelegate = self
        hostView.addSubview(webView)
        hostView.onMouseExited = { [weak self] in
            self?.setHover(false)
        }
        panel.contentView = hostView

        appActivationObserver = NSWorkspace.shared.notificationCenter.addObserver(
            forName: NSWorkspace.didActivateApplicationNotification,
            object: nil,
            queue: .main
        ) { [weak self] _ in
            guard let self = self else { return }
            if !self.panel.frame.contains(NSEvent.mouseLocation) {
                self.setHover(false)
            }
        }

        loadTickerHTML()
    }

    deinit {
        if let obs = appActivationObserver {
            NSWorkspace.shared.notificationCenter.removeObserver(obs)
        }
        webView.configuration.userContentController.removeScriptMessageHandler(forName: "tickerAction")
    }

    func setHover(_ active: Bool) {
        guard isWebReady else { return }
        let flag = active ? "true" : "false"
        webView.evaluateJavaScript("window.AgentTicker && window.AgentTicker.setHover(\(flag));", completionHandler: nil)
    }

    func resumeAfterClick() {
        guard isWebReady else { return }
        webView.evaluateJavaScript("window.AgentTicker && window.AgentTicker.resumeAfterClick();", completionHandler: nil)
    }

    private func loadTickerHTML() {
        let htmlURL: URL
        if let bundleURL = Bundle.main.resourceURL?.appendingPathComponent("ticker.html"),
           FileManager.default.fileExists(atPath: bundleURL.path) {
            htmlURL = bundleURL
        } else {
            htmlURL = URL(fileURLWithPath: FileManager.default.currentDirectoryPath)
                .appendingPathComponent("Resources/ticker.html")
        }
        webView.loadFileURL(htmlURL, allowingReadAccessTo: htmlURL.deletingLastPathComponent())
    }

    private func sanitizeForJS(_ json: String) -> String {
        return json
            .replacingOccurrences(of: "\u{2028}", with: "\\u2028")
            .replacingOccurrences(of: "\u{2029}", with: "\\u2029")
            .replacingOccurrences(of: "</", with: "<\\/")
    }

    func apply(config: TickerConfig, screen: NSScreen) {
        panel.alphaValue = CGFloat(config.opacity)
        panel.ignoresMouseEvents = config.clickThrough
        reposition(config: config, screen: screen)

        let json = sanitizeForJS(config.jsJSON())
        latestConfigJSON = json
        if isWebReady {
            webView.evaluateJavaScript("window.AgentTicker && window.AgentTicker.applyConfig(\(json));", completionHandler: nil)
        }

        if config.visible {
            panel.orderFrontRegardless()
        } else {
            panel.orderOut(nil)
        }
    }

    func syncAck(id: String, ackKey: String, itemState: String) {
        guard isWebReady else { return }
        let payload: [String: String] = ["id": id, "ackKey": ackKey, "state": itemState]
        guard let data = try? JSONSerialization.data(withJSONObject: payload),
              let raw = String(data: data, encoding: .utf8) else { return }
        let safe = sanitizeForJS(raw)
        webView.evaluateJavaScript("window.AgentTicker && window.AgentTicker.recordAck(\(safe));", completionHandler: nil)
    }

    func pushFeed(jsonString: String) {
        let safeJSON = sanitizeForJS(jsonString)
        latestFeedJSON = safeJSON
        guard isWebReady else { return }
        webView.evaluateJavaScript("window.AgentTicker && window.AgentTicker.updateFeed(\(safeJSON));", completionHandler: nil)
    }

    static func computeFrame(for config: TickerConfig, frame: NSRect, visibleFrame visible: NSRect) -> NSRect {
        let h = config.heightPreset.points
        let useInset = config.inset || config.theme == .glassNeon
        let sideMargin: CGFloat = useInset ? 14 : 0
        let vMargin: CGFloat = useInset ? 6 : 0

        let horizontalBounds: NSRect
        switch config.position {
        case .bottomAboveDock, .topBelowMenuBar:
            horizontalBounds = visible
        case .bottomEdge:
            horizontalBounds = frame
        }
        let x = horizontalBounds.minX + sideMargin
        let w = max(320, horizontalBounds.width - sideMargin * 2)

        let y: CGFloat
        switch config.position {
        case .bottomAboveDock:
            y = visible.minY + vMargin
        case .bottomEdge:
            y = frame.minY + vMargin
        case .topBelowMenuBar:
            y = visible.maxY - h - vMargin
        }

        return NSRect(x: x, y: y, width: w, height: h)
    }

    func reposition(config: TickerConfig, screen: NSScreen) {
        let rect = Self.computeFrame(for: config, frame: screen.frame, visibleFrame: screen.visibleFrame)
        panel.setFrame(rect, display: true)
    }

    func close() {
        if let obs = appActivationObserver {
            NSWorkspace.shared.notificationCenter.removeObserver(obs)
            appActivationObserver = nil
        }
        panel.orderOut(nil)
        webView.configuration.userContentController.removeScriptMessageHandler(forName: "tickerAction")
        panel.close()
    }

    // MARK: - WKScriptMessageHandler

    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        guard let body = message.body as? [String: Any],
              let cmd = body["cmd"] as? String else { return }

        switch cmd {
        case "ready":
            isWebReady = true
            if let cfg = latestConfigJSON {
                webView.evaluateJavaScript("window.AgentTicker && window.AgentTicker.applyConfig(\(cfg));", completionHandler: nil)
            }
            if let feed = latestFeedJSON {
                webView.evaluateJavaScript("window.AgentTicker && window.AgentTicker.updateFeed(\(feed));", completionHandler: nil)
            }
        case "toggleBlind":
            resumeAfterClick()
            onToggleBlind?()
        case "openAction":
            resumeAfterClick()
            if let act = body["action"] as? [String: Any] {
                onOpenAction?(act)
            }
        case "ackItem":
            if let itemId = body["id"] as? String {
                let ackKey = (body["ackKey"] as? String) ?? ""
                let st = (body["state"] as? String) ?? "DONE"
                onAckItem?(itemId, ackKey, st)
            }
        case "contextMenu":
            resumeAfterClick()
            onContextMenu?()
        case "openSettings":
            resumeAfterClick()
            onOpenSettings?()
        default:
            break
        }
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        isWebReady = false
        loadTickerHTML()
    }
}

/// Manages one or more floating TickerWindowControllers across selected monitors.
final class TickerClusterController {
    private var controllers: [String: TickerWindowController] = [:]
    private var latestFeedJSON: String?

    var onToggleBlind: (() -> Void)?
    var onOpenAction: (([String: Any]) -> Void)?
    var onAckItem: ((String, String, String) -> Void)?
    var onContextMenu: (() -> Void)?
    var onOpenSettings: (() -> Void)?

    static func screenKey(for screen: NSScreen, index: Int) -> String {
        if let num = screen.deviceDescription[NSDeviceDescriptionKey("NSScreenNumber")] as? NSNumber {
            return "\(screen.localizedName)#\(num.uint32Value)"
        }
        return "\(screen.localizedName)#\(index)"
    }

    func resolvedScreens(for config: TickerConfig) -> [(key: String, screen: NSScreen)] {
        let all = NSScreen.screens
        guard !all.isEmpty else { return [] }

        if config.selectedScreens.isEmpty {
            let primary = all[0]
            return [(Self.screenKey(for: primary, index: 0), primary)]
        }

        var matched: [(String, NSScreen)] = []
        for (idx, sc) in all.enumerated() {
            let key = Self.screenKey(for: sc, index: idx)
            if config.selectedScreens.contains(key) || config.selectedScreens.contains(sc.localizedName) {
                matched.append((key, sc))
            }
        }
        if matched.isEmpty {
            let primary = all[0]
            return [(Self.screenKey(for: primary, index: 0), primary)]
        }
        return matched
    }

    func apply(config: TickerConfig) {
        let targets = resolvedScreens(for: config)
        let targetKeys = Set(targets.map { $0.key })

        // Remove windows for unselected/disconnected screens
        for (key, ctrl) in controllers where !targetKeys.contains(key) {
            ctrl.close()
            controllers.removeValue(forKey: key)
        }

        // Create or update windows for each target screen
        for (key, screen) in targets {
            let ctrl: TickerWindowController
            if let existing = controllers[key] {
                ctrl = existing
            } else {
                ctrl = TickerWindowController()
                ctrl.onToggleBlind = { [weak self] in self?.onToggleBlind?() }
                ctrl.onOpenAction = { [weak self] act in self?.onOpenAction?(act) }
                ctrl.onAckItem = { [weak self] itemId, ackKey, st in
                    guard let self = self else { return }
                    for peer in self.controllers.values {
                        peer.syncAck(id: itemId, ackKey: ackKey, itemState: st)
                    }
                }
                ctrl.onContextMenu = { [weak self] in self?.onContextMenu?() }
                ctrl.onOpenSettings = { [weak self] in self?.onOpenSettings?() }
                controllers[key] = ctrl
                if let feed = latestFeedJSON {
                    ctrl.pushFeed(jsonString: feed)
                }
            }
            ctrl.apply(config: config, screen: screen)
        }
    }

    func pushFeed(jsonString: String) {
        latestFeedJSON = jsonString
        for ctrl in controllers.values {
            ctrl.pushFeed(jsonString: jsonString)
        }
    }
}
