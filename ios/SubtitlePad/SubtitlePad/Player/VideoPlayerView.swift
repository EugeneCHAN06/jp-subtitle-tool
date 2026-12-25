import SwiftUI
import AVFoundation
import MediaPlayer

/// 可播放条目（视频或音频轨统一抽象，供播放页队列使用）。
struct PlayableItem: Identifiable, Hashable {
    let path: String
    let name: String
    let urlString: String?
    /// 能否拖动进度：mp4/m4v/mov 直连可 seek；mkv 等经 ffmpeg 转封装不可 seek
    var seekable: Bool = true
    var id: String { path }
}

struct PlayerLaunch: Identifiable {
    let id = UUID()
    let items: [PlayableItem]
    let index: Int
    let startAt: Double
    let workName: String
    let folder: String
    let subtitles: [SubtitleFile]
    let coverURL: URL?
}

/// AVPlayerLayer 容器。SwiftUI 的 VideoPlayer 无法与外挂字幕层精确对齐，这里自己管图层。
struct VideoSurface: UIViewRepresentable {
    let player: AVPlayer

    final class LayerView: UIView {
        override class var layerClass: AnyClass { AVPlayerLayer.self }
        var playerLayer: AVPlayerLayer { layer as! AVPlayerLayer }
    }

    func makeUIView(context: Context) -> LayerView {
        let v = LayerView()
        v.backgroundColor = .black
        v.playerLayer.player = player
        v.playerLayer.videoGravity = .resizeAspect
        return v
    }

    func updateUIView(_ v: LayerView, context: Context) {
        if v.playerLayer.player !== player { v.playerLayer.player = player }
    }
}

struct VideoPlayerView: View {
    let launch: PlayerLaunch

    @EnvironmentObject private var app: AppModel
    @EnvironmentObject private var downloads: DownloadManager
    @EnvironmentObject private var store: ServerStore
    @Environment(\.dismiss) private var dismiss
    @Environment(\.scenePhase) private var scenePhase

    @StateObject private var engine = PlaybackEngine()

    @State private var index: Int
    @State private var subtitleFile: SubtitleFile?
    @State private var isLoadingSubtitle = false
    @State private var controlsVisible = true
    @State private var hideTask: Task<Void, Never>?
    @State private var activeLoadTask: Task<Void, Never>?
    @State private var nowPlayingTask: Task<Void, Never>?
    @State private var sleepTimerTask: Task<Void, Never>?
    @State private var sleepTimerEnd: Date?
    @State private var sleepTimerRemainingSec: Int?
    @State private var isDismissed = false
    @State private var loadRequestID = 0

    @State private var scrubbing = false
    @State private var scrubValue: Double = 0
    @State private var showList = false
    // 手势
    @State private var gestureAxis: Axis? = nil
    @State private var hud: HUDKind? = nil
    @State private var hudTask: Task<Void, Never>?
    @State private var panStartTime: Double = 0
    @State private var panStartVolume: Float = 0
    @State private var panStartBrightness: CGFloat = 0
    @State private var seekTarget: Double = 0
    @State private var sleepMode = false
    @State private var isPlayingLocal = false

    private enum Axis { case horizontal, vertical }
    private enum HUDKind: Equatable {
        case volume(Float), brightness(CGFloat), seek(Double), playing(Bool), notice(String)
    }

    private static let speedOptions: [Float] = [0.75, 1.0, 1.25, 1.5, 2.0]
    private static let timerOptions: [Int] = [15, 30, 45, 60, 90]

    init(launch: PlayerLaunch) {
        self.launch = launch
        self._index = State(initialValue: launch.index)
    }

    private var items: [PlayableItem] { launch.items }
    private var current: PlayableItem? { items.indices.contains(index) ? items[index] : nil }
    private var isAudioMode: Bool { engine.videoSize.width < 1 }

