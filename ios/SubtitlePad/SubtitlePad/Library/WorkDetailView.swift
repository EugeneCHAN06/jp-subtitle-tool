import SwiftUI

struct WorkDetailView: View {
    let work: Work
    var autoPlayAudio: String? = nil

    @EnvironmentObject private var app: AppModel
    @EnvironmentObject private var store: ServerStore
    @EnvironmentObject private var downloads: DownloadManager
    @Environment(\.dismiss) private var dismiss

    @State private var detail: WorkDetail?
    @State private var loading = true
    @State private var errorText: String?
    @State private var coverError: String?
    @State private var launch: PlayerLaunch?
    @State private var showCoverPicker = false
    @State private var settingCover = false
    @StateObject private var durations = DurationCache()
    @State private var videoOrder: [String] = []
    @State private var draggingVideo: String?
    @State private var dragOffset: CGFloat = 0
    @State private var editingOrder = false
    @State private var orderedCache: [VideoFile] = []
    @State private var dropIndex: Int = 0

    var body: some View {
        ZStack {
            Theme.surface.ignoresSafeArea()
            content
        }
        .navigationBarBackButtonHidden(true)
        .toolbar(.hidden, for: .navigationBar)
        .task { await load() }
        .sheet(isPresented: $showCoverPicker) {
            if let d = detail {
                CoverPickerSheet(detail: d, work: work,
                                 onPick: { path in Task { await applyCover(path: path) } },
                                 onFramePick: { video in Task { await applyFrameCover(video: video) } })
            }
        }
        .fullScreenCover(item: $launch) { l in
            VideoPlayerView(launch: l)
                .environmentObject(app)
                .environmentObject(store)
                .environmentObject(downloads)
        }
        .onChange(of: launch == nil) { _, dismissed in
            if dismissed {
                Task { await app.loadRecent() }
            }
        }
        .alert("封面设置失败", isPresented: Binding(
            get: { coverError != nil },
            set: { if !$0 { coverError = nil } }
        )) {
            Button("确定", role: .cancel) { coverError = nil }
        } message: {
            Text(coverError ?? "")
        }
        .overlay {
            if settingCover {
                ProgressView("正在更新封面…")
                    .padding(18)
                    .background(.ultraThinMaterial, in: RoundedRectangle(cornerRadius: 14, style: .continuous))
            }
        }
    }

    @ViewBuilder
    private var content: some View {
        if loading {
            ProgressView("读取作品…").tint(Theme.primary)
        } else if let errorText {
            ErrorState(message: errorText,
                       secondaryTitle: "返回作品库",
                       secondaryAction: { dismiss() }) { Task { await load() } }
        } else if let detail {
            ScrollView {
                VStack(alignment: .leading, spacing: 18) {
                    header(detail)
                    actions(detail)
                    mediaSection(detail)
                    if !detail.subtitles.isEmpty { subtitleSection(detail) }
                }
                .padding(.horizontal, 24)
                .padding(.top, 8)
                .padding(.bottom, 40)
            }
        }
    }

    // MARK: - 头部

