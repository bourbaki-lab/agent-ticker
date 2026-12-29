import AppKit
import Foundation
#if canImport(SwiftUI)
import SwiftUI
#endif
#if canImport(Translation)
import Translation
#endif

enum TranslationPackStatus: String {
    case unsupportedOS = "unsupported_os"
    case checking = "checking"
    case installed = "installed"
    case needsDownload = "needs_download"
    case downloading = "downloading"
    case unavailable = "unavailable"
}

/// Privacy-first on-device translator for English live reasoning snippets using Apple's
/// built-in Translation framework (macOS 15+, 100% offline, zero external network calls).
/// Weak-linked so macOS 13-14 systems run cleanly with translation gracefully disabled.
final class ReasoningTranslator: @unchecked Sendable {
    private(set) var packStatus: TranslationPackStatus = .checking

    var onStatusChanged: ((TranslationPackStatus) -> Void)?
    var onTranslationsUpdated: (() -> Void)?

    private var cache: [String: String] = [:]
    private var cacheOrder: [String] = []
    private let maxCacheEntries = 256

    private(set) var pendingQueue: [String] = []
    private(set) var inFlight: Set<String> = []
    private(set) var failedCooldown: [String: Date] = [:]
    private var lastAutoRecheckAt: Date = .distantPast
    private(set) var isBatchActive = false
    private var batchWatchdog: DispatchWorkItem?
    private(set) var activeBatch: [String] = []
    private(set) var consecutiveTimeouts = 0

    private static let translatableSources: Set<String> = ["antigravity", "claude", "codex"]

    private var silentHostWindow: NSWindow?
    private var downloadHostWindow: NSWindow?
    private var downloadCloseObserver: NSObjectProtocol?
    private var silentBridgeBox: AnyObject?
    private var downloadBridgeBox: AnyObject?

