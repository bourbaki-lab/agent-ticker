import Darwin
import Foundation

enum TickerLanguage: String, Codable, CaseIterable {
    case auto = "auto"
    case en = "en"
    case ko = "ko"

    var resolvedCode: String {
        switch self {
        case .en: return "en"
        case .ko: return "ko"
        case .auto:
            let first = Locale.preferredLanguages.first?.lowercased() ?? "en"
            return first.hasPrefix("ko") ? "ko" : "en"
        }
    }
}

enum TickerTheme: String, Codable, CaseIterable {
    case slimAmber = "slim-amber"
    case ledMatrix = "led-matrix"
    case bloomberg = "bloomberg"
    case glassNeon = "glass-neon"
}

enum TickerPosition: String, Codable, CaseIterable {
    case bottomAboveDock = "bottomAboveDock"
    case bottomEdge = "bottomEdge"
    case topBelowMenuBar = "topBelowMenuBar"
}

enum HeightPreset: String, Codable, CaseIterable {
    case slim = "slim"
    case standard = "standard"
    case large = "large"

    var points: CGFloat {
        switch self {
        case .slim: return 30
        case .standard: return 34
        case .large: return 42
        }
    }
}

struct TickerConfig: Codable {
    static let validSources = ["antigravity", "claude", "codex", "quota", "system", "custom"]

    var language: TickerLanguage = .auto
    var theme: TickerTheme = .slimAmber
    var position: TickerPosition = .bottomAboveDock
    var heightPreset: HeightPreset = .standard
    var speed: Double = 1.0
    var opacity: Double = 0.96
    var blindMode: Bool = false
    var reasoningMode: Bool = true
    var translateReasoning: Bool = false
    var clickThrough: Bool = false
    var visible: Bool = true
    var inset: Bool = false
    var screenName: String? = nil
    var selectedScreens: [String] = []
    var enabledSources: [String] = TickerConfig.validSources
    var pollInterval: Double = 3.0
    var pushPort: Int = 18745

    enum CodingKeys: String, CodingKey {
        case language, theme, position, heightPreset, speed, opacity, blindMode, reasoningMode, translateReasoning, clickThrough, visible, inset
        case screenName, selectedScreens, enabledSources, pollInterval, pushPort
    }

    init() {}

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        language = (try? c.decodeIfPresent(TickerLanguage.self, forKey: .language)) ?? .auto
        theme = (try? c.decodeIfPresent(TickerTheme.self, forKey: .theme)) ?? .slimAmber
        position = (try? c.decodeIfPresent(TickerPosition.self, forKey: .position)) ?? .bottomAboveDock
        heightPreset = (try? c.decodeIfPresent(HeightPreset.self, forKey: .heightPreset)) ?? .standard

        let rawSpeed = (try? c.decodeIfPresent(Double.self, forKey: .speed)) ?? 1.0
        speed = min(2.5, max(0.4, rawSpeed.isFinite ? rawSpeed : 1.0))

        let rawOpacity = (try? c.decodeIfPresent(Double.self, forKey: .opacity)) ?? 0.96
        opacity = min(1.0, max(0.5, rawOpacity.isFinite ? rawOpacity : 0.96))

        blindMode = (try? c.decodeIfPresent(Bool.self, forKey: .blindMode)) ?? false
        reasoningMode = (try? c.decodeIfPresent(Bool.self, forKey: .reasoningMode)) ?? true
        translateReasoning = (try? c.decodeIfPresent(Bool.self, forKey: .translateReasoning)) ?? false
        clickThrough = (try? c.decodeIfPresent(Bool.self, forKey: .clickThrough)) ?? false
        visible = (try? c.decodeIfPresent(Bool.self, forKey: .visible)) ?? true
        inset = (try? c.decodeIfPresent(Bool.self, forKey: .inset)) ?? false
        screenName = (try? c.decodeIfPresent(String.self, forKey: .screenName)) ?? nil

        let decodedScreens = (try? c.decodeIfPresent([String].self, forKey: .selectedScreens)) ?? []
        selectedScreens = decodedScreens
        if selectedScreens.isEmpty, let legacy = screenName, !legacy.isEmpty {
            selectedScreens = [legacy]
        }

