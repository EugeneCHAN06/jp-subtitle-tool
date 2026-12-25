import Foundation
import SwiftUI
import Combine

/// 应用级状态：连接、作品库、续播。
/// 所有网络调用都在这里收口，视图只读状态、发意图。
@MainActor
final class AppModel: ObservableObject {

    enum Phase: Equatable {
        case idle           // 还没配服务器
        case connecting
        case needsAuth      // 服务器要口令
        case ready
        case failed(String)
    }

    @Published private(set) var phase: Phase = .idle
    @Published private(set) var roots: [LibraryRoot] = []
    @Published private(set) var info: ServerInfo?
    @Published private(set) var resumeState: PlaybackStatePayload?
    @Published private(set) var history: [HistoryItem] = []
    @Published private(set) var recent: [RecentItem] = []
    /// NAS 同步回来的进度（key = 音轨绝对路径）
    @Published private(set) var nasProgress: [String: BridgeProgressItem] = [:]
    @Published private(set) var lastSyncText: String = ""
    @Published private(set) var isScanning = false
    @Published private(set) var lastSyncAt: Date?
    @Published private(set) var isSyncing = false
    @Published private(set) var serverHasRecent = true
    @Published private(set) var isLoadingHistory = false
    @Published private(set) var isLoadingLibrary = false
    @Published private(set) var viewingOffline = false
    @Published private(set) var isResolvingQC = false
    @Published var qcStatusText: String = ""
    @Published var searchText: String = ""
    @Published var showSettings = false
    @Published var section: MainSection = {
        #if DEBUG
        if let s = ProcessInfo.processInfo.environment["SUBTITLE_SECTION"],
           let m = MainSection(rawValue: s) { return m }
        #endif
        return .library
    }()

    let store: ServerStore
    private(set) var client: APIClient?
    private(set) var bridge: APIClient?

    /// 本地离线播放进度记录（持久化到 UserDefaults，断网时先放本地，连上 NAS 或点手动同步后自动回写）
    struct LocalOfflineRecord: Codable, Hashable {
        var audio: String
        var folder: String
        var workName: String
        var track: String
        var position: Double
        var duration: Double
        var updatedAt: Date
        var dirty: Bool
    }

    private static let offlineRecordsKey = "offline.progress.records"

    @Published private(set) var localProgress: [String: LocalOfflineRecord] = AppModel.loadOfflineRecords()

    private static func loadOfflineRecords() -> [String: LocalOfflineRecord] {
        guard let data = UserDefaults.standard.data(forKey: offlineRecordsKey),
              let map = try? JSONDecoder().decode([String: LocalOfflineRecord].self, from: data) else {
            return [:]
        }
        return map
    }

    private func persistOfflineRecords() {
        if let data = try? JSONEncoder().encode(localProgress) {
            UserDefaults.standard.set(data, forKey: Self.offlineRecordsKey)
        }
    }

    var dirtyOfflineCount: Int {
        localProgress.values.filter(\.dirty).count
    }

    /// 供「离线缓存」判断是否有待同步的本地进度
    func hasDirtyProgress(for cached: DownloadManager.CachedWork) -> Bool {
        let folder = (cached.folder ?? "").nfc
        let names = Set(cached.mediaFiles.map { $0.name.nfc })
        return localProgress.values.contains { rec in
            guard rec.dirty else { return false }
            if !folder.isEmpty && rec.folder.nfc == folder { return true }
            return names.contains(rec.track.nfc) && rec.workName.nfc == cached.name.nfc
        }
    }