    var body: some View {
        GeometryReader { geo in
            let rect = fitRect(videoSize: engine.videoSize, in: geo.size)

            ZStack {
                Color.black.ignoresSafeArea()

                VideoSurface(player: engine.player)
                    .frame(width: rect.width, height: rect.height)
                    .position(x: geo.size.width / 2, y: geo.size.height / 2)

                // 纯音频作品：用柔化封面营造沉浸背景，避免大片死黑
                if isAudioMode && !sleepMode {
                    audioBackdrop(in: geo.size)
                        .allowsHitTesting(false)
                }

                // 字幕层：音频作品必显示；视频默认不叠加（片源已内嵌硬字幕）
                if isAudioMode || store.subtitleInVideo {
                    SubtitleOverlay(cue: engine.currentCue, style: store.style)
                        .frame(width: max(120, rect.width - 80), height: 260)
                        .position(x: geo.size.width / 2,
                                  y: rect.maxY - store.style.bottomInset - 115)
                        .allowsHitTesting(false)
                }

                // 手势层：铺满画面，接手指拖动 + 触控板滚动
                PlayerGestureLayer(
                    onSingleTap: { toggleControls() },
                    onDoubleTap: {
                        engine.toggle()
                        engine.syncNowPlayingTime()
                        scheduleHide()
                        flash(.playing(engine.isPlaying))
                    },
                    onTripleTap: { enterSleep() },
                    onPanBegan: { _, _ in beginPan() },
                    onPanChanged: { t, loc, size in panChanged(t, loc, size) },
                    onPanEnded: { endPan() }
                )
                .allowsHitTesting(!sleepMode)

                controls(in: geo.size)
                    .opacity(controlsVisible ? 1 : 0)
                    .allowsHitTesting(controlsVisible)
                    .animation(.easeInOut(duration: 0.22), value: controlsVisible)

                if let failure = engine.failureText ?? engine.errorText { failureOverlay(failure) }

                if let h = hud { hudView(h) }

                if sleepMode { sleepOverlay.zIndex(100) }
            }
            .contentShape(Rectangle())
        }
        .focusable()
        .onKeyPress(.space) {
            engine.toggle()
            engine.syncNowPlayingTime()
            scheduleHide()
            flash(.playing(engine.isPlaying))
            return .handled
        }
        .onKeyPress(.leftArrow) {
            guard engine.isSeekable else { return .handled }
            let target = max(0, engine.currentTime - 10)
            flash(.seek(target))
            Task { await engine.skip(by: -10); engine.syncNowPlayingTime() }
            return .handled
        }
        .onKeyPress(.rightArrow) {
            guard engine.isSeekable else { return .handled }
            let target = engine.duration > 0 ? min(engine.duration, engine.currentTime + 10) : engine.currentTime + 10
            flash(.seek(target))
            Task { await engine.skip(by: 10); engine.syncNowPlayingTime() }
            return .handled
        }
        .onKeyPress(.upArrow) {
            engine.setVolume(min(1, engine.volume + 0.1)); flash(.volume(engine.volume)); return .handled
        }
        .onKeyPress(.downArrow) {
            engine.setVolume(max(0, engine.volume - 0.1)); flash(.volume(engine.volume)); return .handled
        }
        .onKeyPress(.escape) { dismiss(); return .handled }
        .statusBarHidden(true)
        .onAppear {
            isDismissed = false
            engine.onEnded = { advance() }
            setupRemoteCommands()
            UIApplication.shared.beginReceivingRemoteControlEvents()
            startLoad(index: index, startAt: launch.startAt)
            scheduleHide()
            requestLandscapeIfAcceptance()
        }
        .onDisappear {
            isDismissed = true
            UIApplication.shared.isIdleTimerDisabled = false
            hideTask?.cancel()
            hudTask?.cancel()
            activeLoadTask?.cancel()
            nowPlayingTask?.cancel()
            sleepTimerTask?.cancel()
            activeLoadTask = nil
            nowPlayingTask = nil
            sleepTimerTask = nil

            // 先同步捕获最终进度，再彻底销毁引擎（杜绝后台残留音轨）
            let finalPayload = buildReportPayload()
            engine.shutdown()
            clearRemoteCommands()
            MPNowPlayingInfoCenter.default().nowPlayingInfo = nil

            if let finalPayload {
                app.updateLocalResumeState(finalPayload)
                if let c = app.client {
                    Task { try? await c.savePlaybackState(finalPayload) }
                }
            }
        }
        .onChange(of: engine.currentCue) { _, cue in
            guard !isDismissed, store.lockScreenSubtitle else { return }
            engine.updateLockScreenSubtitle(lockLine(cue))
        }
        .onChange(of: scenePhase) { _, phase in
            guard !isDismissed else { return }
            switch phase {
            case .inactive:
                engine.setUIActive(false)
            case .background:
                engine.setUIActive(false)
                if store.backgroundPlayback {
                    engine.activateSession()
                } else {
                    engine.pause()
                }
                updateNowPlaying()
                if store.lockScreenSubtitle {
                    engine.updateLockScreenSubtitle(lockLine(engine.currentCue))
                }
                sendReportAsync()
            case .active:
                engine.setUIActive(true)
                engine.syncNowPlayingTime()
                scheduleHide()
            @unknown default:
                break
            }
        }
        .task {
            while !Task.isCancelled {
                try? await Task.sleep(nanoseconds: 5_000_000_000)
                if !isDismissed && engine.isPlaying { await report() }
            }
        }
        .sheet(isPresented: $showList) {
            VideoListSheet(
                items: items,
                currentIndex: index,
                playMode: Binding(get: { store.playMode }, set: { store.playMode = $0 })
            ) { i in
                showList = false
                switchTo(i)
            }
        }
    }

    // MARK: - 音频沉浸背景

    private func audioBackdrop(in size: CGSize) -> some View {
        ZStack {
            RemoteImage(url: launch.coverURL, seed: launch.folder, title: launch.workName)
                .frame(width: size.width, height: size.height)
                .blur(radius: 36)
                .scaleEffect(1.12)
                .opacity(0.45)

            LinearGradient(
                colors: [.black.opacity(0.45), .black.opacity(0.65), .black.opacity(0.85)],
                startPoint: .top, endPoint: .bottom
            )
            .ignoresSafeArea()

            // 居中封面卡片（在无字幕或双语字幕上方留白展示）
            let coverSide = min(size.width * 0.34, size.height * 0.36, 260)
            RemoteImage(url: launch.coverURL, seed: launch.folder, title: launch.workName)
                .frame(width: coverSide, height: coverSide)
                .clipShape(RoundedRectangle(cornerRadius: 22, style: .continuous))
                .overlay(RoundedRectangle(cornerRadius: 22, style: .continuous)
                    .strokeBorder(.white.opacity(0.14), lineWidth: 1))
                .shadow(color: .black.opacity(0.45), radius: 26, y: 12)
                .position(x: size.width / 2, y: size.height * 0.38)
        }
    }

    // MARK: - 失败提示

    private func failureOverlay(_ message: String) -> some View {
        VStack(spacing: 12) {
            Image(systemName: "exclamationmark.triangle.fill")
                .font(.system(size: 32))
                .foregroundStyle(Theme.accent)
            Text("这个视频播不了")
                .font(.system(size: 16, weight: .semibold))
                .foregroundStyle(.white)
            Text(message)
                .font(.system(size: 12))
                .foregroundStyle(.white.opacity(0.72))
                .multilineTextAlignment(.center)
                .frame(maxWidth: 420)
            Text("mkv / avi 需要服务端有 ffmpeg 才能实时转封装；也可在电脑端先转成 mp4。")
                .font(.system(size: 11))
                .foregroundStyle(.white.opacity(0.5))
                .multilineTextAlignment(.center)
                .frame(maxWidth: 420)
            HStack(spacing: 12) {
                Button("重试") {
                    startLoad(index: index, startAt: engine.currentTime)
                }
                .font(.system(size: 13, weight: .semibold))
                .padding(.horizontal, 18).padding(.vertical, 9)
                .background(Theme.primary, in: Capsule())
                .foregroundStyle(Theme.onPrimary)

                Button("返回") { dismiss() }
                    .font(.system(size: 13))
                    .padding(.horizontal, 18).padding(.vertical, 9)
                    .background(.white.opacity(0.14), in: Capsule())
                    .foregroundStyle(.white)
            }
            .padding(.top, 4)
        }
        .padding(26)
        .background(.black.opacity(0.72), in: RoundedRectangle(cornerRadius: 20, style: .continuous))
        .padding(40)
    }

