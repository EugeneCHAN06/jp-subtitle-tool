import Foundation
import Security

/// 播放结束后的行为：顺序连播 / 单集循环 / 播完暂停。
enum PlayMode: String, CaseIterable, Identifiable {
    case autoNext
    case loopOne
    case stopAtEnd

    var id: String { rawValue }
    var label: String {
        switch self {
        case .autoNext: return "顺序连播"
        case .loopOne: return "单集循环"
        case .stopAtEnd: return "播完暂停"
        }
    }
    var icon: String {
        switch self {
        case .autoNext: return "repeat"
        case .loopOne: return "repeat.1"
        case .stopAtEnd: return "stop.circle"
        }
    }
    var next: PlayMode {
        let all = Self.allCases
        let idx = all.firstIndex(of: self) ?? 0
        return all[(idx + 1) % all.count]
    }
}

/// 连接模式：自动（局域网优先，不通切远程）、仅局域网、仅远程。
enum ConnectionMode: String, CaseIterable, Identifiable {
    case auto
    case localOnly
    case remoteOnly

    var id: String { rawValue }
    var label: String {
        switch self {
        case .auto: return "自动切换"
        case .localOnly: return "仅局域网"
        case .remoteOnly: return "仅远程"
        }
    }
}

/// 服务器地址与访问口令的持久化。
/// 口令进 Keychain（明文落 UserDefaults 是不该做的）；地址与字幕样式落 UserDefaults。
final class ServerStore: ObservableObject {

    private static let urlKey = "server.url"
    private static let remoteURLKey = "server.remoteUrl"
    private static let remoteBridgeKey = "server.remoteBridge"
    private static let qcIDKey = "server.quickConnectID"
    private static let connModeKey = "server.connectionMode"
    /// 默认服务器地址：用户要求固定为家里的 NAS，不再手动输入。
    static let defaultServerURL = "http://192.168.1.100:8000"   // NAS

    /// 连接候选：默认地址优先；Debug 构建额外带一台开发机兜底，
    /// 这样 NAS 上的服务没起来时 App 也不会直接不可用（Release 只连默认地址）。
    static var candidateServers: [String] {
        // 只连 NAS。之前加的「Mac 兜底」会把客户端切到一份空库上，
        // 表现为「全部作品都没有媒体」，已移除（2026-12-06）。
        return [defaultServerURL]
    }
    private static let styleKey = "subtitle.style"
    private static let kcService = "com.example.subtitlepad"
    private static let kcAccount = "access-password"
    private static let lockSubKey = "player.lockScreenSubtitle"
    private static let bridgeKey = "server.bridge"
    private static let videoSubKey = "player.subtitleInVideo"
    private static let bgKey = "player.backgroundPlayback"
    private static let sleepSubKey = "player.sleepSubtitle"
    private static let sleepSizeKey = "player.sleepSubtitleSize"
    private static let sleepPosKey = "player.sleepSubtitlePosition"
    private static let sleepStyleKey = "player.sleepSubtitleStyle"
    private static let playModeKey = "player.playMode"

