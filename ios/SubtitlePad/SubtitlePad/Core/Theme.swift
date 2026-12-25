import SwiftUI

/// 低饱和度「治愈系」主色预设。
/// 每个预设只定义种子色，容器色/文字色由程序按明暗模式推导，保证对比度。
enum AccentPreset: String, CaseIterable, Identifiable {
    case lavender   // 薰衣草紫（默认，桌面端原色 #6750A4 的低饱和版）
    case sage       // 鼠尾草绿
    case mist       // 雾蓝
    case sand       // 燕麦米
    case rose       // 灰玫瑰
    case clay       // 陶土棕
    case ink        // 墨青

    var id: String { rawValue }

    var label: String {
        switch self {
        case .lavender: return "薰衣草"
        case .sage: return "鼠尾草"
        case .mist: return "雾蓝"
        case .sand: return "燕麦"
        case .rose: return "灰玫瑰"
        case .clay: return "陶土"
        case .ink: return "墨青"
        }
    }

    /// 浅色模式的主色（低饱和，亮度适中）
    var lightHex: String {
        switch self {
        case .lavender: return "#6F5E9E"
        case .sage: return "#5E7A63"
        case .mist: return "#5A7488"
        case .sand: return "#8A7448"
        case .rose: return "#8A5F68"
        case .clay: return "#8A6350"
        case .ink: return "#4E6E6A"
        }
    }

    /// 深色模式的主色（提亮、降饱和，避免刺眼）
    var darkHex: String {
        switch self {
        case .lavender: return "#C6B8E8"
        case .sage: return "#B3CCB6"
        case .mist: return "#AFC6D6"
        case .sand: return "#D9C79B"
        case .rose: return "#D8B4BC"
        case .clay: return "#D6B39F"
        case .ink: return "#A9C7C2"
        }
    }

    /// 主色容器（浅色模式）
    var lightContainerHex: String {
        switch self {
        case .lavender: return "#E8E1F5"
        case .sage: return "#DFEBE0"
        case .mist: return "#DDE9F1"
        case .sand: return "#F0E7D2"
        case .rose: return "#F1DFE3"
        case .clay: return "#EFE0D8"
        case .ink: return "#DCEBE8"
        }
    }

    var darkContainerHex: String {
        switch self {
        case .lavender: return "#332C4A"
        case .sage: return "#2B3A2D"
        case .mist: return "#28353F"
        case .sand: return "#3B3323"
        case .rose: return "#3B2C30"
        case .clay: return "#3A2E28"
        case .ink: return "#263432"
        }
    }

    var swatch: Color { Color(hex: lightHex) }
}

/// 主题状态。持久化在 UserDefaults；`Theme` 在取色时实时读取，
/// 切换后由根视图 `.id()` 强制重建，保证所有颜色重新解析。
enum ThemeState {
    static let key = "theme.accent"
    static let changed = Notification.Name("ThemeAccentChanged")

    static var accent: AccentPreset {
        get { AccentPreset(rawValue: UserDefaults.standard.string(forKey: key) ?? "") ?? .lavender }
        set {
            UserDefaults.standard.set(newValue.rawValue, forKey: key)
            NotificationCenter.default.post(name: changed, object: nil)
        }
    }
}

/// Material 3 设计令牌（明暗双色 + 可换主色）。
/// 取值基调来自桌面端 app.css，主色改为低饱和治愈系并可切换。
enum Theme {

    // MARK: 主色（随预设变化）

    static var primary: Color { dyn { a in a.lightHex } dark: { a in a.darkHex } }
    static var primaryContainer: Color { dyn { a in a.lightContainerHex } dark: { a in a.darkContainerHex } }
    static var onPrimary: Color { dynLightDark(light: "#FFFFFF", dark: "#1A1622") }
    static var onPrimaryContainer: Color {
        dynLightDark(light: "#241C3A", dark: "#EDE6FA")
    }

    // MARK: 中性色（明暗）