    private func header(_ d: WorkDetail) -> some View {
        HStack(alignment: .top, spacing: 16) {
            Button { dismiss() } label: {
                Image(systemName: "chevron.left")
                    .font(.system(size: 15, weight: .semibold))
                    .foregroundStyle(Theme.onSurfaceVariant)
                    .frame(width: 40, height: 40)
                    .background(Theme.surfaceContainer, in: Circle())
            }
            .buttonStyle(PressableStyle())
            .padding(.top, 6)

            Color.clear
                .frame(width: 120, height: 120)
                .overlay(RemoteImage(url: coverURL(d), seed: work.folder, title: work.name))
                .clipShape(RoundedRectangle(cornerRadius: 16, style: .continuous))
                .overlay(RoundedRectangle(cornerRadius: 16, style: .continuous)
                    .strokeBorder(Theme.stroke, lineWidth: 1))

            VStack(alignment: .leading, spacing: 9) {
                HStack(spacing: 8) {
                    Spacer()
                    downloadActionButton
                    Button { showCoverPicker = true } label: {
                        Label("更换封面", systemImage: "photo.on.rectangle.angled")
                            .font(.system(size: 11.5, weight: .medium))
                            .foregroundStyle(Theme.primary)
                            .padding(.horizontal, 10).padding(.vertical, 6)
                            .background(Theme.primaryContainer.opacity(0.55), in: Capsule())
                    }
                    .buttonStyle(PressableStyle())
                }
                Text((d.work.name ?? work.name).displayText)
                    .font(.system(size: 24, weight: .bold))
                    .foregroundStyle(Theme.onSurface)
                    .lineLimit(3)
                    .fixedSize(horizontal: false, vertical: true)

                HStack(spacing: 7) {
                    if let s = d.summary {
                        if (s.videos ?? 0) > 0 { chip("\(s.videos ?? 0) 视频", highlight: true) }
                        if (s.audios ?? 0) > 0 { chip("\(s.audios ?? 0) 音轨") }
                        if (s.subtitles ?? 0) > 0 { chip("\(s.subtitles ?? 0) 字幕") }
                        if let t = s.sizeText { chip(t) }
                    }
                }
                Text(d.work.folder)
                    .font(.system(size: 10.5, design: .monospaced))
                    .foregroundStyle(Theme.outline)
                    .lineLimit(1)
                    .truncationMode(.middle)
            }
            Spacer(minLength: 0)
        }
    }

    private func chip(_ t: String, highlight: Bool = false) -> some View {
        Text(t)
            .font(.system(size: 11.5, weight: .medium))
            .foregroundStyle(highlight ? Theme.onPrimaryContainer : Theme.onSurfaceVariant)
            .padding(.horizontal, 9)
            .padding(.vertical, 4)
            .background(highlight ? Theme.primaryContainer : Theme.surfaceContainer, in: Capsule())
    }

    @ViewBuilder
    private var downloadActionButton: some View {
        let job = downloads.job(work.folder)
        let isLocal = downloads.hasLocalFiles(workName: work.name)
        Button {
            downloads.enqueue(work: work, app: app)
        } label: {
            HStack(spacing: 5) {
                switch job?.state {
                case .running, .queued:
                    ProgressView().scaleEffect(0.6).tint(Theme.primary)
                    Text("\(job?.done ?? 0)/\(job?.total ?? 0)")
                case .done:
                    Image(systemName: "checkmark.circle.fill")
                    Text("已缓存")
                case .failed:
                    Image(systemName: "arrow.clockwise")
                    Text("重试下载")
                default:
                    if isLocal {
                        Image(systemName: "checkmark.circle.fill")
                        Text("已缓存")
                    } else {
                        Image(systemName: "arrow.down.circle")
                        Text("离线缓存")
                    }
                }
            }
            .font(.system(size: 11.5, weight: .medium))
            .foregroundStyle((job?.state == .done || isLocal) ? Theme.success : Theme.primary)
            .padding(.horizontal, 10).padding(.vertical, 6)
            .background(Theme.surfaceContainer, in: Capsule())
        }
        .buttonStyle(PressableStyle())
        .disabled(job?.state == .running || job?.state == .queued)
    }

    private func coverURL(_ d: WorkDetail) -> URL? {
        if let u = d.work.cover?.url { return app.imageURL(forServerPath: u) }
        return app.imageURL(forServerPath: work.cover?.url)
    }

    // MARK: - 播放动作

