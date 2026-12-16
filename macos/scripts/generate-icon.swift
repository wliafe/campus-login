#!/usr/bin/env swift
import AppKit
import CoreGraphics
import Foundation

// Renders a macOS Big Sur+ continuous squircle campus-network globe + verified checkmark icon.
func makeSquirclePath(center: CGPoint, halfSize: CGFloat, exponent: CGFloat = 4.6, steps: Int = 256) -> CGPath {
    let path = CGMutablePath()
    for i in 0..<steps {
        let theta = (CGFloat(i) / CGFloat(steps)) * (.pi * 2.0)
        let cosT = cos(theta)
        let sinT = sin(theta)
        let x = center.x + halfSize * (cosT >= 0 ? 1 : -1) * pow(abs(cosT), 2.0 / exponent)
        let y = center.y + halfSize * (sinT >= 0 ? 1 : -1) * pow(abs(sinT), 2.0 / exponent)
        if i == 0 {
            path.move(to: CGPoint(x: x, y: y))
        } else {
            path.addLine(to: CGPoint(x: x, y: y))
        }
    }
    path.closeSubpath()
    return path
}

func renderIconImage(pixelSize: Int) -> Data? {
    let size = CGFloat(pixelSize)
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
    ) else {
        return nil
    }
    rep.size = NSSize(width: size, height: size)

    guard let nsCtx = NSGraphicsContext(bitmapImageRep: rep) else {
        return nil
    }
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.current = nsCtx
    let cg = nsCtx.cgContext
    cg.setAllowsAntialiasing(true)
    cg.setShouldAntialias(true)
    cg.interpolationQuality = .high

    // Work on a normalized 1024x1024 canvas (bottom-left origin).
    let scale = size / 1024.0
    cg.scaleBy(x: scale, y: scale)

    let colorSpace = CGColorSpaceCreateDeviceRGB()
    let squircle = makeSquirclePath(center: CGPoint(x: 512, y: 512), halfSize: 412)

    // 1. Squircle drop shadow
    cg.saveGState()
    cg.setShadow(
        offset: CGSize(width: 0, height: -16 * scale),
        blur: 24 * scale,
        color: CGColor(red: 0, green: 0.04, blue: 0.14, alpha: 0.30)
    )
    cg.addPath(squircle)
    cg.setFillColor(CGColor(red: 0.05, green: 0.14, blue: 0.35, alpha: 1.0))
    cg.fillPath()
    cg.restoreGState()

    // 2. Clipped diagonal gradient + top-left glass highlight
    cg.saveGState()
    cg.addPath(squircle)
    cg.clip()

    let bgColors = [
        CGColor(red: 0.043, green: 0.122, blue: 0.302, alpha: 1.0), // #0B1F4D
        CGColor(red: 0.114, green: 0.306, blue: 0.847, alpha: 1.0), // #1D4ED8
        CGColor(red: 0.024, green: 0.714, blue: 0.831, alpha: 1.0)  // #06B6D4
    ] as CFArray
    if let bgGradient = CGGradient(colorsSpace: colorSpace, colors: bgColors, locations: [0.0, 0.52, 1.0]) {
        cg.drawLinearGradient(
            bgGradient,
            start: CGPoint(x: 160, y: 920),
            end: CGPoint(x: 880, y: 110),
            options: [.drawsBeforeStartLocation, .drawsAfterEndLocation]
        )
    }

    let glowColors = [
        CGColor(red: 0.56, green: 0.87, blue: 1.0, alpha: 0.28),
        CGColor(red: 0.56, green: 0.87, blue: 1.0, alpha: 0.0)
    ] as CFArray
    if let glowGradient = CGGradient(colorsSpace: colorSpace, colors: glowColors, locations: [0.0, 1.0]) {
        cg.drawRadialGradient(
            glowGradient,
            startCenter: CGPoint(x: 320, y: 760),
            startRadius: 0,
            endCenter: CGPoint(x: 320, y: 760),
            endRadius: 460,
            options: []
        )
    }

    // Subtle inner specular border
    cg.addPath(squircle)
    cg.setStrokeColor(CGColor(red: 1, green: 1, blue: 1, alpha: 0.28))
    cg.setLineWidth(8)
    cg.strokePath()
    cg.restoreGState()

    // 3. Network Globe inside a transparency layer so badge halo punches out cleanly
    let globeCenter = CGPoint(x: 494, y: 526)
    let globeRadius: CGFloat = 236
    let strokeWidth: CGFloat = pixelSize <= 32 ? 48 : 34
    let badgeCenter = CGPoint(x: 700, y: 318)
    let badgeRadius: CGFloat = 132

    cg.saveGState()
    cg.setShadow(
        offset: CGSize(width: 0, height: -8 * scale),
        blur: 16 * scale,
        color: CGColor(red: 0.02, green: 0.08, blue: 0.22, alpha: 0.28)
    )
    cg.beginTransparencyLayer(auxiliaryInfo: nil)

    cg.saveGState()
    cg.setStrokeColor(CGColor(red: 1, green: 1, blue: 1, alpha: 1.0))
    cg.setLineWidth(strokeWidth)
    cg.setLineCap(.round)
    cg.setLineJoin(.round)

    // Clip interior lines to the outer circle, then draw outer ring cleanly on top
    cg.saveGState()
    cg.addEllipse(in: CGRect(
        x: globeCenter.x - globeRadius,
        y: globeCenter.y - globeRadius,
        width: globeRadius * 2,
        height: globeRadius * 2
    ))
    cg.clip()

    // Central meridian ellipse
    cg.strokeEllipse(in: CGRect(
        x: globeCenter.x - globeRadius * 0.48,
        y: globeCenter.y - globeRadius,
        width: globeRadius * 0.96,
        height: globeRadius * 2
    ))

    // Equator line
    cg.move(to: CGPoint(x: globeCenter.x - globeRadius, y: globeCenter.y))
    cg.addLine(to: CGPoint(x: globeCenter.x + globeRadius, y: globeCenter.y))
    cg.strokePath()

    // Upper & lower latitude arcs
    for sign: CGFloat in [1, -1] {
        let latY = globeCenter.y + sign * globeRadius * 0.44
        let halfSpan = globeRadius * 0.92
        let curveOffset = sign * globeRadius * 0.14
        cg.move(to: CGPoint(x: globeCenter.x - halfSpan, y: latY))
        cg.addQuadCurve(
            to: CGPoint(x: globeCenter.x + halfSpan, y: latY),
            control: CGPoint(x: globeCenter.x, y: latY - curveOffset)
        )
        cg.strokePath()
    }
    cg.restoreGState()

    // Outer circle
    cg.strokeEllipse(in: CGRect(
        x: globeCenter.x - globeRadius,
        y: globeCenter.y - globeRadius,
        width: globeRadius * 2,
        height: globeRadius * 2
    ))
    cg.restoreGState()

    // Clear gap ring around the verified badge
    cg.saveGState()
    cg.setBlendMode(.clear)
    let cutoutRadius = badgeRadius + 24
    cg.fillEllipse(in: CGRect(
        x: badgeCenter.x - cutoutRadius,
        y: badgeCenter.y - cutoutRadius,
        width: cutoutRadius * 2,
        height: cutoutRadius * 2
    ))
    cg.restoreGState()

    cg.endTransparencyLayer()
    cg.restoreGState()

    // 4. Emerald-Green Verified Checkmark Badge
    let badgeRect = CGRect(
        x: badgeCenter.x - badgeRadius,
        y: badgeCenter.y - badgeRadius,
        width: badgeRadius * 2,
        height: badgeRadius * 2
    )

    cg.saveGState()
    cg.setShadow(
        offset: CGSize(width: 0, height: -8 * scale),
        blur: 16 * scale,
        color: CGColor(red: 0.01, green: 0.15, blue: 0.10, alpha: 0.32)
    )
    cg.addEllipse(in: badgeRect)
    cg.setFillColor(CGColor(red: 0.020, green: 0.588, blue: 0.412, alpha: 1.0))
    cg.fillPath()
    cg.restoreGState()

    cg.saveGState()
    cg.addEllipse(in: badgeRect)
    cg.clip()
    let badgeColors = [
        CGColor(red: 0.204, green: 0.827, blue: 0.471, alpha: 1.0), // #34D378
        CGColor(red: 0.020, green: 0.588, blue: 0.412, alpha: 1.0)  // #059669
    ] as CFArray
    if let badgeGradient = CGGradient(colorsSpace: colorSpace, colors: badgeColors, locations: [0.0, 1.0]) {
        cg.drawLinearGradient(
            badgeGradient,
            start: CGPoint(x: badgeCenter.x - badgeRadius * 0.6, y: badgeCenter.y + badgeRadius),
            end: CGPoint(x: badgeCenter.x + badgeRadius * 0.6, y: badgeCenter.y - badgeRadius),
            options: [.drawsBeforeStartLocation, .drawsAfterEndLocation]
        )
    }
    cg.addEllipse(in: badgeRect)
    cg.setStrokeColor(CGColor(red: 1, green: 1, blue: 1, alpha: 0.35))
    cg.setLineWidth(6)
    cg.strokePath()
    cg.restoreGState()

    // Crisp white checkmark inside badge
    cg.saveGState()
    cg.setStrokeColor(CGColor(red: 1, green: 1, blue: 1, alpha: 1.0))
    cg.setLineWidth(pixelSize <= 32 ? 42 : 34)
    cg.setLineCap(.round)
    cg.setLineJoin(.round)
    cg.move(to: CGPoint(x: badgeCenter.x - 54, y: badgeCenter.y + 4))
    cg.addLine(to: CGPoint(x: badgeCenter.x - 14, y: badgeCenter.y - 38))
    cg.addLine(to: CGPoint(x: badgeCenter.x + 56, y: badgeCenter.y + 42))
    cg.strokePath()
    cg.restoreGState()

    NSGraphicsContext.restoreGraphicsState()
    return rep.representation(using: .png, properties: [:])
}

