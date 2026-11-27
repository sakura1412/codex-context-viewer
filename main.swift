import AppKit
import ApplicationServices
import WebKit

private let codexBundleIDs: Set<String> = ["com.openai.codex"]
private let statisticsTabs = ["context", "quota", "history", "context"]
private let statisticsLabels = ["上下文窗口", "模型额度", "历史用量", "最近回合平均速度"]

private final class StatisticsPanel: NSPanel {
    override var canBecomeKey: Bool { true }
    override var canBecomeMain: Bool { false }
}

private final class Indicator: NSButton {
    var fraction: CGFloat? { didSet { needsDisplay = true } }
    var metric = "—" { didSet { needsDisplay = true } }
    var tint = NSColor.controlAccentColor { didSet { needsDisplay = true } }

    init(label: String, tag: Int, target: AnyObject, action: Selector) {
        super.init(frame: .zero)
        self.tag = tag
        self.target = target
        self.action = action
        title = ""
        isBordered = false
        focusRingType = .none
        setAccessibilityLabel(label)
    }

    required init?(coder: NSCoder) { nil }

    override func draw(_ dirtyRect: NSRect) {
        if tag == 3 {
            let bolt = NSAttributedString(string: "ϟ", attributes: [
                .font: NSFont.systemFont(ofSize: 16, weight: .semibold), .foregroundColor: tint,
            ])
            bolt.draw(at: NSPoint(x: 7, y: (bounds.height - bolt.size().height) / 2))
        } else {
            let ring = NSRect(x: 4, y: bounds.midY - 6.5, width: 13, height: 13)
            let track = NSBezierPath(ovalIn: ring)
            track.lineWidth = 1.7
            NSColor.secondaryLabelColor.withAlphaComponent(0.32).setStroke()
            track.stroke()
            if let fraction, fraction > 0 {
                let fill = NSBezierPath()
                fill.appendArc(withCenter: NSPoint(x: ring.midX, y: ring.midY), radius: ring.width / 2,
                               startAngle: 90, endAngle: 90 - max(0, min(1, fraction)) * 359.999, clockwise: true)
                fill.lineWidth = 1.75
                fill.lineCapStyle = .round
                tint.setStroke()
                fill.stroke()
            }
        }
        let font = NSFont.monospacedDigitSystemFont(ofSize: bounds.width < 58 ? 10 : 11, weight: .medium)
        let value = NSAttributedString(string: metric, attributes: [.font: font, .foregroundColor: NSColor.labelColor])
        value.draw(at: NSPoint(x: 21, y: (bounds.height - value.size().height) / 2))
        setAccessibilityValue(metric)
    }
}

private struct HostWindow {
    let number: Int
    let bounds: NSRect
    let title: String?
    let screen: NSScreen
}

private final class LocalCollector {
    private var worker: Process?
    private var output: Pipe?
    private var requestPipe: Pipe?
    private var buffer = Data()
    private let script: URL
    private let interpreter: URL
    var deliver: (([String: Any]) -> Void)?
    private(set) var inFlight = false

    init(script: URL) {
        self.script = script
        let options = ["/opt/homebrew/bin/python3", "/usr/local/bin/python3", "/usr/bin/python3"]
        let path = options.first { FileManager.default.isExecutableFile(atPath: $0) } ?? options[2]
        interpreter = URL(fileURLWithPath: path)
    }

    func refresh() {
        guard !inFlight else { return }
        if worker?.isRunning != true {
            stop()
            start()
        }
        guard worker?.isRunning == true else { return }
        inFlight = true
        do {
            try requestPipe?.fileHandleForWriting.write(contentsOf: Data([10]))
        } catch {
            stop()
            deliver?(["error": "collector_write"])
        }
    }

    private func start() {
        let pipe = Pipe()
        let request = Pipe()
        let process = Process()
        process.executableURL = interpreter
        process.arguments = [script.path]
        process.standardInput = request
        process.standardOutput = pipe
        process.standardError = FileHandle.nullDevice
        pipe.fileHandleForReading.readabilityHandler = { [weak self] handle in
            let chunk = handle.availableData
            if chunk.isEmpty { handle.readabilityHandler = nil }
            DispatchQueue.main.async {
                guard let self, self.output === pipe else { return }
                if chunk.isEmpty {
                    self.stop()
                    self.deliver?(["error": "collector_exit"])
                } else {
                    self.receive(chunk)
                }
            }
        }
        do {
            try process.run()
            output = pipe
            requestPipe = request
            worker = process
        } catch {
            pipe.fileHandleForReading.readabilityHandler = nil
            deliver?(["error": "collector_start"])
        }
    }