    private func actions(_ d: WorkDetail) -> some View {
        let items = playableItems(d)
        return HStack(spacing: 12) {
            Button {
                launch = PlayerLaunch(items: items, index: 0, startAt: 0,
                                      workName: d.work.name ?? work.name,
                                      folder: d.work.folder,
                                      subtitles: d.subtitles, coverURL: coverURL(d))
            } label: {
                Label(items.isEmpty ? "没有可播放的媒体" : "播放",
                      systemImage: "play.fill")
                    .font(.system(size: 15, weight: .semibold))
                    .foregroundStyle(Theme.onPrimary)
                    .frame(maxWidth: 200)
                    .padding(.vertical, 14)
                    .background(Theme.primary, in: RoundedRectangle(cornerRadius: 16, style: .continuous))
            }
            .buttonStyle(PressableStyle())
            .disabled(items.isEmpty)

            let key = d.work.folder
            // 优先用历史记录点进来的条目或本作品最近进度；其次全局续播状态；最后 NAS 同步进度
            let autoMatched: RecentItem? = autoPlayAudio.flatMap { target in
                app.recent.first { $0.folder == key && $0.audio == target && ($0.position ?? 0) > 5 && ($0.finished != true) }
            }
            let recentMatch = autoMatched ?? app.recent.first {
                $0.folder == key && ($0.position ?? 0) > 5 && ($0.finished != true)
            }
            let stateMatch: RecentItem? = app.resumeState.flatMap { rs -> RecentItem? in
                guard let a = rs.audio, (rs.position ?? 0) > 5 else { return nil }
                if let rf = rs.folder, !rf.isEmpty, rf != key { return nil }
                return RecentItem(audio: a, position: rs.position, folder: key)
            }
            let nasMatch: RecentItem? = items.compactMap { item -> (String, BridgeProgressItem)? in
                guard let entry = app.nasEntry(for: item.path), (entry.position ?? 0) > 5 else { return nil }
                return (item.path, entry)
            }.sorted { ($0.1.updated ?? "") > ($1.1.updated ?? "") }.first.map { path, entry in
                RecentItem(audio: path, position: entry.position, folder: key)
            }
            let resume = stateMatch ?? recentMatch ?? nasMatch

            if let resume,
               let idx = items.firstIndex(where: { $0.path == resume.audio }),
               (resume.position ?? 0) > 5 {
                Button {
                    launch = PlayerLaunch(items: items, index: idx, startAt: resume.position ?? 0,
                                          workName: d.work.name ?? work.name,
                                          folder: d.work.folder,
                                          subtitles: d.subtitles, coverURL: coverURL(d))
                } label: {
                    Label("继续播放 \(Int.timeText(resume.position ?? 0))", systemImage: "arrow.uturn.right")
                        .font(.system(size: 14, weight: .medium))
                        .foregroundStyle(Theme.primary)
                        .padding(.horizontal, 18)
                        .padding(.vertical, 14)
                        .background(Theme.primaryContainer.opacity(0.55),
                                    in: RoundedRectangle(cornerRadius: 16, style: .continuous))
                }
                .buttonStyle(PressableStyle())
            }
            Spacer()
        }
    }

    // MARK: - 媒体列表

