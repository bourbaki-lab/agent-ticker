import Foundation

struct L10n {
    let isKo: Bool

    init(code: String) {
        self.isKo = code.lowercased().hasPrefix("ko")
    }

    func t(_ en: String, _ ko: String) -> String {
        isKo ? ko : en
    }

    func themeLabel(_ theme: TickerTheme) -> String {
        switch theme {
        case .slimAmber: return t("D+ High-Contrast Slim Amber (Default)", "D+ 고가독성 슬림 앰버 (기본)")
        case .ledMatrix: return t("A. Exchange LED Dot Matrix", "A. 증권거래소 LED 도트 매트릭스")
        case .bloomberg: return t("B. Bloomberg Breaking Bar", "B. 블룸버그 뉴스 속보 바")
        case .glassNeon: return t("C. macOS Glass Neon Dock", "C. macOS 글래스 네온 독")
        }
    }

    func positionLabel(_ pos: TickerPosition) -> String {
        switch pos {
        case .bottomAboveDock: return t("Bottom (Above Dock)", "화면 하단 (독 위)")
        case .bottomEdge: return t("Bottom Edge (Flush)", "화면 최하단 밀착")
        case .topBelowMenuBar: return t("Top (Below Menu Bar)", "화면 상단 (메뉴바 아래)")
        }
    }

    func heightLabel(_ preset: HeightPreset) -> String {
        switch preset {
        case .slim: return t("Slim (30px)", "슬림 (30px)")
        case .standard: return t("Standard · High Legibility (34px)", "기본 · 고가독성 (34px)")
        case .large: return t("Large (42px)", "크게 (42px)")
        }
    }

    func languageLabel(_ lang: TickerLanguage) -> String {
        switch lang {
        case .auto: return t("System Auto", "시스템 자동 감지")
        case .en: return "English"
        case .ko: return "한국어"
        }
    }

    func sourceLabel(_ id: String) -> String {
        switch id {
        case "antigravity": return "Antigravity"
        case "claude": return "Claude Code"
        case "codex": return "Codex"
        case "quota": return t("Remaining Quota (AGY · Codex · Claude)", "잔여 한도 (AGY · Codex · Claude)")
        case "system": return t("Local Mac Resources (CPU · RAM · Battery)", "로컬 Mac 리소스 (CPU · RAM · 배터리)")
        case "custom": return t("Custom Push / Webhook Feed", "외부 Push / Webhook 피드")
        default: return id
        }
    }
}
