import Foundation
import SwiftUI

/// 作品下载与离线缓存管理：把作品媒体与字幕存到 App 的 Documents 下，
/// 可通过「文件」App 访问（Info.plist 已开启 UIFileSharingEnabled）。
@MainActor
final class DownloadManager: ObservableObject {

    struct Job: Identifiable {
        enum State: String { case queued, running, done, failed, cancelled }
        let id: String            // 作品 folder
        var name: String
        var state: State = .queued
        var done: Int = 0
        var total: Int = 0
        var message: String = ""
        var progress: Double { total > 0 ? Double(done) / Double(total) : 0 }
    }

    struct CachedFile: Identifiable, Hashable {
        let id: String            // 完整文件路径
        let name: String
        let url: URL
        let size: Int64
        let isVideo: Bool
        let isAudio: Bool
        let isSubtitle: Bool

        var isPlayableMedia: Bool { isVideo || isAudio }
        var isNativePlayable: Bool {
            if isAudio {
                let ext = (name as NSString).pathExtension.lowercased()
                return Self.nativeAudioExts.contains(ext)
            }
            return APIClient.isNativePlayable(name)
        }

        private static let nativeAudioExts: Set<String> = ["mp3", "m4a", "aac", "wav", "aiff", "caf"]
    }

    struct CachedWork: Identifiable, Hashable {
        let id: String            // 目录名
        let name: String
        let folder: String?       // 服务端原始作品目录（用于历史/进度归属）
        let filePaths: [String: String]? // 本地文件名 -> 服务端原始文件路径（保证离线/在线进度一致）
        let dirURL: URL
        let mediaFiles: [CachedFile]
        let subtitleFiles: [CachedFile]
        let otherFiles: [CachedFile]
        let coverURL: URL?
        let totalSize: Int64
        let modifiedAt: Date?

        var allFiles: [CachedFile] { mediaFiles + subtitleFiles + otherFiles }
        var videoCount: Int { mediaFiles.filter(\.isVideo).count }
        var audioCount: Int { mediaFiles.filter(\.isAudio).count }
    }

    private struct CachedMeta: Codable {
        var folder: String
        var name: String
        var updatedAt: Date
        var filePaths: [String: String]?
    }

    @Published private(set) var jobs: [String: Job] = [:]
    @Published private(set) var activeCount = 0
    @Published private(set) var downloadedDirNames: Set<String> = []
    @Published private(set) var cachedWorks: [CachedWork] = []
    @Published private(set) var totalCacheBytes: Int64 = 0

    private var running: Set<String> = []
    private var tasks: [String: Task<Void, Never>] = [:]

    private static let videoExts: Set<String> = ["mp4", "m4v", "mov", "mkv", "avi", "webm", "wmv", "flv", "ts"]
    private static let audioExts: Set<String> = ["mp3", "m4a", "aac", "wav", "flac", "ogg", "opus", "wma", "aiff", "caf"]
    private static let subtitleExts: Set<String> = ["srt", "vtt", "lrc", "ass", "ssa"]
    private static let metaFileName = ".meta.json"
    private static let coverFileName = ".cover.jpg"

    init() {
        scanCachedWorks()
    }