    /// 为离线缓存作品寻找最佳续播位置（优先：未同步本地记录 -> 当前 resumeState -> NAS 进度 -> 历史记录）
    func bestOfflineResume(for cached: DownloadManager.CachedWork,
                           items: [PlayableItem]) -> (index: Int, position: Double)? {
        guard !items.isEmpty else { return nil }
        let folder = (cached.folder ?? "").nfc

        func matchIndex(audio: String, name: String) -> Int? {
            let normAudio = audio.nfc
            if let i = items.firstIndex(where: { $0.path.nfc == normAudio }) { return i }
            let normName = name.nfc
            if let i = items.firstIndex(where: { $0.name.nfc == normName }) { return i }
            let base = (normAudio as NSString).lastPathComponent.nfc
            return items.firstIndex(where: { $0.name.nfc == base })
        }

        var best: (idx: Int, pos: Double, date: Date, dirty: Bool)?

        // 1) 本地持久化进度（离线播放刚产生的记录优先）
        for rec in localProgress.values where rec.position > 5 {
            guard folder.isEmpty || rec.folder.nfc == folder || rec.workName.nfc == cached.name.nfc else { continue }
            guard let idx = matchIndex(audio: rec.audio, name: rec.track) else { continue }
            let candidate = (idx, rec.position, rec.updatedAt, rec.dirty)
            if let cur = best {
                if (candidate.3 && !cur.dirty) || (candidate.3 == cur.dirty && candidate.2 > cur.date) {
                    best = candidate
                }
            } else {
                best = candidate
            }
        }
        if let best { return (best.idx, best.pos) }

        // 2) 当前内存/服务端 resumeState
        if let rs = resumeState, let pos = rs.position, pos > 5, let ra = rs.audio {
            let rf = (rs.folder ?? "").nfc
            if folder.isEmpty || rf.isEmpty || rf == folder,
               let idx = matchIndex(audio: ra, name: (ra as NSString).lastPathComponent) {
                return (idx, pos)
            }
        }

        // 3) NAS 同步进度（按最新更新时间挑一条）
        let nasBest = items.enumerated().compactMap { idx, item -> (Int, Double, String)? in
            guard let entry = nasEntry(for: item.path), let pos = entry.position, pos > 5 else { return nil }
            return (idx, pos, entry.updated ?? "")
        }.sorted { $0.2 > $1.2 }.first
        if let nasBest { return (nasBest.0, nasBest.1) }

        // 4) 历史记录
        for rec in recent where (rec.position ?? 0) > 5 && rec.finished != true {
            let rf = (rec.folder ?? "").nfc
            if folder.isEmpty || rf.isEmpty || rf == folder,
               let idx = matchIndex(audio: rec.audio, name: (rec.audio as NSString).lastPathComponent) {
                return (idx, rec.position ?? 0)
            }
        }
        return nil
    }

    private func bridgeCandidates(audio: String, folder: String?) -> [String] {
        let parts = audio.split(separator: "/").map(String.init)
        var candidates: [String] = []
        for skip in 0..<max(0, parts.count - 1) {
            candidates.append(parts[skip...].joined(separator: "/"))
        }
        if let folder, !folder.isEmpty, audio.hasPrefix(folder) {
            var rel = String(audio.dropFirst(folder.count))
            while rel.hasPrefix("/") { rel.removeFirst() }
            if !rel.isEmpty, !candidates.contains(rel) {
                candidates.append(rel)
            }
        }
        return candidates
    }