    @Published var serverURLString: String {
        didSet { UserDefaults.standard.set(serverURLString, forKey: Self.urlKey) }
    }
    /// 远程访问地址（DDNS / 公网 IP / DSM 反向代理 / Tailscale）
    @Published var remoteURLString: String {
        didSet { UserDefaults.standard.set(remoteURLString, forKey: Self.remoteURLKey) }
    }
    /// 群晖 QuickConnect ID（用于解析群晖 NAS 的局域网/DDNS/公网地址）
    @Published var quickConnectID: String {
        didSet { UserDefaults.standard.set(quickConnectID, forKey: Self.qcIDKey) }
    }
    /// 连接策略
    @Published var connectionMode: ConnectionMode {
        didSet { UserDefaults.standard.set(connectionMode.rawValue, forKey: Self.connModeKey) }
    }
    /// NAS 进度同步服务（player_bridge）局域网地址，默认取主服务同主机的 8010
    @Published var bridgeURLString: String {
        didSet { UserDefaults.standard.set(bridgeURLString, forKey: Self.bridgeKey) }
    }
    /// 远程进度同步服务地址（可选；留空则从远程主地址派生 8010）
    @Published var remoteBridgeURLString: String {
        didSet { UserDefaults.standard.set(remoteBridgeURLString, forKey: Self.remoteBridgeKey) }
    }
    /// 当前会话命中的路线（用于让 bridge 自动跟随局域网/远程路线）
    @Published var activeIsRemote: Bool = false
    @Published var password: String {
        didSet { Keychain.set(password, service: Self.kcService, account: Self.kcAccount) }
    }
    /// 熄屏/锁屏时是否把当前字幕行推到锁屏播放卡片
    @Published var lockScreenSubtitle: Bool {
        didSet { UserDefaults.standard.set(lockScreenSubtitle, forKey: Self.lockSubKey) }
    }
    /// 视频已内嵌硬字幕，默认不再叠加自己的字幕层；音频作品仍显示。
    @Published var subtitleInVideo: Bool {
        didSet { UserDefaults.standard.set(subtitleInVideo, forKey: Self.videoSubKey) }
    }
    /// 后台/锁屏继续播放
    @Published var backgroundPlayback: Bool {
        didSet { UserDefaults.standard.set(backgroundPlayback, forKey: Self.bgKey) }
    }
    /// 熄屏（伪熄屏）时是否显示字幕
    @Published var sleepSubtitle: Bool {
        didSet { UserDefaults.standard.set(sleepSubtitle, forKey: Self.sleepSubKey) }
    }
    /// 熄屏字幕字号
    @Published var sleepSubtitleSize: Double {
        didSet { UserDefaults.standard.set(sleepSubtitleSize, forKey: Self.sleepSizeKey) }
    }
    /// 熄屏字幕垂直位置（0 = 顶部，1 = 底部，水平始终居中）
    @Published var sleepSubtitlePosition: Double {
        didSet { UserDefaults.standard.set(sleepSubtitlePosition, forKey: Self.sleepPosKey) }
    }
    /// 熄屏字幕样式
    @Published var sleepSubtitleStyle: SleepSubtitleStyle {
        didSet { UserDefaults.standard.set(sleepSubtitleStyle.rawValue, forKey: Self.sleepStyleKey) }
    }
    /// 播放结束后的行为（默认顺序连播）
    @Published var playMode: PlayMode {
        didSet { UserDefaults.standard.set(playMode.rawValue, forKey: Self.playModeKey) }
    }
    @Published var style: SubtitleStyle {
        didSet {
            if let d = try? JSONEncoder().encode(style) {
                UserDefaults.standard.set(d, forKey: Self.styleKey)
            }
        }
    }

    init() {
        // 模拟器/真机首次启动时，允许用环境变量注入（便于自动化验收）。
        let env = ProcessInfo.processInfo.environment
        let saved = UserDefaults.standard.string(forKey: Self.urlKey) ?? ""
        let fallback = Self.defaultServerURL
        if let injected = env["SUBTITLE_SERVER"], !injected.isEmpty {
            serverURLString = injected
        } else {
            serverURLString = saved.isEmpty ? fallback : saved
        }
        remoteURLString = UserDefaults.standard.string(forKey: Self.remoteURLKey) ?? ""
        remoteBridgeURLString = UserDefaults.standard.string(forKey: Self.remoteBridgeKey) ?? ""
        quickConnectID = UserDefaults.standard.string(forKey: Self.qcIDKey) ?? ""
        connectionMode = ConnectionMode(rawValue: UserDefaults.standard.string(forKey: Self.connModeKey) ?? "") ?? .auto
        var pw = Keychain.get(service: Self.kcService, account: Self.kcAccount) ?? ""
        #if DEBUG
        // 仅 Debug：允许从 Info.plist 注入默认口令（用于真机自动化验收，正式包不含该键）
        if pw.isEmpty, let dp = Bundle.main.object(forInfoDictionaryKey: "DEFAULT_PASSWORD") as? String,
           !dp.isEmpty {
            pw = dp
        }
        #endif
        #if DEBUG
        // 验收钩子：无头环境无法输入口令，允许用环境变量注入（仅 DEBUG）
        if let injected = ProcessInfo.processInfo.environment["SUBTITLE_PASSWORD"], !injected.isEmpty {
            pw = injected
        }
        #endif
        password = pw
        lockScreenSubtitle = UserDefaults.standard.object(forKey: Self.lockSubKey) as? Bool ?? true
        bridgeURLString = UserDefaults.standard.string(forKey: Self.bridgeKey) ?? ""
        subtitleInVideo = UserDefaults.standard.object(forKey: Self.videoSubKey) as? Bool ?? false
        backgroundPlayback = UserDefaults.standard.object(forKey: Self.bgKey) as? Bool ?? true
        sleepSubtitle = UserDefaults.standard.object(forKey: Self.sleepSubKey) as? Bool ?? true
        let ss = UserDefaults.standard.double(forKey: Self.sleepSizeKey)
        sleepSubtitleSize = ss > 0 ? ss : 28
        let sp = UserDefaults.standard.object(forKey: Self.sleepPosKey) as? Double
        sleepSubtitlePosition = sp ?? 0.62
        sleepSubtitleStyle = SleepSubtitleStyle(rawValue: UserDefaults.standard.string(forKey: Self.sleepStyleKey) ?? "") ?? .blackBG
        playMode = PlayMode(rawValue: UserDefaults.standard.string(forKey: Self.playModeKey) ?? "") ?? .autoNext
        if let d = UserDefaults.standard.data(forKey: Self.styleKey),
           let s = try? JSONDecoder().decode(SubtitleStyle.self, from: d) {
            style = s
        } else {
            style = .default
        }
    }

