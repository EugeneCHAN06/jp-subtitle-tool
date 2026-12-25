import SwiftUI
import UIKit

/// 播放器手势层。
///
/// 为什么用 UIKit 而不是 SwiftUI 的 DragGesture：
/// 触控板（iPad + Magic Keyboard）的双指滑动产生的是 **scroll 事件**，
/// SwiftUI 手势收不到；`UIPanGestureRecognizer.allowedScrollTypesMask` 才能同时接住
/// 手指拖动与触控板滚动。这是「对触控板优化」的关键。
struct PlayerGestureLayer: UIViewRepresentable {

    var onSingleTap: () -> Void
    var onDoubleTap: () -> Void
    var onTripleTap: () -> Void
    var onPanBegan: (CGPoint, CGSize) -> Void     // 位置, 容器尺寸
    var onPanChanged: (CGSize, CGPoint, CGSize) -> Void  // 位移, 位置, 容器尺寸
    var onPanEnded: () -> Void

    func makeUIView(context: Context) -> UIView {
        let v = UIView()
        v.backgroundColor = .clear
        v.isMultipleTouchEnabled = false

        let pan = UIPanGestureRecognizer(target: context.coordinator,
                                         action: #selector(Coordinator.pan(_:)))
        pan.allowedScrollTypesMask = .all        // 手指 + 触控板滚动
        pan.maximumNumberOfTouches = 2
        pan.delegate = context.coordinator
        v.addGestureRecognizer(pan)

        let single = UITapGestureRecognizer(target: context.coordinator,
                                            action: #selector(Coordinator.single(_:)))
        let double = UITapGestureRecognizer(target: context.coordinator,
                                            action: #selector(Coordinator.double(_:)))
        double.numberOfTapsRequired = 2
        let triple = UITapGestureRecognizer(target: context.coordinator,
                                            action: #selector(Coordinator.triple(_:)))
        triple.numberOfTapsRequired = 3

        single.require(toFail: double)
        double.require(toFail: triple)
        for g in [single, double, triple] {
            g.delegate = context.coordinator
            v.addGestureRecognizer(g)
        }
        return v
    }

    func updateUIView(_ uiView: UIView, context: Context) {
        context.coordinator.parent = self
    }

    func makeCoordinator() -> Coordinator { Coordinator(parent: self) }

    final class Coordinator: NSObject, UIGestureRecognizerDelegate {
        var parent: PlayerGestureLayer
        private var began = false

        init(parent: PlayerGestureLayer) { self.parent = parent }

        @objc func single(_ g: UITapGestureRecognizer) { parent.onSingleTap() }
        @objc func double(_ g: UITapGestureRecognizer) { parent.onDoubleTap() }
        @objc func triple(_ g: UITapGestureRecognizer) { parent.onTripleTap() }

        @objc func pan(_ g: UIPanGestureRecognizer) {
            guard let view = g.view else { return }
            let size = view.bounds.size
            let loc = g.location(in: view)
            switch g.state {
            case .began:
                began = true
                parent.onPanBegan(loc, size)
            case .changed:
                guard began else { return }
                let t = g.translation(in: view)
                parent.onPanChanged(CGSize(width: t.x, height: t.y), loc, size)
            case .ended, .cancelled, .failed:
                guard began else { return }
                began = false
                parent.onPanEnded()
            default:
                break
            }
        }

        /// 允许 pan / tap 与其它手势共存（例如按钮点击）
        func gestureRecognizer(_ g: UIGestureRecognizer,
                               shouldRecognizeSimultaneouslyWith other: UIGestureRecognizer) -> Bool {
            false
        }

        func gestureRecognizer(_ g: UIGestureRecognizer,
                               shouldReceive touch: UITouch) -> Bool {
            // 点在按钮上时让按钮自己处理
            var v: UIView? = touch.view
            while let cur = v {
                if cur is UIControl { return false }
                v = cur.superview
            }
            return true
        }
    }
}