    /// 同步进度。
    /// - 自动扫描本地所有 `dirty` 的离线播放记录并推送回 NAS（连接上 NAS 自动触发 + 手动同步也会触发）。
    /// - Parameter pushBack: true 时（手动同步）额外拉取最新本机 resumeState 并一并回写。
    func syncFromNAS(pushBack: Bool = false) async {
        guard let url = store.bridgeURL else {
            lastSyncText = dirtyOfflineCount > 0
                ? "离线已保存 \(dirtyOfflineCount) 条待同步记录（未配置同步服务）"
                : "未配置同步服务地址"
            return
        }
        isSyncing = true
        defer { isSyncing = false }
        if bridge?.baseURL != url {
            bridge?.invalidate()
            bridge = APIClient(baseURL: url)
        }
        guard let b = bridge else { return }
        do {
            let df = DateFormatter()
            df.dateFormat = "yyyy-MM-dd HH:mm"

            // ① 先翻阅并上传全部本地离线播放记录（dirty == true）
            var pushedCount = 0
            let dirtyKeys = localProgress.filter { $0.value.dirty && $0.value.position > 2 }.map(\.key)
            for key in dirtyKeys {
                guard let rec = localProgress[key] else { continue }
                let cands = bridgeCandidates(audio: rec.audio, folder: rec.folder)
                for cand in cands {
                    let item = BridgeSyncRequest.BridgeSyncItem(
                        audio: cand,
                        track: rec.track.isEmpty ? (rec.audio as NSString).lastPathComponent : rec.track,
                        position: rec.position,
                        duration: rec.duration)
                    if let n = try? await b.pushBridge(
                        device: "iPad 离线同步 " + df.string(from: Date()), items: [item]), n > 0 {
                        localProgress[key]?.dirty = false
                        pushedCount += 1
                        break
                    }
                }
            }
            if pushedCount > 0 {
                persistOfflineRecords()
                // 若有在线客户端，顺便把最新一条离线记录写入服务端 playback_state
                if let c = client,
                   let latest = dirtyKeys.compactMap({ localProgress[$0] }).max(by: { $0.updatedAt < $1.updatedAt }) {
                    var payload = PlaybackStatePayload()
                    payload.audio = latest.audio
                    payload.folder = latest.folder
                    payload.work = latest.workName
                    payload.title = latest.track
                    payload.position = latest.position
                    payload.duration = latest.duration
                    try? await c.savePlaybackState(payload)
                }
            }

            // ② 再从 NAS 拉取最新进度表
            let items = try await b.bridgeProgress()
            var map: [String: BridgeProgressItem] = [:]
            for it in items { map[it.audio] = it }
            nasProgress = map
            let works = Set(items.compactMap { $0.track }).count
            lastSyncAt = Date()
            lastSyncText = "已同步 \(items.count) 条进度"
                + (items.isEmpty ? "（NAS 上还没有播放记录）" : " · \(works) 条音轨")
            if pushedCount > 0 {
                lastSyncText += " · 已上传 \(pushedCount) 条离线记录"
            }

            // ③ 手动同步时，若当前 resumeState 不在已上传的 dirty 集合内，再兜底回写一次
            if pushBack {
                await loadResumeState()
            }
            if pushBack, let st = resumeState,
               let audio = st.audio, (st.position ?? 0) > 5,
               !dirtyKeys.contains(audio.nfc) {
                for cand in bridgeCandidates(audio: audio, folder: st.folder) {
                    let item = BridgeSyncRequest.BridgeSyncItem(
                        audio: cand,
                        track: (audio as NSString).lastPathComponent,
                        position: st.position ?? 0,
                        duration: st.duration ?? 0)
                    if let n = try? await b.pushBridge(
                        device: "iPad 同步 " + df.string(from: Date()), items: [item]), n > 0 {
                        lastSyncText += " · 已回写 1 条"
                        break
                    }
                }
            }
        } catch {
            let pending = dirtyOfflineCount
            lastSyncText = "同步失败：" + ((error as? LocalizedError)?.errorDescription ?? "连不上 8010")
                + (pending > 0 ? "（本地保留 \(pending) 条待同步）" : "")
        }
    }