    /// 由当前生效路线推导 bridge 地址（同主机、端口 8010）；用户可分别覆盖局域网/远程地址。
    var bridgeURL: URL? {
        if activeIsRemote {
            if !remoteBridgeURLString.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                return Self.parseURL(remoteBridgeURLString, defaultHTTPPort: 8010)
            }
            guard let u = remoteURL, var comp = URLComponents(url: u, resolvingAgainstBaseURL: false) else {
                return nil
            }
            comp.port = 8010
            return comp.url
        }
        if !bridgeURLString.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            return Self.parseURL(bridgeURLString, defaultHTTPPort: 8010)
        }
        guard let u = baseURL, var comp = URLComponents(url: u, resolvingAgainstBaseURL: false) else {
            return nil
        }
        comp.port = 8010
        return comp.url
    }

    var baseURL: URL? {
        Self.parseURL(serverURLString, defaultHTTPPort: nil)
    }

    var remoteURL: URL? {
        Self.parseURL(remoteURLString, defaultHTTPPort: nil)
    }

    /// 解析并规范化服务端 URL（`https://` 不强行加 `:8000`，`http://` 或省略协议且无端口时可选补默认端口）
    static func parseURL(_ raw: String, defaultHTTPPort: Int?) -> URL? {
        var s = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !s.isEmpty else { return nil }
        if !s.lowercased().hasPrefix("http://") && !s.lowercased().hasPrefix("https://") {
            s = "http://" + s
        }
        while s.hasSuffix("/") { s.removeLast() }
        guard var comp = URLComponents(string: s), comp.host?.isEmpty == false else { return nil }
        if let port = defaultHTTPPort, comp.scheme?.lowercased() == "http", comp.port == nil {
            comp.port = port
        }
        return comp.url
    }

    /// 规范化字符串：HTTP 未填端口时补全 `:8000`；HTTPS 保持原样（支持反代 443）。
    static func normalizedString(_ raw: String, defaultHTTPPort: Int = 8000) -> String {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return "" }
        return parseURL(trimmed, defaultHTTPPort: defaultHTTPPort)?.absoluteString ?? trimmed
    }

    /// 自动补全 8000 端口，减少用户手输错误的概率。
    func normalizedURLString() -> String {
        Self.normalizedString(serverURLString, defaultHTTPPort: 8000)
    }

    func normalizedRemoteURLString() -> String {
        Self.normalizedString(remoteURLString, defaultHTTPPort: 8000)
    }
}

// MARK: - Keychain 最小封装

enum Keychain {
    static func set(_ value: String, service: String, account: String) {
        let data = Data(value.utf8)
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
        ]
        SecItemDelete(query as CFDictionary)
        guard !value.isEmpty else { return }
        var add = query
        add[kSecValueData as String] = data
        add[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlock
        SecItemAdd(add as CFDictionary, nil)
    }

    static func get(service: String, account: String) -> String? {
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
            kSecReturnData as String: true,
            kSecMatchLimit as String: kSecMatchLimitOne,
        ]
        var item: CFTypeRef?
        guard SecItemCopyMatching(query as CFDictionary, &item) == errSecSuccess,
              let d = item as? Data else { return nil }
        return String(data: d, encoding: .utf8)
    }
}
