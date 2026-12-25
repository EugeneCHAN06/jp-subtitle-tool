import Foundation
import CoreGraphics

/// 一条字幕。双语文件按**位置**取行：第 1 行中文、第 2 行日文。
/// 这是桌面版踩过的坑——按「含不含假名」分类会把坏行判成两行日语。
struct SubtitleCue: Identifiable, Hashable {
    let id = UUID()
    var start: Double
    var end: Double
    var zh: String
    var ja: String

    var isEmpty: Bool { zh.isEmpty && ja.isEmpty }
}

/// 字幕样式。默认值刻意与桌面版不同（桌面是黑字白边），
/// 因为 iPad 播放页背景偏暗，白字黑边可读性更好；设置里提供「桌面配色」开关可切回。
struct SubtitleStyle: Codable, Equatable {
    var fontSize: Double      // 相对基准（桌面默认 24）
    var mode: Mode            // 双语 / 仅中文 / 仅日文
    var fillHex: String
    var strokeHex: String
    var strokeWidth: Double
    var bottomInset: Double

    enum Mode: String, Codable, CaseIterable, Identifiable {
        case both, zh, ja
        var id: String { rawValue }
        var label: String {
            switch self {
            case .both: return "双语"
            case .zh: return "仅中文"
            case .ja: return "仅日文"
            }
        }
    }

    static let `default` = SubtitleStyle(
        fontSize: 30,
        mode: .both,
        fillHex: "#FFFFFF",
        strokeHex: "#000000",
        strokeWidth: 3.2,
        bottomInset: 64
    )

    /// 桌面版配色：黑字白边（字号 24 / 对齐 2 / 边距 V50）
    static let desktop = SubtitleStyle(
        fontSize: 24,
        mode: .both,
        fillHex: "#000000",
        strokeHex: "#FFFFFF",
        strokeWidth: 2.4,
        bottomInset: 50
    )
}

/// 熄屏字幕的三种子样式
enum SleepSubtitleStyle: String, Codable, CaseIterable, Identifiable {
    case blackBG, whiteBG, plainWhite
    var id: String { rawValue }
    var label: String {
        switch self {
        case .blackBG: return "黑底白字"
        case .whiteBG: return "白底黑字"
        case .plainWhite: return "纯白"
        }
    }
}

// MARK: - SRT 解析

enum SRTDecoder {

    /// 解析 SRT 文本。对 BOM、CRLF、`.`/`,` 毫秒分隔符、多余空行都做了容错。
    static func parse(_ raw: String) -> [SubtitleCue] {
        var text = raw
        if text.hasPrefix("\u{FEFF}") { text.removeFirst() }
        text = text.replacingOccurrences(of: "\r\n", with: "\n")
                   .replacingOccurrences(of: "\r", with: "\n")

        var cues: [SubtitleCue] = []
        // 逐行切分空行块（兼容带空格/Tab 的空行）
        var blocks: [[String]] = []
        var current: [String] = []
        for rawLine in text.components(separatedBy: "\n") {
            let trimmed = rawLine.trimmingCharacters(in: .whitespaces)
            if trimmed.isEmpty {
                if !current.isEmpty {
                    blocks.append(current)
                    current = []
                }
            } else {
                current.append(trimmed)
            }
        }
        if !current.isEmpty { blocks.append(current) }

        // 若完全没有 SRT/VTT 的 "-->" 时间行，尝试按 LRC 格式 `[mm:ss.xx]文本` 解析
        if !text.contains("-->") {
            let lrcCues = parseLRC(text)
            if !lrcCues.isEmpty { return lrcCues }
        }

        for lines in blocks {
            guard lines.count >= 2 else { continue }

            // 找出时间行（可能第 0 行是序号，也可能没有序号）
            var timeIdx = -1
            for (i, l) in lines.enumerated() where l.contains("-->") {
                timeIdx = i
                break
            }
            guard timeIdx >= 0, timeIdx < lines.count - 1 else { continue }

            guard let (start, end) = parseTimeLine(lines[timeIdx]) else { continue }

            let textLines = Array(lines[(timeIdx + 1)...]).map { cleanMarkup($0).nfc }
            guard !textLines.isEmpty else { continue }

            // 双语：第 1 行中文、第 2 行日文；3 行以上把 2..n 合并进日文
            let zh = textLines.first ?? ""
            let ja = textLines.count > 1
                ? textLines.dropFirst().joined(separator: " ")
                : ""

            cues.append(SubtitleCue(start: start, end: max(end, start + 0.05), zh: zh, ja: ja))
        }

        cues.sort { $0.start < $1.start }
        return cues
    }

