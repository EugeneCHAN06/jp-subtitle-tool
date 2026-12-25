import SwiftUI
import UIKit

/// 离线缓存管理与本地播放页：
/// 展示 `Documents/字幕工具` 下的已下载作品、实时下载任务队列、占用空间与文件明细，
/// 支持离线直接播放、按文件/按作品删除及清空缓存。
struct OfflineCacheView: View {
    @EnvironmentObject private var app: AppModel
    @EnvironmentObject private var downloads: DownloadManager
    @EnvironmentObject private var store: ServerStore

    @State private var expanded: Set<String> = []
    @State private var confirmClearAll = false
    @State private var pendingDeleteWork: DownloadManager.CachedWork?
    @State private var launch: PlayerLaunch?
    @State private var searchText = ""

    private var filteredWorks: [DownloadManager.CachedWork] {
        let q = searchText.trimmingCharacters(in: .whitespaces)
        guard !q.isEmpty else { return downloads.cachedWorks }
        return downloads.cachedWorks.filter {
            $0.name.displayText.localizedCaseInsensitiveContains(q)
                || $0.name.localizedCaseInsensitiveContains(q)
        }
    }

    private var sortedJobs: [DownloadManager.Job] {
        let rank: (DownloadManager.Job.State) -> Int = {
            switch $0 {
            case .running: return 0
            case .queued: return 1
            case .failed: return 2
            case .cancelled: return 3
            case .done: return 4
            }
        }
        return downloads.jobs.values.sorted {
            let r0 = rank($0.state), r1 = rank($1.state)
            if r0 != r1 { return r0 < r1 }
            return $0.name < $1.name
        }
    }

    var body: some View {
        ZStack {
            Theme.surface.ignoresSafeArea()
            ScrollView {
                VStack(alignment: .leading, spacing: 18) {
                    header
                    if !sortedJobs.isEmpty { jobsSection }
                    if filteredWorks.isEmpty && sortedJobs.isEmpty {
                        emptyState
                    } else if filteredWorks.isEmpty {
                        Text("没有匹配的离线作品")
                            .font(.system(size: 13))
                            .foregroundStyle(Theme.outline)
                            .padding(.top, 10)
                    } else {
                        worksSection
                    }
                }
                .padding(.horizontal, 24)
                .padding(.top, 14)
                .padding(.bottom, 40)
            }
            .refreshable { downloads.scanCachedWorks() }
        }
        .onAppear { downloads.scanCachedWorks() }
        .alert("清空全部离线缓存？", isPresented: $confirmClearAll) {
            Button("取消", role: .cancel) {}
            Button("清空", role: .destructive) { downloads.clearAllCache() }
        } message: {
            Text("将删除本地已下载的 \(downloads.cachedWorks.count) 部作品（共 \(DownloadManager.formatBytes(downloads.totalCacheBytes))），不影响 NAS 上的原文件。")
        }
        .alert("删除离线作品？", isPresented: Binding(
            get: { pendingDeleteWork != nil },
            set: { if !$0 { pendingDeleteWork = nil } }
        )) {
            Button("取消", role: .cancel) { pendingDeleteWork = nil }
            Button("删除", role: .destructive) {
                if let w = pendingDeleteWork { downloads.deleteWork(w) }
                pendingDeleteWork = nil
            }
        } message: {
            if let w = pendingDeleteWork {
                Text("将删除「\(w.name.displayText)」本地缓存（\(DownloadManager.formatBytes(w.totalSize))），不影响 NAS 上的原文件。")
            }
        }
        .fullScreenCover(item: $launch) { l in
            VideoPlayerView(launch: l)
                .environmentObject(app)
                .environmentObject(store)
                .environmentObject(downloads)
        }
    }

    // MARK: - 头部

