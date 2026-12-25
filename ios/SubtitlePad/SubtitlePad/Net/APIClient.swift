import Foundation

/// 与 Windows 服务端通信的唯一入口。
///
/// 关键点（都来自桌面版踩坑记录 §12.5）：
/// - 鉴权是 **Cookie + HMAC**，`POST /api/login` 返回 **302 + Set-Cookie**，
///   所以这里禁用自动跟随重定向，自己截获 `Set-Cookie` 并逐请求手动带上。
///   对 `192.168.x.x` 这类 IP 主机，`HTTPCookieStorage` 常常不自动附加，手动更稳。
/// - 中日文路径一律走 `URLComponents.queryItems` 编码，不要手工拼 `&`/`+`。
final class APIClient: NSObject {

    private(set) var baseURL: URL
    var session: URLSession!      // internal：供 BridgeSync 扩展复用
    private let lock = NSLock()
    private var cookieHeader: String?

    init(baseURL: URL) {
        self.baseURL = baseURL
        super.init()
        let cfg = URLSessionConfiguration.ephemeral
        cfg.timeoutIntervalForRequest = 45
        cfg.timeoutIntervalForResource = 240
        cfg.httpShouldSetCookies = false      // 我们自己管 cookie
        cfg.httpCookieAcceptPolicy = .never
        cfg.waitsForConnectivity = false
        self.session = URLSession(configuration: cfg, delegate: self, delegateQueue: nil)
    }

    func invalidate() {
        session.finishTasksAndInvalidate()
    }

    func updateBaseURL(_ url: URL) { baseURL = url }

    // MARK: - Cookie

    func setCookie(_ value: String?) {
        lock.lock(); cookieHeader = value; lock.unlock()
    }

    var hasCookie: Bool {
        lock.lock(); defer { lock.unlock() }
        return cookieHeader?.isEmpty == false
    }

    private func applyCommonHeaders(_ req: inout URLRequest) {
        lock.lock(); let c = cookieHeader; lock.unlock()
        if let c, !c.isEmpty { req.setValue(c, forHTTPHeaderField: "Cookie") }
        req.setValue("SubtitlePad/1.0 (iPad)", forHTTPHeaderField: "User-Agent")
        req.setValue("application/json", forHTTPHeaderField: "Accept")
    }

    // MARK: - URL 组装

    func url(path: String, query: [String: String] = [:]) -> URL? {
        guard var comp = URLComponents(url: baseURL.appendingPathComponent(path), resolvingAgainstBaseURL: false)
        else { return nil }
        if !query.isEmpty {
            comp.queryItems = query.map { URLQueryItem(name: $0.key, value: $0.value) }
            // Flask/Werkzeug 会把查询参数里的 `+` 解为空格，需显式编码为 `%2B`
            comp.percentEncodedQuery = comp.percentEncodedQuery?.replacingOccurrences(of: "+", with: "%2B")
        }
        return comp.url
    }

    func absoluteURL(forServerPath p: String) -> URL? {
        if p.hasPrefix("http://") || p.hasPrefix("https://") { return URL(string: p) }
        let s = p.hasPrefix("/") ? p : "/" + p
        return URL(string: baseURL.absoluteString + s)
    }

    /// AVPlayer 能直接解封装播放的容器。
    /// 注意：桌面端白名单里有 webm/ogv（浏览器能播），但 **AVPlayer 不认**，
    /// 所以 iOS 端要收窄，其余一律走后端 `ffmpeg` 实时转封装。
    static let nativeVideoExtensions: Set<String> = ["mp4", "m4v", "mov"]

    static func isNativePlayable(_ path: String) -> Bool {
        nativeVideoExtensions.contains((path as NSString).pathExtension.lowercased())
    }

    /// 按容器选播放源：能直连就 `/api/stream`（支持 Range/206，可拖动），
    /// 不能直连就 `/api/transcode`（ffmpeg 管道，**不可拖动**）。
    static func mediaPath(for path: String) -> String {
        let route = isNativePlayable(path) ? "/api/stream" : "/api/transcode"
        var comp = URLComponents()
        comp.path = route
        comp.queryItems = [URLQueryItem(name: "path", value: path)]
        comp.percentEncodedQuery = comp.percentEncodedQuery?.replacingOccurrences(of: "+", with: "%2B")
        return comp.string ?? route
    }

    /// 给 AVPlayer 用的请求头（外挂字幕/音频流都要带 cookie）。
    var mediaHTTPHeaders: [String: String] {
        lock.lock(); defer { lock.unlock() }
        var h = ["User-Agent": "SubtitlePad/1.0 (iPad)"]
        if let c = cookieHeader, !c.isEmpty { h["Cookie"] = c }
        return h
    }

    // MARK: - 通用请求