    private func mediaSection(_ d: WorkDetail) -> some View {
        VStack(alignment: .leading, spacing: 18) {
            // 视频区（有就显示）
            let ordered = orderedVideoFiles(d)
            let items = playableItems(d)
            if !ordered.isEmpty {
                let base = baseVideos(d)
                HStack(spacing: 8) {
                    sectionHead("视频", count: ordered.count)
                    Spacer()
                    Button(editingOrder ? "完成" : "排序") {
                        withAnimation(.easeInOut(duration: 0.18)) { editingOrder.toggle() }
                    }
                    .font(.system(size: 12, weight: .medium))
                    .foregroundStyle(Theme.primary)
                }
                VStack(spacing: 6) {
                    ForEach(Array(ordered.enumerated()), id: \.element.id) { i, v in
                        videoRow(d, video: v, items: items, index: i, total: ordered.count,
                                 dragging: draggingVideo == v.path,
                                 offset: draggingVideo == v.path ? dragOffset : 0,
                                 editing: editingOrder,
                                 moveUp: {
                                     guard let p = v.path, let from = videoOrder.firstIndex(of: p), from > 0 else { return }
                                     videoOrder.swapAt(from, from - 1)
                                     withAnimation(.interactiveSpring(response: 0.24, dampingFraction: 0.85)) {
                                         orderedCache = sortedVideos(base, order: videoOrder)
                                     }
                                     MediaOrderStore.save(videoOrder, for: d.work.folder)
                                 },
                                 moveDown: {
                                     guard let p = v.path, let from = videoOrder.firstIndex(of: p),
                                           from < videoOrder.count - 1 else { return }
                                     videoOrder.swapAt(from, from + 1)
                                     withAnimation(.interactiveSpring(response: 0.24, dampingFraction: 0.85)) {
                                         orderedCache = sortedVideos(base, order: videoOrder)
                                     }
                                     MediaOrderStore.save(videoOrder, for: d.work.folder)
                                 })
                            .zIndex(draggingVideo == v.path ? 1 : 0)
                            // 长按后拖动排序：自己实现，比系统 drag&drop 可控
                            .simultaneousGesture(
                                // 长按 1 秒才进入排序：避免和上下滑动翻页抢手势
                                LongPressGesture(minimumDuration: 1.0, maximumDistance: 12)
                                    .sequenced(before: DragGesture(minimumDistance: 0))
                                    .onChanged { value in
                                        guard case .second(true, let drag?) = value,
                                              let path = v.path else { return }
                                        if draggingVideo != path {
                                            draggingVideo = path
                                            if videoOrder.isEmpty { videoOrder = ordered.compactMap { $0.path } }
                                        }
                                        dragOffset = drag.translation.height

                                        // 只计算「会插到第几位」，并画一条指示线；
                                        // 真正的换位留到松手，避免拖动过程中反复重排（卡顿根源）
                                        let stride = VideoRowMetrics.height + 6
                                        let from = videoOrder.firstIndex(of: path) ?? 0
                                        let raw = CGFloat(from) + (dragOffset / stride).rounded()
                                        dropIndex = max(0, min(videoOrder.count - 1, Int(raw)))
                                    }
                                    .onEnded { _ in
                                        if let path = draggingVideo,
                                           let from = videoOrder.firstIndex(of: path),
                                           dropIndex != from {
                                            let item = videoOrder.remove(at: from)
                                            videoOrder.insert(item, at: min(dropIndex, videoOrder.count))
                                            MediaOrderStore.save(videoOrder, for: d.work.folder)
                                        }
                                        withAnimation(.spring(response: 0.34, dampingFraction: 0.86)) {
                                            orderedCache = sortedVideos(base, order: videoOrder)
                                            draggingVideo = nil
                                            dragOffset = 0
                                        }
                                    }
                            )
                    }
                }
                // 拖动时的插入指示线：一眼看出会落到哪
                .overlay(alignment: .top) {
                    if let drag = draggingVideo,
                       let from = videoOrder.firstIndex(of: drag) {
                        let stride = VideoRowMetrics.height + 6
                        let slot = dropIndex > from ? dropIndex + 1 : dropIndex
                        Capsule()
                            .fill(Theme.primary)
                            .frame(height: 3)
                            .padding(.horizontal, 8)
                            .offset(y: CGFloat(slot) * stride - 3)
                            .allowsHitTesting(false)
                            .transition(.opacity)
                            .animation(.easeOut(duration: 0.12), value: dropIndex)
                    }
                }
            }

            // 音轨区（按 part 分组）
            let mp3Tracks = d.tracks.filter { allowed($0.display?.path ?? $0.streamPath) }
            let shownTracks = mp3Tracks.isEmpty ? d.tracks : mp3Tracks
            if !shownTracks.isEmpty {
                sectionHead("音轨", count: shownTracks.count)
                ForEach(groupedTracks(d), id: \.0) { part, tracks in
                    VStack(alignment: .leading, spacing: 6) {
                        if !part.isEmpty {
                            HStack(spacing: 6) {
                                Image(systemName: "folder")
                                    .font(.system(size: 10))
                                    .foregroundStyle(Theme.outline)
                                Text(part)
                                    .font(.system(size: 11.5, weight: .medium, design: .monospaced))
                                    .foregroundStyle(Theme.outline)
                                    .lineLimit(1)
                            }
                            .padding(.top, 2)
                        }
                        trackRows(d, tracks: tracks, items: playableItems(d))
                    }
                }
            }

            if (d.videos?.isEmpty ?? true) && d.tracks.isEmpty {
                Text("这部作品里没有找到视频或音轨。")
                    .font(.system(size: 13))
                    .foregroundStyle(Theme.outline)
            }
        }
    }