    private static func parseTimeLine(_ line: String) -> (Double, Double)? {
        let parts = line.components(separatedBy: "-->")
        guard parts.count == 2 else { return nil }
        guard let a = parseTime(parts[0]), let b = parseTime(parts[1]) else { return nil }
        return (a, b)
    }

    private static func parseTime(_ s: String) -> Double? {
        // 去掉 "X1:..." 之类的 VTT 坐标标记
        var t = s.trimmingCharacters(in: .whitespaces)
        if let sp = t.firstIndex(where: { $0 == " " }) { t = String(t[..<sp]) }
        t = t.replacingOccurrences(of: ",", with: ".")
        let comps = t.components(separatedBy: ":")
        if comps.count == 3,
           let h = Double(comps[0]), let m = Double(comps[1]), let sec = Double(comps[2]) {
            return h * 3600 + m * 60 + sec
        }
        // WebVTT 常见两段格式 MM:SS.mmm
        if comps.count == 2,
           let m = Double(comps[0]), let sec = Double(comps[1]) {
            return m * 60 + sec
        }
        return nil
    }

    private static func parseLRC(_ text: String) -> [SubtitleCue] {
        guard let re = try? NSRegularExpression(pattern: #"\[(\d{1,3}):(\d{1,2})(?:[.:](\d{1,3}))?\]"#) else {
            return []
        }
        var timed: [(Double, String)] = []
        for rawLine in text.components(separatedBy: "\n") {
            let line = rawLine.trimmingCharacters(in: .whitespaces)
            guard !line.isEmpty else { continue }
            let ns = line as NSString
            let matches = re.matches(in: line, range: NSRange(location: 0, length: ns.length))
            guard !matches.isEmpty else { continue }
            let clean = re.stringByReplacingMatches(in: line, range: NSRange(location: 0, length: ns.length), withTemplate: "")
                .trimmingCharacters(in: .whitespaces).nfc
            guard !clean.isEmpty else { continue }
            for m in matches {
                let mm = Double(ns.substring(with: m.range(at: 1))) ?? 0
                let ss = Double(ns.substring(with: m.range(at: 2))) ?? 0
                var frac = 0.0
                if m.range(at: 3).location != NSNotFound {
                    let fs = ns.substring(with: m.range(at: 3))
                    if let fv = Double(fs) {
                        frac = fs.count == 1 ? fv / 10 : (fs.count == 2 ? fv / 100 : fv / 1000)
                    }
                }
                timed.append((mm * 60 + ss + frac, clean))
            }
        }
        guard !timed.isEmpty else { return [] }
        timed.sort { $0.0 < $1.0 }
        var out: [SubtitleCue] = []
        for i in 0..<timed.count {
            let st = timed[i].0
            let ed = (i + 1 < timed.count) ? max(st + 0.5, min(timed[i + 1].0, st + 8.0)) : (st + 5.0)
            out.append(SubtitleCue(start: st, end: ed, zh: timed[i].1, ja: ""))
        }
        return out
    }