    /// 验收钩子（仅 DEBUG）：播放页呈现之后再请求横屏。
    private func requestLandscapeIfAcceptance() {
        #if DEBUG
        guard ProcessInfo.processInfo.environment["SUBTITLE_ORIENTATION"] == "landscape" else { return }
        Task { @MainActor in
            try? await Task.sleep(nanoseconds: 1_500_000_000)
            guard let scene = UIApplication.shared.connectedScenes
                .compactMap({ $0 as? UIWindowScene }).first else { return }
            scene.requestGeometryUpdate(.iOS(interfaceOrientations: .landscape)) { _ in }
        }
        #endif
    }

    // MARK: - 画面区域

    private func fitRect(videoSize: CGSize, in container: CGSize) -> CGRect {
        let full = CGRect(origin: .zero, size: container)
        guard videoSize.width > 1, videoSize.height > 1 else { return full }
        let scale = min(container.width / videoSize.width, container.height / videoSize.height)
        let w = videoSize.width * scale, h = videoSize.height * scale
        return CGRect(x: (container.width - w) / 2, y: (container.height - h) / 2, width: w, height: h)
    }

    // MARK: - 控制层

    private func controls(in size: CGSize) -> some View {
        VStack(spacing: 0) {
            topBar
            Spacer(minLength: 0)
            if !isAudioMode { centerPlay }
            Spacer(minLength: 0)
            bottomBar
        }
        .background(
            VStack(spacing: 0) {
                LinearGradient(colors: [.black.opacity(0.62), .clear],
                               startPoint: .top, endPoint: .bottom)
                    .frame(height: 130)
                Spacer()
                LinearGradient(colors: [.clear, .black.opacity(0.80)],
                               startPoint: .top, endPoint: .bottom)
                    .frame(height: 240)
            }
            .ignoresSafeArea()
            .allowsHitTesting(false)
        )
    }

    private var topBar: some View {
        HStack(spacing: 10) {
            Button { dismiss() } label: {
                Image(systemName: "xmark")
                    .font(.system(size: 15, weight: .semibold))
                    .foregroundStyle(.white)
                    .frame(width: 40, height: 40)
                    .background(.black.opacity(0.38), in: Circle())
            }
            .buttonStyle(PressableStyle())

            VStack(alignment: .leading, spacing: 2) {
                Text(launch.workName.displayText)
                    .font(.system(size: 14, weight: .semibold))
                    .foregroundStyle(.white)
                    .lineLimit(1)
                HStack(spacing: 6) {
                    Text("\(index + 1)/\(items.count)")
                        .font(.system(size: 10.5, weight: .semibold, design: .monospaced))
                        .foregroundStyle(.white.opacity(0.55))
                    Text((current?.name ?? "").displayText)
                        .font(.system(size: 11.5))
                        .foregroundStyle(.white.opacity(0.72))
                        .lineLimit(1)
                }
            }

            Spacer(minLength: 8)

            if isPlayingLocal {
                Label("本地", systemImage: "arrow.down.circle.fill")
                    .font(.system(size: 10.5, weight: .medium))
                    .foregroundStyle(.white.opacity(0.88))
                    .padding(.horizontal, 9).padding(.vertical, 5)
                    .background(.black.opacity(0.36), in: Capsule())
            }

            if !engine.isSeekable {
                Label("转封装 · 不可拖动", systemImage: "arrow.triangle.2.circlepath")
                    .font(.system(size: 10.5, weight: .medium))
                    .foregroundStyle(.white.opacity(0.82))
                    .padding(.horizontal, 9).padding(.vertical, 5)
                    .background(.black.opacity(0.36), in: Capsule())
            }

            if isLoadingSubtitle {
                ProgressView().tint(.white).scaleEffect(0.8)
            } else {
                Label(engine.subtitleCount > 0 ? "\(engine.subtitleCount) 句" : "无字幕",
                      systemImage: "captions.bubble")
                    .font(.system(size: 11, weight: .medium))
                    .foregroundStyle(.white.opacity(0.85))
                    .padding(.horizontal, 10).padding(.vertical, 5)
                    .background(.black.opacity(0.36), in: Capsule())
            }

            subtitleMenu

            Button { showList = true } label: {
                Image(systemName: "list.bullet")
                    .font(.system(size: 15, weight: .medium))
                    .foregroundStyle(.white)
                    .frame(width: 40, height: 40)
                    .background(.black.opacity(0.38), in: Circle())
            }
            .buttonStyle(PressableStyle())
        }
        .padding(.horizontal, 20)
        .padding(.top, 10)
    }