    private func sectionHead(_ title: String, count: Int) -> some View {
        HStack(spacing: 8) {
            Text(title)
                .font(.system(size: 14, weight: .semibold))
                .foregroundStyle(Theme.onSurfaceVariant)
            Text("共 \(count)")
                .font(.system(size: 11))
                .foregroundStyle(Theme.outline)
            Spacer()
        }
    }

    private func videoRow(_ d: WorkDetail, video: VideoFile, items: [PlayableItem], index: Int, total: Int,
                          dragging: Bool = false, offset: CGFloat = 0,
                          editing: Bool = false,
                          moveUp: @escaping () -> Void = {},
                          moveDown: @escaping () -> Void = {}) -> some View {
        let rowBody = HStack(spacing: 13) {
            ZStack {
                RoundedRectangle(cornerRadius: 10, style: .continuous)
                    .fill(Theme.primaryContainer)
                    .frame(width: 40, height: 40)
                Image(systemName: "play.rectangle.fill")
                    .font(.system(size: 16))
                    .foregroundStyle(Theme.primary)
            }
            VStack(alignment: .leading, spacing: 3) {
                Text((video.name ?? "").displayText)
                    .font(.system(size: 14, weight: .medium))
                    .foregroundStyle(Theme.onSurface)
                    .lineLimit(2)
                    .multilineTextAlignment(.leading)
                HStack(spacing: 8) {
                    if let dur = durations.text(for: video.path ?? "") {
                        Text(dur)
                            .font(.system(size: 10.5, design: .monospaced))
                            .foregroundStyle(Theme.onSurfaceVariant)
                    } else if let sz = video.sizeText {
                        Text(sz).font(.system(size: 10.5)).foregroundStyle(Theme.outline)
                    }
                    if durations.text(for: video.path ?? "") != nil, let sz = video.sizeText {
                        Text(sz).font(.system(size: 10.5)).foregroundStyle(Theme.outline)
                    }
                }
                .onAppear {
                    guard let p = video.path, let c = app.client else { return }
                    durations.duration(for: p,
                                       url: c.absoluteURL(forServerPath: APIClient.mediaPath(for: p)),
                                       headers: c.mediaHTTPHeaders)
                }
            }
            Spacer(minLength: 4)
            if editing {
                HStack(spacing: 8) {
                    Button(action: moveUp) {
                        Image(systemName: "arrow.up.circle.fill")
                            .font(.system(size: 24))
                            .foregroundStyle(index == 0 ? Theme.outline.opacity(0.35) : Theme.primary)
                    }
                    .buttonStyle(.plain)
                    .disabled(index == 0)

                    Button(action: moveDown) {
                        Image(systemName: "arrow.down.circle.fill")
                            .font(.system(size: 24))
                            .foregroundStyle(index >= total - 1 ? Theme.outline.opacity(0.35) : Theme.primary)
                    }
                    .buttonStyle(.plain)
                    .disabled(index >= total - 1)
                }
            } else {
                Image(systemName: "play.circle.fill")
                    .font(.system(size: 24))
                    .foregroundStyle(Theme.primary)
            }
        }
        .padding(.horizontal, 14)
        .frame(height: VideoRowMetrics.height)
        .background(Theme.surfaceLow, in: RoundedRectangle(cornerRadius: 14, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous)
            .strokeBorder(dragging ? Theme.primary : Theme.stroke, lineWidth: dragging ? 1.5 : 1))
        .scaleEffect(dragging ? 1.02 : 1.0)
        .shadow(color: .black.opacity(dragging ? 0.20 : 0), radius: dragging ? 10 : 0, y: dragging ? 4 : 0)
        .offset(y: offset)

        return Group {
            if editing {
                rowBody
            } else {
                Button {
                    guard draggingVideo == nil else { return }
                    launch = PlayerLaunch(items: items, index: index, startAt: 0,
                                          workName: d.work.name ?? work.name,
                                          folder: d.work.folder,
                                          subtitles: d.subtitles, coverURL: coverURL(d))
                } label: {
                    rowBody
                }
                .buttonStyle(PressableStyle())
            }
        }
    }

