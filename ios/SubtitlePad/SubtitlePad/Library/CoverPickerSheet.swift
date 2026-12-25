import SwiftUI

/// 更换封面：列出作品里的图片，点一张即写回服务端（`POST /api/work/cover`）。
/// 文档【2.3】：传空 path 即恢复「自动挑选」。
struct CoverPickerSheet: View {
    let detail: WorkDetail
    let work: Work
    let onPick: (String) -> Void
    var onFramePick: ((String) -> Void)? = nil

    @EnvironmentObject private var app: AppModel
    @Environment(\.dismiss) private var dismiss

    private let cols = [GridItem(.adaptive(minimum: 120, maximum: 180), spacing: 10)]

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    if let cover = detail.work.cover {
                        HStack(spacing: 8) {
                            Image(systemName: "info.circle")
                                .font(.system(size: 12))
                                .foregroundStyle(Theme.primary)
                            Text(sourceText(cover.source))
                                .font(.system(size: 11.5))
                                .foregroundStyle(Theme.onSurfaceVariant)
                            Spacer()
                        }
                        .padding(12)
                        .background(Theme.primaryContainer.opacity(0.45),
                                    in: RoundedRectangle(cornerRadius: 12, style: .continuous))
                    }

                    if detail.images.isEmpty {
                        Text("这部作品里没有图片文件。可以从下面的视频里取一帧当封面：")
                            .font(.system(size: 12.5))
                            .foregroundStyle(Theme.onSurfaceVariant)
                            .fixedSize(horizontal: false, vertical: true)

                        if let vids = detail.videos, !vids.isEmpty {
                            VStack(spacing: 6) {
                                ForEach(Array(vids.prefix(20).enumerated()), id: \.element.id) { i, v in
                                    if let p = v.path {
                                        Button {
                                            onFramePick?(p)
                                            dismiss()
                                        } label: {
                                            HStack(spacing: 10) {
                                                Image(systemName: "film")
                                                    .font(.system(size: 13))
                                                    .foregroundStyle(Theme.primary)
                                                Text((v.name ?? "").displayText)
                                                    .font(.system(size: 12.5))
                                                    .foregroundStyle(Theme.onSurface)
                                                    .lineLimit(1)
                                                Spacer()
                                                Text("取这一帧")
                                                    .font(.system(size: 11.5, weight: .medium))
                                                    .foregroundStyle(Theme.primary)
                                            }
                                            .padding(.horizontal, 12).padding(.vertical, 10)
                                            .background(Theme.surfaceContainer,
                                                        in: RoundedRectangle(cornerRadius: 10, style: .continuous))
                                        }
                                        .buttonStyle(PressableStyle())
                                    }
                                }
                            }
                            .padding(.top, 4)
                        } else {
                            Text("这部作品里也没有视频，无法取帧。")
                                .font(.system(size: 12))
                                .foregroundStyle(Theme.outline)
                                .padding(.top, 4)
                        }
                    } else {
                        LazyVGrid(columns: cols, spacing: 10) {
                            ForEach(detail.images, id: \.path) { img in
                                Button {
                                    if let p = img.path {
                                        onPick(p)
                                        dismiss()
                                    }
                                } label: {
                                    VStack(spacing: 5) {
                                        Color.clear
                                            .aspectRatio(1, contentMode: .fit)
                                            .overlay(RemoteImage(
                                                url: app.client?.url(
                                                    path: "/api/thumb",
                                                    query: ["path": img.path ?? "", "size": "256"]),
                                                seed: img.path ?? "", title: img.name ?? ""))
                                            .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
                                            .overlay(RoundedRectangle(cornerRadius: 10, style: .continuous)
                                                .strokeBorder(Theme.stroke, lineWidth: 1))
                                        Text((img.name ?? "").displayText)
                                            .font(.system(size: 9.5, design: .monospaced))
                                            .foregroundStyle(Theme.outline)
                                            .lineLimit(1)
                                    }
                                }
                                .buttonStyle(PressableStyle())
                            }
                        }
                    }

                    Button {
                        onPick("")
                        dismiss()
                    } label: {
                        Label("恢复自动挑选", systemImage: "arrow.counterclockwise")
                            .font(.system(size: 13, weight: .medium))
                            .foregroundStyle(Theme.primary)
                            .frame(maxWidth: .infinity)
                            .padding(.vertical, 12)
                            .background(Theme.surfaceContainer,
                                        in: RoundedRectangle(cornerRadius: 12, style: .continuous))
                    }
                    .buttonStyle(PressableStyle())
                    .padding(.top, 6)
                }
                .padding(18)
            }
            .background(Theme.surface)
            .navigationTitle("更换封面")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    Button("完成") { dismiss() }.foregroundStyle(Theme.primary)
                }
            }
        }
    }

    private func sourceText(_ source: String?) -> String {
        switch source {
        case "user": return "当前：手动指定"
        case "auto": return "当前：从作品目录自动挑选"
        case "embedded": return "当前：音频内嵌封面"
        case "frame": return "当前：视频抽帧"
        default: return "当前：无封面（显示占位图）"
        }
    }
}
