import Foundation
import AVFoundation
import SwiftUI

/// 作品内的媒体顺序（长按拖拽排序）。按作品目录分别记住，重启不丢。
enum MediaOrderStore {
    private static let key = "media.order"
    private static var all: [String: [String]] {
        get { (UserDefaults.standard.dictionary(forKey: key) as? [String: [String]]) ?? [:] }
        set { UserDefaults.standard.set(newValue, forKey: key) }
    }

    static func order(for folder: String) -> [String] { all[folder] ?? [] }

    static func save(_ order: [String], for folder: String) {
        var m = all
        m[folder] = order
        all = m
    }

    /// 按记住的顺序重排；没记录过的条目按原顺序追加在后面。
    static func sorted(_ items: [String], for folder: String) -> [String] {
        let saved = order(for: folder)
        guard !saved.isEmpty else { return items }
        let idx = Dictionary(saved.enumerated().map { ($1, $0) }, uniquingKeysWith: { first, _ in first })
        return items.sorted { a, b in
            let ia = idx[a] ?? Int.max
            let ib = idx[b] ?? Int.max
            if ia == ib { return false }
            return ia < ib
        }
    }
}

/// 媒体时长缓存：按需用 AVURLAsset 读一次，之后复用。
/// 只对可见的条目按需加载，不会在打开页面时把整部作品的视频都读一遍。
@MainActor
final class DurationCache: ObservableObject {
    @Published private(set) var durations: [String: Double] = [:]
    private var loading: Set<String> = []

    func duration(for key: String, url: URL?, headers: [String: String]) {
        guard let url, durations[key] == nil, !loading.contains(key) else { return }
        // 避免对远端 /api/transcode（mkv/avi 等）发起探测，防止在 NAS 上触发多路 ffmpeg 转码
        if !url.isFileURL && url.path.contains("/api/transcode") { return }
        loading.insert(key)
        Task {
            defer { loading.remove(key) }
            let useHeaders = !url.isFileURL && !headers.isEmpty
            let options: [String: Any] = useHeaders ? ["AVURLAssetHTTPHeaderFieldsKey": headers] : [:]
            let asset = AVURLAsset(url: url, options: options)
            if let d = try? await asset.load(.duration), !Task.isCancelled {
                let s = d.seconds
                if s.isFinite, s > 0 { durations[key] = s }
            }
        }
    }

    func text(for key: String) -> String? {
        guard let s = durations[key], s > 0 else { return nil }
        return Int.timeText(s)
    }
}


/// 媒体行的高度（拖动排序时用来把位移换算成行数）
enum VideoRowMetrics {
    static let height: CGFloat = 76
}