    init() {
        #if canImport(Translation) && canImport(SwiftUI)
        if #available(macOS 15.0, *) {
            packStatus = .checking
        } else {
            packStatus = .unsupportedOS
        }
        #else
        packStatus = .unavailable
        #endif
    }

    deinit {
        shutdown()
    }

    func shutdown() {
        batchWatchdog?.cancel()
        batchWatchdog = nil
        if let obs = downloadCloseObserver {
            NotificationCenter.default.removeObserver(obs)
            downloadCloseObserver = nil
        }
        silentHostWindow?.orderOut(nil)
        silentHostWindow?.close()
        silentHostWindow = nil
        silentBridgeBox = nil

        downloadHostWindow?.orderOut(nil)
        downloadHostWindow?.close()
        downloadHostWindow = nil
        downloadBridgeBox = nil
    }

    // MARK: - Pure Text Detection & Prefix Helpers

    static func splitPrefix(_ title: String) -> (prefix: String, body: String) {
        if let range = title.range(of: " ▸ ") {
            let prefix = String(title[..<range.upperBound])
            let body = String(title[range.upperBound...])
            return (prefix, body)
        }
        return ("", title)
    }

    static func needsKoreanTranslation(_ text: String) -> Bool {
        var latinCount = 0
        var hangulCount = 0
        var hasSpace = false
        for scalar in text.unicodeScalars {
            let v = scalar.value
            if (v >= 0x41 && v <= 0x5A) || (v >= 0x61 && v <= 0x7A) {
                latinCount += 1
            } else if (v >= 0xAC00 && v <= 0xD7A3) || (v >= 0x3131 && v <= 0x318E) {
                hangulCount += 1
            } else if v == 0x20 {
                hasSpace = true
            }
        }
        // Require at least two words (space) so bare repo slugs like "agent-ticker" stay untouched
        return hasSpace && latinCount >= 8 && (hangulCount * 3 < latinCount)
    }

    static func isTranslatableItem(_ item: [String: Any]) -> Bool {
        if (item["reasoning"] as? Bool) == true {
            return true
        }
        if let src = (item["source"] as? String)?.lowercased(), translatableSources.contains(src) {
            return true
        }
        return false
    }

    static func normalizeForTranslation(_ body: String) -> (clean: String, hadEllipsis: Bool) {
        let trimmed = body.trimmingCharacters(in: .whitespacesAndNewlines)
        if trimmed.hasSuffix("…") {
            let stripped = String(trimmed.dropLast()).trimmingCharacters(in: .whitespacesAndNewlines)
            return (stripped, true)
        }
        if trimmed.hasSuffix("...") {
            let stripped = String(trimmed.dropLast(3)).trimmingCharacters(in: .whitespacesAndNewlines)
            return (stripped, true)
        }
        return (trimmed, false)
    }

    static func restoreEllipsis(_ translated: String, hadEllipsis: Bool) -> String {
        let clean = translated
            .replacingOccurrences(of: "\n", with: " ")
            .replacingOccurrences(of: "\r", with: " ")
            .trimmingCharacters(in: .whitespacesAndNewlines)
        guard !clean.isEmpty else { return "" }
        if hadEllipsis && !clean.hasSuffix("…") && !clean.hasSuffix(".") {
            return clean + "…"
        }
        return clean
    }

    // MARK: - Availability Check & Language Pack Download

    func refreshPackStatus() {
        #if canImport(Translation) && canImport(SwiftUI)
        guard #available(macOS 15.0, *) else {
            updateStatus(.unsupportedOS)
            return
        }
        Task { @MainActor [weak self] in
            let avail = LanguageAvailability()
            let st = await avail.status(
                from: Locale.Language(identifier: "en"),
                to: Locale.Language(identifier: "ko")
            )
            guard let self = self else { return }
            switch st {
            case .installed:
                self.updateStatus(.installed)
                self.triggerSilentBatchIfNeeded()
            case .supported:
                if self.packStatus != .downloading {
                    self.updateStatus(.needsDownload)
                }
            case .unsupported:
                self.updateStatus(.unavailable)
            @unknown default:
                self.updateStatus(.unavailable)
            }
        }
        #else
        updateStatus(.unavailable)
        #endif
    }

    func requestLanguagePackDownload(anchorWindow: NSWindow? = nil, langCode: String = "ko") {
        #if canImport(Translation) && canImport(SwiftUI)
        guard #available(macOS 15.0, *) else {
            updateStatus(.unsupportedOS)
            return
        }
        if packStatus == .installed {
            triggerSilentBatchIfNeeded()
            return
        }
        if packStatus == .downloading {
            downloadHostWindow?.makeKeyAndOrderFront(nil)
            return
        }

        updateStatus(.downloading)
        presentDownloadHost(anchorWindow: anchorWindow, isKo: langCode.lowercased().hasPrefix("ko"))
        #else
        updateStatus(.unavailable)
        #endif
    }

    private func updateStatus(_ next: TranslationPackStatus) {
        guard packStatus != next else { return }
        packStatus = next
        onStatusChanged?(next)
    }

    // MARK: - Feed JSON Non-Blocking Translation Pass

    func applyTranslations(
        toFeedJSON jsonStr: String,
        enabled: Bool,
        blindMode: Bool,
        targetLang: String = "ko"
    ) -> String {
        _ = targetLang // Translation toggle explicitly requests EN -> KO regardless of UI language
        guard enabled,
              !blindMode,
              let data = jsonStr.data(using: .utf8),
              var root = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any],
              var items = root["items"] as? [[String: Any]] else {
            return jsonStr
        }

        let now = Date()
        pruneExpiredCooldowns(now: now)
        if packStatus == .needsDownload && now.timeIntervalSince(lastAutoRecheckAt) >= 6.0 {
            lastAutoRecheckAt = now
            refreshPackStatus()
        }
        var mutated = false
        var enqueuedNew = false

        for idx in items.indices {
            guard Self.isTranslatableItem(items[idx]),
                  let rawTitle = items[idx]["title"] as? String,
                  !rawTitle.isEmpty else {
                continue
            }

            let (prefix, body) = Self.splitPrefix(rawTitle)
            guard Self.needsKoreanTranslation(body) else { continue }

            let (clean, hadEllipsis) = Self.normalizeForTranslation(body)
            guard !clean.isEmpty else { continue }

            if let cached = cache[clean] {
                let restored = Self.restoreEllipsis(cached, hadEllipsis: hadEllipsis)
                if !restored.isEmpty {
                    items[idx]["title"] = prefix + restored
                    mutated = true
                }
            } else if packStatus == .installed {
                if let until = failedCooldown[clean], until > now {
                    continue
                }
                if !inFlight.contains(clean) && !pendingQueue.contains(clean) {
                    pendingQueue.append(clean)
                    enqueuedNew = true
                }
            }
        }

        if enqueuedNew && packStatus == .installed {
            triggerSilentBatchIfNeeded()
        }

        guard mutated else { return jsonStr }
        root["items"] = items
        guard let outData = try? JSONSerialization.data(withJSONObject: root),
              let outStr = String(data: outData, encoding: .utf8) else {
            return jsonStr
        }
        return outStr
    }

    // MARK: - Cache & Queue Helpers

    func pruneExpiredCooldowns(now: Date = Date()) {
        guard !failedCooldown.isEmpty else { return }
        failedCooldown = failedCooldown.filter { $0.value > now }
    }

    func storeCachedTranslation(source: String, translated: String) {
        let trimmed = translated.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return }
        if cache[source] == nil {
            cacheOrder.append(source)
            if cacheOrder.count > maxCacheEntries {
                let evicted = cacheOrder.removeFirst()
                cache.removeValue(forKey: evicted)
            }
        }
        cache[source] = trimmed
        failedCooldown.removeValue(forKey: source)
    }

    func takeNextBatch(limit: Int = 8) -> [String] {
        guard !pendingQueue.isEmpty else { return [] }
        let count = min(limit, pendingQueue.count)
        let batch = Array(pendingQueue.prefix(count))
        pendingQueue.removeFirst(count)
        for item in batch {
            inFlight.insert(item)
        }
        activeBatch = batch
        return batch
    }

    private func finishBatch(batch: [String], results: [String: String], failed: Bool) {
        batchWatchdog?.cancel()
        batchWatchdog = nil
        activeBatch = []
        let now = Date()
        pruneExpiredCooldowns(now: now)
        var addedAny = false
        for src in batch {
            inFlight.remove(src)
            if let tr = results[src], !tr.isEmpty {
                storeCachedTranslation(source: src, translated: tr)
                addedAny = true
            } else if failed {
                failedCooldown[src] = now.addingTimeInterval(60.0)
            }
        }
        if addedAny || !failed {
            consecutiveTimeouts = 0
        }
        isBatchActive = false
        if addedAny {
            onTranslationsUpdated?()
        }
        if !pendingQueue.isEmpty && packStatus == .installed {
            // Defer next invalidation so SwiftUI finishes exiting the current .translationTask first
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.08) { [weak self] in
                self?.triggerSilentBatchIfNeeded()
            }
        }
    }

    func handleBatchTimeout(now: Date = Date()) {
        batchWatchdog = nil
        guard isBatchActive else { return }
        pruneExpiredCooldowns(now: now)
        let cooldown = min(300.0, 60.0 * pow(2.0, Double(min(consecutiveTimeouts, 3))))
        let until = now.addingTimeInterval(cooldown)
        for src in activeBatch {
            inFlight.remove(src)
            failedCooldown[src] = until
        }
        activeBatch = []
        isBatchActive = false
        consecutiveTimeouts += 1
        // Recycle the silent host window in case SwiftUI dropped a coalesced invalidation
        silentHostWindow?.orderOut(nil)
        silentHostWindow?.close()
        silentHostWindow = nil
        silentBridgeBox = nil
        if !pendingQueue.isEmpty && packStatus == .installed {
            let backoffDelay = min(30.0, pow(2.0, Double(min(consecutiveTimeouts - 1, 4))))
            DispatchQueue.main.asyncAfter(deadline: .now() + backoffDelay) { [weak self] in
                self?.triggerSilentBatchIfNeeded()
            }
        }
    }

    func seedActiveBatchForTesting(_ batch: [String]) {
        activeBatch = batch
        for item in batch {
            inFlight.insert(item)
        }
        isBatchActive = true
    }

    func setFailedCooldownForTesting(_ source: String, until: Date) {
        failedCooldown[source] = until
    }

    // MARK: - macOS 15+ SwiftUI TranslationSession Bridge

    private func triggerSilentBatchIfNeeded() {
        #if canImport(Translation) && canImport(SwiftUI)
        guard #available(macOS 15.0, *) else { return }
        guard packStatus == .installed, !isBatchActive, !pendingQueue.isEmpty else { return }

        isBatchActive = true
        batchWatchdog?.cancel()
        let wd = DispatchWorkItem { [weak self] in
            self?.handleBatchTimeout()
        }
        batchWatchdog = wd
        DispatchQueue.main.asyncAfter(deadline: .now() + 8.0, execute: wd)

        let bridge = ensureSilentBridge()
        bridge.requestRun()
        #endif
    }

    #if canImport(Translation) && canImport(SwiftUI)
    @available(macOS 15.0, *)
    private func ensureSilentBridge() -> SilentTranslationBridgeModel {
        if let existing = silentBridgeBox as? SilentTranslationBridgeModel, silentHostWindow != nil {
            return existing
        }

        let model = SilentTranslationBridgeModel()
        model.onSessionReady = { [weak self] session in
            guard let self = self else { return }
            let batch = await MainActor.run { self.takeNextBatch(limit: 8) }
            guard !batch.isEmpty else {
                await MainActor.run { self.isBatchActive = false }
                return
            }

            let requests = batch.enumerated().map { idx, text in
                TranslationSession.Request(sourceText: text, clientIdentifier: "\(idx)")
            }
            do {
                let responses = try await session.translations(from: requests)
                var mapped: [String: String] = [:]
                for resp in responses {
                    if let idStr = resp.clientIdentifier,
                       let idx = Int(idStr),
                       idx >= 0 && idx < batch.count {
                        mapped[batch[idx]] = resp.targetText
                    }
                }
                let finalMapped = mapped
                await MainActor.run {
                    self.finishBatch(batch: batch, results: finalMapped, failed: false)
                }
            } catch {
                await MainActor.run {
                    self.finishBatch(batch: batch, results: [:], failed: true)
                }
            }
        }

        let view = SilentTranslationBridgeView(model: model)
        let hosting = NSHostingView(rootView: view)
        hosting.frame = NSRect(x: 0, y: 0, width: 2, height: 2)

        let screenOrigin = NSScreen.screens.first?.frame.origin ?? .zero
        let win = NSPanel(
            contentRect: NSRect(x: screenOrigin.x, y: screenOrigin.y, width: 2, height: 2),
            styleMask: [.borderless, .nonactivatingPanel],
            backing: .buffered,
            defer: false
        )
        win.isOpaque = false
        win.backgroundColor = .clear
        win.alphaValue = 0.01
        win.hasShadow = false
        win.ignoresMouseEvents = true
        win.hidesOnDeactivate = false
        win.level = .floating
        win.collectionBehavior = [.canJoinAllSpaces, .stationary, .ignoresCycle]
        win.contentView = hosting
        win.orderFrontRegardless()

        silentHostWindow = win
        silentBridgeBox = model
        return model
    }

    @available(macOS 15.0, *)
    private func cleanupDownloadHostAndRefresh() {
        if let obs = downloadCloseObserver {
            NotificationCenter.default.removeObserver(obs)
            downloadCloseObserver = nil
        }
        if let win = downloadHostWindow {
            downloadHostWindow = nil
            win.orderOut(nil)
            win.close()
        }
        downloadBridgeBox = nil
        packStatus = .checking
        refreshPackStatus()
    }

    @available(macOS 15.0, *)
    private func presentDownloadHost(anchorWindow: NSWindow?, isKo: Bool) {
        if let obs = downloadCloseObserver {
            NotificationCenter.default.removeObserver(obs)
            downloadCloseObserver = nil
        }
        downloadHostWindow?.orderOut(nil)
        downloadHostWindow?.close()
        downloadHostWindow = nil
        downloadBridgeBox = nil

        let model = DownloadTranslationBridgeModel(isKo: isKo)
        model.onPrepare = { [weak self] session in
            do {
                try await session.prepareTranslation()
            } catch {
                // User cancelled or system error — fall through to verify real installed status
            }
            let translator = self
            await MainActor.run {
                translator?.cleanupDownloadHostAndRefresh()
            }
        }
        model.onCancel = { [weak self] in
            self?.cleanupDownloadHostAndRefresh()
        }

        let view = DownloadTranslationBridgeView(model: model)
        let hosting = NSHostingView(rootView: view)
        let rect = NSRect(x: 0, y: 0, width: 340, height: 118)
        hosting.frame = rect

        let win = NSWindow(
            contentRect: rect,
            styleMask: [.titled, .closable],
            backing: .buffered,
            defer: false
        )
        win.title = isKo ? "Apple 온디바이스 번역" : "Apple On-Device Translation"
        win.isReleasedWhenClosed = false
        win.appearance = NSAppearance(named: .darkAqua)
        win.backgroundColor = NSColor(calibratedRed: 0.08, green: 0.09, blue: 0.12, alpha: 1.0)
        win.contentView = hosting

        if let anchor = anchorWindow {
            let af = anchor.frame
            win.setFrameOrigin(NSPoint(x: af.midX - rect.width / 2, y: af.midY - rect.height / 2))
        } else {
            let mouse = NSEvent.mouseLocation
            if let sc = NSScreen.screens.first(where: { NSMouseInRect(mouse, $0.frame, false) }) ?? NSScreen.screens.first {
                let vf = sc.visibleFrame
                win.setFrameOrigin(NSPoint(x: vf.midX - rect.width / 2, y: vf.midY - rect.height / 2))
            } else {
                win.center()
            }
        }

        downloadHostWindow = win
        downloadBridgeBox = model
        downloadCloseObserver = NotificationCenter.default.addObserver(
            forName: NSWindow.willCloseNotification,
            object: win,
            queue: .main
        ) { [weak self] _ in
            guard let self = self, self.downloadHostWindow != nil else { return }
            self.cleanupDownloadHostAndRefresh()
        }

        NSApp.activate()
        win.makeKeyAndOrderFront(nil)
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.15) { [weak model] in
            model?.startPrepare()
        }
    }
    #endif
}