    private var header: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(alignment: .center, spacing: 12) {
                VStack(alignment: .leading, spacing: 3) {
                    HStack(spacing: 10) {
                        Text("离线缓存")
                            .font(.system(size: 30, weight: .bold))
                            .foregroundStyle(Theme.onSurface)
                        if !app.isConnected {
                            Button {
                                app.exitOfflineToConnect()
                            } label: {
                                Label("连接 NAS", systemImage: "wifi")
                                    .font(.system(size: 11.5, weight: .medium))
                                    .foregroundStyle(Theme.primary)
                                    .padding(.horizontal, 11).padding(.vertical, 6)
                                    .background(Theme.primaryContainer.opacity(0.65), in: Capsule())
                            }
                            .buttonStyle(PressableStyle())
                        }
                    }
                    HStack(spacing: 8) {
                        Text("\(downloads.cachedWorks.count) 部作品 · 占用 \(DownloadManager.formatBytes(downloads.totalCacheBytes))")
                            .font(.system(size: 12.5))
                            .foregroundStyle(Theme.onSurfaceVariant)
                        Text("· 位于「文件 → 字幕工具」")
                            .font(.system(size: 12))
                            .foregroundStyle(Theme.outline)
                    }
                }
                Spacer(minLength: 16)

                if !downloads.cachedWorks.isEmpty {
                    searchField
                }

                Button { downloads.scanCachedWorks() } label: {
                    Label("刷新", systemImage: "arrow.clockwise")
                        .font(.system(size: 12, weight: .medium))
                        .foregroundStyle(Theme.primary)
                        .padding(.horizontal, 12).padding(.vertical, 8)
                        .background(Theme.surfaceContainer, in: Capsule())
                }
                .buttonStyle(PressableStyle())

                if !downloads.cachedWorks.isEmpty {
                    Button { confirmClearAll = true } label: {
                        Label("清空", systemImage: "trash")
                            .font(.system(size: 12, weight: .medium))
                            .foregroundStyle(Theme.error)
                            .padding(.horizontal, 12).padding(.vertical, 8)
                            .background(Theme.surfaceContainer, in: Capsule())
                    }
                    .buttonStyle(PressableStyle())
                }
            }
        }
    }

    private var searchField: some View {
        HStack(spacing: 8) {
            Image(systemName: "magnifyingglass")
                .font(.system(size: 13))
                .foregroundStyle(Theme.outline)
            TextField("筛选缓存", text: $searchText)
                .textFieldStyle(.plain)
                .font(.system(size: 13.5))
                .foregroundStyle(Theme.onSurface)
                .frame(width: 135)
            if !searchText.isEmpty {
                Button { searchText = "" } label: {
                    Image(systemName: "xmark.circle.fill")
                        .font(.system(size: 13))
                        .foregroundStyle(Theme.outline)
                }
                .buttonStyle(.plain)
            }
        }
        .padding(.horizontal, 12)
        .frame(height: 38)
        .background(Theme.surfaceLow, in: RoundedRectangle(cornerRadius: 10, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 10, style: .continuous)
            .strokeBorder(Theme.stroke, lineWidth: 1))
    }

    // MARK: - 下载任务队列

    private var jobsSection: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text("下载任务")
                    .font(.system(size: 14, weight: .semibold))
                    .foregroundStyle(Theme.onSurfaceVariant)
                Spacer()
                if sortedJobs.contains(where: { $0.state != .running && $0.state != .queued }) {
                    Button("清除已完成") { downloads.clearFinished() }
                        .font(.system(size: 12, weight: .medium))
                        .foregroundStyle(Theme.primary)
                }
            }
            VStack(spacing: 8) {
                ForEach(sortedJobs) { job in
                    HStack(spacing: 12) {
                        jobIcon(job.state)
                        VStack(alignment: .leading, spacing: 4) {
                            HStack {
                                Text(job.name.displayText)
                                    .font(.system(size: 13.5, weight: .medium))
                                    .foregroundStyle(Theme.onSurface)
                                    .lineLimit(1)
                                Spacer()
                                if job.total > 0 {
                                    Text("\(job.done)/\(job.total)")
                                        .font(.system(size: 11, design: .monospaced))
                                        .foregroundStyle(Theme.outline)
                                }
                            }
                            if job.state == .running || job.state == .queued {
                                ProgressView(value: job.total > 0 ? job.progress : 0)
                                    .tint(Theme.primary)
                            } else if !job.message.isEmpty {
                                Text(job.message)
                                    .font(.system(size: 11))
                                    .foregroundStyle(job.state == .failed ? Theme.error : Theme.outline)
                            }
                        }
                        if job.state == .running || job.state == .queued {
                            Button("取消") { downloads.cancel(folder: job.id) }
                                .font(.system(size: 11.5, weight: .medium))
                                .foregroundStyle(Theme.error)
                        }
                    }
                    .padding(.horizontal, 14).padding(.vertical, 11)
                    .background(Theme.surfaceLow, in: RoundedRectangle(cornerRadius: 12, style: .continuous))
                    .overlay(RoundedRectangle(cornerRadius: 12, style: .continuous)
                        .strokeBorder(Theme.stroke, lineWidth: 1))
                }
            }
        }
    }

    @ViewBuilder
    private func jobIcon(_ state: DownloadManager.Job.State) -> some View {
        switch state {
        case .running, .queued:
            ProgressView().scaleEffect(0.8).tint(Theme.primary).frame(width: 24, height: 24)
        case .done:
            Image(systemName: "checkmark.circle.fill")
                .font(.system(size: 18)).foregroundStyle(Theme.success)
        case .failed:
            Image(systemName: "exclamationmark.circle.fill")
                .font(.system(size: 18)).foregroundStyle(Theme.error)
        case .cancelled:
            Image(systemName: "xmark.circle.fill")
                .font(.system(size: 18)).foregroundStyle(Theme.outline)
        }
    }

    // MARK: - 已缓存作品

    private var worksSection: some View {
        VStack(alignment: .leading, spacing: 10) {
            ForEach(filteredWorks) { cached in
                let isExpanded = expanded.contains(cached.id)
                VStack(alignment: .leading, spacing: 12) {
                    HStack(spacing: 14) {
                        localCover(cached)
                            .frame(width: 68, height: 68)
                            .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
                            .overlay(RoundedRectangle(cornerRadius: 12, style: .continuous)
                                .strokeBorder(Theme.stroke, lineWidth: 1))

                        VStack(alignment: .leading, spacing: 5) {
                            Text(cached.name.displayText)
                                .font(.system(size: 15, weight: .semibold))
                                .foregroundStyle(Theme.onSurface)
                                .lineLimit(2)

                            HStack(spacing: 8) {
                                if cached.videoCount > 0 { chip("\(cached.videoCount) 视频") }
                                if cached.audioCount > 0 { chip("\(cached.audioCount) 音轨") }
                                if !cached.subtitleFiles.isEmpty { chip("\(cached.subtitleFiles.count) 字幕") }
                                chip(DownloadManager.formatBytes(cached.totalSize), highlight: true)
                                if app.hasDirtyProgress(for: cached) {
                                    Text("待同步")
                                        .font(.system(size: 10.5, weight: .semibold))
                                        .foregroundStyle(Color.orange)
                                        .padding(.horizontal, 7).padding(.vertical, 3)
                                        .background(Color.orange.opacity(0.14), in: Capsule())
                                }
                            }
                        }

                        Spacer(minLength: 8)

                        let items = downloads.playableItems(for: cached)
                        let resumeHit = app.bestOfflineResume(for: cached, items: items)
                        HStack(spacing: 8) {
                            Button {
                                playCached(cached, index: 0, startAtOverride: 0)
                            } label: {
                                Label("播放", systemImage: "play.fill")
                                    .font(.system(size: 13, weight: .semibold))
                                    .foregroundStyle(Theme.onPrimary)
                                    .padding(.horizontal, 14).padding(.vertical, 9)
                                    .background(Theme.primary, in: Capsule())
                            }
                            .buttonStyle(PressableStyle())
                            .disabled(items.isEmpty)
                            .opacity(items.isEmpty ? 0.45 : 1)

                            if let resumeHit {
                                Button {
                                    playCached(cached, index: resumeHit.index, startAtOverride: resumeHit.position)
                                } label: {
                                    Label("继续播放 \(Int.timeText(resumeHit.position))", systemImage: "arrow.uturn.right")
                                        .font(.system(size: 12.5, weight: .semibold))
                                        .foregroundStyle(Theme.primary)
                                        .padding(.horizontal, 12).padding(.vertical, 9)
                                        .background(Theme.primaryContainer.opacity(0.75), in: Capsule())
                                }
                                .buttonStyle(PressableStyle())
                            }
                        }

                        Button {
                            withAnimation(.easeInOut(duration: 0.18)) {
                                if isExpanded { expanded.remove(cached.id) }
                                else { expanded.insert(cached.id) }
                            }
                        } label: {
                            Image(systemName: isExpanded ? "chevron.up" : "chevron.down")
                                .font(.system(size: 13, weight: .semibold))
                                .foregroundStyle(Theme.onSurfaceVariant)
                                .frame(width: 34, height: 34)
                                .background(Theme.surfaceContainer, in: Circle())
                        }
                        .buttonStyle(PressableStyle())

                        Button {
                            pendingDeleteWork = cached
                        } label: {
                            Image(systemName: "trash")
                                .font(.system(size: 13, weight: .medium))
                                .foregroundStyle(Theme.error)
                                .frame(width: 34, height: 34)
                                .background(Theme.surfaceContainer, in: Circle())
                        }
                        .buttonStyle(PressableStyle())
                    }

                    if isExpanded {
                        Divider().overlay(Theme.stroke)
                        fileList(for: cached)
                    }
                }
                .padding(14)
                .cardBackground()
            }
        }
    }

    @ViewBuilder
    private func localCover(_ cached: DownloadManager.CachedWork) -> some View {
        if let u = cached.coverURL, let img = UIImage(contentsOfFile: u.path) {
            Image(uiImage: img)
                .resizable()
                .aspectRatio(contentMode: .fill)
        } else {
            ArtPlaceholder(seed: cached.folder ?? cached.id, title: cached.name)
        }
    }

    @ViewBuilder
    private func fileList(for cached: DownloadManager.CachedWork) -> some View {
        let items = downloads.playableItems(for: cached)
        VStack(spacing: 6) {
            ForEach(cached.allFiles) { f in
                let playIdx = items.firstIndex(where: { $0.urlString == f.url.absoluteString })
                HStack(spacing: 10) {
                    Image(systemName: fileIcon(f))
                        .font(.system(size: 13))
                        .foregroundStyle(f.isPlayableMedia ? Theme.primary : Theme.outline)
                        .frame(width: 20)

                    if let playIdx {
                        Button {
                            playCached(cached, index: playIdx)
                        } label: {
                            HStack {
                                Text(f.name.displayText)
                                    .font(.system(size: 13))
                                    .foregroundStyle(Theme.onSurface)
                                    .lineLimit(1)
                                Spacer()
                                Text(DownloadManager.formatBytes(f.size))
                                    .font(.system(size: 11, design: .monospaced))
                                    .foregroundStyle(Theme.outline)
                            }
                        }
                        .buttonStyle(.plain)
                    } else {
                        Text(f.name.displayText)
                            .font(.system(size: 12.5, design: f.isSubtitle ? .monospaced : .default))
                            .foregroundStyle(Theme.onSurfaceVariant)
                            .lineLimit(1)
                        Spacer()
                        Text(DownloadManager.formatBytes(f.size))
                            .font(.system(size: 11, design: .monospaced))
                            .foregroundStyle(Theme.outline)
                    }

                    Button {
                        downloads.deleteFile(f, in: cached)
                    } label: {
                        Image(systemName: "xmark.circle")
                            .font(.system(size: 14))
                            .foregroundStyle(Theme.outline)
                    }
                    .buttonStyle(.plain)
                }
                .padding(.horizontal, 12).padding(.vertical, 8)
                .background(Theme.surfaceContainer.opacity(0.75),
                            in: RoundedRectangle(cornerRadius: 10, style: .continuous))
            }
        }
    }

    private func fileIcon(_ f: DownloadManager.CachedFile) -> String {
        if f.isVideo { return "play.rectangle.fill" }
        if f.isAudio { return "waveform" }
        if f.isSubtitle { return "captions.bubble" }
        return "doc"
    }

    private func chip(_ t: String, highlight: Bool = false) -> some View {
        Text(t)
            .font(.system(size: 11, weight: .medium))
            .foregroundStyle(highlight ? Theme.onPrimaryContainer : Theme.onSurfaceVariant)
            .padding(.horizontal, 8).padding(.vertical, 3)
            .background(highlight ? Theme.primaryContainer : Theme.surfaceContainer, in: Capsule())
    }

    private func playCached(_ cached: DownloadManager.CachedWork, index: Int, startAtOverride: Double? = nil) {
        let items = downloads.playableItems(for: cached)
        guard items.indices.contains(index) else { return }
        let target = items[index]
        let subs = downloads.subtitleFiles(for: cached)
        let startAt: Double
        if let override = startAtOverride {
            startAt = override
        } else if let hit = app.bestOfflineResume(for: cached, items: [target]) {
            startAt = hit.position
        } else {
            startAt = 0
        }
        launch = PlayerLaunch(items: items,
                              index: index,
                              startAt: startAt,
                              workName: cached.name,
                              folder: cached.folder ?? cached.dirURL.path,
                              subtitles: subs,
                              coverURL: cached.coverURL)
    }

    private var emptyState: some View {
        VStack(spacing: 12) {
            Image(systemName: "arrow.down.circle")
                .font(.system(size: 40, weight: .light))
                .foregroundStyle(Theme.outline)
            Text("还没有离线缓存")
                .font(.system(size: 16, weight: .semibold))
                .foregroundStyle(Theme.onSurface)
            Text("在「作品库」点击作品右上角 ↓ 或「选择」批量下载，即可离线播放并在这里管理空间。也可以通过「文件」App 把媒体拖入「字幕工具」目录后点右上角刷新。")
                .font(.system(size: 13))
                .foregroundStyle(Theme.onSurfaceVariant)
                .multilineTextAlignment(.center)
                .frame(maxWidth: 420)
        }
        .frame(maxWidth: .infinity)
        .padding(.vertical, 60)
    }
}
