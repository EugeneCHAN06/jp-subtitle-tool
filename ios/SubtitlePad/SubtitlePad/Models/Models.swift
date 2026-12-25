import Foundation

// MARK: - 连通与鉴权

struct AuthStatus: Codable {
    var ok: Bool?
    var loggedIn: Bool?
    var password: String?
    var cookieName: String?
    var external: Bool?
    var localClient: Bool?

    enum CodingKeys: String, CodingKey {
        case ok, password, external
        case loggedIn = "logged_in"
        case cookieName = "cookie_name"
        case localClient = "local_client"
    }
}

struct PingResult: Codable { var ok: Bool }

struct ServerInfo: Codable {
    var cuda: Bool?
    var ffmpeg: Bool?
    var mkvmerge: Bool?
    var libraryRoot: String?
    var libraryRoots: [String]?
    var localClient: Bool?
    var browseStart: String?

    enum CodingKeys: String, CodingKey {
        case cuda, ffmpeg, mkvmerge
        case libraryRoot = "library_root"
        case libraryRoots = "library_roots"
        case localClient = "local_client"
        case browseStart = "browse_start"
    }
}

// MARK: - 作品库

struct CoverRef: Codable, Hashable {
    var path: String?
    var source: String?      // user / auto / embedded / frame / none
    var url: String?         // 列表用（320）
    var urlFull: String?     // 详情用（640）

    enum CodingKeys: String, CodingKey {
        case path, source, url
        case urlFull = "url_full"
    }
}

struct WorkSummary: Codable, Hashable {
    var audios: Int?
    var files: Int?
    var images: Int?
    var kind: String?
    var ready: Int?
    var size: Int?
    var sizeText: String?
    var subtitles: Int?
    var tracks: Int?
    var videoTracks: Int?
    var videos: Int?

    enum CodingKeys: String, CodingKey {
        case audios, files, images, kind, ready, size, subtitles, tracks, videos
        case sizeText = "size_text"
        case videoTracks = "video_tracks"
    }
}

struct Work: Codable, Identifiable, Hashable {
    var folder: String
    var name: String
    var root: String?
    var rootDisplay: String?
    var starred: Int?
    var edited: Bool?
    var exists: Bool?
    var cover: CoverRef?
    var summary: WorkSummary?

    var id: String { folder }

    enum CodingKeys: String, CodingKey {
        case folder, name, root, starred, edited, exists, cover, summary
        case rootDisplay = "root_display"
    }
}

struct LibraryRoot: Codable, Identifiable, Hashable {
    var path: String
    var name: String?
    var display: String?
    var parent: String?
    var exists: Bool?
    var count: Int?
    var subdirs: Int?
    var collapsed: Int?
    var works: [Work]?

    var id: String { path }
}

struct LibraryRootsResponse: Codable {
    var count: Int?
    var exists: Bool?
    var missing: [String]?
    var orphans: [String]?
    var root: String?
    var roots: [LibraryRoot]
    var works: [Work]?
}

// MARK: - 作品详情

struct FileInfo: Codable, Hashable {
    var ext: String?
    var name: String?
    var path: String?
    var rel: String?
    var size: Int?
    var sizeText: String?
    var priority: Int?
    var sub: String?
    var isOutput: Bool?

    enum CodingKeys: String, CodingKey {
        case ext, name, path, rel, size, priority, sub
        case sizeText = "size_text"
        case isOutput = "is_output"
    }
}

struct Track: Codable, Identifiable, Hashable {
    var key: String
    var title: String?
    var srt: String?
    var srtName: String?
    var sub: String?
    var url: String?
    var size: Int?
    var display: FileInfo?
    var preferred: FileInfo?
    var variants: [FileInfo]?
    var stale: [String]?

    var id: String { key }

    /// 播放地址优先用服务端给好的 url；没有就按 path 自己拼。
    var streamPath: String? {
        if let url, !url.isEmpty { return url }
        return display?.path ?? preferred?.path
    }

    var displayName: String {
        display?.name ?? preferred?.name ?? (title ?? key)
    }

    enum CodingKeys: String, CodingKey {
        case key, title, srt, sub, url, size, display, preferred, variants, stale
        case srtName = "srt_name"
    }
}

struct SubtitleFile: Codable, Hashable {
    var name: String
    var path: String
    var rel: String?
}

struct ImageFile: Codable, Hashable {
    var name: String?
    var path: String?
    var rel: String?
    var w: Int?
    var h: Int?
    var isCover: Bool?
    var size: Int?

    enum CodingKeys: String, CodingKey {
        case name, path, rel, w, h, size
        case isCover = "is_cover"
    }
}

struct WorkRef: Codable, Hashable {
    var folder: String
    var name: String?
    var root: String?
    var starred: Int?
    var cover: CoverRef?
}

struct WorkDetail: Codable {
    var ok: Bool?
    var exists: Bool?
    var fmt: String?
    var tracks: [Track]
    var subtitles: [SubtitleFile]
    var images: [ImageFile]
    var videos: [VideoFile]?
    var videoTracks: [VideoFile]?
    var others: [VideoFile]?   // 与 videos 同构：扁平文件条目，没有 key 字段
    var summary: WorkSummary?
    var work: WorkRef