    var rootURL: URL {
        let d = FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0]
        return d.appendingPathComponent("字幕工具", isDirectory: true)
    }

    func job(_ folder: String) -> Job? { jobs[folder] }

    func refreshDownloadedIndex() {
        scanCachedWorks()
    }

    /// 扫描本地 `Documents/字幕工具` 全部离线缓存作品及大小
    func scanCachedWorks() {
        let fm = FileManager.default
        guard let dirURLs = try? fm.contentsOfDirectory(
            at: rootURL,
            includingPropertiesForKeys: [.isDirectoryKey, .contentModificationDateKey],
            options: [.skipsHiddenFiles]
        ) else {
            downloadedDirNames = []
            cachedWorks = []
            totalCacheBytes = 0
            return
        }

        var names: Set<String> = []
        var works: [CachedWork] = []
        var totalAll: Int64 = 0

        for dir in dirURLs {
            let values = try? dir.resourceValues(forKeys: [.isDirectoryKey, .contentModificationDateKey])
            guard values?.isDirectory == true else { continue }

            let fileURLs = (try? fm.contentsOfDirectory(
                at: dir,
                includingPropertiesForKeys: [.fileSizeKey, .isRegularFileKey],
                options: [.skipsHiddenFiles]
            )) ?? []

            var media: [CachedFile] = []
            var subs: [CachedFile] = []
            var others: [CachedFile] = []
            var workSize: Int64 = 0

            for f in fileURLs {
                let rv = try? f.resourceValues(forKeys: [.fileSizeKey, .isRegularFileKey])
                guard rv?.isRegularFile == true else { continue }
                let sz = Int64(rv?.fileSize ?? 0)
                workSize += sz
                let fn = f.lastPathComponent
                let ext = f.pathExtension.lowercased()
                let isVid = Self.videoExts.contains(ext)
                let isAud = Self.audioExts.contains(ext)
                let isSub = Self.subtitleExts.contains(ext)
                let item = CachedFile(id: f.path, name: fn, url: f, size: sz,
                                      isVideo: isVid, isAudio: isAud, isSubtitle: isSub)
                if isVid || isAud {
                    media.append(item)
                } else if isSub {
                    subs.append(item)
                } else {
                    others.append(item)
                }
            }

            let metaURL = dir.appendingPathComponent(Self.metaFileName)
            let meta = (try? Data(contentsOf: metaURL)).flatMap {
                try? JSONDecoder().decode(CachedMeta.self, from: $0)
            }
            let coverURL = dir.appendingPathComponent(Self.coverFileName)
            let hasCover = fm.fileExists(atPath: coverURL.path)

            if media.isEmpty && subs.isEmpty && others.isEmpty { continue }

            names.insert(dir.lastPathComponent)
            totalAll += workSize

            media.sort { $0.name.localizedStandardCompare($1.name) == .orderedAscending }
            subs.sort { $0.name.localizedStandardCompare($1.name) == .orderedAscending }
            others.sort { $0.name.localizedStandardCompare($1.name) == .orderedAscending }

            works.append(CachedWork(
                id: dir.lastPathComponent,
                name: meta?.name ?? dir.lastPathComponent,
                folder: meta?.folder,
                filePaths: meta?.filePaths,
                dirURL: dir,
                mediaFiles: media,
                subtitleFiles: subs,
                otherFiles: others,
                coverURL: hasCover ? coverURL : nil,
                totalSize: workSize,
                modifiedAt: values?.contentModificationDate
            ))
        }

        works.sort { ($0.modifiedAt ?? .distantPast) > ($1.modifiedAt ?? .distantPast) }
        downloadedDirNames = names
        cachedWorks = works
        totalCacheBytes = totalAll
    }

    func hasLocalFiles(workName: String) -> Bool {
        downloadedDirNames.contains(safeDirName(workName))
    }

    /// 是否已经下载过（目录里有任意文件）
    func isDownloaded(_ folder: String, name: String) -> Bool {
        let dir = dirFor(name: name)
        guard let items = try? FileManager.default.contentsOfDirectory(atPath: dir.path) else {
            return false
        }
        return items.contains { !$0.hasPrefix(".") }
    }

    private func safeDirName(_ name: String) -> String {
        name.replacingOccurrences(of: "/", with: "_")
    }

    private func dirFor(name: String) -> URL {
        rootURL.appendingPathComponent(safeDirName(name), isDirectory: true)
    }

    /// 已下载文件（存在才返回）
    func localURL(workName: String, fileName: String) -> URL? {
        let u = dirFor(name: workName).appendingPathComponent(fileName)
        return FileManager.default.fileExists(atPath: u.path) ? u : nil
    }

    /// 为离线作品构建播放队列。
    /// 关键：`path` 优先使用服务端原始 NAS 路径（`filePaths[name]` 或 `folder/name`），
    /// 这样离线播放上报/读取的进度与在线版完全共用同一条键，双向自动同步；
    /// `urlString` 仍指向本地 `file://`，保证无网秒开播放。
    func playableItems(for cached: CachedWork) -> [PlayableItem] {
        let videos = cached.mediaFiles.filter(\.isVideo)
        let audios = cached.mediaFiles.filter(\.isAudio)
        let source = videos.isEmpty ? audios : videos
        return source.map { f in
            let canonicalPath: String
            if let mapped = cached.filePaths?[f.name], !mapped.isEmpty {
                canonicalPath = mapped
            } else if let folder = cached.folder, !folder.isEmpty {
                let sep = folder.hasSuffix("/") ? "" : "/"
                canonicalPath = folder + sep + f.name
            } else {
                canonicalPath = f.url.path
            }
            return PlayableItem(path: canonicalPath,
                                name: f.name,
                                urlString: f.url.absoluteString,
                                seekable: f.isNativePlayable)
        }
    }

    func subtitleFiles(for cached: CachedWork) -> [SubtitleFile] {
        cached.subtitleFiles.map { f in
            SubtitleFile(name: f.name, path: f.url.path, rel: nil)
        }
    }

    func cancel(folder: String) {
        tasks[folder]?.cancel()
        tasks[folder] = nil
        running.remove(folder)
        if jobs[folder]?.state == .running || jobs[folder]?.state == .queued {
            jobs[folder]?.state = .cancelled
            jobs[folder]?.message = "已取消"
        }
    }

    func deleteWork(_ cached: CachedWork) {
        try? FileManager.default.removeItem(at: cached.dirURL)
        if let folder = cached.folder {
            jobs.removeValue(forKey: folder)
        }
        scanCachedWorks()
    }

    func deleteFile(_ file: CachedFile, in cached: CachedWork) {
        try? FileManager.default.removeItem(at: file.url)
        let remaining = (try? FileManager.default.contentsOfDirectory(
            at: cached.dirURL,
            includingPropertiesForKeys: nil,
            options: [.skipsHiddenFiles]
        )) ?? []
        if remaining.isEmpty {
            try? FileManager.default.removeItem(at: cached.dirURL)
        }
        scanCachedWorks()
    }

    func clearAllCache() {
        for folder in Array(tasks.keys) { cancel(folder: folder) }
        if FileManager.default.fileExists(atPath: rootURL.path) {
            try? FileManager.default.removeItem(at: rootURL)
        }
        jobs = [:]
        scanCachedWorks()
    }

    /// 入队下载：仅下载 MP4 视频与字幕文件（节约 iPad 空间，跳过 MKV/WAV/MP3 等大体积原档）。
    func enqueue(work: Work, app: AppModel) {
        let folder = work.folder
        guard running.insert(folder).inserted else { return }
        jobs[folder] = Job(id: folder, name: work.name, state: .queued)
        activeCount += 1

        let task = Task {
            defer {
                running.remove(folder)
                tasks.removeValue(forKey: folder)
                activeCount = max(0, activeCount - 1)
            }
            do {
                let detail = try await app.loadWork(folder: folder)
                guard let client = app.client else { throw APIError.notConfigured }

                // 仅保留 MP4 视频文件（去重，避免重复下载同名文件），节约 iPad 存储空间
                var files: [(path: String, name: String, isSubtitle: Bool)] = []
                var seenNames: Set<String> = []
                for v in (detail.videos ?? []) {
                    guard let p = v.path else { continue }
                    let fileName = v.name ?? (p as NSString).lastPathComponent
                    guard (fileName as NSString).pathExtension.lowercased() == "mp4" else { continue }
                    let key = fileName.lowercased()
                    if seenNames.insert(key).inserted {
                        files.append((p, fileName, false))
                    }
                }
                guard !files.isEmpty else {
                    throw APIError.http(0, "这部作品没有 MP4 视频文件可下载")
                }
                // 字幕文件一并下载（.srt / .vtt / .lrc / .ass / .ssa），离线与熄屏都能显示字幕
                for s in detail.subtitles {
                    let ext = (s.name as NSString).pathExtension.lowercased()
                    guard Self.subtitleExts.contains(ext) else { continue }
                    let key = s.name.lowercased()
                    if seenNames.insert(key).inserted {
                        files.append((s.path, s.name, true))
                    }
                }

                let dir = dirFor(name: work.name)
                try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)

                // 保存作品元数据（含本地文件名 -> 服务端原始路径映射）与本地封面缓存，离线浏览与进度同步都能完整对齐
                let filePathsMap = Dictionary(
                    files.filter { !$0.isSubtitle }.map { ($0.name, $0.path) },
                    uniquingKeysWith: { first, _ in first }
                )
                let meta = CachedMeta(folder: work.folder, name: work.name, updatedAt: Date(), filePaths: filePathsMap)
                if let metaData = try? JSONEncoder().encode(meta) {
                    try? metaData.write(to: dir.appendingPathComponent(Self.metaFileName))
                }
                let localCover = dir.appendingPathComponent(Self.coverFileName)
                if !FileManager.default.fileExists(atPath: localCover.path),
                   let coverPath = detail.work.cover?.url ?? work.cover?.url,
                   let coverURL = client.absoluteURL(forServerPath: coverPath),
                   let imgData = try? await client.imageData(url: coverURL),
                   !imgData.isEmpty {
                    try? imgData.write(to: localCover)
                }

                jobs[folder]?.total = files.count
                jobs[folder]?.state = .running

                var okCount = 0, failCount = 0
                for f in files {
                    if Task.isCancelled {
                        jobs[folder]?.state = .cancelled
                        jobs[folder]?.message = "已取消"
                        scanCachedWorks()
                        return
                    }
                    let target = dir.appendingPathComponent(f.name)
                    if let attrs = try? FileManager.default.attributesOfItem(atPath: target.path),
                       let sz = attrs[.size] as? Int64, sz > 0 {
                        okCount += 1
                        jobs[folder]?.done = okCount + failCount
                        continue
                    }
                    let reqURL: URL? = f.isSubtitle
                        ? client.url(path: "/api/files", query: ["path": f.path, "inline": "1"])
                        : client.url(path: "/api/stream", query: ["path": f.path])
                    guard let url = reqURL ?? client.absoluteURL(forServerPath: f.path) else {
                        failCount += 1
                        jobs[folder]?.done = okCount + failCount
                        continue
                    }
                    do {
                        var req = URLRequest(url: url)
                        for (k, v) in client.mediaHTTPHeaders {
                            req.setValue(v, forHTTPHeaderField: k)
                        }
                        // 必须走 client.session，防止未登录 302 重定向被 URLSession.shared 跟随后把登录 HTML 存成本地文件
                        let (tmp, resp) = try await client.session.download(for: req)
                        if let http = resp as? HTTPURLResponse {
                            if !(200...299).contains(http.statusCode) {
                                try? FileManager.default.removeItem(at: tmp)
                                throw APIError.http(http.statusCode, nil)
                            }
                            if let mime = http.mimeType?.lowercased(), mime.contains("text/html") {
                                try? FileManager.default.removeItem(at: tmp)
                                throw APIError.unauthorized
                            }
                        }
                        try? FileManager.default.removeItem(at: target)
                        try FileManager.default.moveItem(at: tmp, to: target)
                        okCount += 1
                    } catch {
                        failCount += 1
                    }
                    jobs[folder]?.done = okCount + failCount
                }

                scanCachedWorks()
                jobs[folder]?.state = failCount == 0 ? .done : .failed
                jobs[folder]?.message = failCount == 0
                    ? "已下载 \(okCount) 个文件"
                    : "完成 \(okCount)，失败 \(failCount)"
            } catch {
                if !Task.isCancelled {
                    jobs[folder]?.state = .failed
                    jobs[folder]?.message = (error as? LocalizedError)?.errorDescription
                        ?? "下载失败"
                }
            }
        }
        tasks[folder] = task
    }

    /// 批量下载
    func enqueue(works: [Work], app: AppModel) {
        for w in works { enqueue(work: w, app: app) }
    }

    func clearFinished() {
        jobs = jobs.filter { $0.value.state == .running || $0.value.state == .queued }
    }

    static func formatBytes(_ bytes: Int64) -> String {
        ByteCountFormatter.string(fromByteCount: bytes, countStyle: .file)
    }
}
