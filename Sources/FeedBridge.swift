import Foundation

struct FeedStats {
    let total: Int
    let active: Int
    let approvals: Int
    let alerts: Int

    init(total: Int, active: Int, approvals: Int = 0, alerts: Int) {
        self.total = total
        self.active = active
        self.approvals = approvals
        self.alerts = alerts
    }
}

struct FeedFetchOptions: Equatable {
    let sources: [String]
    let lang: String
    let reasoning: Bool
}

final class FeedBridge {
    private let queue = DispatchQueue(label: "io.github.agentticker.collector", qos: .utility)
    private let stateLock = NSLock()
    private var timer: DispatchSourceTimer?
    private var isFetching = false
    private var isStopped = false
    private var options = FeedFetchOptions(sources: TickerConfig.validSources, lang: "en", reasoning: true)
    private(set) var optionsGeneration: UInt64 = 0
    private var pushPort: Int = 0
    private var pushServerProcess: Process?
    private var activeSubprocess: Process?
    private var activeDataTask: URLSessionDataTask?
    private var lastServerSpawnAt: Date = .distantPast
    private var consecutiveDaemonFailures: Int = 0

    private let httpSession: URLSession = {
        let cfg = URLSessionConfiguration.ephemeral
        cfg.timeoutIntervalForRequest = 4.0
        cfg.timeoutIntervalForResource = 4.5
        cfg.requestCachePolicy = .reloadIgnoringLocalCacheData
        cfg.urlCache = nil
        cfg.httpCookieStorage = nil
        cfg.connectionProxyDictionary = [:]
        return URLSession(configuration: cfg)
    }()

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
        options: FeedFetchOptions,
        pushPort: Int
    ) {
        stop()

        stateLock.lock()
        isStopped = false
        self.options = options
        self.optionsGeneration &+= 1
        self.pushPort = pushPort
        stateLock.unlock()

        let t = DispatchSource.makeTimerSource(queue: queue)
        t.schedule(deadline: .now(), repeating: max(1.5, interval), leeway: .milliseconds(250))
        t.setEventHandler { [weak self] in
            self?.fetchOnce()
        }
        timer = t
        t.resume()
    }

    func updateOptions(_ newOptions: FeedFetchOptions) {
        var taskToCancel: URLSessionDataTask?
        var subToTerminate: Process?

        stateLock.lock()
        let changed = (options != newOptions)
        options = newOptions
        if changed {
            optionsGeneration &+= 1
            taskToCancel = activeDataTask
            activeDataTask = nil
            subToTerminate = activeSubprocess
            activeSubprocess = nil
        }
        stateLock.unlock()

        taskToCancel?.cancel()
        if let sub = subToTerminate, sub.isRunning {
            sub.terminate()
        }
    }

    func currentGeneration() -> UInt64 {
        stateLock.lock()
        defer { stateLock.unlock() }
        return optionsGeneration
    }

    func isGenerationCurrent(_ generation: UInt64) -> Bool {
        stateLock.lock()
        defer { stateLock.unlock() }
        return !isStopped && optionsGeneration == generation
    }

    func refreshNow(options newOptions: FeedFetchOptions? = nil) {
        if let opt = newOptions {
            updateOptions(opt)
        }
        queue.async { [weak self] in
            self?.fetchOnce()
        }
    }

    func stop() {
        timer?.cancel()
        timer = nil

        stateLock.lock()
        isStopped = true
        let task = activeDataTask
        activeDataTask = nil
        let sub = activeSubprocess
        activeSubprocess = nil
        let srv = pushServerProcess
        pushServerProcess = nil
        stateLock.unlock()

        task?.cancel()
        if let sub = sub, sub.isRunning {
            sub.terminate()
        }
        if let srv = srv, srv.isRunning {
            srv.terminate()
        }
    }

    private func snapshotOptionsAndPort() -> (FeedFetchOptions, Int, Bool, UInt64) {
        stateLock.lock()
        defer { stateLock.unlock() }
        return (options, pushPort, isStopped, optionsGeneration)
    }

    /// Ensures the resident localhost collector daemon is running. Returns true if freshly spawned.
    private func ensurePushServerRunning(port: Int, options: FeedFetchOptions) -> Bool {
        guard port > 1024 else { return false }

        stateLock.lock()
        if isStopped {
            stateLock.unlock()
            return false
        }
        if let existing = pushServerProcess, existing.isRunning {
            stateLock.unlock()
            return false
        }
        let now = Date()
        let retryInterval = min(60.0, 5.0 * pow(3.0, Double(min(consecutiveDaemonFailures, 3))))
        if now.timeIntervalSince(lastServerSpawnAt) < retryInterval {
            stateLock.unlock()
            return false
        }
        lastServerSpawnAt = now
        stateLock.unlock()

        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: pythonExecutable)
        let myPID = ProcessInfo.processInfo.processIdentifier
        var args = [collectorScriptPath, "--serve", "\(port)", "--parent-pid", "\(myPID)", "--lang", options.lang]
        if !options.reasoning {
            args.append("--compact")
        }
        proc.arguments = args
        proc.standardOutput = FileHandle.nullDevice
        proc.standardError = FileHandle.nullDevice
        do {
            try proc.run()
            stateLock.lock()
            if isStopped {
                stateLock.unlock()
                if proc.isRunning { proc.terminate() }
                return false
            }
            pushServerProcess = proc
            stateLock.unlock()
            return true
        } catch {
            return false
        }
    }

    private func buildFeedURL(port: Int, options: FeedFetchOptions) -> URL? {
        var comps = URLComponents()
        comps.scheme = "http"
        comps.host = "127.0.0.1"
        comps.port = port
        comps.path = "/api/feed"
        var queryItems: [URLQueryItem] = [
            URLQueryItem(name: "lang", value: options.lang),
            URLQueryItem(name: "compact", value: options.reasoning ? "0" : "1"),
        ]
        if !options.sources.isEmpty {
            queryItems.append(URLQueryItem(name: "sources", value: options.sources.joined(separator: ",")))
        }
        comps.queryItems = queryItems
        return comps.url
    }

    private func fetchViaDaemon(port: Int, options: FeedFetchOptions, allowWarmupRetry: Bool) -> Data? {
        guard let url = buildFeedURL(port: port, options: options) else { return nil }
        let attempts = allowWarmupRetry ? 4 : 1

        for attempt in 0..<attempts {
            let (_, _, stopped, _) = snapshotOptionsAndPort()
            if stopped { return nil }

            var req = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 4.0)
            req.httpMethod = "GET"

            let sem = DispatchSemaphore(value: 0)
            var responseData: Data?
            var statusCode = 0

            let task = httpSession.dataTask(with: req) { data, response, error in
                defer { sem.signal() }
                guard error == nil,
                      let http = response as? HTTPURLResponse else {
                    return
                }
                statusCode = http.statusCode
                if statusCode == 200 {
                    responseData = data
                }
            }

            stateLock.lock()
            if isStopped {
                stateLock.unlock()
                return nil
            }
            activeDataTask = task
            stateLock.unlock()

            task.resume()
            let waitResult = sem.wait(timeout: .now() + 4.5)

            stateLock.lock()
            if activeDataTask === task {
                activeDataTask = nil
            }
            stateLock.unlock()

            if waitResult == .timedOut {
                task.cancel()
                return nil
            }
            if statusCode == 200, let data = responseData, !data.isEmpty {
                return data
            }
            if attempt + 1 < attempts {
                Thread.sleep(forTimeInterval: 0.15)
            }
        }
        return nil
    }

    private func fetchViaSubprocess(options: FeedFetchOptions) -> Data? {
        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: pythonExecutable)
        var args = [collectorScriptPath, "--once", "--lang", options.lang]
        if !options.reasoning {
            args.append("--compact")
        }
        if !options.sources.isEmpty {
            args.append(contentsOf: ["--sources", options.sources.joined(separator: ",")])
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
            stateLock.lock()
            if isStopped {
                stateLock.unlock()
                return nil
            }
            activeSubprocess = proc
            stateLock.unlock()

            try proc.run()
            DispatchQueue.global(qos: .utility).asyncAfter(deadline: .now() + 6.0, execute: watchdog)
            let data = pipe.fileHandleForReading.readDataToEndOfFile()
            proc.waitUntilExit()
            watchdog.cancel()

            stateLock.lock()
            if activeSubprocess === proc {
                activeSubprocess = nil
            }
            stateLock.unlock()

            guard proc.terminationStatus == 0, !data.isEmpty else {
                return nil
            }
            return data
        } catch {
            watchdog.cancel()
            stateLock.lock()
            if activeSubprocess === proc {
                activeSubprocess = nil
            }
            stateLock.unlock()
            return nil
        }
    }

    private func fetchOnce() {
        guard !isFetching else { return }
        isFetching = true
        defer { isFetching = false }

        let (opt, port, stopped, fetchGen) = snapshotOptionsAndPort()
        guard !stopped else { return }

        var data: Data?
        var parsedObj: [String: Any]?
        if port > 1024 {
            let freshlySpawned = ensurePushServerRunning(port: port, options: opt)
            stateLock.lock()
            let daemonAlive = pushServerProcess?.isRunning == true
            let withinWarmup = freshlySpawned || Date().timeIntervalSince(lastServerSpawnAt) < 2.0
            stateLock.unlock()
            if daemonAlive,
               let candidate = fetchViaDaemon(port: port, options: opt, allowWarmupRetry: withinWarmup),
               let obj = try? JSONSerialization.jsonObject(with: candidate) as? [String: Any],
               (obj["apiVersion"] as? Int ?? 0) >= 2 {
                data = candidate
                parsedObj = obj
                stateLock.lock()
                consecutiveDaemonFailures = 0
                stateLock.unlock()
            } else {
                stateLock.lock()
                if (freshlySpawned || !daemonAlive) && optionsGeneration == fetchGen {
                    consecutiveDaemonFailures = min(consecutiveDaemonFailures + 1, 6)
                }
                stateLock.unlock()
            }
        }
        if data == nil {
            guard isGenerationCurrent(fetchGen) else { return }
            if let subData = fetchViaSubprocess(options: opt),
               let obj = try? JSONSerialization.jsonObject(with: subData) as? [String: Any] {
                data = subData
                parsedObj = obj
            }
        }

        // Drop stale in-flight feed if settings changed before completion
        guard isGenerationCurrent(fetchGen),
              let payloadData = data,
              let obj = parsedObj,
              !payloadData.isEmpty,
              let jsonStr = String(data: payloadData, encoding: .utf8)?.trimmingCharacters(in: .whitespacesAndNewlines),
              !jsonStr.isEmpty,
              obj["items"] is [[String: Any]] else {
            return
        }

        var stats = FeedStats(total: 0, active: 0, approvals: 0, alerts: 0)
        if let st = obj["stats"] as? [String: Any] {
            stats = FeedStats(
                total: st["total"] as? Int ?? 0,
                active: st["active"] as? Int ?? 0,
                approvals: st["approvals"] as? Int ?? 0,
                alerts: st["alerts"] as? Int ?? 0
            )
        }

        DispatchQueue.main.async { [weak self] in
            guard let self = self, self.isGenerationCurrent(fetchGen) else { return }
            self.onFeedUpdate?(jsonStr, stats)
        }
    }
}