    static var surface: Color { dynLightDark(light: "#FEF7FF", dark: "#141218") }
    static var onSurface: Color { dynLightDark(light: "#1D1B20", dark: "#E8E1EA") }
    static var surfaceVariant: Color { dynLightDark(light: "#E7E0EC", dark: "#332F38") }
    static var onSurfaceVariant: Color { dynLightDark(light: "#49454F", dark: "#C9C2CF") }
    static var surfaceLowest: Color { dynLightDark(light: "#FFFFFF", dark: "#0E0C11") }
    static var surfaceLow: Color { dynLightDark(light: "#F7F2FA", dark: "#1B181F") }
    static var surfaceContainer: Color { dynLightDark(light: "#F3EDF7", dark: "#211E25") }
    static var surfaceHigh: Color { dynLightDark(light: "#ECE6F0", dark: "#2A262E") }
    static var surfaceHighest: Color { dynLightDark(light: "#E6E0E9", dark: "#353039") }
    static var outline: Color { dynLightDark(light: "#79747E", dark: "#948E99") }
    static var outlineVariant: Color { dynLightDark(light: "#CAC4D0", dark: "#4A444F") }
    static var error: Color { dynLightDark(light: "#B3261E", dark: "#F2B8B5") }

    // MARK: 兼容既有调用点的别名

    static var bg: Color { surface }
    static var bgElevated: Color { surfaceContainer }
    static var card: Color { surfaceLow }
    static var cardHover: Color { surfaceHigh }
    static var text: Color { onSurface }
    static var textSecondary: Color { onSurfaceVariant }
    static var textTertiary: Color { outline }
    static var accent: Color { primary }
    static var accentDim: Color { primaryContainer }
    static var onAccent: Color { onPrimary }
    static var danger: Color { error }
    static var success: Color { dynLightDark(light: "#386A20", dark: "#8FD07A") }
    static var stroke: Color { outlineVariant.opacity(0.55) }
    static var strokeStrong: Color { outlineVariant }

    // MARK: 形状

    static let corner: CGFloat = 16
    static let cornerSmall: CGFloat = 12
    static let cornerTiny: CGFloat = 8
    static let cornerLarge: CGFloat = 28

    // MARK: - 颜色解析

    /// 主色相关：浅色取 `light`，深色取 `dark`
    private static func dyn(_ light: @escaping (AccentPreset) -> String,
                            dark: @escaping (AccentPreset) -> String) -> Color {
        Color(uiColor: UIColor { trait in
            let a = ThemeState.accent
            let hex = trait.userInterfaceStyle == .dark ? dark(a) : light(a)
            return UIColor(Color(hex: hex))
        })
    }

    private static func dynLightDark(light: String, dark: String) -> Color {
        Color(uiColor: UIColor { trait in
            UIColor(Color(hex: trait.userInterfaceStyle == .dark ? dark : light))
        })
    }
}

extension View {
    func cardBackground(_ radius: CGFloat = Theme.corner) -> some View {
        self.background(
            RoundedRectangle(cornerRadius: radius, style: .continuous)
                .fill(Theme.surfaceLow)
        )
        .overlay(
            RoundedRectangle(cornerRadius: radius, style: .continuous)
                .strokeBorder(Theme.stroke, lineWidth: 1)
        )
    }
}

struct PressableStyle: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .scaleEffect(configuration.isPressed ? 0.975 : 1.0)
            .opacity(configuration.isPressed ? 0.9 : 1.0)
            .animation(.easeOut(duration: 0.12), value: configuration.isPressed)
    }
}

extension Int {
    static func timeText(_ seconds: Double) -> String {
        guard seconds.isFinite, seconds >= 0 else { return "0:00" }
        let total = Int(seconds.rounded(.down))
        let h = total / 3600, m = (total % 3600) / 60, s = total % 60
        if h > 0 { return String(format: "%d:%02d:%02d", h, m, s) }
        return String(format: "%d:%02d", m, s)
    }
}