    private var subtitleMenu: some View {
        Menu {
            Picker("显示", selection: Binding(get: { store.style.mode },
                                              set: { store.style.mode = $0 })) {
                ForEach(SubtitleStyle.Mode.allCases) { m in Text(m.label).tag(m) }
            }
            Divider()
            Button { store.style.fontSize = min(54, store.style.fontSize + 3) } label: {
                Label("字号 +", systemImage: "textformat.size.larger")
            }
            Button { store.style.fontSize = max(16, store.style.fontSize - 3) } label: {
                Label("字号 −", systemImage: "textformat.size.smaller")
            }
            Divider()
            Button {
                let isDesktop = store.style.fillHex == SubtitleStyle.desktop.fillHex
                store.style.fillHex = isDesktop ? SubtitleStyle.default.fillHex : SubtitleStyle.desktop.fillHex
                store.style.strokeHex = isDesktop ? SubtitleStyle.default.strokeHex : SubtitleStyle.desktop.strokeHex
            } label: {
                Label(store.style.fillHex == SubtitleStyle.desktop.fillHex
                      ? "切换为白字黑边" : "切换为桌面配色（黑字白边）",
                      systemImage: "circle.lefthalf.filled")
            }
            Divider()
            Toggle(isOn: Binding(get: { store.lockScreenSubtitle },
                                 set: { store.lockScreenSubtitle = $0 })) {
                Label("锁屏显示字幕", systemImage: "lock.rectangle.stack")
            }
        } label: {
            Image(systemName: "textformat")
                .font(.system(size: 15, weight: .medium))
                .foregroundStyle(.white.opacity(0.9))
                .frame(width: 40, height: 40)
                .background(.black.opacity(0.38), in: Circle())
        }
    }

    private var centerPlay: some View {
        Button {
            engine.toggle()
            engine.syncNowPlayingTime()
            scheduleHide()
        } label: {
            ZStack {
                Circle().fill(.black.opacity(0.45)).frame(width: 74, height: 74)
                if engine.isBuffering {
                    ProgressView().tint(.white)
                } else {
                    Image(systemName: engine.isPlaying ? "pause.fill" : "play.fill")
                        .font(.system(size: 30, weight: .semibold))
                        .foregroundStyle(.white)
                        .offset(x: engine.isPlaying ? 0 : 2)
                }
            }
        }
        .buttonStyle(PressableStyle())
    }

    private var bottomBar: some View {
        VStack(spacing: 10) {
            HStack(spacing: 12) {
                Text(Int.timeText(displayTime))
                    .font(.system(size: 11.5, design: .monospaced))
                    .foregroundStyle(.white.opacity(0.88))
                    .frame(width: 56, alignment: .trailing)

                ZStack(alignment: .center) {
                    if engine.duration > 0, !engine.subtitleCues.isEmpty {
                        GeometryReader { geo in
                            let dur = engine.duration
                            let cues = engine.subtitleCues
                            let pad: CGFloat = 14
                            let usable = max(1, geo.size.width - pad * 2)
                            Canvas { ctx, size in
                                let midY = size.height / 2
                                let tickH: CGFloat = 10
                                let tickW: CGFloat = 2
                                var lastX: CGFloat = -10
                                let color = Color.orange.opacity(0.92)
                                for cue in cues {
                                    let ratio = min(1, max(0, cue.start / dur))
                                    let x = pad + CGFloat(ratio) * usable
                                    if x - lastX < 2.2 { continue }
                                    lastX = x
                                    let rect = CGRect(x: x - tickW / 2, y: midY - tickH / 2,
                                                      width: tickW, height: tickH)
                                    ctx.fill(Path(roundedRect: rect, cornerRadius: 1), with: .color(color))
                                }
                            }
                        }
                        .frame(height: 28)
                        .allowsHitTesting(false)
                    }

                    Slider(value: Binding(get: { displayTime }, set: { scrubValue = $0 }),
                           in: 0...max(engine.duration, 1),
                           onEditingChanged: { editing in
                        if editing {
                            scrubbing = true
                            scrubValue = engine.currentTime
                            controlsVisible = true
                            hideTask?.cancel()
                        } else {
                            scrubbing = false
                            Task {
                                await engine.seek(to: scrubValue)
                                engine.syncNowPlayingTime()
                            }
                            scheduleHide()
                        }
                    })
                    .tint(Theme.primary)
                    .disabled(engine.duration <= 0 || !engine.isSeekable)
                }

                Text(Int.timeText(engine.duration))
                    .font(.system(size: 11.5, design: .monospaced))
                    .foregroundStyle(.white.opacity(0.88))
                    .frame(width: 56, alignment: .leading)
            }
            .padding(.horizontal, 26)

            HStack(spacing: 16) {
                // 左侧功能胶囊：播放模式 + 倍速
                HStack(spacing: 8) {
                    Button {
                        store.playMode = store.playMode.next
                        flash(.notice(store.playMode.label))
                        scheduleHide()
                    } label: {
                        Label(store.playMode.label, systemImage: store.playMode.icon)
                            .font(.system(size: 11, weight: .medium))
                            .foregroundStyle(.white.opacity(0.9))
                            .padding(.horizontal, 10).padding(.vertical, 6)
                            .background(.white.opacity(0.14), in: Capsule())
                    }
                    .buttonStyle(PressableStyle())

                    speedMenu
                }
                .frame(maxWidth: .infinity, alignment: .leading)

                // 中央播放控制
                HStack(spacing: 28) {
                    Button { switchTo(index - 1) } label: {
                        Image(systemName: "backward.end.fill")
                            .font(.system(size: 18))
                            .foregroundStyle(index > 0 ? .white : .white.opacity(0.28))
                    }
                    .disabled(index <= 0)

                    Button {
                        Task { await engine.skip(by: -10); engine.syncNowPlayingTime() }
                        scheduleHide()
                    } label: {
                        Image(systemName: "gobackward.10")
                            .font(.system(size: 22))
                            .foregroundStyle(engine.isSeekable ? .white.opacity(0.92) : .white.opacity(0.28))
                    }
                    .disabled(!engine.isSeekable)

                    Button {
                        engine.toggle()
                        engine.syncNowPlayingTime()
                        scheduleHide()
                    } label: {
                        ZStack {
                            Circle().fill(.white.opacity(0.18)).frame(width: 54, height: 54)
                            if engine.isBuffering {
                                ProgressView().tint(.white)
                            } else {
                                Image(systemName: engine.isPlaying ? "pause.fill" : "play.fill")
                                    .font(.system(size: 24, weight: .semibold))
                                    .foregroundStyle(.white)
                                    .offset(x: engine.isPlaying ? 0 : 1.5)
                            }
                        }
                    }
                    .buttonStyle(PressableStyle())

                    Button {
                        Task { await engine.skip(by: 10); engine.syncNowPlayingTime() }
                        scheduleHide()
                    } label: {
                        Image(systemName: "goforward.10")
                            .font(.system(size: 22))
                            .foregroundStyle(engine.isSeekable ? .white.opacity(0.92) : .white.opacity(0.28))
                    }
                    .disabled(!engine.isSeekable)

                    Button { switchTo(index + 1) } label: {
                        Image(systemName: "forward.end.fill")
                            .font(.system(size: 18))
                            .foregroundStyle(index < items.count - 1 ? .white : .white.opacity(0.28))
                    }
                    .disabled(index >= items.count - 1)
                }

                // 右侧功能胶囊：定时关闭 + 熄屏播放
                HStack(spacing: 8) {
                    sleepTimerMenu

                    Button { enterSleep() } label: {
                        Label("熄屏", systemImage: "moon.zzz")
                            .font(.system(size: 11, weight: .medium))
                            .foregroundStyle(.white.opacity(0.9))
                            .padding(.horizontal, 10).padding(.vertical, 6)
                            .background(.white.opacity(0.14), in: Capsule())
                    }
                    .buttonStyle(PressableStyle())
                }
                .frame(maxWidth: .infinity, alignment: .trailing)
            }
            .padding(.horizontal, 24)
            .padding(.bottom, 18)
        }
        .padding(.top, 6)
    }

