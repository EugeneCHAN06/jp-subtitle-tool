import Foundation

/// 群晖 QuickConnect 地址解析器（适用于群晖 NAS）。
///
/// 通过 Synology QuickConnect 目录服务（global.quickconnect.cn / global.quickconnect.to）
/// 查询 QuickConnect ID 对应的局域网 IP、DDNS 域名与公网 IP，并探测 `:8000` 端口是否可达。
enum QuickConnectResolver {

    struct Candidate: Identifiable, Hashable {
        enum Kind: String {
            case local = "局域网"
            case ddns = "DDNS"
            case externalIPv4 = "公网 IPv4"
            case externalIPv6 = "公网 IPv6"
        }
        let kind: Kind
        let urlString: String
        var id: String { urlString }
    }

    struct Resolution {
        let qcID: String
        let candidates: [Candidate]
        let reachableLocal: String?
        let reachableRemote: String?
        let message: String
    }

    /// 从用户输入中提取纯 QuickConnect ID（兼容 `myid`、`https://myid.quickconnect.to`、`http://quickconnect.cn/myid`）。
    static func cleanID(_ raw: String) -> String {
        var s = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        if s.isEmpty { return "" }
        if let u = URL(string: s.contains("://") ? s : "https://" + s),
           let host = u.host?.lowercased() {
            if host.hasSuffix(".quickconnect.to") || host.hasSuffix(".quickconnect.cn") {
                return host.split(separator: ".").first.map(String.init) ?? s
            }
            if host == "quickconnect.to" || host == "quickconnect.cn" {
                let seg = u.path.split(separator: "/").first.map(String.init) ?? ""
                if !seg.isEmpty { return seg }
            }
        }
        if let dot = s.firstIndex(of: ".") {
            s = String(s[..<dot])
        }
        return s.trimmingCharacters(in: CharacterSet(charactersIn: "/ "))
    }

    /// 查询 QuickConnect 目录并逐个探测 `:8000/api/ping`。
    static func resolveAndProbe(rawID: String) async -> Resolution {
        let qcID = cleanID(rawID)
        guard !qcID.isEmpty else {
            return Resolution(qcID: "", candidates: [], reachableLocal: nil, reachableRemote: nil,
                              message: "请输入群晖 QuickConnect ID")
        }

        let endpoints = [
            "https://global.quickconnect.cn/Serv.php",
            "https://global.quickconnect.to/Serv.php",
        ]

        var parsedCandidates: [Candidate] = []
        var lastErr: String = ""

        for ep in endpoints {
            do {
                let cands = try await fetchServerInfo(qcID: qcID, endpoint: ep)
                if !cands.isEmpty {
                    parsedCandidates = cands
                    break
                }
            } catch {
                lastErr = error.localizedDescription
            }
        }

        guard !parsedCandidates.isEmpty else {
            let detail = lastErr.isEmpty ? "未找到可用网络地址" : lastErr
            return Resolution(qcID: qcID, candidates: [], reachableLocal: nil, reachableRemote: nil,
                              message: "QuickConnect 解析失败（\(detail)）。请确认 QuickConnect ID 正确，或直接填写远程 DDNS / 反代地址。")
        }

        var localHit: String?
        var remoteHit: String?
        for c in parsedCandidates {
            if await ping(urlString: c.urlString) {
                if c.kind == .local {
                    if localHit == nil { localHit = c.urlString }
                } else {
                    if remoteHit == nil { remoteHit = c.urlString }
                }
            }
        }

        if let hit = remoteHit ?? localHit {
            let desc = remoteHit != nil ? "已探测到可直连的远程地址：\(hit)" : "已探测到可直连的局域网地址：\(hit)"
            return Resolution(qcID: qcID, candidates: parsedCandidates,
                              reachableLocal: localHit, reachableRemote: remoteHit,
                              message: desc)
        } else {
            let list = parsedCandidates.map { "\($0.kind.rawValue): \($0.urlString)" }.joined(separator: "；")
            return Resolution(qcID: qcID, candidates: parsedCandidates,
                              reachableLocal: nil, reachableRemote: nil,
                              message: "已解析到 NAS（\(list)），但 8000 端口暂不可达。群晖 QuickConnect 官方中继仅代理 DSM（5000/5001），远程访问 8000/8010 需配合端口转发、DSM 反向代理或 Tailscale/VPN。")
        }
    }

    private static func fetchServerInfo(qcID: String, endpoint: String) async throws -> [Candidate] {
        guard let url = URL(string: endpoint) else { return [] }
        let payload: [String: Any] = [
            "version": 1,
            "command": "get_server_info",
            "stop_when_error": false,
            "stop_when_success": false,
            "id": "dsm_portal_https",
            "serverID": qcID,
            "is_go_info": false,
        ]
        let body = try JSONSerialization.data(withJSONObject: payload)
        var req = URLRequest(url: url)
        req.httpMethod = "POST"
        req.timeoutInterval = 8
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.httpBody = body

        let (data, _) = try await URLSession.shared.data(for: req)
        guard let obj = try JSONSerialization.jsonObject(with: data) as? [String: Any] else {
            return []
        }

        // 若返回区域重定向站点（sites），递归查一次首推站点
        if let errno = obj["errno"] as? Int, errno != 0,
           let sites = obj["sites"] as? [String], let firstSite = sites.first,
           !endpoint.contains(firstSite) {
            return try await fetchServerInfo(qcID: qcID, endpoint: "https://\(firstSite)/Serv.php")
        }

        guard let server = obj["server"] as? [String: Any] else { return [] }
        var out: [Candidate] = []
        var seen: Set<String> = []

        func append(_ kind: Candidate.Kind, _ urlStr: String) {
            if seen.insert(urlStr).inserted {
                out.append(Candidate(kind: kind, urlString: urlStr))
            }
        }

        if let ifaces = server["interface"] as? [[String: Any]] {
            for iface in ifaces {
                if let ip = iface["ip"] as? String, !ip.isEmpty, ip != "NULL", !ip.hasPrefix("127.") {
                    append(.local, "http://\(ip):8000")
                }
            }
        }
        if let ddns = server["ddns"] as? String, !ddns.isEmpty, ddns != "NULL" {
            append(.ddns, "http://\(ddns):8000")
        }
        if let ext = server["external"] as? [String: Any] {
            if let ip = ext["ip"] as? String, !ip.isEmpty, ip != "NULL" {
                append(.externalIPv4, "http://\(ip):8000")
            }
            if let v6 = ext["ipv6"] as? String, !v6.isEmpty, v6 != "::", v6 != "NULL", !v6.hasPrefix("fe80") {
                append(.externalIPv6, "http://[\(v6)]:8000")
            }
        }
        return out
    }

    private static func ping(urlString: String) async -> Bool {
        guard let base = URL(string: urlString) else { return false }
        var req = URLRequest(url: base.appendingPathComponent("api/ping"))
        req.timeoutInterval = 3.5
        guard let (data, resp) = try? await URLSession.shared.data(for: req),
              let http = resp as? HTTPURLResponse, (200...299).contains(http.statusCode),
              let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              (obj["ok"] as? Bool) == true else {
            return false
        }
        return true
    }
}