    private func receive(_ chunk: Data) {
        buffer.append(chunk)
        while let newline = buffer.firstIndex(of: 10) {
            let line = Data(buffer[..<newline])
            buffer.removeFirst(buffer.distance(from: buffer.startIndex, to: newline) + 1)
            inFlight = false
            if let object = try? JSONSerialization.jsonObject(with: line) as? [String: Any] {
                deliver?(object)
            }
        }
    }

    func readQuota(binary: String, completion: @escaping ([String: Any]) -> Void) {
        let interpreter = interpreter
        let script = script
        DispatchQueue.global(qos: .utility).async {
            var result: [String: Any] = ["quotaStatus": "账号查询暂不可用，继续显示本地额度快照。"]
            let process = Process()
            let output = Pipe()
            process.executableURL = interpreter
            process.arguments = [script.path, "--quota", binary]
            process.standardOutput = output
            process.standardError = FileHandle.nullDevice
            if (try? process.run()) != nil {
                let bytes = output.fileHandleForReading.readDataToEndOfFile()
                process.waitUntilExit()
                if let parsed = try? JSONSerialization.jsonObject(with: bytes) as? [String: Any] {
                    result = parsed
                }
            }
            let reply = result
            DispatchQueue.main.async { completion(reply) }
        }
    }

    func stop() {
        output?.fileHandleForReading.readabilityHandler = nil
        try? requestPipe?.fileHandleForWriting.close()
        if worker?.isRunning == true { worker?.terminate() }
        worker = nil
        output = nil
        requestPipe = nil
        buffer = Data()
        inFlight = false
    }
}

