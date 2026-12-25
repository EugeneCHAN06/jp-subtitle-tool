import SwiftUI

struct SettingsView: View {
    @EnvironmentObject private var app: AppModel
    @EnvironmentObject private var store: ServerStore

    @State private var serverText = ""
    @State private var remoteText = ""
    @State private var qcText = ""
    @State private var passwordText = ""

    var body: some View {
        ZStack {
            Theme.surface.ignoresSafeArea()
            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    Text("设置")
                        .font(.system(size: 30, weight: .bold))
                        .foregroundStyle(Theme.onSurface)
                        .padding(.bottom, 2)

                    appearanceCard
                    playbackCard
                    subtitleCard
                    sleepSubtitleCard
                    connectionCard
                    aboutCard
                }
                .padding(.horizontal, 24)
                .padding(.top, 14)
                .padding(.bottom, 40)
                .frame(maxWidth: 760, alignment: .leading)
            }
        }
        .onAppear {
            serverText = store.serverURLString
            remoteText = store.remoteURLString
            qcText = store.quickConnectID
            passwordText = store.password
        }
    }

    // MARK: - 外观（暗色跟随系统 + 可选主色）

    private var appearanceCard: some View {
        card(title: "外观", icon: "paintpalette") {
            VStack(alignment: .leading, spacing: 14) {
                HStack(spacing: 8) {
                    Image(systemName: "circle.lefthalf.filled")
                        .font(.system(size: 12))
                        .foregroundStyle(Theme.primary)
                    Text("浅色 / 深色跟随系统设置自动切换")
                        .font(.system(size: 12))
                        .foregroundStyle(Theme.onSurfaceVariant)
                    Spacer()
                }

                Text("主题色")
                    .font(.system(size: 12, weight: .medium))
                    .foregroundStyle(Theme.onSurfaceVariant)

                LazyVGrid(columns: [GridItem(.adaptive(minimum: 86, maximum: 120), spacing: 10)],
                          spacing: 10) {
                    ForEach(AccentPreset.allCases) { preset in
                        Button {
                            ThemeState.accent = preset
                        } label: {
                            VStack(spacing: 6) {
                                Circle()
                                    .fill(preset.swatch)
                                    .frame(width: 30, height: 30)
                                    .overlay(
                                        Circle().strokeBorder(
                                            ThemeState.accent == preset ? Theme.primary : .clear,
                                            lineWidth: 2)
                                            .padding(-4)
                                    )
                                Text(preset.label)
                                    .font(.system(size: 11))
                                    .foregroundStyle(ThemeState.accent == preset
                                                     ? Theme.primary : Theme.onSurfaceVariant)
                            }
                            .frame(maxWidth: .infinity)
                            .padding(.vertical, 9)
                            .background(
                                ThemeState.accent == preset
                                    ? Theme.primaryContainer.opacity(0.55) : Theme.surfaceContainer,
                                in: RoundedRectangle(cornerRadius: 12, style: .continuous))
                        }
                        .buttonStyle(PressableStyle())
                    }
                }

                SubtitlePreview(style: store.style)
            }
        }
    }

    // MARK: - 播放与同步

    private var playbackCard: some View {
        card(title: "播放与同步", icon: "arrow.triangle.2.circlepath") {
            VStack(alignment: .leading, spacing: 14) {
                HStack {
                    Text("播放模式")
                        .font(.system(size: 14))
                        .foregroundStyle(Theme.onSurface)
                    Spacer()
                    Picker("", selection: $store.playMode) {
                        ForEach(PlayMode.allCases) { m in
                            Text(m.label).tag(m)
                        }
                    }
                    .pickerStyle(.segmented)
                    .frame(width: 240)
                }

                Divider().overlay(Theme.stroke)

                Toggle(isOn: Binding(get: { store.backgroundPlayback },
                                     set: { store.backgroundPlayback = $0 })) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text("后台 / 锁屏继续播放")
                            .font(.system(size: 14))
                            .foregroundStyle(Theme.onSurface)
                        Text("关闭后，切到后台或锁屏会暂停。音频作品与视频作品都适用。")
                            .font(.system(size: 11.5))
                            .foregroundStyle(Theme.onSurfaceVariant)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
                .tint(Theme.primary)

                Toggle(isOn: Binding(get: { store.subtitleInVideo },
                                     set: { store.subtitleInVideo = $0 })) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text("视频上叠加字幕")
                            .font(.system(size: 14))
                            .foregroundStyle(Theme.onSurface)
                        Text("视频已内嵌硬字幕时保持关闭；音频作品不受影响，始终显示。")
                            .font(.system(size: 11.5))
                            .foregroundStyle(Theme.onSurfaceVariant)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
                .tint(Theme.primary)

                Toggle(isOn: Binding(get: { store.lockScreenSubtitle },
                                     set: { store.lockScreenSubtitle = $0 })) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text("锁屏显示字幕")
                            .font(.system(size: 14))
                            .foregroundStyle(Theme.onSurface)
                        Text("熄屏或锁屏时，当前这句字幕会显示在锁屏播放卡片上，声音继续播放。")
                            .font(.system(size: 11.5))
                            .foregroundStyle(Theme.onSurfaceVariant)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
                .tint(Theme.primary)

                Divider().overlay(Theme.stroke)

                VStack(alignment: .leading, spacing: 8) {
                    Text("NAS 进度同步（player_bridge）")
                        .font(.system(size: 13, weight: .medium))
                        .foregroundStyle(Theme.onSurface)
                    Text("每个作品目录下的 `_ASMR播放器同步.txt` 由 8010 的 bridge 读写；这里读的就是它。")
                        .font(.system(size: 11.5))
                        .foregroundStyle(Theme.onSurfaceVariant)
                        .fixedSize(horizontal: false, vertical: true)

                    HStack(spacing: 10) {
                        TextField(bridgePlaceholder, text: Binding(
                            get: { store.activeIsRemote ? store.remoteBridgeURLString : store.bridgeURLString },
                            set: {
                                if store.activeIsRemote { store.remoteBridgeURLString = $0 }
                                else { store.bridgeURLString = $0 }
                            }))
                            .font(.system(size: 12.5, design: .monospaced))
                            .textInputAutocapitalization(.never)
                            .autocorrectionDisabled()
                            .keyboardType(.URL)
                            .padding(.horizontal, 10).padding(.vertical, 9)
                            .background(Theme.surfaceContainer,
                                        in: RoundedRectangle(cornerRadius: 10, style: .continuous))

                        Button {
                            Task { await app.syncFromNAS() }
                        } label: {
                            HStack(spacing: 6) {
                                if app.isSyncing { ProgressView().scaleEffect(0.7) }
                                Text("立即同步").font(.system(size: 13, weight: .semibold))
                            }
                            .foregroundStyle(Theme.onPrimary)
                            .padding(.horizontal, 16).padding(.vertical, 10)
                            .background(Theme.primary, in: Capsule())
                        }
                        .buttonStyle(PressableStyle())
                        .disabled(app.isSyncing)
                    }

                    if !app.lastSyncText.isEmpty {
                        Text(app.lastSyncText)
                            .font(.system(size: 11.5))
                            .foregroundStyle(Theme.onSurfaceVariant)
                    }
                }

                Divider().overlay(Theme.stroke)

                VStack(alignment: .leading, spacing: 5) {
                    Label("播放进度自动保存", systemImage: "checkmark.circle.fill")
                        .font(.system(size: 13, weight: .medium))
                        .foregroundStyle(Theme.success)
                    Text("进度每 5 秒写入服务端，与「历史记录」共用同一份数据；Windows 桌面端读到的就是这里写下的位置。")
                        .font(.system(size: 11.5))
                        .foregroundStyle(Theme.onSurfaceVariant)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
        }
    }

    private var bridgePlaceholder: String {
        let base = store.activeIsRemote ? store.remoteURL : store.baseURL
        guard let u = base, var comp = URLComponents(url: u, resolvingAgainstBaseURL: false) else {
            return "http://192.168.1.100:8010"
        }
        comp.port = 8010
        return comp.string ?? "http://192.168.1.100:8010"
    }

    // MARK: - 字幕样式

    private var subtitleCard: some View {
        card(title: "字幕样式", icon: "textformat") {
            VStack(alignment: .leading, spacing: 15) {
                HStack {
                    Text("显示模式").font(.system(size: 13)).foregroundStyle(Theme.onSurfaceVariant)
                    Spacer()
                    Picker("", selection: Binding(get: { store.style.mode },
                                                 set: { store.style.mode = $0 })) {
                        ForEach(SubtitleStyle.Mode.allCases) { m in Text(m.label).tag(m) }
                    }
                    .pickerStyle(.segmented)
                    .frame(width: 220)
                }

                HStack {
                    Text("字号").font(.system(size: 13)).foregroundStyle(Theme.onSurfaceVariant)
                    Slider(value: Binding(get: { store.style.fontSize },
                                          set: { store.style.fontSize = $0 }), in: 16...54)
                        .tint(Theme.primary)
                    Text("\(Int(store.style.fontSize))")
                        .font(.system(size: 12, design: .monospaced))
                        .foregroundStyle(Theme.outline)
                        .frame(width: 26)
                }

                HStack {
                    Text("底部留白").font(.system(size: 13)).foregroundStyle(Theme.onSurfaceVariant)
                    Slider(value: Binding(get: { store.style.bottomInset },
                                          set: { store.style.bottomInset = $0 }), in: 16...180)
                        .tint(Theme.primary)
                    Text("\(Int(store.style.bottomInset))")
                        .font(.system(size: 12, design: .monospaced))
                        .foregroundStyle(Theme.outline)
                        .frame(width: 26)
                }

                HStack {
                    Text("配色").font(.system(size: 13)).foregroundStyle(Theme.onSurfaceVariant)
                    Spacer()
                    Button {
                        store.style = (store.style.fillHex == SubtitleStyle.desktop.fillHex)
                            ? SubtitleStyle.default : SubtitleStyle.desktop
                    } label: {
                        Text(store.style.fillHex == SubtitleStyle.desktop.fillHex
                             ? "桌面配色（黑字白边）" : "iPad 配色（白字黑边）")
                            .font(.system(size: 12, weight: .medium))
                            .foregroundStyle(Theme.primary)
                            .padding(.horizontal, 13)
                            .padding(.vertical, 8)
                            .background(Theme.primaryContainer.opacity(0.6), in: Capsule())
                    }
                    .buttonStyle(PressableStyle())
                }

                SubtitlePreview(style: store.style)
            }
        }
    }


    // MARK: - 熄屏字幕

    private var sleepSubtitleCard: some View {
        card(title: "熄屏字幕", icon: "moon.zzz") {
            VStack(alignment: .leading, spacing: 15) {
                Toggle(isOn: Binding(get: { store.sleepSubtitle },
                                     set: { store.sleepSubtitle = $0 })) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text("三击熄屏时显示字幕").font(.system(size: 13))
                            .foregroundStyle(Theme.onSurface)
                        Text("熄屏后画面全黑，只保留字幕，用来安心听。")
                            .font(.system(size: 11)).foregroundStyle(Theme.outline)
                    }
                }
                .tint(Theme.primary)

                HStack {
                    Text("字号").font(.system(size: 13)).foregroundStyle(Theme.onSurfaceVariant)
                    Slider(value: Binding(get: { store.sleepSubtitleSize },
                                          set: { store.sleepSubtitleSize = $0 }), in: 16...48)
                        .tint(Theme.primary)
                    Text("\(Int(store.sleepSubtitleSize))")
                        .font(.system(size: 12, design: .monospaced))
                        .foregroundStyle(Theme.outline).frame(width: 26)
                }

                HStack {
                    Text("上下位置").font(.system(size: 13)).foregroundStyle(Theme.onSurfaceVariant)
                    Slider(value: Binding(get: { store.sleepSubtitlePosition },
                                          set: { store.sleepSubtitlePosition = $0 }), in: 0.12...0.9)
                        .tint(Theme.primary)
                    Text("\(Int(store.sleepSubtitlePosition * 100))%")
                        .font(.system(size: 11, design: .monospaced))
                        .foregroundStyle(Theme.outline).frame(width: 34)
                }

                HStack {
                    Text("子样式").font(.system(size: 13)).foregroundStyle(Theme.onSurfaceVariant)
                    Spacer()
                    Picker("", selection: Binding(get: { store.sleepSubtitleStyle },
                                                  set: { store.sleepSubtitleStyle = $0 })) {
                        ForEach(SleepSubtitleStyle.allCases) { s in
                            Text(s.label).tag(s)
                        }
                    }
                    .pickerStyle(.segmented)
                    .frame(width: 250)
                }

                SleepSubtitlePreview(style: store.sleepSubtitleStyle,
                                     size: store.sleepSubtitleSize)
                    .opacity(store.sleepSubtitle ? 1 : 0.4)
            }
        }
    }

    // MARK: - 服务器

    private var connectionCard: some View {
        card(title: "服务器与远程访问（群晖 NAS）", icon: "desktopcomputer") {
            VStack(alignment: .leading, spacing: 12) {
                HStack {
                    Text("连接模式").font(.system(size: 13)).foregroundStyle(Theme.onSurfaceVariant)
                    Spacer()
                    Picker("", selection: $store.connectionMode) {
                        ForEach(ConnectionMode.allCases) { m in
                            Text(m.label).tag(m)
                        }
                    }
                    .pickerStyle(.segmented)
                    .frame(width: 240)
                }

                labeled("局域网地址") {
                    TextField("192.168.1.100:8000", text: $serverText)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .keyboardType(.URL)
                }

                labeled("群晖 QuickConnect ID") {
                    HStack(spacing: 8) {
                        TextField("例如 my_nas", text: $qcText)
                            .textInputAutocapitalization(.never)
                            .autocorrectionDisabled()
                        Button {
                            Task {
                                let res = await app.resolveQuickConnect(id: qcText)
                                if let l = res.reachableLocal { serverText = l }
                                if let r = res.reachableRemote { remoteText = r }
                            }
                        } label: {
                            HStack(spacing: 4) {
                                if app.isResolvingQC { ProgressView().scaleEffect(0.65) }
                                Text("探测").font(.system(size: 12, weight: .semibold))
                            }
                            .foregroundStyle(Theme.onPrimary)
                            .padding(.horizontal, 11).padding(.vertical, 6)
                            .background(Theme.primary, in: Capsule())
                        }
                        .buttonStyle(.plain)
                        .disabled(app.isResolvingQC || qcText.trimmingCharacters(in: .whitespaces).isEmpty)
                    }
                }

                if !app.qcStatusText.isEmpty {
                    Text(app.qcStatusText)
                        .font(.system(size: 11.5))
                        .foregroundStyle(Theme.onSurfaceVariant)
                        .fixedSize(horizontal: false, vertical: true)
                }

                labeled("远程地址（DDNS / 反向代理 / Tailscale）") {
                    TextField("https://... 或 http://xxx.synology.me:8000", text: $remoteText)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .keyboardType(.URL)
                }

                Text("提示：QuickConnect 官方中继仅代理 DSM 5000/5001。外网直连本工具 8000/8010 需在路由器做端口转发、在 DSM 配反向代理，或通过 Tailscale/VPN 组网。")
                    .font(.system(size: 11))
                    .foregroundStyle(Theme.outline)
                    .fixedSize(horizontal: false, vertical: true)

                labeled("访问口令") {
                    SecureField("未设置", text: $passwordText)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                }

                Button {
                    Task { await app.rescanLibrary() }
                } label: {
                    HStack(spacing: 8) {
                        if app.isScanning { ProgressView().controlSize(.small) }
                        Text(app.isScanning ? "正在重扫作品库…" : "重新扫描作品库")
                            .font(.system(size: 13, weight: .medium))
                    }
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 10)
                    .background(Theme.surfaceContainer, in: RoundedRectangle(cornerRadius: 10, style: .continuous))
                }
                .buttonStyle(.plain)
                .foregroundStyle(Theme.onSurfaceVariant)
                .disabled(app.isScanning || !app.isConnected)

                Text("NAS 上新增了作品时点这里；平时打开 App 也会自动增量更新。")
                    .font(.system(size: 11))
                    .foregroundStyle(Theme.outline)

                HStack(spacing: 10) {
                    Button {
                        let local = ServerStore.normalizedString(serverText, defaultHTTPPort: 8000)
                        let remote = ServerStore.normalizedString(remoteText, defaultHTTPPort: 8000)
                        let qc = QuickConnectResolver.cleanID(qcText)
                        guard !local.isEmpty || !remote.isEmpty || !qc.isEmpty else { return }
                        if !local.isEmpty {
                            store.serverURLString = local
                            serverText = local
                        }
                        store.remoteURLString = remote
                        remoteText = remote
                        store.quickConnectID = qc
                        qcText = qc
                        store.password = passwordText
                        Task { await app.connect() }
                    } label: {
                        Text("保存并重连")
                            .font(.system(size: 14, weight: .semibold))
                            .foregroundStyle(Theme.onPrimary)
                            .padding(.horizontal, 20)
                            .padding(.vertical, 11)
                            .background(Theme.primary, in: Capsule())
                    }
                    .buttonStyle(PressableStyle())

                    Button {
                        app.disconnect()
                    } label: {
                        Text("断开")
                            .font(.system(size: 14, weight: .medium))
                            .foregroundStyle(Theme.error)
                            .padding(.horizontal, 18)
                            .padding(.vertical, 11)
                            .background(Theme.surfaceContainer, in: Capsule())
                    }
                    .buttonStyle(PressableStyle())

                    Spacer()

                    HStack(spacing: 5) {
                        Circle()
                            .fill(app.isConnected ? Theme.success : Theme.outline)
                            .frame(width: 6, height: 6)
                        Text(app.isConnected ? (store.activeIsRemote ? "远程已连接" : "局域网已连接") : "未连接")
                            .font(.system(size: 11.5))
                            .foregroundStyle(Theme.outline)
                    }
                }
            }
        }
    }

    private var aboutCard: some View {
        card(title: "关于", icon: "info.circle") {
            VStack(alignment: .leading, spacing: 8) {
                Text("字幕工具 · 客户端 \(Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "1.1")")
                    .font(.system(size: 13))
                    .foregroundStyle(Theme.onSurface)
                Text("iPad 只负责浏览与播放视频；识别、翻译、烧字幕仍在电脑上完成。界面风格沿用桌面端的 Material 3 设计令牌。")
                    .font(.system(size: 11.5))
                    .foregroundStyle(Theme.onSurfaceVariant)
                    .fixedSize(horizontal: false, vertical: true)
                if let info = app.info {
                    HStack(spacing: 8) {
                        miniChip(info.ffmpeg == true ? "ffmpeg ✓" : "ffmpeg ✗")
                        miniChip(info.cuda == true ? "CUDA ✓" : "CUDA −")
                        miniChip("\(app.allWorks.count) 部作品")
                        miniChip("\(app.history.count) 条历史")
                    }
                    .padding(.top, 2)
                }
            }
        }
    }

    private func miniChip(_ s: String) -> some View {
        Text(s)
            .font(.system(size: 10.5, design: .monospaced))
            .foregroundStyle(Theme.outline)
            .padding(.horizontal, 7)
            .padding(.vertical, 3)
            .background(Theme.surfaceContainer, in: Capsule())
    }

    // MARK: - 组件

    private func card<C: View>(title: String, icon: String,
                               @ViewBuilder content: () -> C) -> some View {
        VStack(alignment: .leading, spacing: 13) {
            HStack(spacing: 8) {
                Image(systemName: icon)
                    .font(.system(size: 12, weight: .semibold))
                    .foregroundStyle(Theme.primary)
                Text(title)
                    .font(.system(size: 13, weight: .semibold))
                    .foregroundStyle(Theme.onSurface)
            }
            content()
        }
        .padding(18)
        .frame(maxWidth: .infinity, alignment: .leading)
        .cardBackground()
    }

    private func labeled<C: View>(_ title: String, @ViewBuilder content: () -> C) -> some View {
        VStack(alignment: .leading, spacing: 5) {
            Text(title)
                .font(.system(size: 11))
                .foregroundStyle(Theme.outline)
            content()
                .font(.system(size: 14))
                .padding(.horizontal, 12)
                .padding(.vertical, 10)
                .background(Theme.surfaceContainer, in: RoundedRectangle(cornerRadius: 12, style: .continuous))
                .overlay(RoundedRectangle(cornerRadius: 12, style: .continuous)
                    .strokeBorder(Theme.stroke, lineWidth: 1))
        }
    }
}

