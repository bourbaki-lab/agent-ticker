import Foundation

struct FeedStats {
    let total: Int
    let active: Int
    let alerts: Int
}

final class FeedBridge {
    private let queue = DispatchQueue(label: "io.github.agentticker.collector", qos: .utility)
    private var timer: DispatchSourceTimer?
    private var isFetching = false
    private var pushServerProcess: Process?

    var onFeedUpdate: ((String, FeedStats) -> Void)?

    private var collectorScriptPath: String {
        if let res = Bundle.main.resourceURL?.appendingPathComponent("collector.py").path,
           FileManager.default.fileExists(atPath: res) {
            return res
        }
        let cwdPath = URL(fileURLWithPath: FileManager.default.currentDirectoryPath)
            .appendingPathComponent("Resources/collector.py").path
        return cwdPath
    }

    private var pythonExecutable: String {
        for path in ["/opt/homebrew/bin/python3", "/usr/local/bin/python3", "/usr/bin/python3"] {
            if FileManager.default.isExecutableFile(atPath: path) {
                return path
            }
        }
        return "/usr/bin/python3"
    }

    func start(
        interval: Double,
        enabledSources: @escaping () -> [String],
        languageProvider: @escaping () -> String,
        reasoningProvider: @escaping () -> Bool,
        pushPort: Int
    ) {
        stop()
        startPushServer(port: pushPort, lang: languageProvider(), reasoning: reasoningProvider())

        let t = DispatchSource.makeTimerSource(queue: queue)
        t.schedule(deadline: .now(), repeating: max(1.5, interval), leeway: .milliseconds(250))
        t.setEventHandler { [weak self] in
            self?.fetchOnce(sources: enabledSources(), lang: languageProvider(), reasoning: reasoningProvider())
        }
        timer = t
        t.resume()
    }

    func refreshNow(sources: [String], lang: String, reasoning: Bool) {
        queue.async { [weak self] in
            self?.fetchOnce(sources: sources, lang: lang, reasoning: reasoning)
        }
    }

    func stop() {
        timer?.cancel()
        timer = nil
        if let proc = pushServerProcess, proc.isRunning {
            proc.terminate()
        }
        pushServerProcess = nil
    }

    private func startPushServer(port: Int, lang: String, reasoning: Bool) {
        guard port > 1024 else { return }
        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: pythonExecutable)
        let myPID = ProcessInfo.processInfo.processIdentifier
        var args = [collectorScriptPath, "--serve", "\(port)", "--parent-pid", "\(myPID)", "--lang", lang]
        if !reasoning {
            args.append("--compact")
        }
        proc.arguments = args
        proc.standardOutput = FileHandle.nullDevice
        proc.standardError = FileHandle.nullDevice
        do {
            try proc.run()
            pushServerProcess = proc
        } catch {
            pushServerProcess = nil
        }
    }

    private func fetchOnce(sources: [String], lang: String, reasoning: Bool) {
        guard !isFetching else { return }
        isFetching = true
        defer { isFetching = false }

        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: pythonExecutable)
        var args = [collectorScriptPath, "--once", "--lang", lang]
        if !reasoning {
            args.append("--compact")
        }
        if !sources.isEmpty {
            args.append(contentsOf: ["--sources", sources.joined(separator: ",")])
        }
        proc.arguments = args

        let pipe = Pipe()
        proc.standardOutput = pipe
        proc.standardError = FileHandle.nullDevice

        let watchdog = DispatchWorkItem {
            if proc.isRunning {
                proc.terminate()
            }
        }

        do {
            try proc.run()
            DispatchQueue.global(qos: .utility).asyncAfter(deadline: .now() + 6.0, execute: watchdog)
            let data = pipe.fileHandleForReading.readDataToEndOfFile()
            proc.waitUntilExit()
            watchdog.cancel()
            guard proc.terminationStatus == 0,
                  !data.isEmpty,
                  let jsonStr = String(data: data, encoding: .utf8)?.trimmingCharacters(in: .whitespacesAndNewlines),
                  !jsonStr.isEmpty else {
                return
            }

            var stats = FeedStats(total: 0, active: 0, alerts: 0)
            if let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
               let st = obj["stats"] as? [String: Any] {
                stats = FeedStats(
                    total: st["total"] as? Int ?? 0,
                    active: st["active"] as? Int ?? 0,
                    alerts: st["alerts"] as? Int ?? 0
                )
            }

            DispatchQueue.main.async { [weak self] in
                self?.onFeedUpdate?(jsonStr, stats)
            }
        } catch {
            watchdog.cancel()
            return
        }
    }
}