    /// NAS 上这条音轨的进度（按完整路径或作品内相对路径匹配，不跨作品仅按文件名匹配）
    func nasEntry(for path: String) -> BridgeProgressItem? {
        guard !path.isEmpty else { return nil }
        if let hit = nasProgress[path] { return hit }
        let normPath = path.nfc
        if let exact = nasProgress.first(where: { key, _ in
            let normKey = key.nfc
            if normKey == normPath { return true }
            return normKey.contains("/") && normPath.hasSuffix("/" + normKey)
        })?.value {
            return exact
        }
        // 离线缓存与在线路径层级可能不同（例如含 02_本編(MP3)/ 子目录或不同盘符），
        // 按「相同文件名 + 共享作品目录名」安全兜底匹配，避免跨作品串号。
        let normFile = (normPath as NSString).lastPathComponent
        guard !normFile.isEmpty else { return nil }
        let genericDirs: Set<String> = ["Volumes", "公用", "ASMR", "Documents", "OfflineWorks", "var", "mobile", "Containers", "Data", "Application", "mp3", "MP3", "wav", "WAV", "bonus", "02_本編(MP3)", "03_おまけ音源(施術音のみMP3)"]
        let pathParts = Set(normPath.split(separator: "/").dropLast().map(String.init).filter { !genericDirs.contains($0) })
        return nasProgress.first { key, _ in
            let normKey = key.nfc
            guard (normKey as NSString).lastPathComponent == normFile else { return false }
            let keyParts = normKey.split(separator: "/").dropLast().map(String.init)
            return keyParts.contains { pathParts.contains($0) && $0.count >= 2 }
        }?.value
    }

    /// NAS 上这条音轨的进度（秒）
    func nasPosition(for path: String) -> Double? {
        nasEntry(for: path)?.position
    }

    init(store: ServerStore) {
        self.store = store
    }

    var allWorks: [Work] {
        roots.flatMap { $0.works ?? [] }
    }

    var filteredWorks: [Work] {
        let q = searchText.trimmingCharacters(in: .whitespaces)
        guard !q.isEmpty else { return allWorks }
        return allWorks.filter { $0.name.localizedCaseInsensitiveContains(q) }
    }

    var filteredRoots: [(LibraryRoot, [Work])] {
        let q = searchText.trimmingCharacters(in: .whitespaces)
        return roots.compactMap { root in
            let works = (root.works ?? []).filter {
                q.isEmpty || $0.name.localizedCaseInsensitiveContains(q)
            }
            return works.isEmpty ? nil : (root, works)
        }
    }

    var isConnected: Bool { phase == .ready }

    func enterOfflineCache() {
        viewingOffline = true
        section = .cache
    }

    func exitOfflineToConnect() {
        viewingOffline = false
    }

    /// 主动解析群晖 QuickConnect ID 并探测可达地址；成功探测到后自动回填。
    func resolveQuickConnect(id: String) async -> QuickConnectResolver.Resolution {
        isResolvingQC = true
        defer { isResolvingQC = false }
        let res = await QuickConnectResolver.resolveAndProbe(rawID: id)
        if !res.qcID.isEmpty {
            store.quickConnectID = res.qcID
        }
        if let local = res.reachableLocal {
            store.serverURLString = local
        }
        if let remote = res.reachableRemote {
            store.remoteURLString = remote
        }
        qcStatusText = res.message
        return res
    }

    // MARK: - 连接