/// 字幕实时预览（模拟一帧偏暗的视频画面）
struct SubtitlePreview: View {
    let style: SubtitleStyle
    @State private var cue: SubtitleCue? = SubtitleCue(
        start: 0, end: 10,
        zh: "这是中文字幕的预览效果。",
        ja: "これは日本語字幕のプレビューです。"
    )

    var body: some View {
        ZStack {
            LinearGradient(colors: [Color(red: 0.20, green: 0.18, blue: 0.28),
                                    Color(red: 0.09, green: 0.09, blue: 0.13)],
                           startPoint: .top, endPoint: .bottom)
            SubtitleOverlay(cue: cue, style: style)
                .frame(height: 110)
                .padding(.horizontal, 14)
        }
        .frame(height: 130)
        .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 12, style: .continuous)
            .strokeBorder(Theme.stroke, lineWidth: 1))
    }
}

/// 熄屏字幕缩略预览（黑底演示实际观感）
struct SleepSubtitlePreview: View {
    let style: SleepSubtitleStyle
    let size: Double

    var body: some View {
        ZStack {
            Color.black
            VStack(spacing: 4) {
                Text("这是熄屏字幕的预览效果")
                    .font(.system(size: min(21, size * 0.62), weight: .semibold))
                Text("ねむい夜のプレビュー")
                    .font(.system(size: min(18, size * 0.52), weight: .regular))
                    .opacity(style == .plainWhite ? 0.92 : 1)
            }
            .foregroundStyle(style == .whiteBG ? Color.black : Color.white)
            .padding(.horizontal, 12)
            .padding(.vertical, 8)
            .background(
                (style == .whiteBG ? Color.white : Color.black)
                    .opacity(style == .plainWhite ? 0 : 0.86),
                in: RoundedRectangle(cornerRadius: 10, style: .continuous))
            .shadow(color: style == .plainWhite ? .black.opacity(0.85) : .clear, radius: 5, y: 1)
        }
        .frame(height: 92)
        .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 12, style: .continuous)
            .strokeBorder(Theme.stroke, lineWidth: 1))
    }
}