    private var speedMenu: some View {
        Menu {
            ForEach(Self.speedOptions, id: \.self) { rate in
                Button {
                    engine.setRate(rate)
                    engine.syncNowPlayingTime()
                    flash(.notice(speedText(rate)))
                    scheduleHide()
                } label: {
                    HStack {
                        Text(speedText(rate))
                        if abs(engine.playbackRate - rate) < 0.01 {
                            Image(systemName: "checkmark")
                        }
                    }
                }
            }
        } label: {
            Text(speedText(engine.playbackRate))
                .font(.system(size: 11, weight: .semibold, design: .monospaced))
                .foregroundStyle(.white.opacity(0.92))
                .padding(.horizontal, 10).padding(.vertical, 6)
                .background(.white.opacity(0.14), in: Capsule())
        }
    }

    private func speedText(_ rate: Float) -> String {
        rate == 1.0 ? "1.0x" : String(format: "%g×", rate)
    }

    private var sleepTimerMenu: some View {
        Menu {
            Button("关闭定时") {
                cancelSleepTimer()
                flash(.notice("已关闭定时"))
            }
            Divider()
            ForEach(Self.timerOptions, id: \.self) { mins in
                Button("\(mins) 分钟后暂停") {
                    startSleepTimer(minutes: mins)
                    flash(.notice("定时 \(mins) 分钟"))
                }
            }
        } label: {
            Label(timerLabel, systemImage: sleepTimerRemainingSec == nil ? "timer" : "timer.circle.fill")
                .font(.system(size: 11, weight: .medium, design: sleepTimerRemainingSec == nil ? .default : .monospaced))
                .foregroundStyle(sleepTimerRemainingSec == nil ? .white.opacity(0.9) : Theme.primary)
                .padding(.horizontal, 10).padding(.vertical, 6)
                .background(sleepTimerRemainingSec == nil ? .white.opacity(0.14) : Theme.primaryContainer.opacity(0.85),
                            in: Capsule())
        }
    }

    private var timerLabel: String {
        guard let sec = sleepTimerRemainingSec else { return "定时" }
        return Int.timeText(Double(max(0, sec)))
    }

    private func startSleepTimer(minutes: Int) {
        cancelSleepTimer()
        let end = Date().addingTimeInterval(TimeInterval(minutes * 60))
        sleepTimerEnd = end
        sleepTimerRemainingSec = minutes * 60
        sleepTimerTask = Task {
            while !Task.isCancelled {
                let left = Int(ceil(end.timeIntervalSinceNow))
                if left <= 0 {
                    sleepTimerEnd = nil
                    sleepTimerRemainingSec = nil
                    if !isDismissed {
                        engine.pause()
                        engine.syncNowPlayingTime()
                        sendReportAsync()
                        flash(.notice("定时已到 · 已暂停"))
                    }
                    return
                }
                sleepTimerRemainingSec = left
                try? await Task.sleep(nanoseconds: 1_000_000_000)
            }
        }
    }

    private func cancelSleepTimer() {
        sleepTimerTask?.cancel()
        sleepTimerTask = nil
        sleepTimerEnd = nil
        sleepTimerRemainingSec = nil
    }

    private var displayTime: Double { scrubbing ? scrubValue : engine.currentTime }

    // MARK: - 手势

    private func beginPan() {
        gestureAxis = nil
        panStartTime = engine.currentTime
        panStartVolume = engine.volume
        panStartBrightness = UIScreen.main.brightness
        seekTarget = engine.currentTime
    }

    private func panChanged(_ t: CGSize, _ loc: CGPoint, _ size: CGSize) {
        if gestureAxis == nil {
            let dx = abs(t.width), dy = abs(t.height)
            guard max(dx, dy) > 6 else { return }
            gestureAxis = dx > dy ? .horizontal : .vertical
        }
        switch gestureAxis {
        case .horizontal:
            guard engine.isSeekable, engine.duration > 0 else { return }
            // 整屏宽度 ≈ 2 分钟
            let delta = Double(t.width / max(size.width, 1)) * 120
            seekTarget = min(max(0, panStartTime + delta), engine.duration)
            flash(.seek(seekTarget))
        case .vertical:
            let ratio = -t.height / max(size.height, 1)   // 上滑为正
            if loc.x < size.width / 2 {
                let v = min(max(0, panStartBrightness + ratio), 1)
                UIScreen.main.brightness = v
                flash(.brightness(v))
            } else {
                let v = min(max(0, panStartVolume + Float(ratio)), 1)
                engine.setVolume(v)
                flash(.volume(v))
            }
        case .none:
            break
        }
    }

