import AVFoundation
import Combine
import MediaPlayer
import os

/// 播放引擎：AVPlayer + 0.1s 时间观察 + 字幕游标。
///
/// 关键可靠性保障（修复自动连播多路音频叠播 bug）：
/// 1. `activeEngine` 全局弱引用互斥：同一时刻全 App 只允许一个引擎出声。
/// 2. `endObserver` 严格校验 `note.object === player.currentItem`，绝不响应其他播放器的结束事件。
/// 3. `shutdown()` 彻底停播、`replaceCurrentItem(with: nil)`、移除全部观察者与 `onEnded`。
/// 4. `interruptionObserver` 仅在中断前确实处于播放状态且未销毁时才自动续播。
/// 5. `loadGeneration` + `isDisposed` 阻止退出页面/快速切集后异步加载回调误调用 `play()`。
@MainActor
final class PlaybackEngine: ObservableObject {

    /// 全局唯一活跃播放引擎，杜绝任何过渡/残留实例同时发声。
    private static weak var activeEngine: PlaybackEngine?

    @Published private(set) var isPlaying = false
    @Published private(set) var currentTime: Double = 0
    @Published private(set) var duration: Double = 0
    @Published private(set) var currentCue: SubtitleCue?
    @Published private(set) var isBuffering = false
    @Published private(set) var subtitleCount = 0
    @Published private(set) var subtitleCues: [SubtitleCue] = []
    @Published private(set) var videoSize: CGSize = .zero
    /// false = 走后端 ffmpeg 转封装（mkv 等），流不可 seek
    @Published private(set) var isSeekable = true
    @Published private(set) var playbackRate: Float = 1.0
    @Published var errorText: String?
    /// 播放失败原因（容器不支持、转封装失败、网络中断等）
    @Published private(set) var failureText: String?

    let player = AVPlayer()

    private var timeObserver: Any?
    private var endObserver: NSObjectProtocol?
    private var itemStatus: NSKeyValueObservation?
    private var interruptionObserver: NSObjectProtocol?
    private var cues: [SubtitleCue] = []
    private var uiActive = true
    private var loadGeneration = 0
    private var wasPlayingBeforeInterruption = false
    private(set) var isDisposed = false
    private(set) var currentURL: URL?

    private let log = Logger(subsystem: "com.example.subtitlepad", category: "playback")

    var onEnded: (() -> Void)?

    init() {
        configureAudioSession()
        player.actionAtItemEnd = .pause
        // 允许屏幕自然熄灭（"熄屏"继续放声音），不要在播视频时强制常亮
        player.preventsDisplaySleepDuringVideoPlayback = false
        addTimeObserver()

        // 来电/其他 App 抢占音频后，仅在中断前正在播放且引擎未销毁时才自动续播
        interruptionObserver = NotificationCenter.default.addObserver(
            forName: AVAudioSession.interruptionNotification, object: nil, queue: .main
        ) { [weak self] note in
            guard let info = note.userInfo,
                  let raw = info[AVAudioSessionInterruptionTypeKey] as? UInt,
                  let type = AVAudioSession.InterruptionType(rawValue: raw) else { return }
            let optRaw = info[AVAudioSessionInterruptionOptionKey] as? UInt
            Task { @MainActor in
                guard let self, !self.isDisposed else { return }
                if type == .began {
                    self.wasPlayingBeforeInterruption = self.isPlaying || self.player.rate > 0
                    self.player.pause()
                    self.isPlaying = false
                } else if let optRaw,
                          AVAudioSession.InterruptionOptions(rawValue: optRaw).contains(.shouldResume),
                          self.wasPlayingBeforeInterruption {
                    self.wasPlayingBeforeInterruption = false
                    self.play()
                } else {
                    self.wasPlayingBeforeInterruption = false
                }
            }
        }

        // 严格只响应当前 player.currentItem 的播放结束通知（修复 object: nil 导致的多引擎连锁连播）
        endObserver = NotificationCenter.default.addObserver(
            forName: .AVPlayerItemDidPlayToEndTime, object: nil, queue: .main
        ) { [weak self] note in
            let endedItem = note.object as? AVPlayerItem
            Task { @MainActor in
                guard let self, !self.isDisposed else { return }
                guard let endedItem, endedItem === self.player.currentItem else { return }
                self.isPlaying = false
                self.wasPlayingBeforeInterruption = false
                self.onEnded?()
            }
        }
    }

    deinit {
        player.pause()
        player.replaceCurrentItem(with: nil)
        itemStatus?.invalidate()
        if let timeObserver { player.removeTimeObserver(timeObserver) }
        if let endObserver { NotificationCenter.default.removeObserver(endObserver) }
        if let interruptionObserver { NotificationCenter.default.removeObserver(interruptionObserver) }
    }

