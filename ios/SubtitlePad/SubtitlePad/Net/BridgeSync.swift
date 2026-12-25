import Foundation

/// NAS 进度同步（`player_bridge` :8010）。
///
/// 这是文档【3】说的那套机制：每个作品根目录下的 `_ASMR播放器同步.txt`
/// 由 bridge 读写，PC / 安卓 / iPad 三方共享。**不新建第二种同步文件。**
extension APIClient {

    /// 实时读盘拿全部作品的最新进度（bridge 每次请求都现读，没有缓存）。
    func bridgeProgress() async throws -> [BridgeProgressItem] {
        var req = URLRequest(url: baseURL.appendingPathComponent("api/player/progress"))
        req.setValue("application/json", forHTTPHeaderField: "Accept")
        let (d, h) = try await session.data(for: req)
        guard let http = h as? HTTPURLResponse else { throw APIError.transport("无响应") }
        try check(http, d)
        do {
            return try JSONDecoder().decode(BridgeProgressResponse.self, from: d).items ?? []
        } catch {
            throw APIError.decoding(String(describing: error))
        }
    }

    /// 上报进度。`audio` 必须是**作品内相对路径**（文档 3.5 明确要求）。
    @discardableResult
    func pushBridge(device: String, items: [BridgeSyncRequest.BridgeSyncItem]) async throws -> Int {
        let body = try JSONEncoder().encode(BridgeSyncRequest(device: device, items: items))
        var req = URLRequest(url: baseURL.appendingPathComponent("api/player/progress"))
        req.httpMethod = "POST"
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.httpBody = body
        let (d, h) = try await session.data(for: req)
        guard let http = h as? HTTPURLResponse else { throw APIError.transport("无响应") }
        try check(http, d)
        struct Resp: Decodable { var written: Int? }
        return (try? JSONDecoder().decode(Resp.self, from: d))?.written ?? 0
    }
}

extension BridgeProgressItem {
    /// 相对作品目录的路径：bridge 给的 audio 是「作品目录 + 相对路径」。
    /// 用 folder 前缀比对（两端可能一边是 /Volumes/… 一边是 UNC）。
    func relPath(workFolder: String) -> String? {
        if audio.hasPrefix(workFolder) {
            var r = String(audio.dropFirst(workFolder.count))
            while r.hasPrefix("/") { r.removeFirst() }
            return r
        }
        // 退化：按路径尾段匹配（取音频文件名）
        return (audio as NSString).lastPathComponent.isEmpty
            ? nil : (audio as NSString).lastPathComponent
    }
}
