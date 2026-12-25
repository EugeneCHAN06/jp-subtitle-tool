import SwiftUI

/// 从作品库进入作品详情的导航载荷。
struct LibraryRoute: Hashable {
    var work: Work
    var autoPlayAudio: String?
}

struct LibraryView: View {
    @EnvironmentObject private var app: AppModel
    @EnvironmentObject private var store: ServerStore
    @State private var path = NavigationPath()
    @State private var selecting = false
    @State private var selected: Set<String> = []
    @EnvironmentObject private var downloads: DownloadManager

    private let columns = [GridItem(.adaptive(minimum: 196, maximum: 260), spacing: 16)]

    var body: some View {
        NavigationStack(path: $path) {
            ZStack {
                Theme.bg.ignoresSafeArea()
                content
            }
            .navigationBarTitleDisplayMode(.inline)
            .toolbar(.hidden, for: .navigationBar)
            .navigationDestination(for: LibraryRoute.self) { route in
                WorkDetailView(work: route.work, autoPlayAudio: route.autoPlayAudio)
            }
        }
        .task {
            if app.phase == .idle && store.baseURL != nil { await app.connect() }
            await autoOpenForAcceptance()
        }
    }

    /// 验收钩子（仅 DEBUG）：用环境变量自动进入某部作品，便于命令行截图回归。
    private func autoOpenForAcceptance() async {
        #if DEBUG
        let env = ProcessInfo.processInfo.environment
        guard let needle = env["SUBTITLE_AUTOPEN"], !needle.isEmpty else { return }
        for _ in 0..<40 {
            if let work = app.allWorks.first(where: { $0.name.contains(needle) }) {
                if path.isEmpty {
                    path.append(LibraryRoute(work: work, autoPlayAudio: nil))
                }
                return
            }
            try? await Task.sleep(nanoseconds: 250_000_000)
        }
        #endif
    }

    @ViewBuilder
    private var content: some View {
        if app.isLoadingLibrary && app.allWorks.isEmpty {
            ProgressView("读取作品库…").tint(Theme.accent)
                .foregroundStyle(Theme.textSecondary)
        } else if case .failed(let msg) = app.phase, app.allWorks.isEmpty {
            ErrorState(message: msg,
                       secondaryTitle: "修改服务器地址",
                       secondaryAction: {
                           app.disconnect()
                           app.showSettings = true
                       }) {
                Task { await app.connect() }
            }
        } else if app.allWorks.isEmpty {
            EmptyLibraryState()
        } else {
            libraryList
        }
    }

    private var libraryList: some View {
        ZStack(alignment: .bottom) {
        ScrollView {
            // 下拉刷新 = 增量重扫 + 重新拉库（和在 PC 上按刷新一个意思）
            VStack(alignment: .leading, spacing: 22) {
                header
                if let resume = app.resumeState, (resume.position ?? 0) > 5,
                   let work = app.allWorks.first(where: { $0.folder == resume.folder }) {
                    NavigationLink(value: LibraryRoute(work: work, autoPlayAudio: resume.audio)) {
                        ResumeCard(state: resume, work: work)
                    }
                    .buttonStyle(PressableStyle())
                }
                ForEach(app.filteredRoots, id: \.0.path) { root, works in
                    section(root: root, works: works)
                }
            }
            .padding(.horizontal, 26)
            .padding(.top, 14)
            .padding(.bottom, 40)
        }
        .scrollDismissesKeyboard(.immediately)
        .refreshable {
            // 下拉刷新：增量重扫（NAS 上新加的作品会自动出现）+ 重新拉库
            if app.client == nil { await app.connect() } else { await app.refreshAll() }
        }
        if selecting { batchBar }
        }
    }

