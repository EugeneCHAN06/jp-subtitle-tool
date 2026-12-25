import SwiftUI

/// 带鉴权与缓存的远程图片。
/// 不能用 `AsyncImage`：它走 `URLSession.shared`，拿不到我们手动维护的 Cookie，
/// 在「本机免密」的模拟器里看着正常，一到真机（局域网 + 口令）封面就全白。
struct RemoteImage: View {
    let url: URL?
    var contentMode: ContentMode = .fill
    /// 没有封面时，用作品路径/名字生成稳定的渐变色，避免出现"图片损坏"的观感
    var seed: String = ""
    var title: String = ""

    @EnvironmentObject private var app: AppModel
    @State private var image: UIImage?
    @State private var failed = false

    static func clearCache() { cache.removeAllObjects() }

    private static let cache: NSCache<NSURL, UIImage> = {
        let c = NSCache<NSURL, UIImage>()
        c.countLimit = 200
        return c
    }()

    var body: some View {
        GeometryReader { geo in
            ZStack {
                if let image {
                    Image(uiImage: image)
                        .resizable()
                        .aspectRatio(contentMode: contentMode)
                        .frame(width: geo.size.width, height: geo.size.height)
                        .clipped()
                        .transition(.opacity)
                } else {
                    placeholder
                }
            }
            .frame(width: geo.size.width, height: geo.size.height)
        }
        .task(id: url) { await load() }
    }

    private var placeholder: some View {
        ArtPlaceholder(seed: seed.isEmpty ? (url?.absoluteString ?? "x") : seed,
                       title: title)
    }

    private func load() async {
        guard let url else {
            image = nil
            failed = false
            return
        }
        if let hit = Self.cache.object(forKey: url as NSURL) {
            image = hit
            failed = false
            return
        }
        image = nil
        let data: Data?
        if url.isFileURL {
            data = try? Data(contentsOf: url)
        } else {
            data = await app.fetchImage(url)
        }
        guard !Task.isCancelled else { return }
        if let data, let img = UIImage(data: data) {
            Self.cache.setObject(img, forKey: url as NSURL)
            image = img
            failed = false
        } else {
            failed = true
        }
    }
}

/// 无封面时的占位图：按名字稳定取色 + 首字，比"破图图标"体面得多。
struct ArtPlaceholder: View {
    let seed: String
    let title: String

    var body: some View {
        let h = Double(stableHash(seed) % 360) / 360.0
        let c1 = Color(hue: h, saturation: 0.34, brightness: 0.42)
        let c2 = Color(hue: (h + 0.08).truncatingRemainder(dividingBy: 1),
                       saturation: 0.30, brightness: 0.22)

        ZStack {
            LinearGradient(colors: [c1, c2], startPoint: .topLeading, endPoint: .bottomTrailing)
            GeometryReader { geo in
                let s = min(geo.size.width, geo.size.height)
                Text(initial)
                    .font(.system(size: s * 0.30, weight: .semibold, design: .rounded))
                    .foregroundStyle(.white.opacity(0.92))
                    .frame(width: geo.size.width, height: geo.size.height)
            }
        }
    }

    private var initial: String {
        let t = title.trimmingCharacters(in: .whitespacesAndNewlines)
        // 跳过 "01_" "02_" 这类序号前缀，取真正的标题首字
        let stripped = t.replacingOccurrences(of: #"^\d+[_-]\s*"#, with: "", options: .regularExpression)
        let s = stripped.isEmpty ? t : stripped
        return s.isEmpty ? "♪" : String(s.prefix(1))
    }

    /// Swift 的 hashValue 每次启动都变，这里用稳定的 djb2。
    private func stableHash(_ s: String) -> UInt32 {
        var h: UInt32 = 5381
        for b in s.utf8 { h = (h &* 33) &+ UInt32(b) }
        return h
    }
}
