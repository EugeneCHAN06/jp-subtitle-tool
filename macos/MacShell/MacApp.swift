import Cocoa
import WebKit
import Darwin

// MARK: - Utilities

private func jsonSerialize(_ obj: Any) -> String {
    guard JSONSerialization.isValidJSONObject(obj),
          let data = try? JSONSerialization.data(withJSONObject: obj, options: []),
          let str = String(data: data, encoding: .utf8) else {
        return "null"
    }
    return str
}

private func isPortFree(_ port: Int) -> Bool {
    let fd = socket(AF_INET, SOCK_STREAM, 0)
    guard fd >= 0 else { return false }
    defer { close(fd) }
    var addr = sockaddr_in()
    addr.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
    addr.sin_family = sa_family_t(AF_INET)
    addr.sin_port = in_port_t(port).bigEndian
    addr.sin_addr = in_addr(s_addr: INADDR_ANY)
    let ok = withUnsafePointer(to: &addr) {
        $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
            bind(fd, $0, socklen_t(MemoryLayout<sockaddr_in>.size)) == 0
        }
    }
    return ok
}

private func findFreePort(preferred: [Int]) -> Int {
    for p in preferred {
        if isPortFree(p) { return p }
    }
    return 8768
}

// MARK: - Native Floating Subtitle Overlay (Always-On-Top Transparent NSPanel)

struct SubtitleLine {
    var jp: String = ""
    var zh: String = ""
    var rom: String = ""

    var isEmpty: Bool {
        jp.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty &&
        zh.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty &&
        rom.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }
}

struct SubtitleStyle {
    var size: CGFloat = 24
    var mode: String = "both"      // "both" | "jp" | "zh"
    var bg: String = "none"        // "none" | "dark" | "light"
    var align: String = "center"   // "center" | "left" | "right"
    var maxWidth: CGFloat = 920
}

final class SubtitleCanvasView: NSView {
    var line = SubtitleLine() { didSet { needsDisplay = true } }
    var style = SubtitleStyle() { didSet { needsDisplay = true } }
    var isHovering = false { didSet { needsDisplay = true } }

    private var trackingArea: NSTrackingArea?

    override var isFlipped: Bool { true }

    override func updateTrackingAreas() {
        super.updateTrackingAreas()
        if let ta = trackingArea { removeTrackingArea(ta) }
        let ta = NSTrackingArea(
            rect: bounds,
            options: [.mouseEnteredAndExited, .activeAlways, .inVisibleRect],
            owner: self,
            userInfo: nil
        )
        addTrackingArea(ta)
        trackingArea = ta
    }

    override func mouseEntered(with event: NSEvent) { isHovering = true }
    override func mouseExited(with event: NSEvent) { isHovering = false }

    func renderedLines() -> [(text: String, fontSize: CGFloat, weight: NSFont.Weight, isSecondary: Bool)] {
        var out: [(String, CGFloat, NSFont.Weight, Bool)] = []
        let sz = max(12, min(72, style.size))
        let jp = line.jp.trimmingCharacters(in: .whitespacesAndNewlines)
        let zh = line.zh.trimmingCharacters(in: .whitespacesAndNewlines)
        let rom = line.rom.trimmingCharacters(in: .whitespacesAndNewlines)

        switch style.mode {
        case "jp":
            if !jp.isEmpty { out.append((jp, sz, .semibold, false)) }
            else if !zh.isEmpty { out.append((zh, sz, .semibold, false)) }
            if !rom.isEmpty { out.append((rom, max(12, sz * 0.68), .regular, true)) }
        case "zh":
            if !zh.isEmpty { out.append((zh, sz, .semibold, false)) }
            else if !jp.isEmpty { out.append((jp, sz, .semibold, false)) }
        default: // "both"
            if !zh.isEmpty { out.append((zh, sz, .semibold, false)) }
            if !jp.isEmpty {
                out.append((jp, zh.isEmpty ? sz : max(13, sz * 0.78), zh.isEmpty ? .semibold : .medium, !zh.isEmpty))
            }
            if !rom.isEmpty { out.append((rom, max(11, sz * 0.62), .regular, true)) }
        }
        return out
    }

    private func makeFont(size: CGFloat, weight: NSFont.Weight) -> NSFont {
        let name: String
        switch weight {
        case .semibold, .bold: name = "PingFangSC-Semibold"
        case .medium: name = "PingFangSC-Medium"
        default: name = "PingFangSC-Regular"
        }
        return NSFont(name: name, size: size) ?? NSFont.systemFont(ofSize: size, weight: weight)
    }

    private func makeParagraph() -> NSParagraphStyle {
        let p = NSMutableParagraphStyle()
        switch style.align {
        case "left": p.alignment = .left
        case "right": p.alignment = .right
        default: p.alignment = .center
        }
        p.lineBreakMode = .byWordWrapping
        p.lineSpacing = 3
        return p
    }