    func connect() async {
        phase = .connecting
        var lastError = "没有可用的服务器地址"

        struct Target {
            let url: String
            let isRemote: Bool
            let fastProbe: Bool
        }

        var targets: [Target] = []
        let localURL = store.normalizedURLString()
        let remoteURL = store.normalizedRemoteURLString()

        switch store.connectionMode {
        case .auto:
            if store.baseURL != nil {
                targets.append(Target(url: localURL, isRemote: false,
                                      fastProbe: !remoteURL.isEmpty || !store.quickConnectID.isEmpty))
            }
            if !remoteURL.isEmpty, remoteURL != localURL {
                targets.append(Target(url: remoteURL, isRemote: true, fastProbe: false))
            }
        case .localOnly:
            if store.baseURL != nil {
                targets.append(Target(url: localURL, isRemote: false, fastProbe: false))
            }
        case .remoteOnly:
            if !remoteURL.isEmpty {
                targets.append(Target(url: remoteURL, isRemote: true, fastProbe: false))
            }
        }

        // 若没有直接可用的远程地址但填了 QuickConnect ID，则动态探测补充候选
        if targets.isEmpty || (store.connectionMode != .localOnly && remoteURL.isEmpty && !store.quickConnectID.isEmpty) {
            if store.connectionMode == .remoteOnly || targets.isEmpty {
                let res = await resolveQuickConnect(id: store.quickConnectID)
                if let r = res.reachableRemote {
                    targets.append(Target(url: r, isRemote: true, fastProbe: false))
                }
                if store.connectionMode != .remoteOnly, let l = res.reachableLocal, !targets.contains(where: { $0.url == l }) {
                    targets.append(Target(url: l, isRemote: false, fastProbe: false))
                }
            }
        }

        // 先依次尝试已有候选；若全失败且配置了 QuickConnect ID，再兜底解析一次
        var didTryQC = false
        var idx = 0
        while idx < targets.count {
            let target = targets[idx]
            idx += 1
            guard let base = URL(string: target.url) else { continue }
            client?.invalidate()
            let c = APIClient(baseURL: base)
            self.client = c
            do {
                if target.fastProbe {
                    _ = try await c.ping(timeout: 3.0)
                } else {
                    _ = try? await c.ping(timeout: 5.0)
                }
                let auth = try await c.authStatus()

                // ① 已有有效 cookie
                if auth.loggedIn == true {
                    store.activeIsRemote = target.isRemote
                    viewingOffline = false
                    phase = .ready
                    await refreshAll()
                    return
                }
                // ② 本机：服务端只在回环请求里回传口令，拿它自动登录
                if let pw = auth.password, !pw.isEmpty,
                   try await c.login(password: pw) {
                    store.activeIsRemote = target.isRemote
                    viewingOffline = false
                    phase = .ready
                    await refreshAll()
                    return
                }
                // ③ 局域网/远程：用用户填过/注入的口令
                if !store.password.isEmpty,
                   try await c.login(password: store.password) {
                    store.activeIsRemote = target.isRemote
                    viewingOffline = false
                    phase = .ready
                    await refreshAll()
                    return
                }
                // ④ 服务器可达但要口令：停在登录页
                store.activeIsRemote = target.isRemote
                phase = .needsAuth
                return
            } catch {
                lastError = (error as? LocalizedError)?.errorDescription
                    ?? error.localizedDescription
                if idx == targets.count && !didTryQC && store.connectionMode != .localOnly && !store.quickConnectID.isEmpty {
                    didTryQC = true
                    let res = await resolveQuickConnect(id: store.quickConnectID)
                    if let r = res.reachableRemote, !targets.contains(where: { $0.url == r }) {
                        targets.append(Target(url: r, isRemote: true, fastProbe: false))
                    }
                    if store.connectionMode != .remoteOnly, let l = res.reachableLocal, !targets.contains(where: { $0.url == l }) {
                        targets.append(Target(url: l, isRemote: false, fastProbe: false))
                    }
                }
            }
        }
        phase = .failed(lastError)
    }

    func login(password: String) async {
        guard let c = client else { return }
        phase = .connecting
        do {
            let ok = try await c.login(password: password)
            if ok {
                store.password = password
                viewingOffline = false
                phase = .ready
                await refreshAll()
            } else {
                phase = .needsAuth
            }
        } catch {
            phase = .needsAuth
        }
    }

    func refreshAll() async {
        // 和服务端桌面版一致：进作品库先做一次增量更新，
        // 这样在 NAS 上新放进来的作品不用重启就能出现。
        if let c = client {
            let added = await c.autoScan()
            if added > 0 { NSLog("AUTOSCAN added=%d", added) }
        }
        await loadLibrary()
        await loadResumeState()
        await loadRecent()
        if let c = client { info = try? await c.info() }
        await syncFromNAS()          // 启动时同步一次（用户要求：不实时编辑文档）
    }