    private var header: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack(alignment: .center, spacing: 14) {
                VStack(alignment: .leading, spacing: 3) {
                    HStack(spacing: 12) {
                        Text("作品库")
                            .font(.system(size: 30, weight: .bold))
                            .foregroundStyle(Theme.text)

                        Button {
                            Task { await app.syncFromNAS(pushBack: true) }
                        } label: {
                            HStack(spacing: 5) {
                                if app.isSyncing {
                                    ProgressView().scaleEffect(0.6).tint(Theme.primary)
                                } else {
                                    Image(systemName: "arrow.triangle.2.circlepath")
                                        .font(.system(size: 11, weight: .semibold))
                                }
                                Text("手动同步进度")
                                    .font(.system(size: 11.5, weight: .medium))
                            }
                            .foregroundStyle(Theme.primary)
                            .padding(.horizontal, 11).padding(.vertical, 6)
                            .background(Theme.primaryContainer.opacity(0.55), in: Capsule())
                        }
                        .buttonStyle(PressableStyle())
                        .disabled(app.isSyncing)
                    }
                    HStack(spacing: 7) {
                        Circle().fill(Theme.success).frame(width: 6, height: 6)
                        Text("\(store.activeIsRemote ? "远程已连接" : "已连接") · \(app.allWorks.count) 部作品")
                            .font(.system(size: 12.5))
                            .foregroundStyle(Theme.textSecondary)
                        if let t = app.lastSyncAt {
                            Text("· 同步 " + t.formatted(date: .omitted, time: .shortened))
                                .font(.system(size: 12.5))
                                .foregroundStyle(Theme.textTertiary)
                        }
                        Text(shortHost)
                            .font(.system(size: 12.5, design: .monospaced))
                            .foregroundStyle(Theme.textTertiary)
                    }
                }
                Spacer(minLength: 20)
                Button {
                    selecting.toggle()
                    if !selecting { selected.removeAll() }
                } label: {
                    Text(selecting ? "取消" : "选择")
                        .font(.system(size: 12.5, weight: .medium))
                        .foregroundStyle(selecting ? Theme.error : Theme.primary)
                        .padding(.horizontal, 12).padding(.vertical, 7)
                        .background(Theme.surfaceContainer, in: Capsule())
                }
                .buttonStyle(PressableStyle())
                searchField
            }
        }
        .padding(.bottom, 2)
    }

    private var searchField: some View {
        HStack(spacing: 8) {
            Image(systemName: "magnifyingglass")
                .font(.system(size: 13))
                .foregroundStyle(Theme.textTertiary)
            TextField("搜索作品", text: $app.searchText)
                .textFieldStyle(.plain)
                .font(.system(size: 14))
                .foregroundStyle(Theme.text)
                .frame(width: 150)
            if !app.searchText.isEmpty {
                Button { app.searchText = "" } label: {
                    Image(systemName: "xmark.circle.fill")
                        .font(.system(size: 13))
                        .foregroundStyle(Theme.textTertiary)
                }
                .buttonStyle(.plain)
            }
        }
        .padding(.horizontal, 12)
        .frame(height: 42)
        .background(Theme.card, in: RoundedRectangle(cornerRadius: 11, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 11, style: .continuous)
            .strokeBorder(Theme.stroke, lineWidth: 1))
    }

    private var shortHost: String {
        guard let u = app.client?.baseURL ?? store.baseURL else { return "" }
        return u.host ?? ""
    }

    private func toggleSelect(_ work: Work) {
        if selected.contains(work.folder) { selected.remove(work.folder) }
        else { selected.insert(work.folder) }
    }

    @ViewBuilder
    private func downloadBadge(_ work: Work) -> some View {
        let job = downloads.job(work.folder)
        Button {
            downloads.enqueue(work: work, app: app)
        } label: {
            ZStack {
                Circle().fill(.black.opacity(0.45)).frame(width: 30, height: 30)
                switch job?.state {
                case .running, .queued:
                    ProgressView().scaleEffect(0.6).tint(.white)
                case .done:
                    Image(systemName: "checkmark").font(.system(size: 12, weight: .bold))
                        .foregroundStyle(.white)
                case .failed:
                    Image(systemName: "exclamationmark").font(.system(size: 12, weight: .bold))
                        .foregroundStyle(.white)
                default:
                    if downloads.hasLocalFiles(workName: work.name) {
                        Image(systemName: "checkmark").font(.system(size: 12, weight: .bold))
                            .foregroundStyle(.white)
                    } else {
                        Image(systemName: "arrow.down.circle").font(.system(size: 15))
                            .foregroundStyle(.white)
                    }
                }
            }
        }
        .buttonStyle(.plain)
        .disabled(job?.state == .running || job?.state == .queued)
    }

    private var batchBar: some View {
        HStack(spacing: 14) {
            Text(selected.isEmpty ? "未选择作品" : "已选 \(selected.count) 部")
                .font(.system(size: 13, weight: .medium))
                .foregroundStyle(Theme.onSurface)
            Spacer()
            Button {
                let works = app.allWorks.filter { selected.contains($0.folder) }
                downloads.enqueue(works: works, app: app)
                selecting = false
                selected.removeAll()
            } label: {
                Label("下载选中", systemImage: "arrow.down.to.line")
                    .font(.system(size: 13.5, weight: .semibold))
                    .foregroundStyle(Theme.onPrimary)
                    .padding(.horizontal, 18).padding(.vertical, 10)
                    .background(Theme.primary, in: Capsule())
            }
            .buttonStyle(PressableStyle())
            .disabled(selected.isEmpty)
            .opacity(selected.isEmpty ? 0.5 : 1)
        }
        .padding(.horizontal, 20).padding(.vertical, 12)
        .background(.ultraThinMaterial)
        .overlay(alignment: .top) { Rectangle().fill(Theme.stroke).frame(height: 1) }
    }

    private func section(root: LibraryRoot, works: [Work]) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(spacing: 8) {
                Text((root.display ?? root.name ?? "作品库").displayText)
                    .font(.system(size: 15, weight: .semibold))
                    .foregroundStyle(Theme.textSecondary)
                Text("\(works.count)")
                    .font(.system(size: 11, weight: .semibold, design: .rounded))
                    .foregroundStyle(Theme.textTertiary)
                    .padding(.horizontal, 6)
                    .padding(.vertical, 2)
                    .background(Theme.bgElevated, in: Capsule())
                Spacer()
            }
            LazyVGrid(columns: columns, alignment: .leading, spacing: 16) {
                ForEach(works) { work in
                    if selecting {
                        Button { toggleSelect(work) } label: {
                            WorkCard(work: work, selecting: true,
                                     selected: selected.contains(work.folder))
                        }
                        .buttonStyle(PressableStyle())
                    } else {
                        ZStack(alignment: .topTrailing) {
                            NavigationLink(value: LibraryRoute(work: work, autoPlayAudio: nil)) {
                                WorkCard(work: work)
                            }
                            .buttonStyle(PressableStyle())

                            downloadBadge(work)
                                .padding(8)
                        }
                    }
                }
            }
        }
    }
}

