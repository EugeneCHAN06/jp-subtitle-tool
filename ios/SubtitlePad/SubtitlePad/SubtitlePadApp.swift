import SwiftUI

@main
struct SubtitlePadApp: App {
    @StateObject private var store: ServerStore
    @StateObject private var app: AppModel
    @StateObject private var downloads = DownloadManager()

    init() {
        let s = ServerStore()
        _store = StateObject(wrappedValue: s)
        _app = StateObject(wrappedValue: AppModel(store: s))
    }

    var body: some Scene {
        WindowGroup {
            RootView()
                .environmentObject(app)
                .environmentObject(store)
                .environmentObject(downloads)
                .preferredColorScheme(nil)
        }
    }
}

struct RootView: View {
    @EnvironmentObject private var app: AppModel
    @EnvironmentObject private var store: ServerStore
    @State private var themeVersion = 0

    var body: some View {
        Group {
            if app.phase == .ready || app.viewingOffline {
                MainView()
                    .transition(.opacity)
            } else {
                ConnectView()
                    .transition(.opacity)
            }
        }
        .animation(.easeInOut(duration: 0.22), value: app.phase == .ready || app.viewingOffline)
        .id(themeVersion)
        .onReceive(NotificationCenter.default.publisher(for: ThemeState.changed)) { _ in
            themeVersion += 1          // 主色变了：整棵树重建，颜色全部重新解析
        }
        .onAppear { forceOrientationIfRequested() }
    }

    /// 验收钩子（仅 DEBUG）：无头模拟器没有旋转接口，
    /// 用 iOS 16+ 的 requestGeometryUpdate 让 App 自己请求横屏，便于截横屏布局。
    private func forceOrientationIfRequested() {
        #if DEBUG
        guard let want = ProcessInfo.processInfo.environment["SUBTITLE_ORIENTATION"] else { return }
        let mask: UIInterfaceOrientationMask =
            want == "landscape" ? .landscape : .portrait
        Task { @MainActor in
            try? await Task.sleep(nanoseconds: 800_000_000)
            guard let scene = UIApplication.shared.connectedScenes
                .compactMap({ $0 as? UIWindowScene }).first else { return }
            scene.requestGeometryUpdate(.iOS(interfaceOrientations: mask)) { error in
                print("ORIENTATION_REQUEST_FAILED: \(error)")
                NSLog("ORIENTATION_REQUEST_FAILED %@", String(describing: error))
            }
        }
        #endif
    }
}
