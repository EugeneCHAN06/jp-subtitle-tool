import SwiftUI

/// 观看历史 + 进度。主数据源是 `/api/recent`（含播放位置），
/// 服务端未安装附加路由时退回 `/api/history`（只有加工记录，无进度）。
struct HistoryView: View {
    @EnvironmentObject private var app: AppModel
    @State private var path = NavigationPath()

    var body: some View {
        NavigationStack(path: $path) {
            ZStack {
                Theme.surface.ignoresSafeArea()
                content
            }
            .toolbar(.hidden, for: .navigationBar)
            .navigationDestination(for: LibraryRoute.self) { route in
                WorkDetailView(work: route.work, autoPlayAudio: route.autoPlayAudio)
            }
        }
        .task {
            await app.loadRecent()
        }
    }

    @ViewBuilder
    private var content: some View {
        if app.isLoadingHistory && app.recent.isEmpty && app.history.isEmpty {
            ProgressView("读取历史记录…").tint(Theme.primary)
        } else if app.recent.isEmpty && app.history.isEmpty {
            emptyState
        } else {
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    header
                    if app.recent.isEmpty {
                        fallbackNotice
                        VStack(spacing: 6) { ForEach(app.history) { row(for: $0) } }
                    } else {
                        VStack(spacing: 6) { ForEach(app.recent) { row(recent: $0) } }
                    }
                }
                .padding(.horizontal, 24)
                .padding(.top, 12)
                .padding(.bottom, 40)
            }
            .refreshable { await app.loadRecent() }
        }
    }

    private var header: some View {
        VStack(alignment: .leading, spacing: 3) {
            Text("历史记录")
                .font(.system(size: 30, weight: .bold))
                .foregroundStyle(Theme.onSurface)
            Text("\(app.recent.isEmpty ? app.history.count : app.recent.count) 条 · 进度与电脑端同步")
                .font(.system(size: 12.5))
                .foregroundStyle(Theme.onSurfaceVariant)
        }
        .padding(.bottom, 2)
    }

    private var fallbackNotice: some View {
        HStack(spacing: 9) {
            Image(systemName: "info.circle")
                .font(.system(size: 13))
                .foregroundStyle(Theme.primary)
            Text("服务端未安装观看历史接口，下面显示的是加工记录。按交接文档把 `ios_extra_routes.py` 放进 server/ 即可获得带进度的观看历史。")
                .font(.system(size: 11.5))
                .foregroundStyle(Theme.onSurfaceVariant)
                .fixedSize(horizontal: false, vertical: true)
        }
        .padding(12)
        .background(Theme.primaryContainer.opacity(0.45),
                    in: RoundedRectangle(cornerRadius: 12, style: .continuous))
    }

    private var emptyState: some View {
        VStack(spacing: 12) {
            Image(systemName: "clock.arrow.circlepath")
                .font(.system(size: 38, weight: .light))
                .foregroundStyle(Theme.outline)
            Text("还没有观看记录")
                .font(.system(size: 16, weight: .semibold))
                .foregroundStyle(Theme.onSurface)
            Text("播放任意作品后，这里会出现记录与进度，电脑端也能接着看。")
                .font(.system(size: 13))
                .foregroundStyle(Theme.onSurfaceVariant)
                .multilineTextAlignment(.center)
                .frame(maxWidth: 320)
        }
    }

    // MARK: - 带进度的观看历史

    @ViewBuilder
    private func row(recent item: RecentItem) -> some View {
        let work = app.work(forFolder: item.folder)
        Group {
            if let work {
                NavigationLink(value: LibraryRoute(work: work, autoPlayAudio: item.audio)) {
                    recentContent(item, enabled: true)
                }
                .buttonStyle(PressableStyle())
            } else {
                recentContent(item, enabled: false)
            }
        }
    }

    private func coverURL(for item: RecentItem) -> URL? {
        guard let w = app.work(forFolder: item.folder) else { return nil }
        if let u = w.cover?.url { return app.imageURL(forServerPath: u) }
        return nil
    }

    private func recentContent(_ item: RecentItem, enabled: Bool) -> some View {
        HStack(spacing: 13) {
            // 封面缩略图 + 左上角「已播放 N/M」角标
            ZStack(alignment: .topLeading) {
                RemoteImage(url: coverURL(for: item),
                            seed: item.folder ?? item.audio,
                            title: item.work ?? "")
                    .frame(width: 56, height: 56)
                    .clipShape(RoundedRectangle(cornerRadius: 11, style: .continuous))

                if item.finished == true {
                    Text("✅")
                        .font(.system(size: 13))
                        .padding(3)
                        .offset(x: -2, y: -3)
                } else if let total = item.total, total > 0, let played = item.played, played > 0 {
                    Text("已播放：\(min(played, total))/\(total)")
                        .font(.system(size: 8.5, weight: .semibold))
                        .foregroundStyle(.white)
                        .padding(.horizontal, 4)
                        .padding(.vertical, 2)
                        .background(.black.opacity(0.66), in: Capsule())
                        .offset(x: -4, y: -4)
                        .lineLimit(1)
                        .fixedSize()
                }
            }
            .zIndex(1)

            VStack(alignment: .leading, spacing: 6) {
                HStack(spacing: 8) {
                    Text((item.work?.isEmpty == false ? item.work! : (item.title ?? "")).displayText)
                        .font(.system(size: 14.5, weight: .medium))
                        .foregroundStyle(enabled ? Theme.onSurface : Theme.onSurfaceVariant)
                        .lineLimit(1)
                    Spacer()
                    Text("\(Int.timeText(item.position ?? 0)) / \(Int.timeText(item.duration ?? 0))")
                        .font(.system(size: 10.5, design: .monospaced))
                        .foregroundStyle(Theme.outline)
                }

                // 进度条
                GeometryReader { g in
                    ZStack(alignment: .leading) {
                        Capsule().fill(Theme.surfaceHighest)
                        Capsule().fill(Theme.primary)
                            .frame(width: max(2, g.size.width * item.progress))
                    }
                }
                .frame(height: 4)

                HStack(spacing: 8) {
                    Text((item.title ?? "").displayText)
                        .font(.system(size: 10.5, design: .monospaced))
                        .foregroundStyle(Theme.outline)
                        .lineLimit(1)
                    Spacer()
                    if let u = item.updated, !u.isEmpty {
                        Text(u.count >= 16 ? String(u.prefix(16)) : u)
                            .font(.system(size: 10))
                            .foregroundStyle(Theme.outline)
                    }
                }
            }
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 12)
        .background(Theme.surfaceLow, in: RoundedRectangle(cornerRadius: 14, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous)
            .strokeBorder(Theme.stroke, lineWidth: 1))
        .opacity(enabled ? 1 : 0.65)
    }

    // MARK: - 兜底：加工历史

    private func row(for item: HistoryItem) -> some View {
        let work = app.work(for: item)
        return HStack(spacing: 13) {
            ZStack {
                RoundedRectangle(cornerRadius: 12, style: .continuous)
                    .fill(work != nil ? Theme.primaryContainer : Theme.surfaceContainer)
                    .frame(width: 46, height: 46)
                Image(systemName: item.kindText == "视频" ? "play.rectangle.fill" : "waveform")
                    .font(.system(size: 16))
                    .foregroundStyle(work != nil ? Theme.primary : Theme.outline)
            }
            VStack(alignment: .leading, spacing: 3) {
                Text((item.title ?? (item.audio as NSString).lastPathComponent).displayText)
                    .font(.system(size: 14.5, weight: .medium))
                    .foregroundStyle(Theme.onSurface)
                    .lineLimit(1)
                HStack(spacing: 9) {
                    Text(item.kindText)
                        .font(.system(size: 10.5))
                        .foregroundStyle(Theme.onSurfaceVariant)
                    if let d = item.date { Text(d).font(.system(size: 10.5)).foregroundStyle(Theme.outline) }
                }
            }
            Spacer()
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 12)
        .background(Theme.surfaceLow, in: RoundedRectangle(cornerRadius: 14, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous)
            .strokeBorder(Theme.stroke, lineWidth: 1))
    }
}