    enum CodingKeys: String, CodingKey {
        case ok, exists, fmt, tracks, subtitles, images, videos, others, summary, work
        case videoTracks = "video_tracks"
    }
}


/// 作品详情里的 `videos[]`：扁平结构，**没有 `key` 字段**，
/// 不能复用 Track（Track.key 非可选，直接解码会失败）。
struct VideoFile: Codable, Hashable, Identifiable {
    var name: String?
    var path: String?
    var rel: String?
    var size: Int?
    var sizeText: String?
    var url: String?
    var isOutput: Bool?

    var id: String { path ?? name ?? UUID().uuidString }

    var displayName: String { name ?? (path as NSString?)?.lastPathComponent ?? "视频" }

    enum CodingKeys: String, CodingKey {
        case name, path, rel, size, url
        case sizeText = "size_text"
        case isOutput = "is_output"
    }
}

/// 历史记录条目（`/api/history`）。
struct HistoryItem: Codable, Hashable, Identifiable {
    var audio: String
    var title: String?
    var srt: String?
    var mp4: String?
    var mkv: String?
    var mp3: String?
    var date: String?
    var layout: String?
    var outputs: String?

    var id: String { audio }

    /// 这条记录关联的媒体绝对路径（优先视频）
    var mediaPaths: [String] {
        [mp4, mkv, audio, mp3].compactMap { $0 }.filter { !$0.isEmpty }
    }

    var kindText: String {
        if mp4?.isEmpty == false || mkv?.isEmpty == false { return "视频" }
        return "音频"
    }
}

struct HistoryResponse: Codable {
    var items: [HistoryItem]
}

/// 观看历史（`/api/recent`，由 iOS 附加路由提供）。
struct RecentItem: Codable, Hashable, Identifiable {
    var audio: String
    var title: String?
    var position: Double?
    var duration: Double?
    var updated: String?
    var folder: String?
    var work: String?
    var exists: Bool?
    /// 这部作品里已经播放过的条目数
    var played: Int?
    /// 这部作品里可播放的条目总数
    var total: Int?
    /// 整部作品是否已全部看完
    var finished: Bool?

    var id: String { audio }

    var progress: Double {
        let d = duration ?? 0
        guard d > 0 else { return 0 }
        return min(1, max(0, (position ?? 0) / d))
    }
}

struct RecentResponse: Codable {
    var ok: Bool?
    var items: [RecentItem]
    var total: Int?
}

// MARK: - NAS 进度同步（player_bridge :8010）

/// `GET /api/player/progress` 的一条记录。
/// audio 是**作品内相对路径**（如 `02_本編(MP3)/01-2_….mp3`），不是磁盘绝对路径。
struct BridgeProgressItem: Codable, Hashable, Identifiable {
    var track: String?
    var audio: String
    var position: Double?
    var duration: Double?
    var updated: String?

    var id: String { audio }
}

struct BridgeProgressResponse: Codable {
    var ok: Bool?
    var items: [BridgeProgressItem]?
    var errors: [String]?
}

struct BridgeSyncRequest: Codable {
    var device: String
    var items: [BridgeSyncItem]

    struct BridgeSyncItem: Codable {
        var audio: String
        var track: String
        var position: Double
        var duration: Double
    }
}

// MARK: - 播放进度

struct PlaybackStatePayload: Codable {
    var audio: String?
    var srt: String?
    var folder: String?
    var work: String?
    var title: String?
    var position: Double?
    var duration: Double?
    var mode: String?
    var queue: [String]?
    var queueIndex: Int?
    var all: Bool?

    enum CodingKeys: String, CodingKey {
        case audio, srt, folder, work, title, position, duration, mode, queue, all
        case queueIndex = "queue_index"
    }
}

struct PlaybackStateResponse: Codable {
    var ok: Bool?
    var state: PlaybackStatePayload?
    var updated: String?
}

struct PlaylistItem: Codable, Identifiable {
    var audio: String
    var srt: String?
    var position: Double?
    var duration: Double?
    var updated: String?

    var id: String { audio }
}

struct PlaylistResponse: Codable {
    var items: [PlaylistItem]
}

// MARK: - 服务端设置

struct ServerSettings: Codable {
    var accessPassword: String?
    var floatSubSize: Double?
    var floatSubMode: String?
    var floatSubPos: String?

    enum CodingKeys: String, CodingKey {
        case accessPassword = "access_password"
        case floatSubSize = "float_sub_size"
        case floatSubMode = "float_sub_mode"
        case floatSubPos = "float_sub_pos"
    }
}

struct SettingsResponse: Codable {
    var ok: Bool?
    var settings: ServerSettings?
}

// MARK: - 错误

enum APIError: LocalizedError {
    case badURL
    case notConfigured
    case http(Int, String?)
    case unauthorized
    case decoding(String)
    case transport(String)

    var errorDescription: String? {
        switch self {
        case .badURL: return "服务器地址格式不正确"
        case .notConfigured: return "尚未配置服务器地址"
        case .http(let code, let msg): return msg ?? "服务器返回 HTTP \(code)"
        case .unauthorized: return "访问口令不正确或已失效"
        case .decoding(let m): return "数据解析失败：\(m)"
        case .transport(let m): return "网络连接失败：\(m)"
        }
    }
}