    private func endPan() {
        if gestureAxis == .horizontal, engine.isSeekable {
            let target = seekTarget
            Task {
                await engine.seek(to: target)
                engine.syncNowPlayingTime()
            }
        }
        gestureAxis = nil
    }

    private func flash(_ kind: HUDKind) {
        hud = kind
        hudTask?.cancel()
        hudTask = Task {
            try? await Task.sleep(nanoseconds: 900_000_000)
            guard !Task.isCancelled else { return }
            hud = nil
        }
    }

    @ViewBuilder
    private func hudView(_ kind: HUDKind) -> some View {
        VStack(spacing: 8) {
            switch kind {
            case .volume(let v):
                Image(systemName: v < 0.01 ? "speaker.slash.fill" : "speaker.wave.2.fill")
                    .font(.system(size: 26)).foregroundStyle(.white)
                bar(Double(v))
                Text("\(Int(v * 100))%").font(.system(size: 11, design: .monospaced))
                    .foregroundStyle(.white.opacity(0.8))
            case .brightness(let v):
                Image(systemName: "sun.max.fill")
                    .font(.system(size: 26)).foregroundStyle(.white)
                bar(Double(v))
                Text("\(Int(v * 100))%").font(.system(size: 11, design: .monospaced))
                    .foregroundStyle(.white.opacity(0.8))
            case .seek(let t):
                Image(systemName: t >= engine.currentTime ? "goforward" : "gobackward")
                    .font(.system(size: 24)).foregroundStyle(.white)
                Text("\(Int.timeText(t)) / \(Int.timeText(engine.duration))")
                    .font(.system(size: 13, weight: .medium, design: .monospaced))
                    .foregroundStyle(.white)
            case .playing(let playing):
                Image(systemName: playing ? "play.fill" : "pause.fill")
                    .font(.system(size: 26)).foregroundStyle(.white)
                Text(playing ? "继续播放" : "已暂停")
                    .font(.system(size: 12, weight: .medium))
                    .foregroundStyle(.white.opacity(0.85))
            case .notice(let text):
                Text(text)
                    .font(.system(size: 13, weight: .medium))
                    .foregroundStyle(.white)
            }
        }
        .padding(.horizontal, 20)
        .padding(.vertical, 15)
        .background(.black.opacity(0.60), in: RoundedRectangle(cornerRadius: 16, style: .continuous))
        .transition(.opacity)
        .allowsHitTesting(false)
    }

    private func bar(_ v: Double) -> some View {
        ZStack(alignment: .leading) {
            Capsule().fill(.white.opacity(0.25)).frame(width: 120, height: 4)
            Capsule().fill(.white).frame(width: max(2, 120 * v), height: 4)
        }
    }

    // MARK: - 熄屏（伪熄屏：黑屏但继续出声）

    private var sleepOverlay: some View {
        GeometryReader { geo in
            ZStack {
                Color.black.ignoresSafeArea()

                if store.sleepSubtitle, let cue = engine.currentCue {
                    sleepSubtitleText(cue)
                        .frame(maxWidth: geo.size.width - 60)
                        .position(x: geo.size.width / 2,
                                  y: geo.size.height * store.sleepSubtitlePosition)
                }

                VStack {
                    Spacer()
                    HStack(spacing: 8) {
                        Image(systemName: "moon.zzz.fill")
                            .font(.system(size: 11))
                        Text(sleepStatusHint)
                            .font(.system(size: 11))
                    }
                    .foregroundStyle(.white.opacity(0.38))
                    .padding(.bottom, 22)
                }
            }
            .contentShape(Rectangle())
            .onTapGesture { exitSleep() }
        }
        .ignoresSafeArea()
        .transition(.opacity)
    }

    private func sleepSubtitleText(_ cue: SubtitleCue) -> some View {
        let size = store.sleepSubtitleSize
        let kind = store.sleepSubtitleStyle
        let fg: Color = (kind == .whiteBG) ? .black : .white
        let bgOpacity: Double = (kind == .plainWhite) ? 0 : 0.86
        let bgColor: Color = (kind == .whiteBG) ? .white : .black

        return VStack(spacing: 5) {
            if !cue.zh.isEmpty {
                Text(cue.zh)
                    .font(.system(size: size, weight: .semibold))
            }
            if !cue.ja.isEmpty {
                Text(cue.ja)
                    .font(.system(size: size * 0.84, weight: .regular))
                    .opacity(kind == .plainWhite ? 0.92 : 1)
            }
        }
        .foregroundStyle(fg)
        .multilineTextAlignment(.center)
        .padding(.horizontal, 14)
        .padding(.vertical, 9)
        .background(bgColor.opacity(bgOpacity),
                    in: RoundedRectangle(cornerRadius: 12, style: .continuous))
        .shadow(color: kind == .plainWhite ? .black.opacity(0.85) : .clear,
                radius: 5, y: 1)
    }

    private var sleepStatusHint: String {
        let base = sleepTimerRemainingSec == nil
            ? "熄屏播放中"
            : "熄屏播放中 · 定时 \(timerLabel)"
        if !store.sleepSubtitle {
            return "\(base) · 熄屏字幕已关闭（可在设置开启）· 轻点唤醒"
        }
        if isLoadingSubtitle {
            return "\(base) · 正在载入字幕… · 轻点唤醒"
        }
        if engine.subtitleCount == 0 {
            return "\(base) · 当前视频无外挂字幕文件 · 轻点唤醒"
        }
        return "\(base) · 轻点屏幕唤醒"
    }