    private func baseVideos(_ d: WorkDetail) -> [VideoFile] {
        let allVids = d.videos ?? []
        let mp4s = allVids.filter { allowed($0.path) }
        return mp4s.isEmpty ? allVids : mp4s
    }

    private func orderedVideoFiles(_ d: WorkDetail) -> [VideoFile] {
        let base = baseVideos(d)
        return orderedCache.isEmpty ? orderedVideos(base, folder: d.work.folder) : orderedCache
    }

    /// 按「音频所在子目录」给音轨分组，顺序按出现先后（服务端已按 part 自然序排好）。
    /// 按给定顺序重排视频（不重新排序数组时用它，避免每帧重算）。
    private func sortedVideos(_ base: [VideoFile], order: [String]) -> [VideoFile] {
        let idx = Dictionary(order.enumerated().map { ($1, $0) }, uniquingKeysWith: { first, _ in first })
        return base.sorted { a, b in
            let ia = idx[a.path ?? ""] ?? Int.max
            let ib = idx[b.path ?? ""] ?? Int.max
            return ia == ib ? false : ia < ib
        }
    }

    /// 按记住的顺序排；没有记录就用原顺序。
    private func orderedVideos(_ base: [VideoFile], folder: String) -> [VideoFile] {
        let paths = base.compactMap { $0.path }
        let order = videoOrder.isEmpty ? MediaOrderStore.sorted(paths, for: folder) : videoOrder
        guard !order.isEmpty else { return base }
        let idx = Dictionary(order.enumerated().map { ($1, $0) }, uniquingKeysWith: { first, _ in first })
        return base.sorted { a, b in
            let ia = idx[a.path ?? ""] ?? Int.max
            let ib = idx[b.path ?? ""] ?? Int.max
            if ia == ib { return false }
            return ia < ib
        }
    }

    /// 只保留 mp3 / mp4（用户要求：作品内不显示其它格式）
    private func allowed(_ path: String?) -> Bool {
        let ext = (path ?? "").pathExtensionForMedia
        return ext == "mp3" || ext == "mp4"
    }

    private func groupedTracks(_ d: WorkDetail) -> [(String, [Track])] {
        var order: [String] = []
        var map: [String: [Track]] = [:]
        let filtered = d.tracks.filter { allowed($0.display?.path ?? $0.streamPath) }
        let source = filtered.isEmpty ? d.tracks : filtered
        for t in source {
            let rel = t.display?.rel ?? t.key
            let comps = rel.split(separator: "/").map(String.init)
            let part = comps.count > 1 ? comps.dropLast().joined(separator: "/") : ""
            if map[part] == nil { order.append(part); map[part] = [] }
            map[part]?.append(t)
        }
        return order.map { ($0, map[$0] ?? []) }
    }

