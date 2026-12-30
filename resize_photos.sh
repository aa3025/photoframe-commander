#!/usr/bin/env bash
set -euo pipefail

# Resize & center-crop all images in the current working directory for the PF1001 photo frame:
#   1. Center-crops symmetrically to 16:10 (landscape) or 10:16 (portrait)
#   2. Resizes (downscales or upscales) to exact 1280x800 or 800x1280
#   3. Applies subtle luminance sharpening after resize
#   4. Converts all non-.jpg formats (HEIC, JPEG, PNG, WebP, TIFF, BMP, GIF) to .jpg at 95% quality
#   5. Backs up every modified original into ./originals/ (created if missing, never overwriting existing backups)

TARGET_DIR="${1:-$PWD}"

if [ ! -d "$TARGET_DIR" ]; then
  echo "Error: directory not found: $TARGET_DIR" >&2
  exit 1
fi

/usr/bin/swift - "$TARGET_DIR" <<'SWIFT'
import Foundation
import CoreGraphics
import CoreImage
import ImageIO
import UniformTypeIdentifiers

let nativeLongSide = 1280
let nativeShortSide = 800
let jpegQuality: CGFloat = 0.95
let sharpenAmount: Double = 0.35
let sharpenRadius: Double = 1.2
let srgbColorSpace = CGColorSpace(name: CGColorSpace.sRGB) ?? CGColorSpaceCreateDeviceRGB()
let ciContext = CIContext(options: [.workingColorSpace: srgbColorSpace])
let imageExtensions: Set<String> = [
    "jpg", "jpeg", "png", "gif", "bmp", "webp", "heic", "heif", "tif", "tiff"
]

let fm = FileManager.default
let dirURL = URL(fileURLWithPath: CommandLine.arguments[1], isDirectory: true)
let originalsDir = dirURL.appendingPathComponent("originals", isDirectory: true)

let items: [URL]
do {
    items = try fm.contentsOfDirectory(
        at: dirURL,
        includingPropertiesForKeys: [.isRegularFileKey, .isDirectoryKey],
        options: [.skipsHiddenFiles]
    ).sorted { $0.lastPathComponent.localizedCaseInsensitiveCompare($1.lastPathComponent) == .orderedAscending }
} catch {
    fputs("Error reading directory \(dirURL.path): \(error.localizedDescription)\n", stderr)
    exit(1)
}

func uniqueDestinationURL(in dir: URL, baseName: String, sourceURL: URL) -> URL {
    let candidate = dir.appendingPathComponent(baseName + ".jpg")
    // Allow overwriting in-place if it's the exact same file (e.g. photo.jpg -> photo.jpg or photo.JPG -> photo.jpg)
    if candidate.path.lowercased() == sourceURL.path.lowercased() || !fm.fileExists(atPath: candidate.path) {
        return candidate
    }
    var idx = 1
    while true {
        let alt = dir.appendingPathComponent("\(baseName)_\(idx).jpg")
        if !fm.fileExists(atPath: alt.path) {
            return alt
        }
        idx += 1
    }
}

func backupOriginal(_ fileURL: URL) throws {
    if !fm.fileExists(atPath: originalsDir.path) {
        try fm.createDirectory(at: originalsDir, withIntermediateDirectories: true)
    }
    let backupURL = originalsDir.appendingPathComponent(fileURL.lastPathComponent)
    if !fm.fileExists(atPath: backupURL.path) {
        try fm.copyItem(at: fileURL, to: backupURL)
    }
}

var processed = 0
var skipped = 0
var failed = 0

