import SwiftUI
import UIKit

/// 双语字幕层。用 UILabel + NSAttributedString 的描边属性自绘，
/// 而不是叠两个 SwiftUI Text —— 只有 NSAttributedString 能给出真正的轮廓描边。
struct SubtitleOverlay: UIViewRepresentable {
    let cue: SubtitleCue?
    let style: SubtitleStyle

    func makeUIView(context: Context) -> SubtitleOverlayUIView {
        SubtitleOverlayUIView()
    }

    func updateUIView(_ view: SubtitleOverlayUIView, context: Context) {
        view.apply(cue: cue, style: style)
    }
}

final class SubtitleOverlayUIView: UIView {

    private let zhLabel = OutlinedLabel()
    private let jaLabel = OutlinedLabel()
    private let stack = UIStackView()
    private var lastKey: String = ""

    override init(frame: CGRect) {
        super.init(frame: frame)
        isUserInteractionEnabled = false
        backgroundColor = .clear

        for l in [zhLabel, jaLabel] {
            l.numberOfLines = 0
            l.textAlignment = .center
            l.lineBreakMode = .byWordWrapping
            l.layer.shadowColor = UIColor.black.cgColor
            l.layer.shadowOpacity = 0.55
            l.layer.shadowRadius = 6
            l.layer.shadowOffset = CGSize(width: 0, height: 1)
        }
        stack.axis = .vertical
        stack.alignment = .center
        stack.spacing = 6
        stack.translatesAutoresizingMaskIntoConstraints = false
        addSubview(stack)
        stack.addArrangedSubview(zhLabel)
        stack.addArrangedSubview(jaLabel)

        NSLayoutConstraint.activate([
            stack.leadingAnchor.constraint(greaterThanOrEqualTo: leadingAnchor, constant: 40),
            stack.trailingAnchor.constraint(lessThanOrEqualTo: trailingAnchor, constant: -40),
            stack.centerXAnchor.constraint(equalTo: centerXAnchor),
            stack.bottomAnchor.constraint(equalTo: bottomAnchor),
        ])
    }

    required init?(coder: NSCoder) { fatalError("init(coder:) has not been implemented") }

    func apply(cue: SubtitleCue?, style: SubtitleStyle) {
        let key = "\(cue?.id.uuidString ?? "-")|\(style.fontSize)|\(style.mode)|\(style.fillHex)|\(style.strokeHex)|\(style.strokeWidth)"
        guard key != lastKey else { return }
        lastKey = key

        guard let cue else {
            zhLabel.attributedText = nil
            jaLabel.attributedText = nil
            zhLabel.isHidden = true
            jaLabel.isHidden = true
            return
        }

        let zh = cue.zh.trimmingCharacters(in: .whitespaces)
        let ja = cue.ja.trimmingCharacters(in: .whitespaces)

        // 字号相对基准 24 换算，保证「同一套样式参数」在 iPad 上比例一致
        let base = style.fontSize * 1.0
        let fill = UIColor(Color(hex: style.fillHex))
        let stroke = UIColor(Color(hex: style.strokeHex))

        func attr(_ text: String, size: CGFloat, weight: UIFont.Weight) -> NSAttributedString {
            let para = NSMutableParagraphStyle()
            para.alignment = .center
            para.lineSpacing = size * 0.18
            // 不再用 .strokeWidth：它是向内描边，字一粗就会把字形内部吃掉，
            // 看起来就是「字里面出现黑块」。改成 OutlinedLabel 的外描边。
            return NSAttributedString(string: text, attributes: [
                .font: UIFont.systemFont(ofSize: size, weight: weight),
                .foregroundColor: fill,
                .paragraphStyle: para,
            ])
        }

        let outline = max(0, style.strokeWidth) * (base / 24.0)
        for l in [zhLabel, jaLabel] {
            l.outlineColor = stroke
            l.outlineWidth = outline
            l.setNeedsDisplay()
        }

        switch style.mode {
        case .both:
            zhLabel.isHidden = zh.isEmpty
            jaLabel.isHidden = ja.isEmpty
            zhLabel.attributedText = attr(zh, size: base, weight: .semibold)
            jaLabel.attributedText = attr(ja, size: base * 0.82, weight: .regular)
        case .zh:
            zhLabel.isHidden = zh.isEmpty
            jaLabel.isHidden = true
            zhLabel.attributedText = attr(zh, size: base, weight: .semibold)
        case .ja:
            zhLabel.isHidden = true
            jaLabel.isHidden = ja.isEmpty
            jaLabel.attributedText = attr(ja, size: base, weight: .regular)
        }
    }
}


/// 外描边文本：先沿圆周用描边色把文字画一圈，再画正常填充。
/// 用 `.strokeWidth` 做描边是**向内**收的，笔画一多就会把字形内部糊成实心块。
final class OutlinedLabel: UILabel {
    var outlineColor: UIColor = .black
    var outlineWidth: CGFloat = 0

    override func drawText(in rect: CGRect) {
        guard let text = attributedText, outlineWidth > 0 else {
            super.drawText(in: rect)
            return
        }
        let steps = 12
        let strokeText = NSMutableAttributedString(attributedString: text)
        strokeText.addAttribute(.foregroundColor, value: outlineColor,
                                range: NSRange(location: 0, length: text.length))
        for i in 0..<steps {
            let a = CGFloat(i) / CGFloat(steps) * .pi * 2
            strokeText.draw(in: rect.offsetBy(dx: cos(a) * outlineWidth,
                                              dy: sin(a) * outlineWidth))
        }
        text.draw(in: rect)
    }
}