    func computePreferredSize(maxWidth limit: CGFloat) -> NSSize {
        let safeLimit = max(320, limit)
        let items = renderedLines()
        if items.isEmpty { return NSSize(width: 420, height: 64) }
        let padX: CGFloat = 24
        let padY: CGFloat = 14
        let innerMax = max(240, safeLimit - padX * 2)
        let para = makeParagraph()
        var maxW: CGFloat = 0
        var totalH: CGFloat = 0
        let gap: CGFloat = 6

        for (idx, item) in items.enumerated() {
            let font = makeFont(size: item.fontSize, weight: item.weight)
            let attrs: [NSAttributedString.Key: Any] = [.font: font, .paragraphStyle: para]
            let ns = item.text as NSString
            let rect = ns.boundingRect(
                with: NSSize(width: innerMax, height: 1200),
                options: [.usesLineFragmentOrigin, .usesFontLeading],
                attributes: attrs
            )
            maxW = max(maxW, ceil(rect.width))
            totalH += ceil(rect.height)
            if idx < items.count - 1 { totalH += gap }
        }
        let w = min(safeLimit, max(280, maxW + padX * 2 + 12))
        let h = max(56, totalH + padY * 2 + 6)
        return NSSize(width: w, height: h)
    }

    override func draw(_ dirtyRect: NSRect) {
        NSColor.clear.setFill()
        dirtyRect.fill()

        let items = renderedLines()
        if items.isEmpty { return }

        let bgRect = bounds.insetBy(dx: 2, dy: 2)
        let radius: CGFloat = 14
        if style.bg == "dark" {
            NSColor(calibratedRed: 0.08, green: 0.08, blue: 0.11, alpha: 0.76).setFill()
            NSBezierPath(roundedRect: bgRect, xRadius: radius, yRadius: radius).fill()
            NSColor(white: 1.0, alpha: 0.12).setStroke()
            let bp = NSBezierPath(roundedRect: bgRect, xRadius: radius, yRadius: radius)
            bp.lineWidth = 1
            bp.stroke()
        } else if style.bg == "light" {
            NSColor(calibratedWhite: 0.98, alpha: 0.86).setFill()
            NSBezierPath(roundedRect: bgRect, xRadius: radius, yRadius: radius).fill()
            NSColor(white: 0.0, alpha: 0.10).setStroke()
            let bp = NSBezierPath(roundedRect: bgRect, xRadius: radius, yRadius: radius)
            bp.lineWidth = 1
            bp.stroke()
        } else if isHovering {
            NSColor(calibratedWhite: 0.10, alpha: 0.24).setFill()
            NSBezierPath(roundedRect: bgRect, xRadius: radius, yRadius: radius).fill()
        }

        let padX: CGFloat = 24
        let padY: CGFloat = 14
        let innerW = max(120, bounds.width - padX * 2)
        let para = makeParagraph()
        let gap: CGFloat = 6

        let isLightBg = (style.bg == "light")
        let primaryFill = isLightBg
            ? NSColor(calibratedWhite: 0.08, alpha: 1.0)
            : NSColor(calibratedWhite: 1.0, alpha: 1.0)
        let secondaryFill = isLightBg
            ? NSColor(calibratedWhite: 0.22, alpha: 0.95)
            : NSColor(calibratedRed: 0.93, green: 0.95, blue: 1.0, alpha: 0.96)
        let outlineColor = isLightBg
            ? NSColor(calibratedWhite: 1.0, alpha: 0.85)
            : NSColor(calibratedWhite: 0.0, alpha: 0.92)

        var y: CGFloat = padY
        let offsets: [(CGFloat, CGFloat)] = [
            (-1.6, 0), (1.6, 0), (0, -1.6), (0, 1.6),
            (-1.2, -1.2), (1.2, -1.2), (-1.2, 1.2), (1.2, 1.2),
            (0, 2.2)
        ]

        for item in items {
            let font = makeFont(size: item.fontSize, weight: item.weight)
            let ns = item.text as NSString
            let measureAttrs: [NSAttributedString.Key: Any] = [.font: font, .paragraphStyle: para]
            let box = ns.boundingRect(
                with: NSSize(width: innerW, height: 1200),
                options: [.usesLineFragmentOrigin, .usesFontLeading],
                attributes: measureAttrs
            )
            let drawRect = NSRect(x: padX, y: y, width: innerW, height: ceil(box.height) + 4)

            if !isLightBg {
                let outlineAttrs: [NSAttributedString.Key: Any] = [
                    .font: font,
                    .paragraphStyle: para,
                    .foregroundColor: outlineColor
                ]
                for (dx, dy) in offsets {
                    ns.draw(with: drawRect.offsetBy(dx: dx, dy: dy),
                            options: [.usesLineFragmentOrigin, .usesFontLeading],
                            attributes: outlineAttrs)
                }
            }

            let fillAttrs: [NSAttributedString.Key: Any] = [
                .font: font,
                .paragraphStyle: para,
                .foregroundColor: item.isSecondary ? secondaryFill : primaryFill
            ]
            ns.draw(with: drawRect,
                    options: [.usesLineFragmentOrigin, .usesFontLeading],
                    attributes: fillAttrs)

            y += ceil(box.height) + gap
        }
    }
}

final class FloatingSubtitlePanel: NSPanel {
    let canvas = SubtitleCanvasView()
    private var defaultPos = "bottom"
    private var customOrigin: NSPoint?
    private var lockedClickThrough = false

    private static var posFileURL: URL {
        FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent(".subtitle_tool/overlay_pos.json")
    }

