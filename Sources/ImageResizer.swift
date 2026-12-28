import Foundation
import ImageIO
import CoreServices
import UniformTypeIdentifiers

enum ImageResizer {
    static let maxWidth = 1280
    static let maxHeight = 800

    /// Resizes an image to fit within 1280x800 (preserving aspect ratio, never upscaling,
    /// applying EXIF orientation) and writes it as a high-quality JPEG to a temporary file.
    /// Returns `(tempFileURL, destinationFileName)` or `nil` if the original file should be pushed as-is.
    static func prepareForFrameIfNeeded(sourceURL: URL) -> (url: URL, destName: String)? {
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

        let needsFormatConversion = (ext == "heic" || ext == "heif" || ext == "tif" || ext == "tiff" || ext == "webp")
        let needsResize = (effW > maxWidth || effH > maxHeight)

        guard needsResize || needsFormatConversion else {
            return nil
        }

        // Compute target max pixel dimension so image fits within 1280x800 bounding box
        let targetMaxPixel: Int
        if effW > 0 && effH > 0 {
            let scaleW = Double(maxWidth) / Double(effW)
            let scaleH = Double(maxHeight) / Double(effH)
            let scale = min(1.0, min(scaleW, scaleH))
            let newW = max(1, Int(round(Double(effW) * scale)))
            let newH = max(1, Int(round(Double(effH) * scale)))
            targetMaxPixel = max(newW, newH)
        } else {
            targetMaxPixel = maxWidth
        }

        let thumbOptions: [CFString: Any] = [
            kCGImageSourceCreateThumbnailFromImageAlways: true,
            kCGImageSourceCreateThumbnailWithTransform: true,
            kCGImageSourceShouldCacheImmediately: true,
            kCGImageSourceThumbnailMaxPixelSize: targetMaxPixel
        ]

        guard let cgImage = CGImageSourceCreateThumbnailAtIndex(source, 0, thumbOptions as CFDictionary) else {
            return nil
        }

        let tempDir = FileManager.default.temporaryDirectory
            .appendingPathComponent("FrameCommanderResize", isDirectory: true)
        try? FileManager.default.createDirectory(at: tempDir, withIntermediateDirectories: true)

        let baseName = sourceURL.deletingPathExtension().lastPathComponent
        let destName: String
        if ext == "jpg" || ext == "jpeg" {
            destName = sourceURL.lastPathComponent
        } else {
            destName = baseName + ".jpg"
        }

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
            kCGImageDestinationLossyCompressionQuality: 0.88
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