// Parse CLI arguments: [--output <icns>] [--preview <png>]
let args = CommandLine.arguments
let macosRoot = URL(fileURLWithPath: #filePath)
    .standardizedFileURL
    .deletingLastPathComponent()
    .deletingLastPathComponent()
var outputPath = macosRoot.appendingPathComponent("Resources/AppIcon.icns").path
var previewPath: String?

var index = 1
while index < args.count {
    switch args[index] {
    case "--output":
        if index + 1 < args.count {
            outputPath = args[index + 1]
            index += 2
        } else {
            fputs("Missing argument for --output\n", stderr)
            exit(1)
        }
    case "--preview":
        if index + 1 < args.count {
            previewPath = args[index + 1]
            index += 2
        } else {
            fputs("Missing argument for --preview\n", stderr)
            exit(1)
        }
    default:
        index += 1
    }
}

let fm = FileManager.default
let tempRoot = fm.temporaryDirectory.appendingPathComponent("campus-login-icon-\(UUID().uuidString)")
let iconsetDir = tempRoot.appendingPathComponent("AppIcon.iconset")
try fm.createDirectory(at: iconsetDir, withIntermediateDirectories: true)
defer { try? fm.removeItem(at: tempRoot) }

let entries: [(name: String, pixels: Int)] = [
    ("icon_16x16.png", 16),
    ("icon_16x16@2x.png", 32),
    ("icon_32x32.png", 32),
    ("icon_32x32@2x.png", 64),
    ("icon_128x128.png", 128),
    ("icon_128x128@2x.png", 256),
    ("icon_256x256.png", 256),
    ("icon_256x256@2x.png", 512),
    ("icon_512x512.png", 512),
    ("icon_512x512@2x.png", 1024)
]

for entry in entries {
    guard let data = renderIconImage(pixelSize: entry.pixels) else {
        fputs("Failed to render \(entry.name)\n", stderr)
        exit(1)
    }
    try data.write(to: iconsetDir.appendingPathComponent(entry.name))
}

if let previewPath {
    let previewURL = URL(fileURLWithPath: previewPath)
    try fm.createDirectory(at: previewURL.deletingLastPathComponent(), withIntermediateDirectories: true)
    if let data = renderIconImage(pixelSize: 512) {
        try data.write(to: previewURL)
    }
}

let outputURL = URL(fileURLWithPath: outputPath)
try fm.createDirectory(at: outputURL.deletingLastPathComponent(), withIntermediateDirectories: true)
if fm.fileExists(atPath: outputURL.path) {
    try fm.removeItem(at: outputURL)
}

let process = Process()
process.executableURL = URL(fileURLWithPath: "/usr/bin/iconutil")
process.arguments = ["-c", "icns", iconsetDir.path, "-o", outputURL.path]
try process.run()
process.waitUntilExit()
guard process.terminationStatus == 0 else {
    fputs("iconutil failed with status \(process.terminationStatus)\n", stderr)
    exit(1)
}
print("Generated \(outputURL.path)")