// MARK: - 作品卡

struct WorkCard: View {
    @EnvironmentObject private var app: AppModel
    let work: Work
    var selecting: Bool = false
    var selected: Bool = false

    var body: some View {
        VStack(alignment: .leading, spacing: 9) {
            Color.clear
                .aspectRatio(1, contentMode: .fit)
                .overlay(
                    RemoteImage(url: app.imageURL(forServerPath: work.cover?.url),
                                seed: work.folder, title: work.name)
                )
                .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
                .overlay(RoundedRectangle(cornerRadius: 12, style: .continuous)
                    .strokeBorder(Theme.stroke, lineWidth: 1))
                .overlay(alignment: .topLeading) {
                    if selecting {
                        ZStack {
                            Circle().fill(selected ? Theme.primary : .black.opacity(0.35))
                                .frame(width: 26, height: 26)
                            if selected {
                                Image(systemName: "checkmark")
                                    .font(.system(size: 12, weight: .bold))
                                    .foregroundStyle(Theme.onPrimary)
                            }
                        }
                        .padding(8)
                    }
                }
                .overlay(alignment: .bottomTrailing) {
                    if (work.starred ?? 0) != 0 {
                        Image(systemName: "star.fill")
                            .font(.system(size: 11))
                            .foregroundStyle(Theme.accent)
                            .padding(6)
                            .background(.ultraThinMaterial, in: Circle())
                            .padding(7)
                    }
                }
                .overlay(alignment: .bottomLeading) {
                    let vids = work.summary?.videos ?? 0
                    let tracks = work.summary?.tracks ?? work.summary?.audios ?? 0
                    if vids > 0 || tracks > 0 {
                        Text(vids > 0 ? "\(vids) 视频" : "\(tracks) 轨")
                            .font(.system(size: 10.5, weight: .semibold))
                            .foregroundStyle(.white)
                            .padding(.horizontal, 7)
                            .padding(.vertical, 3)
                            .background(.black.opacity(0.55), in: Capsule())
                            .padding(8)
                    }
                }

            Text(work.name.displayText)
                .font(.system(size: 13.5, weight: .medium))
                .foregroundStyle(Theme.text)
                .lineLimit(2)
                .multilineTextAlignment(.leading)
                .fixedSize(horizontal: false, vertical: true)
        }
    }
}

