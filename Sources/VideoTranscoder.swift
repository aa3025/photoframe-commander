import Foundation

enum VideoTranscodeError: LocalizedError {
    case ffmpegNotFound
    case cancelled
    case failed(String)

    var errorDescription: String? {
        switch self {
        case .ffmpegNotFound:
            return "ffmpeg executable not found."
        case .cancelled:
            return "Video transcoding cancelled."
        case .failed(let msg):
            return "Video transcoding failed: \(msg)"
        }
    }
}

final class VideoTranscoder {
    static let shared = VideoTranscoder()

    private static let savedPathKey = "FrameCommander.ffmpegPath"
    private let lock = NSLock()
    private var activeProcess: Process?

    var savedFFmpegPath: String? {
        get { UserDefaults.standard.string(forKey: Self.savedPathKey) }
        set {
            if let value = newValue, !value.isEmpty {
                UserDefaults.standard.set(value, forKey: Self.savedPathKey)
            } else {
                UserDefaults.standard.removeObject(forKey: Self.savedPathKey)
            }
        }
    }

    func findFFmpegPath() -> String? {
        if let saved = savedFFmpegPath, FileManager.default.isExecutableFile(atPath: saved) {
            return saved
        }
        let candidates = [
            "/opt/local/bin/ffmpeg",
            "/opt/homebrew/bin/ffmpeg",
            "/usr/local/bin/ffmpeg",
            NSHomeDirectory() + "/.local/bin/ffmpeg"
        ]
        for path in candidates {
            if FileManager.default.isExecutableFile(atPath: path) {
                return path
            }
        }
        if let envPath = ProcessInfo.processInfo.environment["PATH"] {
            for dir in envPath.split(separator: ":") {
                let candidate = String(dir) + "/ffmpeg"
                if FileManager.default.isExecutableFile(atPath: candidate) {
                    return candidate
                }
            }
        }
        return nil
    }

    func cancelActiveTranscode() {
        lock.lock()
        let proc = activeProcess
        lock.unlock()
        if let proc = proc, proc.isRunning {
            proc.terminate()
        }
    }

    /// Probes media duration in seconds using sibling `ffprobe` or `ffmpeg -i` stderr output.
    func probeDurationSeconds(sourceURL: URL, ffmpegPath: String) -> Double? {
        let dir = (ffmpegPath as NSString).deletingLastPathComponent
        let ffprobePath = (dir as NSString).appendingPathComponent("ffprobe")

        if FileManager.default.isExecutableFile(atPath: ffprobePath) {
            let p = Process()
            p.executableURL = URL(fileURLWithPath: ffprobePath)
            p.arguments = [
                "-v", "error",
                "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1",
                sourceURL.path
            ]
            let out = Pipe()
            p.standardInput = FileHandle.nullDevice
            p.standardOutput = out
            p.standardError = FileHandle.nullDevice
            if (try? p.run()) != nil {
                let data = out.fileHandleForReading.readDataToEndOfFile()
                p.waitUntilExit()
                if let str = String(data: data, encoding: .utf8)?
                    .trimmingCharacters(in: .whitespacesAndNewlines),
                   let secs = Double(str), secs.isFinite && secs > 0 {
                    return secs
                }
            }
        }

        // Fallback: parse "Duration: HH:MM:SS.xx" from `ffmpeg -i`
        let p = Process()
        p.executableURL = URL(fileURLWithPath: ffmpegPath)
        p.arguments = ["-nostdin", "-hide_banner", "-i", sourceURL.path]
        let err = Pipe()
        p.standardInput = FileHandle.nullDevice
        p.standardOutput = FileHandle.nullDevice
        p.standardError = err
        if (try? p.run()) != nil {
            let data = err.fileHandleForReading.readDataToEndOfFile()
            p.waitUntilExit()
            if let text = String(data: data, encoding: .utf8),
               let range = text.range(of: #"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)"#, options: .regularExpression) {
                let match = String(text[range])
                    .replacingOccurrences(of: "Duration:", with: "")
                    .trimmingCharacters(in: .whitespaces)
                let parts = match.split(separator: ":")
                if parts.count == 3,
                   let h = Double(parts[0]),
                   let m = Double(parts[1]),
                   let s = Double(parts[2]) {
                    let total = h * 3600 + m * 60 + s
                    if total > 0 { return total }
                }
            }
        }

        return nil
    }

