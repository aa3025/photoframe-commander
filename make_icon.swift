import Cocoa

let outDir = CommandLine.arguments[1]
let fm = FileManager.default
try fm.createDirectory(atPath: outDir, withIntermediateDirectories: true)

let sizes: [(Int, String)] = [
    (16, "icon_16x16.png"),
    (32, "icon_16x16@2x.png"),
    (32, "icon_32x32.png"),
    (64, "icon_32x32@2x.png"),
    (128, "icon_128x128.png"),
    (256, "icon_128x128@2x.png"),
    (256, "icon_256x256.png"),
    (512, "icon_256x256@2x.png"),
    (512, "icon_512x512.png"),
    (1024, "icon_512x512@2x.png")
]

func drawIcon(pixelSize: Int) -> Data? {
    let s = CGFloat(pixelSize)
    guard let rep = NSBitmapImageRep(
        bitmapDataPlanes: nil,
        pixelsWide: pixelSize,
        pixelsHigh: pixelSize,
        bitsPerSample: 8,
        samplesPerPixel: 4,
        hasAlpha: true,
        isPlanar: false,
        colorSpaceName: .deviceRGB,
        bytesPerRow: 0,
        bitsPerPixel: 0
    ) else { return nil }

    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)

    let rect = NSRect(x: s * 0.08, y: s * 0.08, width: s * 0.84, height: s * 0.84)
    let bgPath = NSBezierPath(roundedRect: rect, xRadius: s * 0.18, yRadius: s * 0.18)

    let grad = NSGradient(
        starting: NSColor(calibratedRed: 0.14, green: 0.36, blue: 0.78, alpha: 1.0),
        ending: NSColor(calibratedRed: 0.07, green: 0.17, blue: 0.42, alpha: 1.0)
    )
    grad?.draw(in: bgPath, angle: -90)

    // Two Total-Commander panes
    let paneY = s * 0.22
    let paneH = s * 0.56
    let paneW = s * 0.31
    let leftPane = NSRect(x: s * 0.16, y: paneY, width: paneW, height: paneH)
    let rightPane = NSRect(x: s * 0.53, y: paneY, width: paneW, height: paneH)

    NSColor.white.withAlphaComponent(0.92).setFill()
    NSBezierPath(roundedRect: leftPane, xRadius: s * 0.04, yRadius: s * 0.04).fill()
    NSBezierPath(roundedRect: rightPane, xRadius: s * 0.04, yRadius: s * 0.04).fill()

    // Left pane: file list lines
    NSColor(calibratedRed: 0.20, green: 0.45, blue: 0.85, alpha: 0.75).setFill()
    for i in 0..<5 {
        let ly = leftPane.maxY - s * 0.11 - CGFloat(i) * s * 0.095
        let lineRect = NSRect(x: leftPane.minX + s * 0.045, y: ly, width: paneW - s * 0.09, height: s * 0.045)
        NSBezierPath(roundedRect: lineRect, xRadius: s * 0.015, yRadius: s * 0.015).fill()
    }

    // Right pane: photo landscape inside frame
    let photoRect = rightPane.insetBy(dx: s * 0.035, dy: s * 0.05)
    let skyGrad = NSGradient(
        starting: NSColor(calibratedRed: 0.35, green: 0.72, blue: 0.98, alpha: 1.0),
        ending: NSColor(calibratedRed: 0.72, green: 0.89, blue: 1.0, alpha: 1.0)
    )
    skyGrad?.draw(in: NSBezierPath(roundedRect: photoRect, xRadius: s * 0.02, yRadius: s * 0.02), angle: -90)

    // Sun
    NSColor(calibratedRed: 1.0, green: 0.82, blue: 0.25, alpha: 1.0).setFill()
    let sunSize = s * 0.08
    let sunRect = NSRect(x: photoRect.maxX - sunSize * 1.4, y: photoRect.maxY - sunSize * 1.4, width: sunSize, height: sunSize)
    NSBezierPath(ovalIn: sunRect).fill()

    // Mountains
    let mtn = NSBezierPath()
    mtn.move(to: NSPoint(x: photoRect.minX, y: photoRect.minY))
    mtn.line(to: NSPoint(x: photoRect.minX + photoRect.width * 0.35, y: photoRect.minY + photoRect.height * 0.55))
    mtn.line(to: NSPoint(x: photoRect.minX + photoRect.width * 0.65, y: photoRect.minY + photoRect.height * 0.28))
    mtn.line(to: NSPoint(x: photoRect.minX + photoRect.width * 0.82, y: photoRect.minY + photoRect.height * 0.45))
    mtn.line(to: NSPoint(x: photoRect.maxX, y: photoRect.minY))
    mtn.close()
    NSColor(calibratedRed: 0.16, green: 0.58, blue: 0.38, alpha: 1.0).setFill()
    mtn.fill()

    // Subtle border
    NSColor.white.withAlphaComponent(0.25).setStroke()
    bgPath.lineWidth = max(1, s * 0.015)
    bgPath.stroke()

    NSGraphicsContext.restoreGraphicsState()
    return rep.representation(using: .png, properties: [:])
}

for (px, filename) in sizes {
    if let data = drawIcon(pixelSize: px) {
        try data.write(to: URL(fileURLWithPath: outDir + "/" + filename))
    }
}