    private func request(_ path: String,
                         method: String = "GET",
                         query: [String: String] = [:],
                         body: Data? = nil,
                         timeout: TimeInterval? = nil) async throws -> (Data, HTTPURLResponse) {
        guard let u = url(path: path, query: query) else { throw APIError.badURL }
        var req = URLRequest(url: u)
        req.httpMethod = method
        if let timeout { req.timeoutInterval = timeout }
        applyCommonHeaders(&req)
        if let body {
            req.httpBody = body
            req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        }
        do {
            let (data, resp) = try await session.data(for: req)
            guard let http = resp as? HTTPURLResponse else {
                throw APIError.transport("响应不是 HTTP")
            }
            return (data, http)
        } catch let e as APIError {
            throw e
        } catch {
            throw APIError.transport(error.localizedDescription)
        }
    }

    private func decode<T: Decodable>(_ type: T.Type, _ data: Data) throws -> T {
        do {
            return try JSONDecoder().decode(T.self, from: data)
        } catch {
            throw APIError.decoding(String(describing: error))
        }
    }

    func check(_ http: HTTPURLResponse, _ data: Data) throws {
        switch http.statusCode {
        case 200...299:
            return
        case 401, 403:
            throw APIError.unauthorized
        default:
            var msg: String?
            if let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any] {
                msg = obj["error"] as? String
            }
            throw APIError.http(http.statusCode, msg)
        }
    }

    // MARK: - 端点

    func ping(timeout: TimeInterval? = nil) async throws -> Bool {
        let (d, h) = try await request("/api/ping", timeout: timeout)
        try check(h, d)
        return (try? decode(PingResult.self, d))?.ok ?? false
    }

    func authStatus() async throws -> AuthStatus {
        let (d, h) = try await request("/api/auth/status")
        try check(h, d)
        return try decode(AuthStatus.self, d)
    }

    /// 登录：服务端回 302 + Set-Cookie。我们拦下重定向，从响应头取 cookie。
    @discardableResult
    func login(password: String) async throws -> Bool {
        let body = try JSONSerialization.data(withJSONObject: ["password": password])
        let (d, h) = try await request("/api/login", method: "POST", body: body)
        if h.statusCode == 302 || h.statusCode == 200 {
            if let c = h.value(forHTTPHeaderField: "Set-Cookie"),
               let first = c.split(separator: ";").first {
                setCookie(String(first))
                return true
            }
            // 有些部署会直接 200 + JSON
            if let obj = try? JSONSerialization.jsonObject(with: d) as? [String: Any],
               (obj["ok"] as? Bool) == true { return true }
            // 302 但没有 Set-Cookie：可能本机免密
            if h.statusCode == 302 { return true }
            return false
        }
        try check(h, d)
        return false
    }

    func info() async throws -> ServerInfo {
        let (d, h) = try await request("/api/info")
        try check(h, d)
        return try decode(ServerInfo.self, d)
    }

    /// 快速列表（不扫描目录；需要服务端装 ios_extra_routes.py）。
    /// NAS 上 `/api/library/roots` 要 140 秒，这个只要 0.05 秒。
    func libraryFast() async throws -> LibraryRootsResponse {
        let (d, h) = try await request("/api/library/fast")
        try check(h, d)
        return try decode(LibraryRootsResponse.self, d)
    }

    /// 作品库自动增量更新（原版行为：进库先刷新）。
    /// 服务端按母文件夹 mtime 判断，没变化时几乎零开销。返回新增作品数。
    func autoScan(force: Bool = false) async -> Int {
        var req = URLRequest(url: baseURL.appendingPathComponent("api/library/autoscan"))
        req.httpMethod = "POST"
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.httpBody = try? JSONSerialization.data(withJSONObject: ["force": force])
        applyCommonHeaders(&req)
        guard let (d, h) = try? await session.data(for: req),
              let http = h as? HTTPURLResponse, (200..<300).contains(http.statusCode),
              let obj = (try? JSONSerialization.jsonObject(with: d)) as? [String: Any] else { return 0 }
        return (obj["added"] as? Int) ?? 0
    }

    func libraryRoots() async throws -> LibraryRootsResponse {
        let (d, h) = try await request("/api/library/roots")
        try check(h, d)
        return try decode(LibraryRootsResponse.self, d)
    }

    func work(folder: String) async throws -> WorkDetail {
        let (d, h) = try await request("/api/work", query: ["folder": folder])
        try check(h, d)
        return try decode(WorkDetail.self, d)
    }

    /// 取外挂 SRT 原文（`inline=1` 才是内联返回，否则是下载）。
    func subtitleText(path: String) async throws -> String {
        guard let u = url(path: "/api/files", query: ["path": path, "inline": "1"]) else {
            throw APIError.badURL
        }
        var req = URLRequest(url: u)
        applyCommonHeaders(&req)
        let (d, h) = try await session.data(for: req)
        guard let http = h as? HTTPURLResponse else { throw APIError.transport("无响应") }
        try check(http, d)
        // SRT 普遍是 UTF-8；个别老文件是 GBK，用替换字符兜底而不是直接失败。
        if let s = String(data: d, encoding: .utf8) { return s }
        let gb = String.Encoding(
            rawValue: CFStringConvertEncodingToNSStringEncoding(
                CFStringEncoding(CFStringEncodings.GB_18030_2000.rawValue)))
        if let s = String(data: d, encoding: gb) { return s }
        return String(decoding: d, as: UTF8.self)
    }

    func playbackState() async throws -> PlaybackStatePayload? {
        let (d, h) = try await request("/api/playback/state")
        try check(h, d)
        return (try? decode(PlaybackStateResponse.self, d))?.state
    }

    func savePlaybackState(_ state: PlaybackStatePayload) async throws {
        let enc = JSONEncoder()
        let body = try enc.encode(state)
        let (d, h) = try await request("/api/playback/state", method: "POST", body: body)
        try check(h, d)
    }

    func playlist() async throws -> [PlaylistItem] {
        let (d, h) = try await request("/api/playlist")
        try check(h, d)
        return (try? decode(PlaylistResponse.self, d))?.items ?? []
    }

    func serverSettings() async throws -> ServerSettings? {
        let (d, h) = try await request("/api/settings")
        try check(h, d)
        return (try? decode(SettingsResponse.self, d))?.settings
    }

    /// 封面 / 缩略图。必须走本 client 的 session，否则不会带鉴权 Cookie。
    func imageData(url: URL) async throws -> Data {
        var req = URLRequest(url: url)
        applyCommonHeaders(&req)
        req.setValue("image/*", forHTTPHeaderField: "Accept")
        let (d, h) = try await session.data(for: req)
        guard let http = h as? HTTPURLResponse else { throw APIError.transport("无响应") }
        try check(http, d)
        return d
    }

    /// 手动指定作品封面（写入 works.cover）。cover 传空串 = 回到自动挑选。
    /// ⚠️ 契约：`POST /api/work/cover` 要 **JSON body {folder, cover}**，
    /// 不是 query 参数（传 query 会 400，客户端表现为"连接不上"）。
    func setCover(folder: String, cover path: String) async throws {
        let body = try JSONSerialization.data(withJSONObject: ["folder": folder, "cover": path])
        var req = URLRequest(url: baseURL.appendingPathComponent("api/work/cover"))
        req.httpMethod = "POST"
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.httpBody = body
        applyCommonHeaders(&req)
        let (d, h) = try await session.data(for: req)
        guard let http = h as? HTTPURLResponse else { throw APIError.transport("无响应") }
        try check(http, d)
    }

    /// 从视频抽一帧设为封面（服务端 ffmpeg）。
    func frameCover(folder: String, video: String, at: Double = 30) async throws {
        let body = try JSONSerialization.data(withJSONObject:
            ["folder": folder, "video": video, "at": at])
        var req = URLRequest(url: baseURL.appendingPathComponent("api/work/framecover"))
        req.httpMethod = "POST"
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.httpBody = body
        applyCommonHeaders(&req)
        let (d, h) = try await session.data(for: req)
        guard let http = h as? HTTPURLResponse else { throw APIError.transport("无响应") }
        try check(http, d)
    }

    /// 观看历史 + 进度（需要服务端装 `ios_extra_routes.py`；未装会 404）。
    func recent(limit: Int = 100) async throws -> [RecentItem] {
        let (d, h) = try await request("/api/recent", query: ["limit": String(limit)])
        try check(h, d)
        return (try? decode(RecentResponse.self, d))?.items ?? []
    }

    /// 历史记录（加工/播放过的条目，按服务端 date 倒序）。
    func history() async throws -> [HistoryItem] {
        let (d, h) = try await request("/api/history")
        try check(h, d)
        return (try? decode(HistoryResponse.self, d))?.items ?? []
    }

    func setStar(audio: String, starred: Bool) async throws {
        let body = try JSONSerialization.data(withJSONObject: ["audio": audio, "starred": starred])
        let (d, h) = try await request("/api/star", method: "POST", body: body)
        try check(h, d)
    }
}

// MARK: - 拦下 302，截获 Set-Cookie

extension APIClient: URLSessionTaskDelegate {
    func urlSession(_ session: URLSession,
                    task: URLSessionTask,
                    willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest,
                    completionHandler: @escaping (URLRequest?) -> Void) {
        if let raw = response.value(forHTTPHeaderField: "Set-Cookie"),
           let first = raw.split(separator: ";").first, first.contains("=") {
            setCookie(String(first))
        }
        completionHandler(nil)   // 不跟随，把 302 原样交回调用方
    }
}
