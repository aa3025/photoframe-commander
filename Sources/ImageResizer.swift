import Foundation
import CoreGraphics
import CoreImage
import ImageIO
import CoreServices
import UniformTypeIdentifiers

enum ImageResizer {
    static let nativeLongSide = 1280
    static let nativeShortSide = 800
    static let sharpenAmount: Double = 0.35
    static let sharpenRadius: Double = 1.2
    private static let srgbColorSpace = CGColorSpace(name: CGColorSpace.sRGB) ?? CGColorSpaceCreateDeviceRGB()
    private static let ciContext = CIContext(options: [.workingColorSpace: srgbColorSpace])

    /// Optionally center-crops an image to the frame's native 16:10 (landscape) or 10:16 (portrait)
    /// aspect ratio—trimming symmetrically from both sides around the center—and scales it (down or up)
    /// to exact 1280×800 or 800×1280, optionally applies subtle luminance sharpening, applies EXIF
    /// orientation, and writes a high-quality JPEG (95%).
    /// Returns `(tempFileURL, destinationFileName)` or `nil` if no processing is needed.
    static func prepareForFrameIfNeeded(
        sourceURL: URL,
        resize: Bool = true,
        sharpen: Bool = false
    ) -> (url: URL, destName: String)? {
        guard resize || sharpen else { return nil }

        let ext = sourceURL.pathExtension.lowercased()
        guard FileEntry.imageExtensions.contains(ext) else { return nil }

        guard let source = CGImageSourceCreateWithURL(sourceURL as CFURL, nil) else {
            return nil
        }

        let props = CGImageSourceCopyPropertiesAtIndex(source, 0, nil) as? [CFString: Any]
        let rawW = (props?[kCGImagePropertyPixelWidth] as? Int) ?? 0
        let rawH = (props?[kCGImagePropertyPixelHeight] as? Int) ?? 0
        let orientation = (props?[kCGImagePropertyOrientation] as? Int) ?? 1

        // Swap dimensions if rotated 90/270 degrees
        let isRotated = (orientation >= 5 && orientation <= 8)
        let effW = isRotated ? rawH : rawW
        let effH = isRotated ? rawW : rawH
        let longestSide = max(effW, effH)

        let needsFormatConversion = (sourceURL.pathExtension != "jpg")
        let isAlreadyNativeSize = (effW == nativeLongSide && effH == nativeShortSide)
            || (effW == nativeShortSide && effH == nativeLongSide)

        if !sharpen && isAlreadyNativeSize && orientation == 1 && !needsFormatConversion {
            return nil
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
                return nil
            }
            oriented = img
        } else {
            guard let img = CGImageSourceCreateImageAtIndex(source, 0, nil) else {
                return nil
            }
            oriented = img
        }

        let srcW = oriented.width
        let srcH = oriented.height
        guard srcW > 0 && srcH > 0 else { return nil }

        var cgImage: CGImage = oriented

        if resize {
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
                // Wider than target ratio: crop equal amounts from left and right
                cropH = Double(srcH)
                cropW = cropH * targetRatio
                cropX = (Double(srcW) - cropW) / 2.0
                cropY = 0.0
            } else {
                // Taller than target ratio: crop equal amounts from top and bottom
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
                return nil
            }

            // 2. Resize (downscale or upscale) to exact native dimensions (1280×800 or 800×1280)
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
                return nil
            }
            ctx.interpolationQuality = .high
            ctx.draw(cropped, in: CGRect(x: 0, y: 0, width: targetW, height: targetH))

            guard let resizedImage = ctx.makeImage() else {
                return nil
            }
            cgImage = resizedImage
        }

        // 3. Optionally apply subtle luminance sharpening (avoids color fringing)
        if sharpen {
            let ciInput = CIImage(cgImage: cgImage)
            if let filter = CIFilter(name: "CISharpenLuminance") {
                filter.setValue(ciInput, forKey: kCIInputImageKey)
                filter.setValue(sharpenAmount, forKey: kCIInputSharpnessKey)
                filter.setValue(sharpenRadius, forKey: kCIInputRadiusKey)
                if let output = filter.outputImage?.cropped(to: ciInput.extent),
                   let sharpened = ciContext.createCGImage(output, from: ciInput.extent) {
                    cgImage = sharpened
                }
            }
        }

        let tempDir = FileManager.default.temporaryDirectory
            .appendingPathComponent("FrameCommanderResize", isDirectory: true)
        try? FileManager.default.createDirectory(at: tempDir, withIntermediateDirectories: true)

        let baseName = sourceURL.deletingPathExtension().lastPathComponent
        let destName = baseName + ".jpg"

        let tempURL = tempDir.appendingPathComponent("\(UUID().uuidString)_\(destName)")

        guard let dest = CGImageDestinationCreateWithURL(
            tempURL as CFURL,
            UTType.jpeg.identifier as CFString,
            1,
            nil
        ) else {
            return nil
        }

        let destProps: [CFString: Any] = [
            kCGImageDestinationLossyCompressionQuality: 0.95
        ]
        CGImageDestinationAddImage(dest, cgImage, destProps as CFDictionary)

        guard CGImageDestinationFinalize(dest) else {
            try? FileManager.default.removeItem(at: tempURL)
            return nil
        }

        return (tempURL, destName)
    }

    static func imageDimensions(at url: URL) -> (width: Int, height: Int)? {
        guard let source = CGImageSourceCreateWithURL(url as CFURL, nil),
              let props = CGImageSourceCopyPropertiesAtIndex(source, 0, nil) as? [CFString: Any],
              let w = props[kCGImagePropertyPixelWidth] as? Int,
              let h = props[kCGImagePropertyPixelHeight] as? Int else {
            return nil
        }
        let orientation = (props[kCGImagePropertyOrientation] as? Int) ?? 1
        if orientation >= 5 && orientation <= 8 {
            return (h, w)
        }
        return (w, h)
    }
}