    init() {
        super.init(
            contentRect: NSRect(x: 200, y: 100, width: 720, height: 96),
            styleMask: [.borderless, .nonactivatingPanel],
            backing: .buffered,
            defer: false
        )
        level = .statusBar
        collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .ignoresCycle]
        isOpaque = false
        backgroundColor = .clear
        hasShadow = false
        hidesOnDeactivate = false
        isMovableByWindowBackground = true
        ignoresMouseEvents = false

        canvas.frame = contentView?.bounds ?? frame
        canvas.autoresizingMask = [.width, .height]
        contentView = canvas

        loadSavedPosition()
        reposition(keepCenter: false)
    }

    override var canBecomeKey: Bool { false }
    override var canBecomeMain: Bool { false }

    var isLocked: Bool { lockedClickThrough }

    func setLocked(_ locked: Bool) {
        lockedClickThrough = locked
        ignoresMouseEvents = locked
    }

    override func mouseUp(with event: NSEvent) {
        super.mouseUp(with: event)
        customOrigin = frame.origin
        savePosition(frame.origin)
    }

    private func loadSavedPosition() {
        guard let data = try? Data(contentsOf: Self.posFileURL),
              let dict = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let x = dict["x"] as? Double,
              let y = dict["y"] as? Double else { return }
        customOrigin = NSPoint(x: x, y: y)
    }

    private func savePosition(_ pt: NSPoint) {
        let dir = Self.posFileURL.deletingLastPathComponent()
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        let dict: [String: Any] = ["x": Int(pt.x), "y": Int(pt.y)]
        if let data = try? JSONSerialization.data(withJSONObject: dict) {
            try? data.write(to: Self.posFileURL)
        }
    }

    private func clearSavedPosition() {
        try? FileManager.default.removeItem(at: Self.posFileURL)
    }

    func push(lineDict: [String: Any]?) {
        guard let d = lineDict else {
            canvas.line = SubtitleLine()
            orderOut(nil)
            return
        }
        let line = SubtitleLine(
            jp: (d["jp"] as? String) ?? "",
            zh: (d["zh"] as? String) ?? "",
            rom: (d["rom"] as? String) ?? ""
        )
        canvas.line = line
        if line.isEmpty {
            orderOut(nil)
            return
        }
        reposition(keepCenter: customOrigin != nil)
        orderFrontRegardless()
    }

    func updateStyle(_ dict: [String: Any]) {
        if let sz = dict["size"] as? Double { canvas.style.size = CGFloat(sz) }
        else if let sz = dict["size"] as? Int { canvas.style.size = CGFloat(sz) }
        if let mode = dict["mode"] as? String { canvas.style.mode = mode }
        if let bg = dict["bg"] as? String { canvas.style.bg = bg }
        if let align = dict["align"] as? String { canvas.style.align = align }
        if let pos = dict["pos"] as? String, (pos == "top" || pos == "bottom") {
            defaultPos = pos
        }
        // 前端传 max_width: 0 表示「由原生侧按屏幕宽度自动决定」，不能把宽度设成 0
        if let mw = dict["max_width"] as? Double {
            canvas.style.maxWidth = mw >= 240 ? CGFloat(mw) : 0
        } else if let mw = dict["max_width"] as? Int {
            canvas.style.maxWidth = mw >= 240 ? CGFloat(mw) : 0
        }
        reposition(keepCenter: customOrigin != nil)
        canvas.needsDisplay = true
    }

    func place(pos: String?, x: Int?, y: Int?) {
        if let x = x, let y = y {
            let pt = NSPoint(x: CGFloat(x), y: CGFloat(y))
            customOrigin = pt
            savePosition(pt)
            reposition(keepCenter: false)
            return
        }
        if let pos = pos, !pos.isEmpty {
            defaultPos = pos
            customOrigin = nil
            clearSavedPosition()
            reposition(keepCenter: false)
        }
    }

    func showOverlay() {
        if !canvas.line.isEmpty {
            reposition(keepCenter: customOrigin != nil)
            orderFrontRegardless()
        }
    }

    func hideOverlay() {
        orderOut(nil)
    }

    func statusDict() -> [String: Any] {
        return [
            "ok": true,
            "available": true,
            "visible": isVisible,
            "locked": lockedClickThrough,
            "width": Int(frame.width),
            "height": Int(frame.height),
            "x": Int(frame.origin.x),
            "y": Int(frame.origin.y)
        ]
    }

    private func reposition(keepCenter: Bool) {
        let scr = (NSScreen.main ?? NSScreen.screens.first)?.visibleFrame
            ?? NSRect(x: 0, y: 0, width: 1440, height: 900)
        let configuredMax = canvas.style.maxWidth
        let maxW = configuredMax >= 240
            ? min(configuredMax, scr.width - 48)
            : min(1080, scr.width - 64)
        let pref = canvas.computePreferredSize(maxWidth: maxW)

        var origin: NSPoint
        if let saved = customOrigin {
            if keepCenter {
                let oldCenterX = frame.midX
                let clampedX = max(scr.minX + 12, min(scr.maxX - pref.width - 12, oldCenterX - pref.width / 2))
                let clampedY = max(scr.minY + 12, min(scr.maxY - pref.height - 12, saved.y))
                origin = NSPoint(x: clampedX, y: clampedY)
            } else {
                let clampedX = max(scr.minX + 12, min(scr.maxX - pref.width - 12, saved.x))
                let clampedY = max(scr.minY + 12, min(scr.maxY - pref.height - 12, saved.y))
                origin = NSPoint(x: clampedX, y: clampedY)
            }
        } else {
            let x = scr.minX + (scr.width - pref.width) / 2
            let y: CGFloat
            if defaultPos == "top" {
                y = scr.maxY - pref.height - 44
            } else {
                y = scr.minY + 54
            }
            origin = NSPoint(x: x, y: y)
        }
        setFrame(NSRect(origin: origin, size: pref), display: true)
    }
}