    /// Transcodes any video into a PF1001-compatible H.264 (Main@3.1, yuv420p, max 1280x800) + AAC MP4
    /// in a temporary file, reporting live progress (0.0...1.0) via `onProgress`.
    func transcodeForFrame(
        sourceURL: URL,
        ffmpegPath: String,
        isCancelled: @escaping () -> Bool,
        onProgress: @escaping (Double) -> Void
    ) throws -> (url: URL, destName: String) {
        guard FileManager.default.isExecutableFile(atPath: ffmpegPath) else {
            throw VideoTranscodeError.ffmpegNotFound
        }

        let totalDuration = probeDurationSeconds(sourceURL: sourceURL, ffmpegPath: ffmpegPath)

        let tempDir = FileManager.default.temporaryDirectory
            .appendingPathComponent("FrameCommanderTranscode", isDirectory: true)
        try FileManager.default.createDirectory(at: tempDir, withIntermediateDirectories: true)

        let baseName = sourceURL.deletingPathExtension().lastPathComponent
        let destName = baseName + ".mp4"
        let tempURL = tempDir.appendingPathComponent("\(UUID().uuidString)_\(destName)")

        let process = Process()
        process.executableURL = URL(fileURLWithPath: ffmpegPath)
        process.arguments = [
            "-nostdin",
            "-y",
            "-hide_banner",
            "-loglevel", "error",
            "-i", sourceURL.path,
            "-vf", "scale='min(1280,iw)':'min(800,ih)':force_original_aspect_ratio=decrease,scale=trunc(iw/2)*2:trunc(ih/2)*2",
            "-c:v", "libx264",
            "-profile:v", "main",
            "-level", "3.1",
            "-pix_fmt", "yuv420p",
            "-preset", "fast",
            "-crf", "23",
            "-c:a", "aac",
            "-b:a", "128k",
            "-ac", "2",
            "-movflags", "+faststart",
            "-progress", "pipe:1",
            "-nostats",
            tempURL.path
        ]

        let outPipe = Pipe()
        let errPipe = Pipe()
        process.standardInput = FileHandle.nullDevice
        process.standardOutput = outPipe
        process.standardError = errPipe

        // Drain stderr concurrently so pipe never blocks
        var errData = Data()
        let errGroup = DispatchGroup()
        errGroup.enter()
        DispatchQueue.global(qos: .userInitiated).async {
            errData = errPipe.fileHandleForReading.readDataToEndOfFile()
            errGroup.leave()
        }

        lock.lock()
        activeProcess = process
        lock.unlock()

        defer {
            lock.lock()
            if activeProcess === process {
                activeProcess = nil
            }
            lock.unlock()
        }

        try process.run()

        // Stream `-progress pipe:1` lines in real time
        let outHandle = outPipe.fileHandleForReading
        var buffer = ""
        while true {
            let chunk = outHandle.availableData
            if chunk.isEmpty { break }
            if let str = String(data: chunk, encoding: .utf8) {
                buffer += str
                while let newlineIdx = buffer.firstIndex(of: "\n") {
                    let line = String(buffer[..<newlineIdx]).trimmingCharacters(in: .whitespacesAndNewlines)
                    buffer = String(buffer[buffer.index(after: newlineIdx)...])

                    if line.hasPrefix("out_time_us=") || line.hasPrefix("out_time_ms=") {
                        let valStr = line.split(separator: "=", maxSplits: 1).last.map(String.init) ?? ""
                        if let micros = Double(valStr), micros >= 0, let total = totalDuration, total > 0 {
                            let secs = micros / 1_000_000.0
                            let pct = min(0.99, max(0.0, secs / total))
                            onProgress(pct)
                        }
                    } else if line == "progress=end" {
                        onProgress(1.0)
                    }
                }
            }
            if isCancelled() {
                process.terminate()
                break
            }
        }

        process.waitUntilExit()
        errGroup.wait()

        if isCancelled() {
            try? FileManager.default.removeItem(at: tempURL)
            throw VideoTranscodeError.cancelled
        }

        guard process.terminationStatus == 0 else {
            try? FileManager.default.removeItem(at: tempURL)
            let errText = String(data: errData, encoding: .utf8)?
                .trimmingCharacters(in: .whitespacesAndNewlines) ?? "exit code \(process.terminationStatus)"
            throw VideoTranscodeError.failed(errText)
        }

        onProgress(1.0)
        return (tempURL, destName)
    }
}