        let decodedSources = (try? c.decodeIfPresent([String].self, forKey: .enabledSources)) ?? Self.validSources
        let validSet = Set(Self.validSources)
        let filteredSources = decodedSources.filter { validSet.contains($0) }
        enabledSources = filteredSources.isEmpty ? Self.validSources : filteredSources

        let rawPoll = (try? c.decodeIfPresent(Double.self, forKey: .pollInterval)) ?? 3.0
        pollInterval = min(60.0, max(1.5, rawPoll.isFinite ? rawPoll : 3.0))

        let rawPort = (try? c.decodeIfPresent(Int.self, forKey: .pushPort)) ?? 18745
        pushPort = (rawPort == 0 || (rawPort >= 1025 && rawPort <= 65535)) ? rawPort : 18745
    }

    var effectiveLanguage: String {
        language.resolvedCode
    }

    static var configURL: URL {
        let fm = FileManager.default
        let dir = fm.homeDirectoryForCurrentUser.appendingPathComponent(".agent-ticker", isDirectory: true)
        try? fm.createDirectory(at: dir, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        try? fm.setAttributes([.posixPermissions: 0o700], ofItemAtPath: dir.path)
        return dir.appendingPathComponent("config.json")
    }

    static func load() -> TickerConfig {
        guard let data = try? Data(contentsOf: configURL),
              let cfg = try? JSONDecoder().decode(TickerConfig.self, from: data) else {
            return TickerConfig()
        }
        return cfg
    }

    func save(to url: URL = TickerConfig.configURL) {
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.prettyPrinted, .sortedKeys]
        guard let data = try? encoder.encode(self) else { return }

        let dir = url.deletingLastPathComponent()
        let fm = FileManager.default
        try? fm.createDirectory(at: dir, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        try? fm.setAttributes([.posixPermissions: 0o700], ofItemAtPath: dir.path)

        let tmpURL = dir.appendingPathComponent(".config.\(UUID().uuidString).tmp")
        let fd = open(tmpURL.path, O_CREAT | O_EXCL | O_WRONLY, 0o600)
        guard fd >= 0 else { return }

        var writeOK = true
        data.withUnsafeBytes { rawBuf in
            guard let base = rawBuf.baseAddress else { return }
            var remaining = rawBuf.count
            var offset = 0
            while remaining > 0 {
                let written = Darwin.write(fd, base.advanced(by: offset), remaining)
                if written <= 0 {
                    writeOK = false
                    break
                }
                offset += written
                remaining -= written
            }
        }
        let closeOK = Darwin.close(fd) == 0
        guard writeOK && closeOK else {
            _ = unlink(tmpURL.path)
            return
        }
        if rename(tmpURL.path, url.path) != 0 {
            _ = unlink(tmpURL.path)
        }
    }

    func jsJSON() -> String {
        let dict: [String: Any] = [
            "language": effectiveLanguage,
            "theme": theme.rawValue,
            "heightPreset": heightPreset.rawValue,
            "speed": speed,
            "blindMode": blindMode,
            "inset": inset,
            "enabledSources": enabledSources
        ]
        guard let data = try? JSONSerialization.data(withJSONObject: dict),
              let str = String(data: data, encoding: .utf8) else {
            return "{}"
        }
        return str
    }

    func fullSettingsDict(
        launchAtLogin: Bool,
        translationStatus: String = "checking",
        approvalHooks: Bool = false
    ) -> [String: Any] {
        return [
            "language": language.rawValue,
            "effectiveLanguage": effectiveLanguage,
            "theme": theme.rawValue,
            "position": position.rawValue,
            "heightPreset": heightPreset.rawValue,
            "speed": speed,
            "opacity": opacity,
            "blindMode": blindMode,
            "reasoningMode": reasoningMode,
            "translateReasoning": translateReasoning,
            "translationStatus": translationStatus,
            "approvalHooks": approvalHooks,
            "clickThrough": clickThrough,
            "visible": visible,
            "inset": inset,
            "selectedScreens": selectedScreens,
            "enabledSources": enabledSources,
            "launchAtLogin": launchAtLogin
        ]
    }
}