    private func enterSleep() {
        sleepMode = true
        controlsVisible = false
        UIApplication.shared.isIdleTimerDisabled = true
        // 确保时间轴字幕观察立即处于活跃状态，并立即刷新当前字幕行
        engine.setUIActive(true)
    }

    private func exitSleep() {
        sleepMode = false
        UIApplication.shared.isIdleTimerDisabled = false
        controlsVisible = true
        scheduleHide()
    }

    // MARK: - 控制条显隐

    private func toggleControls() {
        controlsVisible.toggle()
        if controlsVisible { scheduleHide() } else { hideTask?.cancel() }
    }

    private func scheduleHide() {
        hideTask?.cancel()
        hideTask = Task {
            try? await Task.sleep(nanoseconds: 3_800_000_000)
            guard !Task.isCancelled, !isDismissed, engine.isPlaying, !scrubbing else { return }
            controlsVisible = false
        }
    }

    // MARK: - 载入与切集（严格串行取消，防叠播）

    private func startLoad(index i: Int, startAt: Double) {
        guard !isDismissed, items.indices.contains(i) else { return }
        activeLoadTask?.cancel()
        nowPlayingTask?.cancel()
        loadRequestID += 1
        let reqID = loadRequestID
        activeLoadTask = Task {
            await load(index: i, startAt: startAt, requestID: reqID)
        }
    }

    private func load(index i: Int, startAt: Double, requestID: Int) async {
        guard !isDismissed, !Task.isCancelled, requestID == loadRequestID,
              items.indices.contains(i) else { return }
        let item = items[i]
        engine.errorText = nil

        // 已下载就放本地文件（离线可用）；也支持直接传入 file:// URL。
        let directFileURL: URL? = {
            if let u = item.urlString, u.hasPrefix("file://"), let fu = URL(string: u),
               FileManager.default.fileExists(atPath: fu.path) {
                return fu
            }
            if FileManager.default.fileExists(atPath: item.path) {
                return URL(fileURLWithPath: item.path)
            }
            return nil
        }()
        let local = directFileURL ?? downloads.localURL(workName: launch.workName, fileName: item.name)
        let remote = app.client?.absoluteURL(forServerPath: item.urlString ?? item.path)
        guard let url = local ?? remote else {
            engine.errorText = app.client == nil ? "尚未连接服务器" : "这个视频没有可播放的地址"
            return
        }
        isPlayingLocal = (local != nil)

        isLoadingSubtitle = true
        let sub = SubtitleMatcher.match(fileName: item.name, subtitles: launch.subtitles)
        subtitleFile = sub
        var cues: [SubtitleCue] = []
        if let sub {
            let localSubURL: URL? = {
                if let u = downloads.localURL(workName: launch.workName, fileName: sub.name) { return u }
                if FileManager.default.fileExists(atPath: sub.path) { return URL(fileURLWithPath: sub.path) }
                return nil
            }()
            if let l = localSubURL,
               let text = readLocalSubtitleText(l) {
                cues = SRTDecoder.parse(text)
            } else {
                cues = (try? await app.loadSubtitles(path: sub.path)) ?? []
            }
        }
        guard !isDismissed, !Task.isCancelled, requestID == loadRequestID else {
            isLoadingSubtitle = false
            return
        }
        isLoadingSubtitle = false

        let loaded = await engine.load(url: url,
                                       headers: local == nil ? (app.client?.mediaHTTPHeaders ?? [:]) : [:],
                                       cues: cues,
                                       startAt: max(0, startAt),
                                       seekable: item.seekable)
        guard loaded, !isDismissed, !Task.isCancelled, requestID == loadRequestID else { return }
        engine.play()
        updateNowPlaying()
    }

    private func readLocalSubtitleText(_ url: URL) -> String? {
        guard let data = try? Data(contentsOf: url) else { return nil }
        if let s = String(data: data, encoding: .utf8) { return s }
        if let s = String(data: data, encoding: .shiftJIS) { return s }
        let gb = String.Encoding(
            rawValue: CFStringConvertEncodingToNSStringEncoding(
                CFStringEncoding(CFStringEncodings.GB_18030_2000.rawValue)))
        return String(data: data, encoding: gb) ?? String(decoding: data, as: UTF8.self)
    }

    private func switchTo(_ i: Int) {
        guard !isDismissed, items.indices.contains(i), i != index else { return }
        // 先同步快照进度并立刻停掉上一首，再异步上报（避免网络卡顿导致双轨重叠）
        sendReportAsync()
        engine.stopCurrent()
        index = i
        controlsVisible = !sleepMode
        startLoad(index: i, startAt: 0)
        if !sleepMode { scheduleHide() }
    }

    private func advance() {
        guard !isDismissed, !engine.isDisposed else { return }
        sendReportAsync()
        switch store.playMode {
        case .loopOne:
            engine.stopCurrent()
            startLoad(index: index, startAt: 0)
        case .stopAtEnd:
            controlsVisible = true
            engine.syncNowPlayingTime()
        case .autoNext:
            if index < items.count - 1 {
                switchTo(index + 1)
            } else {
                controlsVisible = true
                engine.syncNowPlayingTime()
            }
        }
    }

    // MARK: - 进度上报（与桌面端/NAS 同一份数据）

    private func buildReportPayload() -> PlaybackStatePayload? {
        guard let item = current else { return nil }
        var s = PlaybackStatePayload()
        s.audio = item.path
        s.srt = subtitleFile?.path
        s.folder = launch.folder
        s.work = launch.workName
        s.title = item.name
        s.position = engine.currentTime
        s.duration = engine.duration
        s.mode = "single"
        s.queue = items.map { $0.path }
        s.queueIndex = index
        s.all = false
        return s
    }

    private func sendReportAsync() {
        guard let s = buildReportPayload() else { return }
        app.updateLocalResumeState(s)
        guard let c = app.client else { return }
        Task { try? await c.savePlaybackState(s) }
    }