#if canImport(Translation) && canImport(SwiftUI)
@available(macOS 15.0, *)
private final class SilentTranslationBridgeModel: ObservableObject {
    @Published var configuration: TranslationSession.Configuration?
    var onSessionReady: ((TranslationSession) async -> Void)?

    func requestRun() {
        if configuration == nil {
            configuration = TranslationSession.Configuration(
                source: Locale.Language(identifier: "en"),
                target: Locale.Language(identifier: "ko")
            )
        } else {
            configuration?.invalidate()
        }
    }
}

@available(macOS 15.0, *)
private struct SilentTranslationBridgeView: View {
    @ObservedObject var model: SilentTranslationBridgeModel

    var body: some View {
        Color.clear
            .frame(width: 2, height: 2)
            .translationTask(model.configuration) { session in
                await model.onSessionReady?(session)
            }
    }
}

@available(macOS 15.0, *)
private final class DownloadTranslationBridgeModel: ObservableObject {
    @Published var configuration: TranslationSession.Configuration?
    let isKo: Bool
    var onPrepare: ((TranslationSession) async -> Void)?
    var onCancel: (() -> Void)?

    init(isKo: Bool) {
        self.isKo = isKo
    }

    func startPrepare() {
        configuration = TranslationSession.Configuration(
            source: Locale.Language(identifier: "en"),
            target: Locale.Language(identifier: "ko")
        )
    }
}

@available(macOS 15.0, *)
private struct DownloadTranslationBridgeView: View {
    @ObservedObject var model: DownloadTranslationBridgeModel

    var body: some View {
        VStack(spacing: 10) {
            Text(model.isKo
                 ? "macOS 영어 → 한국어 오프라인 번역팩을 준비 중입니다…"
                 : "Preparing macOS English → Korean offline translation pack…")
                .font(.system(size: 12.5, weight: .medium))
                .foregroundColor(.white.opacity(0.92))
                .multilineTextAlignment(.center)
            HStack(spacing: 10) {
                ProgressView()
                    .controlSize(.small)
                Button(model.isKo ? "닫기" : "Close") {
                    model.onCancel?()
                }
                .controlSize(.small)
            }
        }
        .padding(16)
        .frame(width: 340, height: 118)
        .translationTask(model.configuration) { session in
            await model.onPrepare?(session)
        }
    }
}
#endif