private final class Meter: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKScriptMessageHandler {
    private let resources = Bundle.main.resourceURL!
    private let defaults = UserDefaults.standard
    private let preview = CommandLine.arguments.contains("--preview")
    private let windowReport = CommandLine.arguments.contains("--window-report")
    private let capsule = StatisticsPanel(contentRect: NSRect(x: 0, y: 0, width: 190, height: 29),
                                          styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
    private let panel = StatisticsPanel(contentRect: NSRect(x: 0, y: 0, width: 637, height: 655),
                                        styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
    private var web: WKWebView!
    private var status: NSStatusItem!
    private var indicators = [Indicator]()
    private var tracker: Timer?
    private var poller: Timer?
    private var outsideClick: Any?
    private var wakeObserver: NSObjectProtocol?
    private lazy var collector = LocalCollector(script: resources.appendingPathComponent("collector.py"))
    private var snapshot: [String: Any]?
    private var liveRates = [[String: Any]]()
    private var quotaStatus: String?
    private var queryingQuota = false
    private var pinned = ""
    private var identified = ""
    private var host: HostWindow?
    private var ready = false
    private var tab = "context"
    private var detached = false
    private var appearance = "system"
    private var palette = "purple"
    private var lastCapsuleWidth: CGFloat = 0

    func applicationDidFinishLaunching(_ notification: Notification) {
        UserDefaults.standard.register(defaults: ["rightInset": 132.0, "appearance": "system", "palette": "purple"])
        appearance = defaults.string(forKey: "appearance") ?? "system"
        palette = defaults.string(forKey: "palette") ?? "purple"
        pinned = defaults.string(forKey: "selectedSession") ?? ""
        configureWindows()
        configureStatus()
        collector.deliver = { [weak self] snapshot in
            self?.snapshot = snapshot
            self?.matchSession()
            self?.update()
        }
        collector.refresh()
        poller = Timer.scheduledTimer(withTimeInterval: 5, repeats: true) { [weak self] _ in
            self?.collector.refresh()
        }
        tracker = Timer.scheduledTimer(withTimeInterval: 0.35, repeats: true) { [weak self] _ in
            self?.trackWindow()
        }
        outsideClick = NSEvent.addGlobalMonitorForEvents(matching: [.leftMouseDown, .rightMouseDown]) { [weak self] _ in
            guard let self, self.panel.isVisible, !self.detached,
                  !self.capsule.frame.contains(NSEvent.mouseLocation) else { return }
            self.closePanel()
        }
        wakeObserver = NSWorkspace.shared.notificationCenter.addObserver(
            forName: NSWorkspace.didActivateApplicationNotification, object: nil, queue: .main
        ) { [weak self] _ in self?.trackWindow() }
        trackWindow()
        if preview { showPanel(tab: "context", detached: true) }
    }

    private func configureWindows() {
        let material = NSVisualEffectView()
        material.material = .titlebar
        material.blendingMode = .behindWindow
        material.state = .active
        material.wantsLayer = true
        material.layer?.cornerRadius = 8
        material.layer?.masksToBounds = true
        material.layer?.borderWidth = 0.65
        material.layer?.borderColor = NSColor.separatorColor.cgColor
        capsule.contentView = material
        capsule.setAccessibilityLabel("Codex 用量快捷入口")
        for (index, label) in statisticsLabels.enumerated() {
            let button = Indicator(label: label, tag: index, target: self, action: #selector(activateIndicator(_:)))
            material.addSubview(button)
            indicators.append(button)
        }

        let config = WKWebViewConfiguration()
        config.websiteDataStore = .nonPersistent()
        config.userContentController.add(self, name: "meter")
        web = WKWebView(frame: .zero, configuration: config)
        web.navigationDelegate = self
        let container = NSView()
        container.wantsLayer = true
        container.layer?.cornerRadius = 14
        container.layer?.masksToBounds = true
        web.translatesAutoresizingMaskIntoConstraints = false
        container.addSubview(web)
        NSLayoutConstraint.activate([
            web.leadingAnchor.constraint(equalTo: container.leadingAnchor),
            web.trailingAnchor.constraint(equalTo: container.trailingAnchor),
            web.topAnchor.constraint(equalTo: container.topAnchor),
            web.bottomAnchor.constraint(equalTo: container.bottomAnchor),
        ])
        panel.contentView = container
        panel.title = "Codex 用量"
        panel.setAccessibilityLabel("Codex 用量面板")
        panel.hasShadow = true
        web.loadFileURL(resources.appendingPathComponent("index.html"), allowingReadAccessTo: resources)

        for window in [capsule, panel] {
            window.level = .floating
            window.isOpaque = false
            window.backgroundColor = .clear
            window.hidesOnDeactivate = false
            window.isReleasedWhenClosed = false
            window.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .ignoresCycle]
        }
        applyAppearance()
        layoutIndicators(width: 190)
    }

    private func layoutIndicators(width: CGFloat) {
        guard lastCapsuleWidth != width else { return }
        lastCapsuleWidth = width
        let showSpeed = width >= 240
        let speedWidth: CGFloat = showSpeed ? 77 : 0
        let column = (width - 8 - speedWidth) / 3
        for (i, indicator) in indicators.enumerated() {
            indicator.isHidden = i == 3 && !showSpeed
            indicator.frame = NSRect(x: CGFloat(i) * column + 4, y: 0,
                                     width: i == 3 ? speedWidth : column, height: 29)
        }
    }

    private func configureStatus() {
        status = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        status.button?.image = NSImage(systemSymbolName: "chart.pie", accessibilityDescription: "Codex 用量")
        status.button?.toolTip = "Codex 用量"
        let menu = NSMenu()
        let open = menu.addItem(withTitle: "打开 Codex 用量", action: #selector(openFromMenu), keyEquivalent: "")
        open.target = self
        let align = menu.addItem(withTitle: "顶栏位置", action: nil, keyEquivalent: "")
        let positions = NSMenu()
        for (title, inset) in [("靠右", 12), ("右侧 · 留出工具按钮", 132), ("再向左", 226), ("隐藏顶栏入口", -1)] {
            let item = positions.addItem(withTitle: title, action: #selector(moveCapsule(_:)), keyEquivalent: "")
            item.tag = inset
            item.target = self
        }
        align.submenu = positions
        menu.addItem(.separator())
        let quit = menu.addItem(withTitle: "退出用量查看器", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        quit.target = NSApp
        status.menu = menu
        refreshPositionMenu()
    }

    private func refreshPositionMenu() {
        for item in status.menu?.items.first(where: { $0.submenu != nil })?.submenu?.items ?? [] {
            item.state = item.tag == defaults.integer(forKey: "rightInset") ? .on : .off
        }
    }

    @objc private func moveCapsule(_ item: NSMenuItem) {
        defaults.set(item.tag, forKey: "rightInset")
        refreshPositionMenu()
        trackWindow()
    }

    @objc private func openFromMenu() {
        showPanel(tab: tab, detached: host == nil || !capsule.isVisible)
    }

    @objc private func activateIndicator(_ sender: NSButton) {
        let selected = statisticsTabs[sender.tag]
        if panel.isVisible && tab == selected && !detached {
            closePanel()
        } else {
            showPanel(tab: selected, detached: false)
        }
    }

    private func showPanel(tab: String, detached: Bool) {
        self.tab = tab
        self.detached = detached
        placePanel()
        panel.orderFrontRegardless()
        panel.makeKey()
        panel.makeFirstResponder(web)
        if ready { callWeb("window.showMeterTab", arguments: [tab]) }
        collector.refresh()
    }

    private func closePanel() {
        panel.orderOut(nil)
        detached = false
    }

    private func placePanel() {
        guard let screen = (detached ? NSScreen.main : host?.screen) ?? NSScreen.main else { return }
        let visible = screen.visibleFrame.insetBy(dx: 7, dy: 7)
        let width = min(637, visible.width)
        let maxTop = detached ? visible.maxY : min(visible.maxY, capsule.frame.minY - 6)
        let height = max(0, min(655, maxTop - visible.minY))
        let right = detached ? visible.maxX : capsule.frame.maxX
        let x = max(visible.minX, min(right - width, visible.maxX - width))
        panel.setFrame(NSRect(x: x, y: maxTop - height, width: width, height: height), display: true)
    }

    private func trackWindow() {
        let old = host
        host = activeHostWindow()
        if windowReport, old?.number != host?.number || old?.bounds != host?.bounds {
            let report = host.map { "window \($0.number) bounds \($0.bounds)" } ?? "no foreground Codex window"
            NSLog("Codex Context Viewer: %@", report)
        }
        let inset = defaults.double(forKey: "rightInset")
        guard let host, inset >= 0 else {
            if capsule.isVisible { capsule.orderOut(nil) }
            if panel.isVisible && !detached { closePanel() }
            if old != nil { matchSession(); update() }
            return
        }
        let width: CGFloat = host.bounds.width < 700 ? 172 : 270
        let right = host.bounds.maxX - min(inset, max(12, host.bounds.width - width - 45))
        let position = NSPoint(x: right - width, y: host.bounds.maxY - 37)
        let target = NSRect(origin: position, size: NSSize(width: width, height: 29))
        if target != capsule.frame {
            capsule.setFrame(target, display: true)
            layoutIndicators(width: width)
            if panel.isVisible && !detached { placePanel() }
            update()
        }
        if !capsule.isVisible { capsule.orderFrontRegardless() }
        if old?.number != host.number || old?.title != host.title { matchSession(); update() }
    }

    private func activeHostWindow() -> HostWindow? {
        guard let current = NSWorkspace.shared.frontmostApplication,
              let id = current.bundleIdentifier, codexBundleIDs.contains(id),
              let height = NSScreen.screens.first?.frame.maxY,
              let entries = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements],
                                                        kCGNullWindowID) as? [[String: Any]] else { return nil }
        let windows = entries.compactMap { entry -> HostWindow? in
            guard entry[kCGWindowOwnerPID as String] as? pid_t == current.processIdentifier,
                  entry[kCGWindowLayer as String] as? Int == 0,
                  let number = entry[kCGWindowNumber as String] as? Int,
                  let raw = entry[kCGWindowBounds as String] as? [String: CGFloat],
                  let x = raw["X"], let y = raw["Y"], let width = raw["Width"], let size = raw["Height"],
                  width >= 350, size >= 230 else { return nil }
            let bounds = NSRect(x: x, y: height - y - size, width: width, height: size)
            let screen = NSScreen.screens.first { $0.frame.contains(NSPoint(x: bounds.maxX - 10, y: bounds.maxY - 18)) }
                ?? NSScreen.screens.first { $0.frame.intersects(bounds) }
            guard let screen else { return nil }
            return HostWindow(number: number, bounds: bounds, title: entry[kCGWindowName as String] as? String, screen: screen)
        }
        return windows.first
    }

    private var sessions: [[String: Any]] {
        snapshot?["sessions"] as? [[String: Any]] ?? []
    }

    private func matchSession() {
        identified = ""
        guard let host else { return }
        let titles = [host.title, accessibilityTitle()].compactMap { $0 }
        guard !titles.isEmpty else { return }
        let matches = sessions.filter { session in
            guard session["source"] as? String == "desktop", let name = session["title"] as? String else { return false }
            return titles.contains { title in
                name == title || title.hasPrefix(name + " — ") || title.hasSuffix(" — " + name)
            }
        }
        if matches.count == 1 { identified = matches.first?["id"] as? String ?? "" }
    }

    private func accessibilityTitle() -> String? {
        guard AXIsProcessTrusted(),
              let process = NSWorkspace.shared.frontmostApplication?.processIdentifier else { return nil }
        let app = AXUIElementCreateApplication(process)
        AXUIElementSetMessagingTimeout(app, 0.20)
        var window: CFTypeRef?
        guard AXUIElementCopyAttributeValue(app, kAXFocusedWindowAttribute as CFString, &window) == .success,
              let window, CFGetTypeID(window) == AXUIElementGetTypeID() else { return nil }
        let element = unsafeBitCast(window, to: AXUIElement.self)
        var value: CFTypeRef?
        AXUIElementCopyAttributeValue(element, kAXTitleAttribute as CFString, &value)
        return value as? String
    }

    private var selected: [String: Any]? {
        let id = pinned.isEmpty ? identified : pinned
        return sessions.first { $0["id"] as? String == id }
            ?? sessions.first { $0["source"] as? String == "desktop" } ?? sessions.first
    }

    private func rates(_ snapshot: [String: Any]) -> [[String: Any]] {
        let records = (snapshot["rates"] as? [[String: Any]] ?? []) + liveRates
        var latest = [String: [String: Any]]()
        for record in records {
            guard let key = record["id"] as? String, let at = record["at"] as? Double else { continue }
            if at >= (latest[key]?["at"] as? Double ?? 0) { latest[key] = record }
        }
        let keys = latest.keys.sorted { ($0 == "codex" ? "" : $0) < ($1 == "codex" ? "" : $1) }
        return keys.compactMap { latest[$0] }
    }

    private func update() {
        guard var snapshot else { return }
        let rates = rates(snapshot)
        snapshot["rates"] = rates
        if let quotaStatus { snapshot["quotaStatus"] = quotaStatus }
        updateIndicators(snapshot: snapshot, rates: rates)
        if ready { callWeb("window.updateMeter", arguments: [snapshot, pinned, identified]) }
    }

    private func updateIndicators(snapshot: [String: Any], rates: [[String: Any]]) {
        let context = selected?["context"] as? [String: Any]
        let used = context?["used"] as? Double
        let limit = context?["max"] as? Double
        let contextRatio = limit.flatMap { max in used.map { max > 0 ? $0 / max : 0 } }
        let pool = rates.first?["windows"] as? [[String: Any]] ?? []
        let now = Date().timeIntervalSince1970
        let left = pool.compactMap { window -> Double? in
            let reset = (window["resets_at"] ?? window["resetsAt"]) as? Double
            if let reset, reset <= now { return nil }
            return ((window["used_percent"] ?? window["usedPercent"]) as? Double)
                .map { max(0, min(100, 100 - $0)) }
        }.min()
        let days = snapshot["days"] as? [String: [String: [String: Any]]] ?? [:]
        let day = (snapshot["today"] as? String).flatMap { days[$0] } ?? [:]
        let today = day.values.reduce(0.0) { sum, item in
            sum + ((item["usage"] as? [Double])?.last ?? 0)
        }
        let desktopLabel = pinned.isEmpty && identified.isEmpty ? "最近有记录的会话" : "所选会话"
        indicators[0].fraction = contextRatio.map { CGFloat($0) }
        indicators[0].metric = contextRatio.map { "\(Int(($0 * 100).rounded()))%" } ?? "—"
        indicators[0].tint = (contextRatio ?? 0) >= 0.8 ? .systemOrange : .systemBlue
        let speed = (selected?["timing"] as? [String: Any])?["speed"] as? Double
        let speedText = speed.map { " · " + String(format: "%.1f tok/s", $0) } ?? ""
        indicators[0].toolTip = contextRatio.map { _ in
            "\(desktopLabel) · 上下文 \(format(used ?? 0)) / \(format(limit ?? 0))\(speedText)"
        } ?? "上下文窗口"
        indicators[1].fraction = left.map { CGFloat($0 / 100) }
        indicators[1].metric = left.map { "\(Int($0.rounded()))%" } ?? "—"
        indicators[1].tint = (left ?? 100) <= 15 ? .systemOrange : .systemGreen
        indicators[1].toolTip = left.map { "已记录的额度窗口中最低剩余 \(Int($0.rounded()))%" } ?? "模型额度"
        indicators[2].fraction = today > 0 ? 1 : nil
        indicators[2].metric = format(today)
        indicators[2].tint = .systemPurple
        indicators[2].toolTip = "今日 Token 用量 · \(format(today))"
        indicators[3].metric = speed.map { "\(Int($0.rounded())) t/s" } ?? "—"
        indicators[3].tint = .systemOrange
        indicators[3].toolTip = speed.map { "最近回合平均速度 · " + String(format: "%.1f tok/s", $0) }
            ?? "最近回合平均速度"
    }

    private func format(_ number: Double) -> String {
        for (limit, suffix) in [(1e12, "T"), (1e9, "B"), (1e6, "M"), (1e3, "K")] where number >= limit {
            return String(format: "%.1f%@", number / limit, suffix)
        }
        return String(format: "%.0f", number)
    }

    private func callWeb(_ function: String, arguments: [Any]) {
        guard let json = try? JSONSerialization.data(withJSONObject: arguments),
              let text = String(data: json, encoding: .utf8) else { return }
        web.evaluateJavaScript("\(function)(...\(text))", completionHandler: nil)
    }

    private func applyAppearance() {
        let display: NSAppearance?
        switch appearance {
        case "dark": display = NSAppearance(named: .darkAqua)
        case "light": display = NSAppearance(named: .aqua)
        default: display = nil
        }
        capsule.appearance = display
        panel.appearance = display
        if ready {
            callWeb("window.setMeterPreferences",
                    arguments: [appearance, palette, defaults.string(forKey: "subscription") ?? ""])
        }
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        ready = true
        applyAppearance()
        callWeb("window.showMeterTab", arguments: [tab])
        update()
    }

    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        guard message.frameInfo.isMainFrame, let body = message.body as? [String: Any] else { return }
        let value = body["value"] as? String ?? ""
        switch body["method"] as? String {
        case "close": closePanel()
        case "refresh": collector.refresh()
        case "session":
            pinned = value
            defaults.set(value, forKey: "selectedSession")
            update()
        case "appearance":
            guard ["light", "dark", "system"].contains(value) else { return }
            appearance = value
            defaults.set(value, forKey: "appearance")
            applyAppearance()
        case "palette":
            guard ["purple", "blue", "green", "orange"].contains(value) else { return }
            palette = value
            defaults.set(value, forKey: "palette")
        case "subscription":
            if value.isEmpty || Double(value).map({ (0...1_000_000).contains($0) }) == true {
                defaults.set(value, forKey: "subscription")
            }
        case "quota": queryQuota()
        default: break
        }
    }

    private func queryQuota() {
        guard !queryingQuota else { return }
        queryingQuota = true
        quotaStatus = "正在查询账号额度…"
        let bundled = NSWorkspace.shared.urlForApplication(withBundleIdentifier: "com.openai.codex")
            ?? URL(fileURLWithPath: "/Applications/ChatGPT.app")
        let bundledCLI = bundled.appendingPathComponent("Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex").path
        let candidates = [bundledCLI, "/opt/homebrew/bin/codex", "/usr/local/bin/codex",
                          NSHomeDirectory() + "/.local/bin/codex"]
        let binary = candidates.first { FileManager.default.isExecutableFile(atPath: $0) } ?? bundledCLI
        collector.readQuota(binary: binary) { [weak self] result in
            guard let self else { return }
            if let rates = result["rates"] as? [[String: Any]] { self.liveRates = rates }
            self.quotaStatus = result["quotaStatus"] as? String
            self.queryingQuota = false
            self.update()
        }
    }

    func applicationWillTerminate(_ notification: Notification) {
        collector.stop()
        tracker?.invalidate()
        poller?.invalidate()
        if let outsideClick { NSEvent.removeMonitor(outsideClick) }
        if let wakeObserver { NSWorkspace.shared.notificationCenter.removeObserver(wakeObserver) }
    }
}

let application = NSApplication.shared
private let meter = Meter()
application.setActivationPolicy(.accessory)
application.delegate = meter
application.run()