    /// 退出播放页时显式彻底释放：停播、卸除媒体资源、注销所有监听、解除竞态回调。
    func shutdown() {
        guard !isDisposed else { return }
        isDisposed = true
        loadGeneration += 1
        onEnded = nil
        wasPlayingBeforeInterruption = false
        itemStatus?.invalidate()
        itemStatus = nil
        player.pause()
        player.replaceCurrentItem(with: nil)
        isPlaying = false
        isBuffering = false
        if let timeObserver {
            player.removeTimeObserver(timeObserver)
            self.timeObserver = nil
        }
        if let endObserver {
            NotificationCenter.default.removeObserver(endObserver)
            self.endObserver = nil
        }
        if let interruptionObserver {
            NotificationCenter.default.removeObserver(interruptionObserver)
            self.interruptionObserver = nil
        }
        if Self.activeEngine === self {
            Self.activeEngine = nil
        }
        log.info("engine shutdown completed")
    }

    /// 切换音频前主动暂停并清空旧条目，避免网络请求字幕/缓冲期间旧音轨继续发声。
    func stopCurrent() {
        guard !isDisposed else { return }
        loadGeneration += 1
        wasPlayingBeforeInterruption = false
        itemStatus?.invalidate()
        itemStatus = nil
        player.pause()
        player.replaceCurrentItem(with: nil)
        isPlaying = false
        isBuffering = false
        currentCue = nil
    }

    private func configureAudioSession() {
        let s = AVAudioSession.sharedInstance()
        // .moviePlayback 让视频在退到后台时继续出声音（需 Info.plist 的 audio 背景模式）
        try? s.setCategory(.playback, mode: .moviePlayback, options: [])
        try? s.setActive(true)
    }

    private func addTimeObserver() {
        let interval = CMTime(seconds: 0.1, preferredTimescale: 600)
        timeObserver = player.addPeriodicTimeObserver(forInterval: interval, queue: .main) { [weak self] t in
            guard let self else { return }
            let sec = t.seconds
            Task { @MainActor in
                guard !self.isDisposed else { return }
                if sec.isFinite { self.currentTime = sec }
                self.isPlaying = self.player.timeControlStatus == .playing
                self.isBuffering = self.player.timeControlStatus == .waitingToPlayAtSpecifiedRate
                if self.uiActive { self.refreshCue() }
            }
        }
    }

    // MARK: - 载入

    @discardableResult
    func load(url: URL, headers: [String: String], cues: [SubtitleCue],
              startAt: Double = 0, seekable: Bool = true) async -> Bool {
        guard !isDisposed else { return false }
        loadGeneration += 1
        let gen = loadGeneration

        // 若有其他引擎仍在发声，先让其静音/暂停
        if let other = Self.activeEngine, other !== self {
            other.pause()
        }
        Self.activeEngine = self

        let useHeaders = !url.isFileURL && !headers.isEmpty
        let options: [String: Any] = useHeaders ? ["AVURLAssetHTTPHeaderFieldsKey": headers] : [:]
        let asset = AVURLAsset(url: url, options: options)
        let item = AVPlayerItem(asset: asset)

        self.cues = cues
        self.subtitleCues = cues
        self.subtitleCount = cues.count
        self.currentCue = nil
        self.currentTime = startAt
        self.currentURL = url
        self.videoSize = .zero
        self.isSeekable = seekable
        self.wasPlayingBeforeInterruption = false

        log.info("load url=\(url.absoluteString, privacy: .public) seekable=\(seekable, privacy: .public) gen=\(gen, privacy: .public)")
        itemStatus?.invalidate()
        itemStatus = nil
        player.pause()
        player.replaceCurrentItem(with: item)
        errorText = nil
        failureText = nil
        isPlaying = false
        isBuffering = true

        itemStatus = item.observe(\.status, options: [.new]) { [weak self] it, _ in
            guard it.status == .failed else { return }
            let msg = it.error?.localizedDescription ?? "播放器无法解码这个文件"
            Task { @MainActor in
                guard let self, !self.isDisposed, self.loadGeneration == gen else { return }
                self.failureText = msg
                self.isPlaying = false
                self.isBuffering = false
            }
        }

        // 时长必须校验 NaN —— 桌面版曾把 duration 写坏成 NaN，进度条整个作废
        if let d = try? await asset.load(.duration) {
            guard !isDisposed, loadGeneration == gen else { return false }
            let s = d.seconds
            duration = s.isFinite ? max(0, s) : 0
        } else {
            guard !isDisposed, loadGeneration == gen else { return false }
            duration = 0
        }

        if let vt = try? await asset.loadTracks(withMediaType: .video).first,
           let size = try? await vt.load(.naturalSize),
           let transform = try? await vt.load(.preferredTransform) {
            guard !isDisposed, loadGeneration == gen else { return false }
            // 竖屏视频的 naturalSize 是旋转前的，用 transform 矫正
            let applied = size.applying(transform)
            let w = abs(applied.width), h = abs(applied.height)
            videoSize = (w > 1 && h > 1) ? CGSize(width: w, height: h) : size
        }
        guard !isDisposed, loadGeneration == gen else { return false }

        if startAt > 1 { await seek(to: startAt) }
        guard !isDisposed, loadGeneration == gen else { return false }
        refreshCue()
        return true
    }

