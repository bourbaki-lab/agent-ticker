import AppKit
import WebKit

final class SettingsWindowController: NSObject, WKScriptMessageHandler, NSWindowDelegate {
    private var window: NSWindow?
    private var webView: WKWebView?
    private var isReady = false
    private var latestPayloadJSON: String?

    var onPatchConfig: (([String: Any]) -> Void)?
    var onRequestState: (() -> String)?
    var onRefreshFeed: (() -> Void)?
    var onDownloadTranslationPack: (() -> Void)?

    var currentWindow: NSWindow? { window }

    private var pendingTitle = "Agent Ticker Settings"

    func updateTitle(_ title: String) {
        pendingTitle = title
        window?.title = title
    }

    private func centerWindowOnActiveScreen(_ window: NSWindow) {
        let mouse = NSEvent.mouseLocation
        let targetScreen = NSScreen.screens.first { NSMouseInRect(mouse, $0.frame, false) }
            ?? NSScreen.screens.first
            ?? NSScreen.main
        guard let sc = targetScreen else {
            window.center()
            return
        }
        let vf = sc.visibleFrame
        let size = window.frame.size
        let x = vf.midX - size.width / 2.0
        let y = vf.midY - size.height / 2.0
        let clampedX = max(vf.minX, min(x, vf.maxX - size.width))
        let clampedY = max(vf.minY, min(y, vf.maxY - size.height))
        window.setFrameOrigin(NSPoint(x: clampedX, y: clampedY))
    }

    func show() {
        if let w = window {
            centerWindowOnActiveScreen(w)
            NSApp.activate(ignoringOtherApps: true)
            w.makeKeyAndOrderFront(nil)
            pushState()
            return
        }

        let rect = NSRect(x: 0, y: 0, width: 640, height: 790)
        let w = NSWindow(
            contentRect: rect,
            styleMask: [.titled, .closable, .miniaturizable],
            backing: .buffered,
            defer: false
        )
        w.title = pendingTitle
        w.isReleasedWhenClosed = false
        w.appearance = NSAppearance(named: .darkAqua)
        w.backgroundColor = NSColor(calibratedRed: 0.06, green: 0.07, blue: 0.09, alpha: 1.0)
        w.titlebarAppearsTransparent = true
        centerWindowOnActiveScreen(w)
        w.delegate = self

        let wkConfig = WKWebViewConfiguration()
        let ucc = WKUserContentController()
        ucc.add(WeakScriptMessageHandler(self), name: "settingsAction")
        wkConfig.userContentController = ucc

        let wv = WKWebView(frame: NSRect(origin: .zero, size: rect.size), configuration: wkConfig)
        wv.autoresizingMask = [.width, .height]
        wv.setValue(false, forKey: "drawsBackground")

        w.contentView = wv
        window = w
        webView = wv
        isReady = false

        let htmlURL: URL
        if let bundleURL = Bundle.main.resourceURL?.appendingPathComponent("settings.html"),
           FileManager.default.fileExists(atPath: bundleURL.path) {
            htmlURL = bundleURL
        } else {
            htmlURL = URL(fileURLWithPath: FileManager.default.currentDirectoryPath)
                .appendingPathComponent("Resources/settings.html")
        }
        wv.loadFileURL(htmlURL, allowingReadAccessTo: htmlURL.deletingLastPathComponent())

        NSApp.activate(ignoringOtherApps: true)
        w.makeKeyAndOrderFront(nil)
    }

    deinit {
        webView?.configuration.userContentController.removeScriptMessageHandler(forName: "settingsAction")
    }

    private func sanitizeForJS(_ json: String) -> String {
        return json
            .replacingOccurrences(of: "\u{2028}", with: "\\u2028")
            .replacingOccurrences(of: "\u{2029}", with: "\\u2029")
            .replacingOccurrences(of: "</", with: "<\\/")
    }

    func pushState() {
        guard let json = onRequestState?() else { return }
        let safeJSON = sanitizeForJS(json)
        latestPayloadJSON = safeJSON
        guard isReady, let wv = webView else { return }
        wv.evaluateJavaScript("window.TickerSettings && window.TickerSettings.render(\(safeJSON));", completionHandler: nil)
    }

    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        guard let body = message.body as? [String: Any],
              let cmd = body["cmd"] as? String else { return }

        switch cmd {
        case "ready":
            isReady = true
            pushState()
        case "patch":
            if let patch = body["patch"] as? [String: Any] {
                onPatchConfig?(patch)
            }
        case "refreshFeed":
            onRefreshFeed?()
        case "downloadTranslationPack":
            onDownloadTranslationPack?()
        default:
            break
        }
    }
}