// MARK: - Local HTTP Overlay Server (for overlay_host.py & Browser Clients)

final class LocalOverlayHTTPServer {
    private var listenFD: Int32 = -1
    private var running = false
    private let queue = DispatchQueue(label: "overlay.http.server", attributes: .concurrent)
    let port: Int
    private weak var overlay: FloatingSubtitlePanel?

    init(overlay: FloatingSubtitlePanel) {
        self.overlay = overlay
        self.port = findFreePort(preferred: Array(18756...18790))
    }

    var baseURL: String { "http://127.0.0.1:\(port)" }

    func start() {
        let fd = socket(AF_INET, SOCK_STREAM, 0)
        guard fd >= 0 else { return }
        var yes: Int32 = 1
        setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &yes, socklen_t(MemoryLayout<Int32>.size))

        var addr = sockaddr_in()
        addr.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
        addr.sin_family = sa_family_t(AF_INET)
        addr.sin_port = in_port_t(port).bigEndian
        addr.sin_addr = in_addr(s_addr: inet_addr("127.0.0.1"))

        let bound = withUnsafePointer(to: &addr) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                bind(fd, $0, socklen_t(MemoryLayout<sockaddr_in>.size)) == 0
            }
        }
        guard bound, listen(fd, 16) == 0 else {
            close(fd)
            return
        }
        listenFD = fd
        running = true

        queue.async { [weak self] in
            while let self = self, self.running {
                var caddr = sockaddr()
                var clen = socklen_t(MemoryLayout<sockaddr>.size)
                let cfd = accept(self.listenFD, &caddr, &clen)
                if cfd < 0 { continue }
                self.queue.async { self.handleClient(cfd) }
            }
        }
    }

    func stop() {
        running = false
        if listenFD >= 0 {
            close(listenFD)
            listenFD = -1
        }
    }

    private func handleClient(_ fd: Int32) {
        defer { close(fd) }
        var tv = timeval(tv_sec: 2, tv_usec: 0)
        setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &tv, socklen_t(MemoryLayout<timeval>.size))

        var raw = Data()
        var buf = [UInt8](repeating: 0, count: 4096)
        var contentLength = 0
        var headerEnd = -1

        while raw.count < 131072 {
            let n = recv(fd, &buf, buf.count, 0)
            if n <= 0 { break }
            raw.append(contentsOf: buf[0..<n])
            if headerEnd < 0, let range = raw.range(of: Data("\r\n\r\n".utf8)) {
                headerEnd = range.upperBound
                let headStr = String(data: raw[..<range.lowerBound], encoding: .utf8) ?? ""
                for line in headStr.split(separator: "\r\n") {
                    if line.lowercased().hasPrefix("content-length:") {
                        contentLength = Int(line.split(separator: ":").last?.trimmingCharacters(in: .whitespaces) ?? "0") ?? 0
                    }
                }
            }
            if headerEnd >= 0 && raw.count >= headerEnd + contentLength { break }
        }

        guard headerEnd > 0 else { return }
        let headStr = String(data: raw[..<headerEnd], encoding: .utf8) ?? ""
        let firstLine = headStr.split(separator: "\r\n").first ?? ""
        let parts = firstLine.split(separator: " ")
        let path = parts.count >= 2 ? String(parts[1]) : "/"
        let bodyData = raw.count > headerEnd ? raw[headerEnd...] : Data()
        let jsonBody = (try? JSONSerialization.jsonObject(with: bodyData)) as? [String: Any] ?? [:]

        let respObj: [String: Any] = DispatchQueue.main.sync {
            guard let ov = self.overlay else { return ["ok": false, "error": "no overlay"] }
            switch path {
            case "/status":
                return ov.statusDict()
            case "/show":
                ov.showOverlay()
                return ["ok": true]
            case "/hide":
                ov.hideOverlay()
                return ["ok": true]
            case "/push":
                let line = jsonBody["line"] as? [String: Any]
                ov.push(lineDict: line)
                return ["ok": true]
            case "/style":
                let st = (jsonBody["style"] as? [String: Any]) ?? jsonBody
                ov.updateStyle(st)
                return ["ok": true]
            case "/place":
                let pos = jsonBody["pos"] as? String
                let x = jsonBody["x"] as? Int
                let y = jsonBody["y"] as? Int
                ov.place(pos: pos, x: x, y: y)
                return ["ok": true]
            default:
                return ["ok": false, "error": "not found"]
            }
        }

        let respBody = jsonSerialize(respObj)
        let respBytes = Array(respBody.utf8)
        let header = "HTTP/1.1 200 OK\r\nContent-Type: application/json; charset=utf-8\r\nContent-Length: \(respBytes.count)\r\nConnection: close\r\n\r\n"
        var out = Data(header.utf8)
        out.append(contentsOf: respBytes)
        out.withUnsafeBytes { ptr in
            if let base = ptr.baseAddress {
                _ = send(fd, base, out.count, 0)
            }
        }
    }
}