    @ViewBuilder
    private func trackRows(_ d: WorkDetail, tracks: [Track],
                           items: [PlayableItem]) -> some View {
        VStack(spacing: 6) {
            ForEach(tracks) { t in
                let idx = items.firstIndex { $0.path == (t.display?.path ?? t.streamPath) } ?? 0
                let sub = SubtitleMatcher.match(track: t, subtitles: d.subtitles)
                let nas = app.nasPosition(for: t.display?.path ?? t.streamPath ?? "")
                Button {
                    launch = PlayerLaunch(items: items, index: idx, startAt: 0,
                                          workName: d.work.name ?? work.name,
                                          folder: d.work.folder,
                                          subtitles: d.subtitles, coverURL: coverURL(d))
                } label: {
                    HStack(spacing: 13) {
                        ZStack {
                            RoundedRectangle(cornerRadius: 10, style: .continuous)
                                .fill(Theme.primaryContainer)
                                .frame(width: 40, height: 40)
                            Image(systemName: "waveform")
                                .font(.system(size: 15))
                                .foregroundStyle(Theme.primary)
                        }

                        VStack(alignment: .leading, spacing: 3) {
                            Text((t.title ?? t.displayName).displayText)
                                .font(.system(size: 14, weight: .medium))
                                .foregroundStyle(Theme.onSurface)
                                .lineLimit(2)
                                .multilineTextAlignment(.leading)
                            HStack(spacing: 10) {
                                if let sz = t.display?.sizeText {
                                    Text(sz).font(.system(size: 10.5)).foregroundStyle(Theme.outline)
                                }
                                if let sub {
                                    Label(sub.name.displayText, systemImage: "captions.bubble.fill")
                                        .font(.system(size: 10.5))
                                        .foregroundStyle(Theme.success)
                                        .lineLimit(1)
                                } else {
                                    Label("无字幕", systemImage: "captions.bubble")
                                        .font(.system(size: 10.5))
                                        .foregroundStyle(Theme.outline)
                                }
                            }
                        }
                        Spacer(minLength: 4)
                        if let nas, nas > 5 {
                            Text("NAS \(Int.timeText(nas))")
                                .font(.system(size: 10, weight: .medium, design: .monospaced))
                                .foregroundStyle(Theme.primary)
                                .padding(.horizontal, 7).padding(.vertical, 3)
                                .background(Theme.primaryContainer.opacity(0.6), in: Capsule())
                        }
                        Image(systemName: "play.circle.fill")
                            .font(.system(size: 24))
                            .foregroundStyle(Theme.primary)
                    }
                    .padding(.horizontal, 14)
                    .padding(.vertical, 11)
                    .background(Theme.surfaceLow,
                                in: RoundedRectangle(cornerRadius: 14, style: .continuous))
                    .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous)
                        .strokeBorder(Theme.stroke, lineWidth: 1))
                }
                .buttonStyle(PressableStyle())
            }
        }
    }

    /// 有视频就播视频，没有视频则退化为音频轨（兼容既有音频作品）。
    private func playableItems(_ d: WorkDetail) -> [PlayableItem] {
        let orderedV = orderedVideoFiles(d)
        if !orderedV.isEmpty {
            return orderedV.compactMap { v in
                guard let p = v.path else { return nil }
                // mp4/m4v/mov 直连可拖动；mkv 等走 ffmpeg 转封装，不可拖动
                return PlayableItem(path: p,
                                    name: v.name ?? (p as NSString).lastPathComponent,
                                    urlString: APIClient.mediaPath(for: p),
                                    seekable: APIClient.isNativePlayable(p))
            }
        }
        // 音频始终走 /api/stream（支持 Range），不要被视频容器规则误判
        let filteredT = d.tracks.filter { allowed($0.display?.path ?? $0.streamPath) }
        let sourceT = filteredT.isEmpty ? d.tracks : filteredT
        return sourceT.compactMap { t in
            guard let p = t.display?.path ?? t.streamPath else { return nil }
            let fileName = t.display?.name ?? (p as NSString).lastPathComponent
            return PlayableItem(path: p, name: fileName, urlString: t.url, seekable: true)
        }
    }

    // MARK: - 字幕列表

    private func subtitleSection(_ d: WorkDetail) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("字幕文件")
                .font(.system(size: 14, weight: .semibold))
                .foregroundStyle(Theme.onSurfaceVariant)
            VStack(spacing: 5) {
                ForEach(d.subtitles, id: \.path) { s in
                    HStack(spacing: 9) {
                        Image(systemName: "doc.text")
                            .font(.system(size: 12))
                            .foregroundStyle(Theme.outline)
                        Text(s.name.displayText)
                            .font(.system(size: 12.5, design: .monospaced))
                            .foregroundStyle(Theme.onSurfaceVariant)
                            .lineLimit(1)
                        Spacer()
                    }
                    .padding(.horizontal, 14)
                    .padding(.vertical, 10)
                    .background(Theme.surfaceContainer, in: RoundedRectangle(cornerRadius: 10, style: .continuous))
                }
            }
        }
    }

    // MARK: - 载入

    private func applyCover(path: String) async {
        settingCover = true
        defer { settingCover = false }
        do {
            try await app.client?.setCover(folder: work.folder, cover: path)
            RemoteImage.clearCache()      // 封面 URL 不含时间戳，必须清本地图片缓存
            await load()
        } catch {
            coverError = (error as? LocalizedError)?.errorDescription ?? "设置封面失败"
        }
    }

    private func applyFrameCover(video: String) async {
        settingCover = true
        defer { settingCover = false }
        do {
            try await app.client?.frameCover(folder: work.folder, video: video)
            RemoteImage.clearCache()
            await load()
        } catch {
            coverError = (error as? LocalizedError)?.errorDescription ?? "取帧失败"
        }
    }

    private func load() async {
        loading = true
        errorText = nil
        do {
            let d = try await app.loadWork(folder: work.folder)
            detail = d
            loading = false
            let allVids = d.videos ?? []
            let mp4s = allVids.filter { allowed($0.path) }
            let base = mp4s.isEmpty ? allVids : mp4s
            videoOrder = MediaOrderStore.sorted(base.compactMap { $0.path }, for: d.work.folder)
            orderedCache = sortedVideos(base, order: videoOrder)

            let items = playableItems(d)


            #if DEBUG
            let env = ProcessInfo.processInfo.environment
            if launch == nil, env["SUBTITLE_AUTOPLAY"] == "1", !items.isEmpty {
                let at = env["SUBTITLE_STARTAT"].flatMap(Double.init) ?? 0
                try? await Task.sleep(nanoseconds: 900_000_000)
                launch = PlayerLaunch(items: items, index: 0, startAt: at,
                                      workName: d.work.name ?? work.name,
                                      folder: d.work.folder,
                                      subtitles: d.subtitles, coverURL: coverURL(d))
            }
            #endif
        } catch {
            errorText = (error as? LocalizedError)?.errorDescription ?? "读取作品失败"
            loading = false
        }
    }
}

extension Array {
    subscript(safe i: Int) -> Element? { indices.contains(i) ? self[i] : nil }
}

/// 长按拖动排序：拖到某个条目上时，把当前拖动项移到该位置并立即持久化。
struct VideoReorderDelegate: DropDelegate {
    let item: String
    @Binding var order: [String]
    @Binding var dragging: String?
    let folder: String
    let all: [String]

    func dropEntered(info: DropInfo) {
        // 首次拖动时 order 可能还没初始化，用当前可见列表兜底
        if order.isEmpty { order = all }
        guard let drag = dragging, drag != item,
              let from = order.firstIndex(of: drag),
              let to = order.firstIndex(of: item), from != to else { return }
        order.move(fromOffsets: IndexSet(integer: from),
                   toOffset: to > from ? to + 1 : to)
        MediaOrderStore.save(order, for: folder)
    }

    func performDrop(info: DropInfo) -> Bool {
        dragging = nil
        MediaOrderStore.save(order, for: folder)
        return true
    }
}