    private func report() async {
        guard !isDismissed, let s = buildReportPayload() else { return }
        app.updateLocalResumeState(s)
        guard let c = app.client else { return }
        try? await c.savePlaybackState(s)
    }

    private func lockLine(_ cue: SubtitleCue?) -> String {
        guard let cue else { return "" }
        switch store.style.mode {
        case .both: return [cue.zh, cue.ja].filter { !$0.isEmpty }.joined(separator: "  /  ")
        case .zh: return cue.zh
        case .ja: return cue.ja
        }
    }

    private func updateNowPlaying() {
        guard !isDismissed, !engine.isDisposed else { return }
        nowPlayingTask?.cancel()
        let title = current?.name ?? launch.workName
        let line = lockLine(engine.currentCue)
        let cover = launch.coverURL
        nowPlayingTask = Task {
            var art: UIImage?
            if let u = cover {
                if u.isFileURL, let d = try? Data(contentsOf: u) {
                    art = UIImage(data: d)
                } else if let d = await app.fetchImage(u) {
                    art = UIImage(data: d)
                }
            }
            guard !Task.isCancelled, !isDismissed, !engine.isDisposed else { return }
            engine.updateNowPlaying(title: title, subtitleLine: line, artwork: art)
        }
    }

    private func setupRemoteCommands() {
        clearRemoteCommands()
        let cc = MPRemoteCommandCenter.shared()
        cc.playCommand.addTarget { _ in
            guard !isDismissed, !engine.isDisposed else { return .noActionableNowPlayingItem }
            engine.play()
            engine.syncNowPlayingTime()
            return .success
        }
        cc.pauseCommand.addTarget { _ in
            guard !isDismissed, !engine.isDisposed else { return .noActionableNowPlayingItem }
            engine.pause()
            engine.syncNowPlayingTime()
            return .success
        }
        cc.nextTrackCommand.addTarget { _ in
            guard !isDismissed, !engine.isDisposed else { return .noActionableNowPlayingItem }
            Task { @MainActor in switchTo(index + 1) }
            return .success
        }
        cc.previousTrackCommand.addTarget { _ in
            guard !isDismissed, !engine.isDisposed else { return .noActionableNowPlayingItem }
            Task { @MainActor in switchTo(index - 1) }
            return .success
        }
        cc.changePlaybackPositionCommand.addTarget { event in
            guard !isDismissed, !engine.isDisposed,
                  let e = event as? MPChangePlaybackPositionCommandEvent else { return .commandFailed }
            Task { @MainActor in
                await engine.seek(to: e.positionTime)
                engine.syncNowPlayingTime()
            }
            return .success
        }
    }

    private func clearRemoteCommands() {
        let cc = MPRemoteCommandCenter.shared()
        cc.playCommand.removeTarget(nil)
        cc.pauseCommand.removeTarget(nil)
        cc.nextTrackCommand.removeTarget(nil)
        cc.previousTrackCommand.removeTarget(nil)
        cc.changePlaybackPositionCommand.removeTarget(nil)
    }
}

// MARK: - 播放列表

struct VideoListSheet: View {
    let items: [PlayableItem]
    let currentIndex: Int
    @Binding var playMode: PlayMode
    let onSelect: (Int) -> Void
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationStack {
            ScrollViewReader { proxy in
                ScrollView {
                    VStack(spacing: 8) {
                        HStack {
                            Text("播放模式")
                                .font(.system(size: 13, weight: .medium))
                                .foregroundStyle(Theme.onSurfaceVariant)
                            Spacer()
                            Picker("", selection: $playMode) {
                                ForEach(PlayMode.allCases) { m in
                                    Text(m.label).tag(m)
                                }
                            }
                            .pickerStyle(.segmented)
                            .frame(width: 240)
                        }
                        .padding(12)
                        .background(Theme.surfaceContainer, in: RoundedRectangle(cornerRadius: 12, style: .continuous))
                        .padding(.bottom, 4)

                        ForEach(Array(items.enumerated()), id: \.element.id) { i, item in
                            let isCurrent = (i == currentIndex)
                            Button { onSelect(i) } label: {
                                HStack(spacing: 12) {
                                    Text(String(format: "%02d", i + 1))
                                        .font(.system(size: 11.5, weight: .semibold, design: .monospaced))
                                        .foregroundStyle(isCurrent ? Theme.primary : Theme.outline)
                                        .frame(width: 24)

                                    Image(systemName: isCurrent ? "waveform" : "play.circle")
                                        .font(.system(size: 16))
                                        .foregroundStyle(isCurrent ? Theme.primary : Theme.outline)

                                    Text(item.name.displayText)
                                        .font(.system(size: 14, weight: isCurrent ? .semibold : .regular))
                                        .foregroundStyle(isCurrent ? Theme.onPrimaryContainer : Theme.onSurface)
                                        .lineLimit(2)
                                        .multilineTextAlignment(.leading)

                                    Spacer()

                                    if isCurrent {
                                        Text("播放中")
                                            .font(.system(size: 10, weight: .semibold))
                                            .foregroundStyle(Theme.primary)
                                            .padding(.horizontal, 7).padding(.vertical, 3)
                                            .background(Theme.surfaceLowest.opacity(0.7), in: Capsule())
                                    }
                                }
                                .padding(.horizontal, 14)
                                .padding(.vertical, 12)
                                .background(isCurrent ? Theme.primaryContainer : Theme.surfaceLow,
                                            in: RoundedRectangle(cornerRadius: 12, style: .continuous))
                            }
                            .id(i)
                            .buttonStyle(PressableStyle())
                        }
                    }
                    .padding(16)
                }
                .onAppear {
                    proxy.scrollTo(currentIndex, anchor: .center)
                }
            }
            .background(Theme.surface)
            .navigationTitle("播放列表 · \(items.count)")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    Button("完成") { dismiss() }.foregroundStyle(Theme.primary)
                }
            }
        }
    }
}
