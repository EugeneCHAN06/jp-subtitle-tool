import SwiftUI

/// 首屏：局域网 / 远程 / QuickConnect 连接 → 口令 → 进入作品库；也支持直接进入离线缓存。
struct ConnectView: View {
    @EnvironmentObject private var app: AppModel
    @EnvironmentObject private var store: ServerStore
    @EnvironmentObject private var downloads: DownloadManager
    @FocusState private var focus: Field?
    @State private var serverText: String = ""
    @State private var remoteText: String = ""
    @State private var qcText: String = ""
    @State private var passwordText: String = ""
    @State private var showRemoteOptions = false

    private enum Field { case server, remote, qc, password }

    private var busy: Bool { app.phase == .connecting }

    var body: some View {
        ZStack {
            Theme.bg.ignoresSafeArea()
            RadialGradient(colors: [Theme.accent.opacity(0.10), .clear],
                           center: .topLeading, startRadius: 20, endRadius: 620)
                .ignoresSafeArea()

            ScrollView {
                VStack(spacing: 22) {
                    header
                    card
                    footer
                }
                .frame(maxWidth: 540)
                .padding(28)
                .frame(maxWidth: .infinity)
            }
            .scrollDismissesKeyboard(.interactively)
        }
        .onAppear {
            serverText = store.serverURLString
            remoteText = store.remoteURLString
            qcText = store.quickConnectID
            passwordText = store.password
            showRemoteOptions = !store.remoteURLString.isEmpty || !store.quickConnectID.isEmpty || store.connectionMode != .auto
            autoConnectIfPossible()
        }
    }

    private var header: some View {
        VStack(spacing: 10) {
            Image(systemName: "captions.bubble.fill")
                .font(.system(size: 46, weight: .regular))
                .foregroundStyle(Theme.accent)
            Text("字幕工具")
                .font(.system(size: 32, weight: .bold))
                .foregroundStyle(Theme.text)
            Text("连接群晖 NAS（局域网或远程访问），或直接播放离线缓存")
                .font(.system(size: 14))
                .foregroundStyle(Theme.textSecondary)
                .multilineTextAlignment(.center)
        }
    }