// MARK: - Main Application Delegate

final class AppDelegate: NSObject, NSApplicationDelegate, NSWindowDelegate, WKNavigationDelegate, WKUIDelegate, WKScriptMessageHandler {
    private var window: NSWindow!
    private var webView: WKWebView!
    private var overlay: FloatingSubtitlePanel!
    private var overlayServer: LocalOverlayHTTPServer!
    private var statusItem: NSStatusItem!
    private var lockMenuItem: NSMenuItem!

    private var backendProc: Process?
    private var backendPort: Int = 8000
    private var projectRoot: URL!
    private var isQuitting = false
    private var pendingHideAfterExitFullScreen = false

    func applicationDidFinishLaunching(_ notification: Notification) {
        // Single-instance check: focus existing instance if already running
        if let bid = Bundle.main.bundleIdentifier {
            let others = NSRunningApplication.runningApplications(withBundleIdentifier: bid)
                .filter { $0.processIdentifier != ProcessInfo.processInfo.processIdentifier }
            if let existing = others.first {
                if #available(macOS 14.0, *) {
                    existing.activate()
                } else {
                    existing.activate(options: [.activateIgnoringOtherApps, .activateAllWindows])
                }
                NSApp.terminate(nil)
                return
            }
        }

        projectRoot = resolveProjectRoot()
        setupMainMenu()

        // 1. Start native floating subtitle overlay + local HTTP bridge
        overlay = FloatingSubtitlePanel()
        overlayServer = LocalOverlayHTTPServer(overlay: overlay)
        overlayServer.start()

        // 2. Setup Menu Bar status item
        setupStatusBar()

        // 3. Setup Main Window + WKWebView
        setupMainWindow()