    // MARK: - 控制

    /// 重新激活音频会话（后台播放、来电恢复都依赖它）
    func activateSession() {
        guard !isDisposed else { return }
        try? AVAudioSession.sharedInstance().setActive(true)
    }

    func play() {
        guard !isDisposed else { return }
        if let other = Self.activeEngine, other !== self {
            other.pause()
        }
        Self.activeEngine = self
        activateSession()
        player.play()
        if abs(playbackRate - 1.0) > 0.01 {
            player.rate = playbackRate
        }
        isPlaying = true
    }

    func pause() {
        wasPlayingBeforeInterruption = false
        player.pause()
        isPlaying = false
    }

    func toggle() { isPlaying ? pause() : play() }

    func setRate(_ rate: Float) {
        let clamped = max(0.5, min(2.0, rate))
        playbackRate = clamped
        if isPlaying && !isDisposed {
            player.rate = clamped
        }
    }

    /// 播放器音量（0…1）。手势调音量走这里，不改系统音量，避免与其它 App 打架。
    var volume: Float { player.volume }
    func setVolume(_ v: Float) { player.volume = max(0, min(1, v)) }

    /// 拖动后必须**立刻**刷新字幕，不能等下一次 time observer。
    func seek(to seconds: Double) async {
        guard !isDisposed, isSeekable, seconds.isFinite else { return }
        let clamped = duration > 0 ? min(max(0, seconds), duration) : max(0, seconds)
        let t = CMTime(seconds: clamped, preferredTimescale: 600)
        await player.seek(to: t, toleranceBefore: .zero, toleranceAfter: .zero)
        guard !isDisposed else { return }
        currentTime = clamped
        refreshCue()
    }

    func skip(by delta: Double) async {
        await seek(to: currentTime + delta)
    }

    func setUIActive(_ active: Bool) {
        uiActive = active
        if active { refreshCue() }
    }

    private func refreshCue() {
        let next = SRTDecoder.cue(in: cues, at: currentTime)
        if next?.id != currentCue?.id { currentCue = next }
    }

    // MARK: - 锁屏 / 控制中心

    func updateNowPlaying(title: String, subtitleLine: String, artwork: UIImage?) {
        guard !isDisposed else { return }
        var info: [String: Any] = [
            MPMediaItemPropertyTitle: title,
            MPMediaItemPropertyArtist: subtitleLine,
            MPMediaItemPropertyPlaybackDuration: duration,
            MPNowPlayingInfoPropertyElapsedPlaybackTime: currentTime,
            MPNowPlayingInfoPropertyPlaybackRate: isPlaying ? Double(playbackRate) : 0.0,
        ]
        if let artwork {
            info[MPMediaItemPropertyArtwork] = MPMediaItemArtwork(boundsSize: artwork.size) { _ in artwork }
        }
        MPNowPlayingInfoCenter.default().nowPlayingInfo = info
        log.info("now-playing title=\(title, privacy: .public) sub=\(subtitleLine, privacy: .public)")
    }

    /// 熄屏/锁屏时把当前字幕行写到锁屏播放卡片（iOS 唯一允许显示自定义文字的通道）。
    func updateLockScreenSubtitle(_ line: String) {
        guard !isDisposed else { return }
        guard var info = MPNowPlayingInfoCenter.default().nowPlayingInfo else { return }
        info[MPMediaItemPropertyArtist] = line
        MPNowPlayingInfoCenter.default().nowPlayingInfo = info
        log.info("lock-screen subtitle -> \(line, privacy: .public)")
    }

    func syncNowPlayingTime() {
        guard !isDisposed else { return }
        guard var info = MPNowPlayingInfoCenter.default().nowPlayingInfo else { return }
        info[MPNowPlayingInfoPropertyElapsedPlaybackTime] = currentTime
        info[MPNowPlayingInfoPropertyPlaybackRate] = isPlaying ? Double(playbackRate) : 0.0
        MPNowPlayingInfoCenter.default().nowPlayingInfo = info
    }
}