    private var card: some View {
        VStack(alignment: .leading, spacing: 16) {
            field(title: "局域网地址", hint: "家里 Wi-Fi 下的 NAS 地址，例如 192.168.1.100:8000") {
                HStack(spacing: 10) {
                    Image(systemName: "wifi")
                        .foregroundStyle(Theme.textTertiary)
                    TextField("192.168.1.100:8000", text: $serverText)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .keyboardType(.URL)
                        .focused($focus, equals: .server)
                        .foregroundStyle(Theme.text)
                        .onSubmit { submit() }
                }
            }

            DisclosureGroup(isExpanded: $showRemoteOptions) {
                VStack(alignment: .leading, spacing: 14) {
                    Picker("连接模式", selection: $store.connectionMode) {
                        ForEach(ConnectionMode.allCases) { m in
                            Text(m.label).tag(m)
                        }
                    }
                    .pickerStyle(.segmented)
                    .padding(.top, 6)

                    field(title: "群晖 QuickConnect ID（可选）",
                          hint: "填写 QuickConnect ID 点探测，自动获取局域网/DDNS/公网地址（需 8000 端口已映射，或配合下方远程反代地址）") {
                        HStack(spacing: 10) {
                            Image(systemName: "externaldrive.connected.to.line.below")
                                .foregroundStyle(Theme.textTertiary)
                            TextField("例如 my_nas", text: $qcText)
                                .textInputAutocapitalization(.never)
                                .autocorrectionDisabled()
                                .focused($focus, equals: .qc)
                                .foregroundStyle(Theme.text)
                            Button {
                                Task {
                                    let res = await app.resolveQuickConnect(id: qcText)
                                    if let r = res.reachableRemote { remoteText = r }
                                    if let l = res.reachableLocal { serverText = l }
                                }
                            } label: {
                                HStack(spacing: 4) {
                                    if app.isResolvingQC { ProgressView().scaleEffect(0.65) }
                                    Text("探测").font(.system(size: 12, weight: .semibold))
                                }
                                .foregroundStyle(Theme.onPrimary)
                                .padding(.horizontal, 10).padding(.vertical, 5)
                                .background(Theme.primary, in: Capsule())
                            }
                            .buttonStyle(.plain)
                            .disabled(app.isResolvingQC || qcText.trimmingCharacters(in: .whitespaces).isEmpty)
                        }
                    }

                    if !app.qcStatusText.isEmpty {
                        Text(app.qcStatusText)
                            .font(.system(size: 11.5))
                            .foregroundStyle(Theme.textSecondary)
                            .fixedSize(horizontal: false, vertical: true)
                    }

                    field(title: "远程地址（DDNS / 反向代理 / Tailscale）",
                          hint: "例如 https://nas.example.com 或 http://xxx.synology.me:8000") {
                        HStack(spacing: 10) {
                            Image(systemName: "globe")
                                .foregroundStyle(Theme.textTertiary)
                            TextField("https://... 或 IP:8000（可选）", text: $remoteText)
                                .textInputAutocapitalization(.never)
                                .autocorrectionDisabled()
                                .keyboardType(.URL)
                                .focused($focus, equals: .remote)
                                .foregroundStyle(Theme.text)
                                .onSubmit { submit() }
                        }
                    }
                }
            } label: {
                HStack(spacing: 6) {
                    Image(systemName: "globe")
                        .font(.system(size: 12))
                    Text("远程连接 / 群晖 QuickConnect")
                        .font(.system(size: 13, weight: .medium))
                }
                .foregroundStyle(Theme.primary)
            }

            if needsPassword {
                field(title: "访问口令", hint: "服务端「设置 → 访问口令」，可在 NAS 上查看") {
                    HStack(spacing: 10) {
                        Image(systemName: "lock")
                            .foregroundStyle(Theme.textTertiary)
                        SecureField("口令", text: $passwordText)
                            .textInputAutocapitalization(.never)
                            .autocorrectionDisabled()
                            .focused($focus, equals: .password)
                            .foregroundStyle(Theme.text)
                            .onSubmit { submit() }
                    }
                }
            }

            if case .failed(let msg) = app.phase {
                Label(msg, systemImage: "exclamationmark.triangle.fill")
                    .font(.system(size: 13))
                    .foregroundStyle(Theme.danger)
                    .fixedSize(horizontal: false, vertical: true)
            }

            Button(action: submit) {
                HStack(spacing: 8) {
                    if busy { ProgressView().tint(Theme.onPrimary) }
                    Text(busy ? "连接中…" : (needsPassword ? "登录" : "连接"))
                        .font(.system(size: 16, weight: .semibold))
                }
                .frame(maxWidth: .infinity)
                .padding(.vertical, 13)
                .background(Theme.accent, in: RoundedRectangle(cornerRadius: 11, style: .continuous))
                .foregroundStyle(Theme.onPrimary)
            }
            .buttonStyle(PressableStyle())
            .disabled(busy || canSubmit == false)
            .opacity(busy ? 0.7 : 1)

            Button {
                app.enterOfflineCache()
            } label: {
                HStack(spacing: 6) {
                    Image(systemName: "arrow.down.circle")
                    Text(downloads.cachedWorks.isEmpty
                         ? "查看离线缓存"
                         : "查看离线缓存（\(downloads.cachedWorks.count) 部）")
                        .font(.system(size: 14, weight: .medium))
                }
                .frame(maxWidth: .infinity)
                .padding(.vertical, 11)
                .background(Theme.surfaceContainer, in: RoundedRectangle(cornerRadius: 11, style: .continuous))
                .foregroundStyle(Theme.primary)
            }
            .buttonStyle(PressableStyle())
        }
        .padding(22)
        .cardBackground()
    }

    private var canSubmit: Bool {
        !serverText.trimmingCharacters(in: .whitespaces).isEmpty
            || !remoteText.trimmingCharacters(in: .whitespaces).isEmpty
            || !qcText.trimmingCharacters(in: .whitespaces).isEmpty
    }

    private var footer: some View {
        VStack(spacing: 6) {
            Text("支持局域网优先、远程 DDNS/反代/VPN 自动切换，以及本地离线缓存播放。")
                .font(.system(size: 11.5))
                .foregroundStyle(Theme.textTertiary)
            HStack(spacing: 4) {
                Circle().fill(Theme.textTertiary).frame(width: 5, height: 5)
                Text("QuickConnect 官方中继仅代理 DSM 5000/5001，远程播放需映射 8000 或配反向代理")
                    .font(.system(size: 11))
                    .foregroundStyle(Theme.textTertiary)
            }
        }
        .multilineTextAlignment(.center)
    }

    private var needsPassword: Bool {
        app.phase == .needsAuth || !passwordText.isEmpty
    }

    @ViewBuilder
    private func field<Content: View>(title: String, hint: String,
                                      @ViewBuilder content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: 7) {
            Text(title)
                .font(.system(size: 12, weight: .semibold))
                .foregroundStyle(Theme.textSecondary)
            content()
                .padding(.horizontal, 12)
                .padding(.vertical, 11)
                .background(Theme.bgElevated, in: RoundedRectangle(cornerRadius: 9, style: .continuous))
                .overlay(RoundedRectangle(cornerRadius: 9, style: .continuous)
                    .strokeBorder(Theme.stroke, lineWidth: 1))
            Text(hint)
                .font(.system(size: 11))
                .foregroundStyle(Theme.textTertiary)
        }
    }

    private func submit() {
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
    }

    private func autoConnectIfPossible() {
        guard app.phase == .idle else { return }
        guard !store.serverURLString.isEmpty || !store.remoteURLString.isEmpty || !store.quickConnectID.isEmpty else { return }
        Task { await app.connect() }
    }
}