        // 4. Launch Python backend & load URL when ready
        startBackendAndLoad()
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        showMainWindow()
        return true
    }

    func applicationWillTerminate(_ notification: Notification) {
        isQuitting = true
        overlayServer?.stop()
        stopBackend()
    }

    func windowShouldClose(_ sender: NSWindow) -> Bool {
        // 全屏状态下直接 orderOut 会留在空黑屏桌面空间，必须先退出全屏再隐藏到菜单栏
        if sender.styleMask.contains(.fullScreen) {
            pendingHideAfterExitFullScreen = true
            sender.toggleFullScreen(nil)
            return false
        }
        window.orderOut(nil)
        return false
    }

    func windowDidExitFullScreen(_ notification: Notification) {
        if pendingHideAfterExitFullScreen {
            pendingHideAfterExitFullScreen = false
            window.orderOut(nil)
        }
    }

    // MARK: - Project Root

    private func resolveProjectRoot() -> URL {
        if let configured = Bundle.main.object(forInfoDictionaryKey: "SubtitleProjectRoot") as? String,
           !configured.isEmpty,
           FileManager.default.fileExists(atPath: configured) {
            return URL(fileURLWithPath: configured)
        }
        let appSupport = FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/Application Support/SubtitleToolMac")
        if FileManager.default.fileExists(atPath: appSupport.path) {
            return appSupport
        }
        let defaultRoot = (NSHomeDirectory() as NSString).appendingPathComponent("Library/Application Support/SubtitleToolMac")
        if FileManager.default.fileExists(atPath: defaultRoot) {
            return URL(fileURLWithPath: defaultRoot)
        }
        return Bundle.main.bundleURL.deletingLastPathComponent().deletingLastPathComponent()
    }

    // MARK: - Menu Bar & Main Menu

    private func setupMainMenu() {
        let mainMenu = NSMenu()

        // App menu
        let appItem = NSMenuItem()
        let appMenu = NSMenu()
        appMenu.addItem(withTitle: "关于日语字幕工具", action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)), keyEquivalent: "")
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: "隐藏日语字幕工具", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: "退出日语字幕工具", action: #selector(quitApp), keyEquivalent: "q")
        appItem.submenu = appMenu
        mainMenu.addItem(appItem)

        // Edit menu (essential for Cmd+C/V/X/A/Z in WKWebView inputs)
        let editItem = NSMenuItem()
        let editMenu = NSMenu(title: "编辑")
        editMenu.addItem(withTitle: "撤销", action: Selector(("undo:")), keyEquivalent: "z")
        editMenu.addItem(withTitle: "重做", action: Selector(("redo:")), keyEquivalent: "Z")
        editMenu.addItem(.separator())
        editMenu.addItem(withTitle: "剪切", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        editMenu.addItem(withTitle: "拷贝", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        editMenu.addItem(withTitle: "粘贴", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        editMenu.addItem(withTitle: "全选", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        editItem.submenu = editMenu
        mainMenu.addItem(editItem)

        // View menu
        let viewItem = NSMenuItem()
        let viewMenu = NSMenu(title: "视图")
        viewMenu.addItem(withTitle: "刷新页面", action: #selector(reloadWebView), keyEquivalent: "r")
        viewMenu.addItem(withTitle: "在浏览器中打开", action: #selector(openInBrowser), keyEquivalent: "b")
        viewMenu.addItem(.separator())
        viewMenu.addItem(withTitle: "切换全屏", action: #selector(NSWindow.toggleFullScreen(_:)), keyEquivalent: "f")
        viewItem.submenu = viewMenu
        mainMenu.addItem(viewItem)

        // Window menu
        let winItem = NSMenuItem()
        let winMenu = NSMenu(title: "窗口")
        winMenu.addItem(withTitle: "收起到菜单栏", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        winMenu.addItem(withTitle: "最小化", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        winItem.submenu = winMenu
        mainMenu.addItem(winItem)

        NSApp.mainMenu = mainMenu
    }

    private func setupStatusBar() {
        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
        if let btn = statusItem.button {
            if let img = NSImage(systemSymbolName: "captions.bubble.fill", accessibilityDescription: "日语字幕工具") {
                img.isTemplate = true
                btn.image = img
            } else {
                btn.title = "字"
            }
            btn.toolTip = "日语字幕工具"
        }

        let menu = NSMenu()
        menu.addItem(withTitle: "显示主窗口", action: #selector(showMainWindow), keyEquivalent: "")
        menu.addItem(.separator())
        menu.addItem(withTitle: "显示 / 隐藏悬浮字幕", action: #selector(toggleOverlayVisible), keyEquivalent: "")
        lockMenuItem = NSMenuItem(title: "锁定悬浮窗（鼠标穿透）", action: #selector(toggleOverlayLock), keyEquivalent: "")
        menu.addItem(lockMenuItem)
        menu.addItem(withTitle: "复位悬浮字幕位置", action: #selector(resetOverlayPosition), keyEquivalent: "")
        menu.addItem(.separator())
        menu.addItem(withTitle: "在浏览器中打开", action: #selector(openInBrowser), keyEquivalent: "")
        menu.addItem(withTitle: "重启后台服务", action: #selector(restartBackendAction), keyEquivalent: "")
        menu.addItem(.separator())
        menu.addItem(withTitle: "退出日语字幕工具", action: #selector(quitApp), keyEquivalent: "q")
        statusItem.menu = menu
    }

    @objc private func showMainWindow() {
        pendingHideAfterExitFullScreen = false
        NSApp.activate(ignoringOtherApps: true)
        window.makeKeyAndOrderFront(nil)
    }

    @objc private func toggleOverlayVisible() {
        if overlay.isVisible {
            overlay.hideOverlay()
        } else {
            if overlay.canvas.line.isEmpty {
                overlay.push(lineDict: ["zh": "悬浮字幕已就绪（播放音轨时自动同步）", "jp": "字幕オーバーレイ準備完了"])
            } else {
                overlay.showOverlay()
            }
        }
    }

    @objc private func toggleOverlayLock() {
        let next = !overlay.isLocked
        overlay.setLocked(next)
        lockMenuItem.state = next ? .on : .off
    }

    @objc private func resetOverlayPosition() {
        overlay.place(pos: "bottom", x: nil, y: nil)
    }

    @objc private func reloadWebView() {
        webView?.reload()
    }

    @objc private func openInBrowser() {
        if let url = URL(string: "http://127.0.0.1:\(backendPort)") {
            NSWorkspace.shared.open(url)
        }
    }

    @objc private func restartBackendAction() {
        stopBackend()
        loadSplash(message: "正在重启后台服务…")
        startBackendAndLoad()
    }

    @objc private func quitApp() {
        isQuitting = true
        NSApp.terminate(nil)
    }

    // MARK: - Main Window & WKWebView Bridge

    private func setupMainWindow() {
        let cfg = WKWebViewConfiguration()
        cfg.mediaTypesRequiringUserActionForPlayback = []
        cfg.preferences.setValue(true, forKey: "developerExtrasEnabled")

        let ucc = WKUserContentController()
        ucc.add(self, name: "macBridge")

        let bridgeScript = WKUserScript(source: Self.bridgeJS, injectionTime: .atDocumentStart, forMainFrameOnly: true)
        ucc.addUserScript(bridgeScript)
        let readyScript = WKUserScript(
            source: "setTimeout(function(){ window.dispatchEvent(new Event('pywebviewready')); }, 20);",
            injectionTime: .atDocumentEnd,
            forMainFrameOnly: true
        )
        ucc.addUserScript(readyScript)
        cfg.userContentController = ucc

        let rect = NSRect(x: 0, y: 0, width: 1280, height: 820)
        window = NSWindow(
            contentRect: rect,
            styleMask: [.titled, .closable, .miniaturizable, .resizable],
            backing: .buffered,
            defer: false
        )
        window.title = "日语字幕工具"
        window.minSize = NSSize(width: 820, height: 580)
        window.center()
        window.delegate = self
        window.isReleasedWhenClosed = false

        webView = WKWebView(frame: rect, configuration: cfg)
        webView.navigationDelegate = self
        webView.uiDelegate = self
        webView.autoresizingMask = [.width, .height]
        window.contentView = webView

        loadSplash(message: "正在启动本地服务与 Apple Silicon 引擎…")
        NSApp.activate(ignoringOtherApps: true)
        window.makeKeyAndOrderFront(nil)
    }

    private func loadSplash(message: String) {
        let html = """
        <!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8"><style>
        :root{color-scheme:light dark}
        body{margin:0;height:100vh;display:flex;flex-direction:column;align-items:center;justify-content:center;
             font-family:-apple-system,BlinkMacSystemFont,'PingFang SC',sans-serif;
             background:#FEF7FF;color:#1D1B20;gap:16px}
        @media(prefers-color-scheme:dark){body{background:#141218;color:#E6E0E9}}
        .spin{width:38px;height:38px;border-radius:50%;border:3px solid rgba(103,80,164,.22);
              border-top-color:#6750A4;animation:s .85s linear infinite}
        @keyframes s{to{transform:rotate(360deg)}}
        .t{font-size:18px;font-weight:600;letter-spacing:.2px}
        .s{font-size:13px;opacity:.72}
        </style></head><body><div class="spin"></div><div class="t">日语字幕工具</div>
        <div class="s">\(message)</div></body></html>
        """
        webView.loadHTMLString(html, baseURL: nil)
    }

    private static let bridgeJS = """
    (function(){
      if (window.pywebview && window.pywebview.api) return;
      var seq = 0;
      var pending = {};
      window.__macBridgeResolve = function(id, ok, val) {
        var p = pending[id];
        if (!p) return;
        delete pending[id];
        if (ok) p.resolve(val); else p.reject(new Error(String(val || 'bridge error')));
      };
      function call(method, args) {
        return new Promise(function(resolve, reject) {
          var id = ++seq;
          pending[id] = { resolve: resolve, reject: reject };
          try {
            window.webkit.messageHandlers.macBridge.postMessage({ id: id, method: method, args: args || [] });
          } catch (e) {
            delete pending[id];
            reject(e);
          }
        });
      }
      var methods = [
        'pick_folder', 'open_in_explorer', 'open_path', 'app_info',
        'overlay_available', 'overlay_show', 'overlay_hide', 'overlay_push',
        'overlay_set_style', 'overlay_place', 'overlay_info', 'overlay_close'
      ];
      var api = {};
      methods.forEach(function(m) {
        api[m] = function() {
          return call(m, Array.prototype.slice.call(arguments));
        };
      });
      window.pywebview = { api: api, platform: 'darwin' };
    })();
    """

    // MARK: - WKScriptMessageHandler

    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        guard let body = message.body as? [String: Any],
              let id = body["id"] as? Int,
              let method = body["method"] as? String else { return }
        let args = (body["args"] as? [Any]) ?? []

        func reply(_ val: Any, ok: Bool = true) {
            let jsVal: String
            if val is NSNull {
                jsVal = "null"
            } else if let b = val as? Bool {
                jsVal = b ? "true" : "false"
            } else if let n = val as? NSNumber {
                jsVal = n.stringValue
            } else if let s = val as? String {
                let data = (try? JSONSerialization.data(withJSONObject: [s])) ?? Data()
                let arr = String(data: data, encoding: .utf8) ?? "[\"\"]"
                jsVal = String(arr.dropFirst().dropLast())
            } else {
                jsVal = jsonSerialize(val)
            }
            let js = "window.__macBridgeResolve && window.__macBridgeResolve(\(id), \(ok ? "true" : "false"), \(jsVal));"
            DispatchQueue.main.async {
                self.webView?.evaluateJavaScript(js, completionHandler: nil)
            }
        }

        switch method {
        case "pick_folder":
            let start = (args.first as? String) ?? ""
            let panel = NSOpenPanel()
            panel.canChooseDirectories = true
            panel.canChooseFiles = false
            panel.allowsMultipleSelection = false
            panel.prompt = "选择文件夹"
            if !start.isEmpty {
                let expanded = NSString(string: start).expandingTildeInPath
                if FileManager.default.fileExists(atPath: expanded) {
                    panel.directoryURL = URL(fileURLWithPath: expanded)
                }
            }
            panel.beginSheetModal(for: window) { resp in
                if resp == .OK, let url = panel.url {
                    reply(url.path)
                } else {
                    reply("")
                }
            }

        case "open_in_explorer":
            let raw = (args.first as? String) ?? ""
            let p = NSString(string: raw).expandingTildeInPath
            var isDir: ObjCBool = false
            if FileManager.default.fileExists(atPath: p, isDirectory: &isDir) {
                let u = URL(fileURLWithPath: p)
                if isDir.boolValue {
                    NSWorkspace.shared.open(u)
                } else {
                    NSWorkspace.shared.activateFileViewerSelecting([u])
                }
                reply(true)
            } else {
                reply(false)
            }

        case "open_path":
            let raw = (args.first as? String) ?? ""
            let p = NSString(string: raw).expandingTildeInPath
            if FileManager.default.fileExists(atPath: p) {
                let ok = NSWorkspace.shared.open(URL(fileURLWithPath: p))
                reply(ok)
            } else {
                reply(false)
            }

        case "app_info":
            reply(["desktop": true, "platform": "darwin", "version": "macOS-1.0"])

        case "overlay_available":
            reply(["available": true, "reason": ""])

        case "overlay_show":
            overlay.showOverlay()
            reply(["ok": true])

        case "overlay_hide", "overlay_close":
            overlay.hideOverlay()
            reply(["ok": true])

        case "overlay_push":
            let line = args.first as? [String: Any]
            overlay.push(lineDict: line)
            reply(["ok": true])

        case "overlay_set_style":
            if let st = args.first as? [String: Any] {
                overlay.updateStyle(st)
            }
            reply(["ok": true])

        case "overlay_place":
            let pos = args.count > 0 ? (args[0] as? String) : nil
            let x = args.count > 1 ? (args[1] as? Int) : nil
            let y = args.count > 2 ? (args[2] as? Int) : nil
            overlay.place(pos: pos, x: x, y: y)
            reply(["ok": true])

        case "overlay_info":
            reply(overlay.statusDict())

        default:
            reply("unknown method: \(method)", ok: false)
        }
    }

    // MARK: - WKUIDelegate (Alerts, Confirms, File Pickers, External Links)

    func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String, initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping () -> Void) {
        let alert = NSAlert()
        alert.messageText = "日语字幕工具"
        alert.informativeText = message
        alert.addButton(withTitle: "确定")
        alert.beginSheetModal(for: window) { _ in completionHandler() }
    }

    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String, initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        let alert = NSAlert()
        alert.messageText = "日语字幕工具"
        alert.informativeText = message
        alert.addButton(withTitle: "确定")
        alert.addButton(withTitle: "取消")
        alert.beginSheetModal(for: window) { resp in completionHandler(resp == .alertFirstButtonReturn) }
    }

    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration, for navigationAction: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        if let url = navigationAction.request.url {
            NSWorkspace.shared.open(url)
        }
        return nil
    }

    func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters, initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping ([URL]?) -> Void) {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = parameters.allowsMultipleSelection
        panel.canChooseDirectories = parameters.allowsDirectories
        panel.canChooseFiles = true
        panel.beginSheetModal(for: window) { resp in
            completionHandler(resp == .OK ? panel.urls : nil)
        }
    }

    // MARK: - Backend Process Management

    private func startBackendAndLoad() {
        backendPort = findFreePort(preferred: [8000, 8756, 8757, 8758, 8759, 8760, 8761, 8762])

        let pyBin = projectRoot.appendingPathComponent(".venv/bin/python").path
        let runner = projectRoot.appendingPathComponent("server/run_mac_server.py").path
        guard FileManager.default.isExecutableFile(atPath: pyBin),
              FileManager.default.fileExists(atPath: runner) else {
            loadSplash(message: "找不到运行环境：\(pyBin)")
            return
        }

        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: pyBin)
        proc.arguments = [runner]
        proc.currentDirectoryURL = projectRoot.appendingPathComponent("server")

        var env = ProcessInfo.processInfo.environment
        let binDir = projectRoot.appendingPathComponent("bin").path
        let home = FileManager.default.homeDirectoryForCurrentUser.path
        let extraPath = [binDir, "\(home)/.local/bin", "\(home)/.local/ollama", "/opt/homebrew/bin", "/usr/local/bin"].joined(separator: ":")
        env["PATH"] = extraPath + ":" + (env["PATH"] ?? "/usr/bin:/bin")
        env["PORT"] = String(backendPort)
        env["HOST"] = "0.0.0.0"
        env["SUBTITLE_MAC_OVERLAY_URL"] = overlayServer.baseURL
        env["PYTHONUNBUFFERED"] = "1"
        proc.environment = env

        let logDir = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(".subtitle_tool")
        try? FileManager.default.createDirectory(at: logDir, withIntermediateDirectories: true)
        let logURL = logDir.appendingPathComponent("mac_server.log")
        FileManager.default.createFile(atPath: logURL.path, contents: nil)
        if let fh = try? FileHandle(forWritingTo: logURL) {
            fh.seekToEndOfFile()
            proc.standardOutput = fh
            proc.standardError = fh
        }

        do {
            try proc.run()
            backendProc = proc
        } catch {
            loadSplash(message: "后台启动失败：\(error.localizedDescription)")
            return
        }

        waitForBackendReady(port: backendPort, attempt: 0)
    }

    private func waitForBackendReady(port: Int, attempt: Int) {
        if isQuitting { return }
        guard let url = URL(string: "http://127.0.0.1:\(port)/api/ping") else { return }
        var req = URLRequest(url: url, timeoutInterval: 1.0)
        req.cachePolicy = .reloadIgnoringLocalAndRemoteCacheData

        let cfg = URLSessionConfiguration.ephemeral
        cfg.connectionProxyDictionary = [:] // bypass any system proxy for localhost
        let session = URLSession(configuration: cfg)

        session.dataTask(with: req) { [weak self] _, resp, _ in
            guard let self = self else { return }
            if let http = resp as? HTTPURLResponse, http.statusCode == 200 {
                DispatchQueue.main.async {
                    if let target = URL(string: "http://127.0.0.1:\(port)/") {
                        self.webView.load(URLRequest(url: target))
                    }
                }
                return
            }
            if attempt < 60 {
                DispatchQueue.global().asyncAfter(deadline: .now() + 0.25) {
                    self.waitForBackendReady(port: port, attempt: attempt + 1)
                }
            } else {
                DispatchQueue.main.async {
                    self.loadSplash(message: "后台服务启动超时，请查看 ~/.subtitle_tool/mac_server.log")
                }
            }
        }.resume()
    }

    private func stopBackend() {
        guard let proc = backendProc else { return }
        backendProc = nil
        if proc.isRunning {
            proc.terminate()
            let deadline = Date().addingTimeInterval(2.5)
            while proc.isRunning && Date() < deadline {
                Thread.sleep(forTimeInterval: 0.05)
            }
            if proc.isRunning {
                kill(proc.processIdentifier, SIGKILL)
            }
        }
    }
}

// MARK: - Entry Point

let app = NSApplication.shared
app.setActivationPolicy(.regular)
let delegate = AppDelegate()
app.delegate = delegate
app.run()