for fileURL in items {
    let vals = try? fileURL.resourceValues(forKeys: [.isRegularFileKey])
    guard vals?.isRegularFile == true else { continue }

    let rawExt = fileURL.pathExtension
    let ext = rawExt.lowercased()
    guard imageExtensions.contains(ext) else { continue }

    let fileName = fileURL.lastPathComponent
    guard let source = CGImageSourceCreateWithURL(fileURL as CFURL, nil) else {
        fputs("FAIL: \(fileName) (unreadable image)\n", stderr)
        failed += 1
        continue
    }

    let props = CGImageSourceCopyPropertiesAtIndex(source, 0, nil) as? [CFString: Any]
    let rawW = (props?[kCGImagePropertyPixelWidth] as? Int) ?? 0
    let rawH = (props?[kCGImagePropertyPixelHeight] as? Int) ?? 0
    let orientation = (props?[kCGImagePropertyOrientation] as? Int) ?? 1

    let isRotated = (orientation >= 5 && orientation <= 8)
    let effW = isRotated ? rawH : rawW
    let effH = isRotated ? rawW : rawH
    let longestSide = max(effW, effH)

    let needsFormatConversion = (rawExt != "jpg")
    let isAlreadyNativeSize = (effW == nativeLongSide && effH == nativeShortSide)
        || (effW == nativeShortSide && effH == nativeLongSide)

    if isAlreadyNativeSize && orientation == 1 && !needsFormatConversion {
        print("SKIP: \(fileName) (already \(effW)x\(effH) .jpg)")
        skipped += 1
        continue
    }

    // Decode full-resolution upright image with EXIF orientation applied
    let oriented: CGImage
    if longestSide > 0 {
        let decodeOptions: [CFString: Any] = [
            kCGImageSourceCreateThumbnailFromImageAlways: true,
            kCGImageSourceCreateThumbnailWithTransform: true,
            kCGImageSourceShouldCacheImmediately: true,
            kCGImageSourceThumbnailMaxPixelSize: longestSide
        ]
        guard let img = CGImageSourceCreateThumbnailAtIndex(source, 0, decodeOptions as CFDictionary) else {
            fputs("FAIL: \(fileName) (decode failed)\n", stderr)
            failed += 1
            continue
        }
        oriented = img
    } else {
        guard let img = CGImageSourceCreateImageAtIndex(source, 0, nil) else {
            fputs("FAIL: \(fileName) (decode failed)\n", stderr)
            failed += 1
            continue
        }
        oriented = img
    }

    let srcW = oriented.width
    let srcH = oriented.height
    guard srcW > 0 && srcH > 0 else {
        fputs("FAIL: \(fileName) (invalid dimensions)\n", stderr)
        failed += 1
        continue
    }

    // 1. Center-crop symmetrically to 16:10 (landscape) or 10:16 (portrait)
    let isLandscape = srcW >= srcH
    let targetW = isLandscape ? nativeLongSide : nativeShortSide
    let targetH = isLandscape ? nativeShortSide : nativeLongSide
    let targetRatio = Double(targetW) / Double(targetH)
    let srcRatio = Double(srcW) / Double(srcH)

    let cropX: Double
    let cropY: Double
    let cropW: Double
    let cropH: Double

    if srcRatio > targetRatio {
        cropH = Double(srcH)
        cropW = cropH * targetRatio
        cropX = (Double(srcW) - cropW) / 2.0
        cropY = 0.0
    } else {
        cropW = Double(srcW)
        cropH = cropW / targetRatio
        cropX = 0.0
        cropY = (Double(srcH) - cropH) / 2.0
    }

    let rx = max(0.0, min(Double(srcW - 1), round(cropX)))
    let ry = max(0.0, min(Double(srcH - 1), round(cropY)))
    let rw = max(1.0, min(Double(srcW) - rx, round(cropW)))
    let rh = max(1.0, min(Double(srcH) - ry, round(cropH)))
    let cropRect = CGRect(x: rx, y: ry, width: rw, height: rh)

    guard let cropped = oriented.cropping(to: cropRect) else {
        fputs("FAIL: \(fileName) (crop failed)\n", stderr)
        failed += 1
        continue
    }

    // 2. Scale (down or up) to exact native resolution
    let bitmapInfo = CGBitmapInfo.byteOrder32Big.rawValue | CGImageAlphaInfo.noneSkipLast.rawValue
    guard let ctx = CGContext(
        data: nil,
        width: targetW,
        height: targetH,
        bitsPerComponent: 8,
        bytesPerRow: 0,
        space: srgbColorSpace,
        bitmapInfo: bitmapInfo
    ) else {
        fputs("FAIL: \(fileName) (CGContext failed)\n", stderr)
        failed += 1
        continue
    }
    ctx.interpolationQuality = .high
    ctx.draw(cropped, in: CGRect(x: 0, y: 0, width: targetW, height: targetH))

    guard let resizedImage = ctx.makeImage() else {
        fputs("FAIL: \(fileName) (render failed)\n", stderr)
        failed += 1
        continue
    }

    // 2b. Apply subtle luminance sharpening (avoids color fringing)
    var finalImage = resizedImage
    let ciInput = CIImage(cgImage: resizedImage)
    if let filter = CIFilter(name: "CISharpenLuminance") {
        filter.setValue(ciInput, forKey: kCIInputImageKey)
        filter.setValue(sharpenAmount, forKey: kCIInputSharpnessKey)
        filter.setValue(sharpenRadius, forKey: kCIInputRadiusKey)
        if let output = filter.outputImage?.cropped(to: ciInput.extent),
           let sharpened = ciContext.createCGImage(output, from: ciInput.extent) {
            finalImage = sharpened
        }
    }

    // 3. Back up original into ./originals/ before modifying
    do {
        try backupOriginal(fileURL)
    } catch {
        fputs("FAIL: \(fileName) (backup failed: \(error.localizedDescription))\n", stderr)
        failed += 1
        continue
    }

    // 4. Write 95% JPEG atomically to temp file, then replace/rename to <basename>.jpg
    let baseName = fileURL.deletingPathExtension().lastPathComponent
    let destURL = uniqueDestinationURL(in: dirURL, baseName: baseName, sourceURL: fileURL)
    let tempURL = dirURL.appendingPathComponent(".\(UUID().uuidString).tmp.jpg")

    guard let dest = CGImageDestinationCreateWithURL(
        tempURL as CFURL,
        UTType.jpeg.identifier as CFString,
        1,
        nil
    ) else {
        fputs("FAIL: \(fileName) (could not create output file)\n", stderr)
        failed += 1
        continue
    }

    let destProps: [CFString: Any] = [
        kCGImageDestinationLossyCompressionQuality: jpegQuality
    ]
    CGImageDestinationAddImage(dest, finalImage, destProps as CFDictionary)

    guard CGImageDestinationFinalize(dest) else {
        try? fm.removeItem(at: tempURL)
        fputs("FAIL: \(fileName) (JPEG write failed)\n", stderr)
        failed += 1
        continue
    }

    do {
        // Remove source file (already backed up in ./originals/) and move temp file into place
        try fm.removeItem(at: fileURL)
        try fm.moveItem(at: tempURL, to: destURL)
        print("OK: \(fileName) (\(srcW)x\(srcH)) -> \(destURL.lastPathComponent) (\(targetW)x\(targetH))")
        processed += 1
    } catch {
        try? fm.removeItem(at: tempURL)
        fputs("FAIL: \(fileName) (replace failed: \(error.localizedDescription))\n", stderr)
        failed += 1
    }
}

print("Done: \(processed) resized/converted, \(skipped) skipped, \(failed) failed.")
if processed > 0 {
    print("Originals backed up in: \(originalsDir.path)")
}
if failed > 0 {
    exit(1)
}
SWIFT