    /// 手动强制重扫（设置页按钮用）。
    func rescanLibrary() async {
        guard let c = client else { return }
        isScanning = true
        defer { isScanning = false }
        _ = await c.autoScan(force: true)
        await loadLibrary()
    }

    func loadLibrary() async {
        guard let c = client else { return }
        isLoadingLibrary = true
        defer { isLoadingLibrary = false }
        do {
            let resp: LibraryRootsResponse
            do {
                resp = try await c.libraryFast()      // 首选：毫秒级
                NSLog("FAST_LIBRARY_OK count=%d roots=%d", resp.roots.count, resp.count ?? -1)
            } catch {
                NSLog("FAST_LIBRARY_FAIL %@", String(describing: error))
                resp = try await c.libraryRoots()     // 回退：未打补丁的服务端（很慢）
            }
            roots = resp.roots
            if phase == .idle || phase == .connecting { phase = .ready }
        } catch {
            if roots.isEmpty {
                phase = .failed((error as? LocalizedError)?.errorDescription ?? "读取作品库失败")
            }
        }
    }

    /// 优先用 /api/recent（观看历史带进度）；服务端没打补丁时退回 /api/history。
    func loadRecent() async {
        guard let c = client else { return }
        isLoadingHistory = true
        defer { isLoadingHistory = false }
        do {
            recent = try await c.recent()
            serverHasRecent = true
        } catch {
            serverHasRecent = false
            recent = []
            history = (try? await c.history()) ?? []
        }
    }

    func work(forFolder folder: String?) -> Work? {
        guard let folder, !folder.isEmpty else { return nil }
        return allWorks.first { $0.folder == folder }
    }

    func loadHistory() async {
        guard let c = client else { return }
        isLoadingHistory = true
        defer { isLoadingHistory = false }
        history = (try? await c.history()) ?? []
    }

    /// 把历史记录映射回作品库里的作品：媒体绝对路径落在哪个作品目录下。
    func work(for item: HistoryItem) -> Work? {
        let paths = item.mediaPaths.map { ($0 as NSString).deletingLastPathComponent }
        guard !paths.isEmpty else { return nil }
        return allWorks.first { w in
            paths.contains { $0 == w.folder || $0.hasPrefix(w.folder + "/") }
        }
    }

    func updateLocalResumeState(_ state: PlaybackStatePayload) {
        resumeState = state
        guard let audio = state.audio, !audio.isEmpty, let pos = state.position, pos > 2 else { return }
        let key = audio.nfc
        let track = (state.title?.isEmpty == false ? state.title! : (audio as NSString).lastPathComponent)
        let rec = LocalOfflineRecord(
            audio: audio,
            folder: state.folder ?? "",
            workName: state.work ?? "",
            track: track,
            position: pos,
            duration: state.duration ?? 0,
            updatedAt: Date(),
            dirty: true
        )
        localProgress[key] = rec
        persistOfflineRecords()
    }

    private func loadResumeState() async {
        guard let c = client else { return }
        resumeState = try? await c.playbackState()
    }

    func disconnect() {
        client?.invalidate()
        client = nil
        bridge?.invalidate()
        bridge = nil
        store.activeIsRemote = false
        roots = []
        resumeState = nil
        phase = .idle
    }

    // MARK: - 作品详情

    func loadWork(folder: String) async throws -> WorkDetail {
        guard let c = client else { throw APIError.notConfigured }
        return try await c.work(folder: folder)
    }

    func loadSubtitles(path: String) async throws -> [SubtitleCue] {
        guard let c = client else { throw APIError.notConfigured }
        let text = try await c.subtitleText(path: path)
        return SRTDecoder.parse(text)
    }

    // MARK: - 封面

    func imageURL(forServerPath p: String?) -> URL? {
        guard let p, !p.isEmpty, let c = client else { return nil }
        return c.absoluteURL(forServerPath: p)
    }

    func fetchImage(_ url: URL) async -> Data? {
        guard let c = client else { return nil }
        return try? await c.imageData(url: url)
    }
}
