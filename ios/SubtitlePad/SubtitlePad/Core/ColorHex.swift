import SwiftUI

extension Color {
    /// "#RRGGBB" / "#RRGGBBAA" → Color。解析失败回退到白色，避免字幕整块消失。
    init(hex: String, fallback: Color = .white) {
        var s = hex.trimmingCharacters(in: .whitespacesAndNewlines)
        if s.hasPrefix("#") { s.removeFirst() }
        guard s.count == 6 || s.count == 8, let v = UInt64(s, radix: 16) else {
            self = fallback
            return
        }
        let r, g, b, a: Double
        if s.count == 8 {
            r = Double((v >> 24) & 0xFF) / 255
            g = Double((v >> 16) & 0xFF) / 255
            b = Double((v >> 8) & 0xFF) / 255
            a = Double(v & 0xFF) / 255
        } else {
            r = Double((v >> 16) & 0xFF) / 255
            g = Double((v >> 8) & 0xFF) / 255
            b = Double(v & 0xFF) / 255
            a = 1
        }
        self = Color(.sRGB, red: r, green: g, blue: b, opacity: a)
    }
}


extension String {
    /// macOS 文件名是 NFD（分解形），某些字体会把浊点渲染成独立符号。
    var nfc: String { precomposedStringWithCanonicalMapping }

    /// 用户库里有一批文件名是「Shift-JIS 字节被当成 GBK 解码后再按 UTF-8 存」的乱码，
    /// 例如 `01_偲偁傞擔偺丄儕僣…` 实际是 `01_とある日の、リツ…`。
    /// 这里做显示层还原：GBK 编码 → Shift-JIS 解码；还原后假名占比明显更高才采用。
    /// **不改磁盘文件**，只修显示。
    var decodingBrokenName: String {
        guard !isEmpty else { return self }
        // 文件名里常混着正常中文（如 `_日中双语`），整串过 Shift-JIS 会失败。
        // 所以按「非 ASCII 连续段」切开，逐段尝试还原，失败的段原样保留。
        var out = ""
        var run = ""
        func flush() {
            guard !run.isEmpty else { return }
            out += Self.recover(run)
            run = ""
        }
        for ch in self {
            if ch.isASCII {
                flush()
                out.append(ch)
            } else {
                run.append(ch)
            }
        }
        flush()
        return out
    }

    /// GB18030 编码 → Shift-JIS 解码；只有假名占比明显提高才采用。
    private static func recover(_ seg: String) -> String {
        let gb = String.Encoding(
            rawValue: CFStringConvertEncodingToNSStringEncoding(
                CFStringEncoding(CFStringEncodings.GB_18030_2000.rawValue)))
        guard let bytes = seg.data(using: gb),
              let recovered = String(data: bytes, encoding: .shiftJIS),
              !recovered.isEmpty else { return seg }
        return kanaRatio(recovered) > kanaRatio(seg) + 0.15 ? recovered : seg
    }

    /// 显示用：先修编码，再做 NFC 合成。
    var displayText: String { decodingBrokenName.nfc }

    private static func kanaRatio(_ s: String) -> Double {
        let chars = s.unicodeScalars.filter { !$0.isASCII }
        guard !chars.isEmpty else { return 0 }
        let kana = chars.filter { (0x3040...0x30FF).contains($0.value) }.count
        return Double(kana) / Double(chars.count)
    }
}


extension String {
    /// 小写扩展名（含点号的文件名也适用）
    var pathExtensionForMedia: String { (self as NSString).pathExtension.lowercased() }
}
