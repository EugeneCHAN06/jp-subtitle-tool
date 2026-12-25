import SwiftUI

enum MainSection: String, CaseIterable, Identifiable {
    case library, cache, history, settings
    var id: String { rawValue }
    var title: String {
        switch self {
        case .library: return "作品库"
        case .cache: return "离线缓存"
        case .history: return "历史"
        case .settings: return "设置"
        }
    }
    var icon: String {
        switch self {
        case .library: return "square.grid.2x2.fill"
        case .cache: return "arrow.down.circle.fill"
        case .history: return "clock.arrow.circlepath"
        case .settings: return "slider.horizontal.3"
        }
    }
}

/// 左侧导航栏 + 内容区，对应桌面端的左侧 nav。
struct MainView: View {
    @EnvironmentObject private var app: AppModel
    @EnvironmentObject private var store: ServerStore
    @EnvironmentObject private var downloads: DownloadManager

    var body: some View {
        HStack(spacing: 0) {
            rail
            Rectangle().fill(Theme.stroke).frame(width: 1)
            Group {
                switch app.section {
                case .library:
                    if app.isConnected {
                        LibraryView()
                    } else {
                        offlinePlaceholder(title: "当前处于离线模式",
                                           subtitle: "未能连上 NAS 时，可在「离线缓存」直接播放已下载的作品，或在「设置」里配置远程访问。")
                    }
                case .cache:
                    OfflineCacheView()
                case .history:
                    if app.isConnected {
                        HistoryView()
                    } else {
                        offlinePlaceholder(title: "历史记录需连接 NAS",
                                           subtitle: "连上NAS（局域网或远程地址）后可查看与同步播放历史。")
                    }
                case .settings:
                    SettingsView()
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
        .background(Theme.surface)
    }

    private func offlinePlaceholder(title: String, subtitle: String) -> some View {
        VStack(spacing: 14) {
            Image(systemName: "wifi.slash")
                .font(.system(size: 38, weight: .light))
                .foregroundStyle(Theme.outline)
            Text(title)
                .font(.system(size: 17, weight: .semibold))
                .foregroundStyle(Theme.onSurface)
            Text(subtitle)
                .font(.system(size: 13))
                .foregroundStyle(Theme.onSurfaceVariant)
                .multilineTextAlignment(.center)
                .frame(maxWidth: 380)
            HStack(spacing: 12) {
                Button {
                    app.exitOfflineToConnect()
                } label: {
                    Text("连接 NAS")
                        .font(.system(size: 13.5, weight: .semibold))
                        .foregroundStyle(Theme.onPrimary)
                        .padding(.horizontal, 18).padding(.vertical, 10)
                        .background(Theme.primary, in: Capsule())
                }
                .buttonStyle(PressableStyle())

                Button {
                    app.section = .cache
                } label: {
                    Text("查看离线缓存 (\(downloads.cachedWorks.count))")
                        .font(.system(size: 13.5, weight: .medium))
                        .foregroundStyle(Theme.primary)
                        .padding(.horizontal, 18).padding(.vertical, 10)
                        .background(Theme.primaryContainer.opacity(0.6), in: Capsule())
                }
                .buttonStyle(PressableStyle())
            }
            .padding(.top, 4)
        }
        .padding(30)
    }

    private var rail: some View {
        VStack(spacing: 8) {
            ZStack {
                RoundedRectangle(cornerRadius: 14, style: .continuous)
                    .fill(Theme.primary)
                    .frame(width: 46, height: 46)
                Image(systemName: "captions.bubble.fill")
                    .font(.system(size: 20, weight: .medium))
                    .foregroundStyle(Theme.onPrimary)
            }
            .padding(.bottom, 14)

            ForEach(MainSection.allCases) { s in
                Button { app.section = s } label: {
                    VStack(spacing: 4) {
                        ZStack(alignment: .topTrailing) {
                            Image(systemName: s.icon)
                                .font(.system(size: 18, weight: .medium))
                                .frame(width: 28, height: 24)
                            if s == .cache && downloads.activeCount > 0 {
                                Text("\(downloads.activeCount)")
                                    .font(.system(size: 9, weight: .bold))
                                    .foregroundStyle(Theme.onPrimary)
                                    .padding(.horizontal, 4).padding(.vertical, 1)
                                    .background(Theme.primary, in: Capsule())
                                    .offset(x: 8, y: -4)
                            }
                        }
                        Text(s.title)
                            .font(.system(size: 10.5, weight: .medium))
                    }
                    .foregroundStyle(app.section == s ? Theme.onPrimaryContainer : Theme.onSurfaceVariant)
                    .frame(width: 66, height: 58)
                    .background(
                        RoundedRectangle(cornerRadius: 16, style: .continuous)
                            .fill(app.section == s ? Theme.primaryContainer : .clear)
                    )
                }
                .buttonStyle(PressableStyle())
            }

            Spacer(minLength: 0)

            Circle()
                .fill(app.isConnected ? Theme.success : Theme.outline)
                .frame(width: 7, height: 7)
            Text(statusText)
                .font(.system(size: 9.5))
                .foregroundStyle(Theme.outline)
                .multilineTextAlignment(.center)
        }
        .padding(.vertical, 20)
        .frame(width: 86)
        .frame(maxHeight: .infinity)
        .background(Theme.surfaceContainer)
    }

    private var statusText: String {
        guard app.isConnected else { return "离线" }
        return store.activeIsRemote ? "远程在线" : "局域网"
    }
}