    /// SRT 里的 `<i>`、`{\an8}` 这类标记不能直接显示。
    private static func cleanMarkup(_ s: String) -> String {
        var out = s
        out = out.replacingOccurrences(of: #"<[^>]+>"#, with: "", options: .regularExpression)
        out = out.replacingOccurrences(of: #"\{\\[^}]*\}"#, with: "", options: .regularExpression)
        return out.trimmingCharacters(in: .whitespaces)
    }

    /// 二分查找指定时间点的字幕。播放器每 0.1s 调一次，所以必须 O(log n)。
    /// 按有序字段 `start` 二分找最后一个 `start <= time` 的条目，再向前回溯重叠区间，
    /// 避免因时间轴重叠导致按 `end` 剪枝漏掉前一条字幕。
    static func cue(in cues: [SubtitleCue], at time: Double) -> SubtitleCue? {
        guard !cues.isEmpty else { return nil }
        var lo = 0, hi = cues.count - 1
        var rightMost = -1
        while lo <= hi {
            let mid = (lo + hi) / 2
            if cues[mid].start <= time {
                rightMost = mid
                lo = mid + 1
            } else {
                hi = mid - 1
            }
        }
        guard rightMost >= 0 else { return nil }
        // 回溯检查可能重叠的前置字幕（通常 1~2 条，最多回溯 16 条以保持 O(log n)）
        let lower = max(0, rightMost - 16)
        for i in stride(from: rightMost, through: lower, by: -1) {
            let c = cues[i]
            if time >= c.start && time <= c.end {
                return c
            }
        }
        return nil
    }
}

// MARK: - 音轨 ↔ 字幕 配对

enum SubtitleMatcher {
    /// 服务端**不保证** `track.srt` 有值（实测为空串），必须按文件名自己配。
    /// 规则：① 音轨自带的 srt 优先；② 同名主干精确匹配；
    /// ③ 提取文件名尾号或开头序号（`01_xxx` ↔ `01_xxx.srt`）；
    /// ④ 只有一个字幕文件时直接用它；否则返回 nil。
    static func match(track: Track, subtitles: [SubtitleFile]) -> SubtitleFile? {
        if let s = track.srt, !s.isEmpty {
            let name = (s as NSString).lastPathComponent
            if let hit = subtitles.first(where: { $0.name == name || $0.path == s }) { return hit }
            return SubtitleFile(name: name, path: s, rel: nil)
        }
        if let hit = match(fileName: track.displayName, subtitles: subtitles) {
            return hit
        }
        return match(fileName: track.key, subtitles: subtitles)
    }

    /// 视频/音轨按文件名配对字幕。
    /// 支持：
    ///   ① 剥离 `_日中双语 / _双语 / _三行 / _中文` 等产物后缀后的精确主干匹配（兼顾乱码还原显示名）；
    ///   ② 复合序号匹配（如 `01-2` / `03-1` / `p1，2`），且严格区分正篇与 `おまけ/附赠/bonus` 特典，避免 `01-2` 撞 `01` 或 `おまけ01` 撞 `01`；
    ///   ③ 常规开头/结尾序号匹配；
    ///   ④ 多候选时优先 `.srt` > `.ass` > `.vtt` > `.lrc`。
    static func match(fileName: String, subtitles: [SubtitleFile]) -> SubtitleFile? {
        guard !subtitles.isEmpty else { return nil }
        // 优先排好字幕扩展名顺序（.srt 最优先）
        let ordered = subtitles.sorted { extRank($0.name) < extRank($1.name) }

        let targetStems = candidateStems(fileName)
        if let exact = ordered.first(where: { sub in
            let subStems = candidateStems(sub.name)
            return !targetStems.isDisjoint(with: subStems)
        }) {
            return exact
        }

        let targetBonus = isBonusName(fileName)
        let sameKind = ordered.filter { isBonusName($0.name) == targetBonus }
        let pool = sameKind.isEmpty ? ordered : sameKind

        // 复合序号匹配（如 01-2、03-1、p1,2）
        if let compound = compoundKey(fileName),
           let hit = pool.first(where: { compoundKey($0.name) == compound }) {
            return hit
        }

        // 单序号匹配（支持 `おまけ01_...`、`附赠01_...`、`05_...`、`track_01`）
        if let needle = numberToken(fileName),
           let hit = pool.first(where: { numberToken($0.name) == needle }) {
            return hit
        }

        if ordered.count == 1 { return ordered.first }
        return nil
    }

    private static func extRank(_ name: String) -> Int {
        switch (name as NSString).pathExtension.lowercased() {
        case "srt": return 0
        case "ass", "ssa": return 1
        case "vtt": return 2
        case "lrc": return 3
        default: return 4
        }
    }

    private static let outputSuffixes = [
        "_日中双语", "_中日双语", "_双语", "_三行", "_仅中文", "_中文", "_罗马音", "_硬字幕",
        " 日中双语", " 中日双语", " 双语", " 三行",
    ]

    private static func stripOutputSuffix(_ s: String) -> String {
        var cur = s.trimmingCharacters(in: .whitespaces)
        var changed = true
        while changed {
            changed = false
            for suf in outputSuffixes where cur.hasSuffix(suf) {
                cur = String(cur.dropLast(suf.count)).trimmingCharacters(in: .whitespaces)
                changed = true
            }
        }
        return cur
    }

    private static func candidateStems(_ s: String) -> Set<String> {
        let base = ((s as NSString).lastPathComponent as NSString).deletingPathExtension
        let raw = stripOutputSuffix(base.nfc).lowercased()
        let fixed = stripOutputSuffix(base.displayText).lowercased()
        var out: Set<String> = []
        if !raw.isEmpty { out.insert(raw) }
        if !fixed.isEmpty { out.insert(fixed) }
        return out
    }

    private static func isBonusName(_ s: String) -> Bool {
        let fixed = ((s as NSString).lastPathComponent).displayText.lowercased()
        return fixed.contains("おまけ") || fixed.contains("附赠") || fixed.contains("附贈")
            || fixed.contains("特典") || fixed.contains("bonus") || fixed.contains("extra")
    }

    /// 提取复合序号键（如 `01-2_...` → "1-2"，`p1，2 ...` → "p1-2"）。
    private static func compoundKey(_ s: String) -> String? {
        let base = stripOutputSuffix(((s as NSString).lastPathComponent as NSString).deletingPathExtension.displayText)
        let ns = base as NSString
        if let re = try? NSRegularExpression(pattern: #"^p(\d+)\s*[,，\-_]\s*(\d+)"#, options: .caseInsensitive),
           let m = re.firstMatch(in: base, range: NSRange(location: 0, length: ns.length)),
           let a = Int(ns.substring(with: m.range(at: 1))),
           let b = Int(ns.substring(with: m.range(at: 2))) {
            return "p\(a)-\(b)"
        }
        if let re = try? NSRegularExpression(pattern: #"^(\d+)-(\d+)(?:\D|$)"#),
           let m = re.firstMatch(in: base, range: NSRange(location: 0, length: ns.length)),
           let a = Int(ns.substring(with: m.range(at: 1))),
           let b = Int(ns.substring(with: m.range(at: 2))) {
            return "\(a)-\(b)"
        }
        return nil
    }

    /// 提取主序号：依次尝试开头序号（含 `おまけ01`/`附赠01`/`track_01`/`p1` 前缀）与结尾序号。
    private static func numberToken(_ s: String) -> Int? {
        let base = stripOutputSuffix(((s as NSString).lastPathComponent as NSString).deletingPathExtension.displayText)
        let ns = base as NSString
        // ① `p1，2 ...` 取第二个号作为集数（如 `p1，2 膝枕` → 2）
        if let re = try? NSRegularExpression(pattern: #"^p\d+\s*[,，\-_]\s*(\d+)"#, options: .caseInsensitive),
           let m = re.firstMatch(in: base, range: NSRange(location: 0, length: ns.length)),
           let n = Int(ns.substring(with: m.range(at: 1))) {
            return n
        }
        // ② 开头前缀 + 数字（如 `05_...`、`おまけ01_...`、`附赠02_...`、`bonus03`、`track01`）
        if let re = try? NSRegularExpression(pattern: #"^(?:おまけ|附赠|附贈|特典|bonus|extra|track|tr|part|p)?[\s_\-]*(\d+)(?!\d)"#, options: .caseInsensitive),
           let m = re.firstMatch(in: base, range: NSRange(location: 0, length: ns.length)),
           let n = Int(ns.substring(with: m.range(at: 1))) {
            return n
        }
        // ③ 结尾数字（如 `audio_01`）
        let trailing = String(base.reversed().prefix { $0.isNumber }.reversed())
        return Int(trailing)
    }
}