// MARK: - 继续播放

struct ResumeCard: View {
    @EnvironmentObject private var app: AppModel
    let state: PlaybackStatePayload
    let work: Work

    var body: some View {
        HStack(spacing: 14) {
            Color.clear
                .frame(width: 62, height: 62)
                .overlay(RemoteImage(url: app.imageURL(forServerPath: work.cover?.url),
                                     seed: work.folder, title: work.name))
                .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))

            VStack(alignment: .leading, spacing: 4) {
                Text("继续播放")
                    .font(.system(size: 10.5, weight: .bold))
                    .foregroundStyle(Theme.accent)
                    .tracking(0.8)
                Text((state.title ?? work.name).displayText)
                    .font(.system(size: 14.5, weight: .semibold))
                    .foregroundStyle(Theme.text)
                    .lineLimit(1)
                Text("\(Int.timeText(state.position ?? 0)) / \(Int.timeText(state.duration ?? 0))")
                    .font(.system(size: 11.5, design: .monospaced))
                    .foregroundStyle(Theme.textTertiary)
            }
            Spacer()
            Image(systemName: "play.circle.fill")
                .font(.system(size: 30))
                .foregroundStyle(Theme.accent)
        }
        .padding(12)
        .background(Theme.accentDim, in: RoundedRectangle(cornerRadius: 14, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous)
            .strokeBorder(Theme.accent.opacity(0.30), lineWidth: 1))
    }
}

// MARK: - 空态 / 错误态

struct EmptyLibraryState: View {
    var body: some View {
        VStack(spacing: 14) {
            Image(systemName: "tray")
                .font(.system(size: 40, weight: .light))
                .foregroundStyle(Theme.textTertiary)
            Text("作品库是空的")
                .font(.system(size: 17, weight: .semibold))
                .foregroundStyle(Theme.text)
            Text("在电脑上的字幕工具里添加母文件夹，这里就会出现作品。")
                .font(.system(size: 13))
                .foregroundStyle(Theme.textSecondary)
        }
        .padding(30)
    }
}

struct ErrorState: View {
    let message: String
    var secondaryTitle: String? = nil
    var secondaryAction: (() -> Void)? = nil
    let retry: () -> Void

    var body: some View {
        VStack(spacing: 14) {
            Image(systemName: "wifi.exclamationmark")
                .font(.system(size: 40, weight: .light))
                .foregroundStyle(Theme.danger)
            Text("连接不上")
                .font(.system(size: 17, weight: .semibold))
                .foregroundStyle(Theme.text)
            Text(message)
                .font(.system(size: 13))
                .foregroundStyle(Theme.textSecondary)
                .multilineTextAlignment(.center)
                .frame(maxWidth: 380)
            HStack(spacing: 12) {
                Button(action: retry) {
                    Text("重试")
                        .font(.system(size: 14, weight: .semibold))
                        .padding(.horizontal, 20)
                        .padding(.vertical, 9)
                        .background(Theme.accent, in: Capsule())
                        .foregroundStyle(Theme.onPrimary)
                }
                .buttonStyle(PressableStyle())

                if let title = secondaryTitle, let action = secondaryAction {
                    Button(action: action) {
                        Text(title)
                            .font(.system(size: 14, weight: .medium))
                            .padding(.horizontal, 20)
                            .padding(.vertical, 9)
                            .background(Theme.surfaceContainer, in: Capsule())
                            .foregroundStyle(Theme.onSurfaceVariant)
                    }
                    .buttonStyle(PressableStyle())
                }
            }
            .padding(.top, 4)
        }
        .padding(30)
    }
}
