import AppKit
import Foundation

guard CommandLine.arguments.count >= 2 else {
    fputs("Usage: swift make_icon.swift <output_png_path>\n", stderr)
    exit(1)
}
let outPath = CommandLine.arguments[1]
let size = CGSize(width: 1024, height: 1024)

guard let rep = NSBitmapImageRep(
    bitmapDataPlanes: nil,
    pixelsWide: 1024,
    pixelsHigh: 1024,
    bitsPerSample: 8,
    samplesPerPixel: 4,
    hasAlpha: true,
    isPlanar: false,
    colorSpaceName: .deviceRGB,
    bytesPerRow: 0,
    bitsPerPixel: 0
) else {
    exit(1)
}

NSGraphicsContext.saveGraphicsState()
NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
guard let ctx = NSGraphicsContext.current?.cgContext else { exit(1) }

ctx.setAllowsAntialiasing(true)
ctx.setShouldAntialias(true)

// macOS squircle padding (standard ~824px inside 1024px canvas)
let card = CGRect(x: 100, y: 100, width: 824, height: 824)
let bgPath = NSBezierPath(roundedRect: card, xRadius: 185, yRadius: 185)

// Deep obsidian gradient backdrop
NSGraphicsContext.current?.cgContext.saveGState()
bgPath.addClip()
let colors = [
    NSColor(calibratedRed: 0.08, green: 0.09, blue: 0.13, alpha: 1.0).cgColor,
    NSColor(calibratedRed: 0.03, green: 0.035, blue: 0.055, alpha: 1.0).cgColor,
] as CFArray
if let grad = CGGradient(colorsSpace: CGColorSpaceCreateDeviceRGB(), colors: colors, locations: [0.0, 1.0]) {
    ctx.drawLinearGradient(grad, start: CGPoint(x: 512, y: 924), end: CGPoint(x: 512, y: 100), options: [])
}

// Subtle warm ambient glow behind the ticker strip
if let rad = CGGradient(
    colorsSpace: CGColorSpaceCreateDeviceRGB(),
    colors: [
        NSColor(calibratedRed: 1.0, green: 0.78, blue: 0.28, alpha: 0.24).cgColor,
        NSColor(calibratedRed: 1.0, green: 0.72, blue: 0.20, alpha: 0.0).cgColor,
    ] as CFArray,
    locations: [0.0, 1.0]
) {
    ctx.drawRadialGradient(rad, startCenter: CGPoint(x: 512, y: 512), startRadius: 40, endCenter: CGPoint(x: 512, y: 512), endRadius: 420, options: [])
}

// Subtle LED matrix grid lines across background
NSColor(calibratedWhite: 1.0, alpha: 0.035).setStroke()
for i in stride(from: 132, through: 892, by: 36) {
    let hLine = NSBezierPath()
    hLine.move(to: CGPoint(x: 100, y: i))
    hLine.line(to: CGPoint(x: 924, y: i))
    hLine.lineWidth = 1.5
    hLine.stroke()
}
NSGraphicsContext.current?.cgContext.restoreGState()

// Crisp outer metallic/amber rim
NSColor(calibratedRed: 1.0, green: 0.80, blue: 0.34, alpha: 0.55).setStroke()
bgPath.lineWidth = 6
bgPath.stroke()

// Center glowing ticker bar strip
let barRect = CGRect(x: 152, y: 402, width: 720, height: 220)
let barPath = NSBezierPath(roundedRect: barRect, xRadius: 34, yRadius: 34)
NSColor(calibratedRed: 0.04, green: 0.045, blue: 0.065, alpha: 0.96).setFill()
barPath.fill()

ctx.saveGState()
ctx.setShadow(offset: .zero, blur: 28, color: NSColor(calibratedRed: 1.0, green: 0.76, blue: 0.25, alpha: 0.55).cgColor)
NSColor(calibratedRed: 1.0, green: 0.80, blue: 0.32, alpha: 0.92).setStroke()
barPath.lineWidth = 6
barPath.stroke()
ctx.restoreGState()

// Top & bottom miniature status LED rows inside bar
let dotColors: [NSColor] = [
    NSColor(calibratedRed: 0.43, green: 0.95, blue: 1.0, alpha: 1.0),   // Cyan (Antigravity)
    NSColor(calibratedRed: 1.0, green: 0.81, blue: 0.34, alpha: 1.0),   // Amber (Codex)
    NSColor(calibratedRed: 0.38, green: 1.0, blue: 0.68, alpha: 1.0),   // Mint (Claude/Mac)
]

// Left pulsing LIVE pill
let livePill = CGRect(x: 196, y: 472, width: 120, height: 80)
let livePath = NSBezierPath(roundedRect: livePill, xRadius: 18, yRadius: 18)
NSColor(calibratedRed: 1.0, green: 0.76, blue: 0.24, alpha: 0.22).setFill()
livePath.fill()
NSColor(calibratedRed: 1.0, green: 0.80, blue: 0.35, alpha: 0.95).setStroke()
livePath.lineWidth = 4
livePath.stroke()

// Red/Amber live dot inside pill
ctx.saveGState()
ctx.setShadow(offset: .zero, blur: 18, color: NSColor(calibratedRed: 1.0, green: 0.34, blue: 0.48, alpha: 0.95).cgColor)
NSColor(calibratedRed: 1.0, green: 0.42, blue: 0.54, alpha: 1.0).setFill()
NSBezierPath(ovalIn: CGRect(x: 232, y: 488, width: 48, height: 48)).fill()
ctx.restoreGState()

// Glowing LED dot-matrix waveform / ticker blocks to the right
let blockSpecs: [(x: CGFloat, w: CGFloat, color: NSColor)] = [
    (352, 146, dotColors[0]),
    (526, 174, dotColors[1]),
    (728, 106, dotColors[2]),
]
for spec in blockSpecs {
    ctx.saveGState()
    ctx.setShadow(offset: .zero, blur: 20, color: spec.color.withAlphaComponent(0.75).cgColor)
    spec.color.setFill()
    let seg = NSBezierPath(roundedRect: CGRect(x: spec.x, y: 522, width: spec.w, height: 34), xRadius: 10, yRadius: 10)
    seg.fill()
    spec.color.withAlphaComponent(0.55).setFill()
    let sub = NSBezierPath(roundedRect: CGRect(x: spec.x, y: 468, width: spec.w * 0.72, height: 22), xRadius: 8, yRadius: 8)
    sub.fill()
    ctx.restoreGState()
}

// Top & bottom subtle accent bars suggesting multi-monitor / exchange marquee
for (yPos, alpha): (CGFloat, CGFloat) in [(710, 0.35), (286, 0.35)] {
    for i in 0..<9 {
        let dotX = 212 + CGFloat(i) * 72
        let col = dotColors[i % dotColors.count].withAlphaComponent(alpha)
        col.setFill()
        NSBezierPath(ovalIn: CGRect(x: dotX, y: yPos, width: 20, height: 20)).fill()
    }
}

NSGraphicsContext.restoreGraphicsState()

guard let png = rep.representation(using: .png, properties: [:]) else { exit(1) }
try png.write(to: URL(fileURLWithPath: outPath))
print("Icon PNG written: \(outPath)")
