import Foundation
import Darwin

enum ADBError: LocalizedError {
    case adbNotFound
    case noDeviceConnected
    case timedOut
    case commandFailed(String)

    var errorDescription: String? {
        switch self {
        case .adbNotFound:
            return "Could not find `adb`. Please install android-platform-tools (e.g. via MacPorts or Homebrew)."
        case .noDeviceConnected:
            return "No Android photo frame connected over USB."
        case .timedOut:
            return "ADB command timed out."
        case .commandFailed(let msg):
            return msg.isEmpty ? "ADB command failed." : msg
        }
    }
}

struct CommandResult {
    let status: Int32
    let stdout: String
    let stderr: String
}

enum PushFileEvent {
    case preparing(fileName: String, action: String, subFraction: Double?)
    case uploading(fileName: String)
    case finished(fileName: String)
}

final class ADBClient {
    static let shared = ADBClient()

    private static let lastWifiHostKey = "FrameCommander.lastWifiHost"
    private let previewCacheDir: URL

    var lastWifiHost: String? {
        get { UserDefaults.standard.string(forKey: Self.lastWifiHostKey) }
        set {
            if let v = newValue, !v.isEmpty {
                UserDefaults.standard.set(v, forKey: Self.lastWifiHostKey)
            } else {
                UserDefaults.standard.removeObject(forKey: Self.lastWifiHostKey)
            }
        }
    }

    init() {
        previewCacheDir = FileManager.default.temporaryDirectory
            .appendingPathComponent("FrameCommanderPreviewCache", isDirectory: true)
        try? FileManager.default.createDirectory(at: previewCacheDir, withIntermediateDirectories: true)
    }

    func findADBPath() -> String? {
        let candidates = [
            "/opt/local/bin/adb",
            "/opt/homebrew/bin/adb",
            "/usr/local/bin/adb",
            NSHomeDirectory() + "/Library/Android/sdk/platform-tools/adb",
            NSHomeDirectory() + "/.local/bin/adb"
        ]
        for path in candidates {
            if FileManager.default.isExecutableFile(atPath: path) {
                return path
            }
        }
        if let envPath = ProcessInfo.processInfo.environment["PATH"] {
            for dir in envPath.split(separator: ":") {
                let candidate = String(dir) + "/adb"
                if FileManager.default.isExecutableFile(atPath: candidate) {
                    return candidate
                }
            }
        }
        return nil
    }

    func runADB(_ arguments: [String], serial: String? = nil, timeout: TimeInterval? = nil) throws -> CommandResult {
        guard let adbPath = findADBPath() else {
            throw ADBError.adbNotFound
        }

        let process = Process()
        process.executableURL = URL(fileURLWithPath: adbPath)
        var fullArgs: [String] = []
        if let serial = serial {
            fullArgs += ["-s", serial]
        }
        fullArgs += arguments
        process.arguments = fullArgs

        let outPipe = Pipe()
        let errPipe = Pipe()
        process.standardOutput = outPipe
        process.standardError = errPipe

        // Drain stdout and stderr concurrently to avoid pipe buffer deadlocks
        var outData = Data()
        var errData = Data()
        let group = DispatchGroup()

        group.enter()
        DispatchQueue.global(qos: .userInitiated).async {
            outData = outPipe.fileHandleForReading.readDataToEndOfFile()
            group.leave()
        }

        group.enter()
        DispatchQueue.global(qos: .userInitiated).async {
            errData = errPipe.fileHandleForReading.readDataToEndOfFile()
            group.leave()
        }

        try process.run()

        if let timeout = timeout {
            let exitSem = DispatchSemaphore(value: 0)
            DispatchQueue.global(qos: .userInitiated).async {
                process.waitUntilExit()
                exitSem.signal()
            }
            if exitSem.wait(timeout: .now() + timeout) == .timedOut {
                process.terminate()
                _ = exitSem.wait(timeout: .now() + 1.0)
                throw ADBError.timedOut
            }
        } else {
            process.waitUntilExit()
        }
        group.wait()

        let stdout = String(data: outData, encoding: .utf8) ?? ""
        let stderr = String(data: errData, encoding: .utf8) ?? ""
        return CommandResult(status: process.terminationStatus, stdout: stdout, stderr: stderr)
    }

    func detectDevice() throws -> DeviceInfo? {
        let res = try runADB(["devices", "-l"], timeout: 5.0)
        let lines = res.stdout
            .replacingOccurrences(of: "\r", with: "")
            .components(separatedBy: "\n")

        var candidates: [(serial: String, model: String, product: String)] = []
        for line in lines {
            let trimmed = line.trimmingCharacters(in: .whitespaces)
            if trimmed.isEmpty || trimmed.hasPrefix("List of devices") || trimmed.hasPrefix("*") {
                continue
            }
            let parts = trimmed.split(whereSeparator: { $0.isWhitespace })
            guard parts.count >= 2 else { continue }
            let serial = String(parts[0])
            let state = String(parts[1])

            if state == "offline" && serial.contains(":") {
                _ = try? runADB(["disconnect", serial], timeout: 3.0)
                continue
            }
            guard state == "device" else { continue }

            var model = "Android Frame"
            var product = ""
            for token in parts.dropFirst(2) {
                if token.hasPrefix("model:") {
                    model = String(token.dropFirst("model:".count))
                } else if token.hasPrefix("product:") {
                    product = String(token.dropFirst("product:".count))
                }
            }
            candidates.append((serial: serial, model: model, product: product))
        }

        for cand in candidates {
            do {
                let probeCmd = "printf \"VER=%s\\n\" \"$(getprop ro.build.version.release)\"; dumpsys power 2>/dev/null | grep mWakefulness="
                let verRes = try runADB(["shell", probeCmd], serial: cand.serial, timeout: 3.0)
                if verRes.status == 0 {
                    var version = ""
                    var isAsleep = false
                    for ln in verRes.stdout.replacingOccurrences(of: "\r", with: "").components(separatedBy: "\n") {
                        let s = ln.trimmingCharacters(in: .whitespaces)
                        if s.hasPrefix("VER=") {
                            version = String(s.dropFirst(4)).trimmingCharacters(in: .whitespaces)
                        } else if let range = s.range(of: "mWakefulness=") {
                            let stateVal = String(s[range.upperBound...]).trimmingCharacters(in: .whitespaces)
                            isAsleep = (stateVal != "Awake")
                        }
                    }
                    return DeviceInfo(
                        serial: cand.serial,
                        model: cand.model,
                        androidVersion: version,
                        product: cand.product,
                        isAsleep: isAsleep
                    )
                }
            } catch ADBError.timedOut {
                // Prune stale/zombie Wi-Fi ADB session (e.g. frame rebooted or got a new DHCP IP)
                if cand.serial.contains(":") {
                    _ = try? runADB(["disconnect", cand.serial], timeout: 3.0)
                }
            } catch {
                if cand.serial.contains(":") {
                    _ = try? runADB(["disconnect", cand.serial], timeout: 3.0)
                }
            }
        }
        return nil
    }

    func connectWifi(host: String) throws -> String {
        let trimmed = host.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else {
            throw ADBError.commandFailed("Please enter an IP address.")
        }
        let target = trimmed.contains(":") ? trimmed : "\(trimmed):5555"
        let res = try runADB(["connect", target])
        let out = (res.stdout + " " + res.stderr)
            .replacingOccurrences(of: "\r", with: "")
            .trimmingCharacters(in: .whitespacesAndNewlines)
        if res.status != 0 || out.lowercased().contains("failed") || out.lowercased().contains("cannot") || out.lowercased().contains("refused") {
            throw ADBError.commandFailed(out.isEmpty ? "Failed to connect to \(target)." : out)
        }
        let ipOnly = String(target.split(separator: ":").first ?? Substring(trimmed))
        lastWifiHost = ipOnly
        return out
    }

    func disconnectWifi() {
        _ = try? runADB(["disconnect"])
    }

    func shutdownADBServer() {
        _ = try? runADB(["disconnect"])
        _ = try? runADB(["kill-server"])
    }

    private func isExpectedDisconnectError(_ stderr: String) -> Bool {
        let low = stderr.lowercased()
        let tokens = ["closed", "offline", "broken pipe", "reset by peer", "not found"]
        return tokens.contains { low.contains($0) }
    }

    func sleepScreen(serial: String) throws {
        let res = try runADB(["shell", "input keyevent 223"], serial: serial, timeout: 8.0)
        if res.status != 0 && !res.stderr.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            throw ADBError.commandFailed(res.stderr)
        }
    }

    func wakeScreen(serial: String) throws {
        let res = try runADB(["shell", "input keyevent 224"], serial: serial, timeout: 8.0)
        if res.status != 0 && !res.stderr.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            throw ADBError.commandFailed(res.stderr)
        }
    }

    func powerOff(serial: String) throws {
        do {
            let res = try runADB(["shell", "svc power shutdown || reboot -p"], serial: serial, timeout: 5.0)
            if res.status != 0 && !res.stderr.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                && !isExpectedDisconnectError(res.stderr) {
                throw ADBError.commandFailed(res.stderr)
            }
        } catch ADBError.timedOut {
            // Expected over Wi-Fi ADB: frame drops network mid-shutdown without closing TCP
            return
        }
    }

    func reboot(serial: String) throws {
        do {
            let res = try runADB(["shell", "svc power reboot || reboot"], serial: serial, timeout: 5.0)
            if res.status != 0 && !res.stderr.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                && !isExpectedDisconnectError(res.stderr) {
                throw ADBError.commandFailed(res.stderr)
            }
        } catch ADBError.timedOut {
            // Expected over Wi-Fi ADB: frame drops network mid-reboot without closing TCP
            return
        }
    }

    func detectUSBDevice() throws -> DeviceInfo? {
        let res = try runADB(["devices", "-l"])
        let lines = res.stdout
            .replacingOccurrences(of: "\r", with: "")
            .components(separatedBy: "\n")

        for line in lines {
            let trimmed = line.trimmingCharacters(in: .whitespaces)
            if trimmed.isEmpty || trimmed.hasPrefix("List of devices") || trimmed.hasPrefix("*") {
                continue
            }
            let parts = trimmed.split(whereSeparator: { $0.isWhitespace })
            guard parts.count >= 2, parts[1] == "device" else { continue }
            let serial = String(parts[0])
            if serial.contains(":") { continue } // skip TCP/Wi-Fi devices

            var model = "Android Frame"
            var product = ""
            for token in parts.dropFirst(2) {
                if token.hasPrefix("model:") {
                    model = String(token.dropFirst("model:".count))
                } else if token.hasPrefix("product:") {
                    product = String(token.dropFirst("product:".count))
                }
            }
            return DeviceInfo(serial: serial, model: model, androidVersion: "", product: product)
        }
        return nil
    }

    /// Configures persistent Wi-Fi ADB on port 5555 via a one-time USB connection
    /// (`setprop persist.adb.tcp.port 5555` + `adb tcpip 5555`).
    func enablePersistentWifiADB() throws -> (ip: String?, details: String) {
        guard let usbDev = try detectUSBDevice() else {
            throw ADBError.commandFailed(
                "No photo frame detected over USB.\n\nTo enable persistent Wi-Fi ADB:\n1. Connect the frame to your Mac with a USB data cable.\n2. Wait until the frame boots and connects to Wi-Fi.\n3. Open Wi-Fi… (⌘K) and click \"Enable Persistent Wi-Fi ADB (USB)\" once.\n4. Unplug USB and power the frame from a wall charger — port 5555 will stay enabled across reboots."
            )
        }

        // 1. Set persistent property so adbd listens on TCP port 5555 automatically after every reboot
        let propRes = try runADB(["shell", "setprop persist.adb.tcp.port 5555"], serial: usbDev.serial)
        if propRes.status != 0 {
            throw ADBError.commandFailed("Failed to set persist.adb.tcp.port: \(propRes.stderr)")
        }

        // Verify property persisted
        let verifyRes = try runADB(["shell", "getprop persist.adb.tcp.port"], serial: usbDev.serial)
        let verifiedPort = verifyRes.stdout.replacingOccurrences(of: "\r", with: "").trimmingCharacters(in: .whitespacesAndNewlines)
        guard verifiedPort == "5555" else {
            throw ADBError.commandFailed("Could not verify persist.adb.tcp.port=5555 (got '\(verifiedPort)'). Root adbd is required.")
        }

        // 2. Immediately switch adbd to TCP mode on port 5555 for the current session too
        let tcpRes = try runADB(["tcpip", "5555"], serial: usbDev.serial)
        if tcpRes.status != 0 {
            throw ADBError.commandFailed(tcpRes.stderr.isEmpty ? tcpRes.stdout : tcpRes.stderr)
        }

        Thread.sleep(forTimeInterval: 1.5)

        // 3. Read frame's current Wi-Fi IP and connect right away if available
        let ipRes = try? runADB(["shell", "ip addr show wlan0 2>/dev/null"], serial: usbDev.serial)
        var detectedIP: String?
        if let ipOut = ipRes?.stdout {
            for line in ipOut.components(separatedBy: "\n") {
                let trimmed = line.trimmingCharacters(in: .whitespaces)
                if trimmed.hasPrefix("inet ") {
                    let parts = trimmed.split(whereSeparator: { $0.isWhitespace })
                    if parts.count >= 2 {
                        detectedIP = String(parts[1].split(separator: "/").first ?? "")
                        break
                    }
                }
            }
        }

        if let ip = detectedIP, !ip.isEmpty {
            _ = try? connectWifi(host: ip)
            return (
                ip,
                "Persistent Wi-Fi ADB (port 5555) is now enabled on \(usbDev.model)!\n\nCurrent Wi-Fi IP: \(ip):5555\n\nYou can now unplug USB and power the frame from a wall charger. Port 5555 will stay enabled across reboots — use Wi-Fi… → Auto-Find if DHCP assigns a new IP."
            )
        } else {
            return (
                nil,
                "Persistent Wi-Fi ADB (port 5555) is now enabled on \(usbDev.model)!\n\nThe frame isn't connected to Wi-Fi yet. Once it joins your Wi-Fi network, use Wi-Fi… → Auto-Find on Wi-Fi to connect wirelessly."
            )
        }
    }

    /// Returns local private IPv4 /24 prefixes (e.g. ["10.42.0", "192.168.0"]) from active interfaces.
    func localPrivateSubnets() -> [String] {
        var ifaddr: UnsafeMutablePointer<ifaddrs>?
        guard getifaddrs(&ifaddr) == 0, let first = ifaddr else { return [] }
        defer { freeifaddrs(ifaddr) }

        var subnets: [String] = []
        var seen: Set<String> = []
        var ptr: UnsafeMutablePointer<ifaddrs>? = first

        while let cur = ptr {
            defer { ptr = cur.pointee.ifa_next }
            let flags = Int32(cur.pointee.ifa_flags)
            guard (flags & IFF_UP) != 0, (flags & IFF_LOOPBACK) == 0 else { continue }
            guard let addr = cur.pointee.ifa_addr, addr.pointee.sa_family == UInt8(AF_INET) else { continue }

            var hostBuf = [CChar](repeating: 0, count: Int(NI_MAXHOST))
            if getnameinfo(addr, socklen_t(addr.pointee.sa_len), &hostBuf, socklen_t(hostBuf.count), nil, 0, NI_NUMERICHOST) == 0 {
                let ip = String(cString: hostBuf)
                // Only scan private LAN ranges (10.x, 192.168.x, 172.16-31.x); skip link-local & CGNAT/Tailscale (100.x)
                let octets = ip.split(separator: ".").compactMap { Int($0) }
                guard octets.count == 4 else { continue }
                let isPrivate = (octets[0] == 10)
                    || (octets[0] == 192 && octets[1] == 168)
                    || (octets[0] == 172 && octets[1] >= 16 && octets[1] <= 31)
                guard isPrivate else { continue }
                let prefix = "\(octets[0]).\(octets[1]).\(octets[2])"
                if !seen.contains(prefix) {
                    seen.insert(prefix)
                    subnets.append(prefix)
                }
            }
        }
        return subnets
    }

    /// Fast non-blocking TCP probe on a single IPv4 host & port.
    private func probeTCP(ip: String, port: UInt16, timeoutMs: Int32) -> Bool {
        let fd = socket(AF_INET, SOCK_STREAM, 0)
        guard fd >= 0 else { return false }
        defer { close(fd) }

        let origFlags = fcntl(fd, F_GETFL, 0)
        _ = fcntl(fd, F_SETFL, origFlags | O_NONBLOCK)

        var sa = sockaddr_in()
        sa.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
        sa.sin_family = sa_family_t(AF_INET)
        sa.sin_port = port.bigEndian
        guard inet_pton(AF_INET, ip, &sa.sin_addr) == 1 else { return false }

        let connectRes = withUnsafePointer(to: &sa) { ptr -> Int32 in
            ptr.withMemoryRebound(to: sockaddr.self, capacity: 1) { saPtr in
                Darwin.connect(fd, saPtr, socklen_t(MemoryLayout<sockaddr_in>.size))
            }
        }

        if connectRes == 0 { return true }
        if errno != EINPROGRESS { return false }

        var pfd = pollfd(fd: fd, events: Int16(POLLOUT), revents: 0)
        let pollRes = poll(&pfd, 1, timeoutMs)
        guard pollRes > 0, (pfd.revents & Int16(POLLOUT)) != 0 else { return false }

        var soError: Int32 = 0
        var len = socklen_t(MemoryLayout<Int32>.size)
        if getsockopt(fd, SOL_SOCKET, SO_ERROR, &soError, &len) == 0 && soError == 0 {
            return true
        }
        return false
    }

    /// Scans local private /24 subnets in parallel for an open ADB TCP port (5555).
    func scanForWifiFrames(port: UInt16 = 5555) -> [String] {
        var candidates: [String] = []
        if let last = lastWifiHost, !last.isEmpty {
            candidates.append(last)
        }
        for prefix in localPrivateSubnets() {
            for host in 1...254 {
                let ip = "\(prefix).\(host)"
                if !candidates.contains(ip) {
                    candidates.append(ip)
                }
            }
        }
        guard !candidates.isEmpty else { return [] }

        let lock = NSLock()
        var openHosts: [String] = []
        let group = DispatchGroup()
        let sem = DispatchSemaphore(value: 64)
        let queue = DispatchQueue.global(qos: .userInitiated)

        for ip in candidates {
            group.enter()
            queue.async {
                sem.wait()
                let isOpen = self.probeTCP(ip: ip, port: port, timeoutMs: 350)
                sem.signal()
                if isOpen {
                    lock.lock()
                    openHosts.append(ip)
                    lock.unlock()
                }
                group.leave()
            }
        }
        group.wait()
        return openHosts
    }

    func listStorages(serial: String, useSM: Bool = true) -> [FrameStorage] {
        var storages: [FrameStorage] = [
            FrameStorage(id: "pictures", label: "Pictures", path: "/sdcard/Pictures", kind: .internalPictures, isAvailable: true),
            FrameStorage(id: "aimor", label: "Wi-Fi Photos", path: "/sdcard/aimor/image", kind: .wifiPhotos, isAvailable: true),
            FrameStorage(id: "internal", label: "Internal (/sdcard)", path: "/sdcard", kind: .internalRoot, isAvailable: true)
        ]

        // Discover mounted external SD cards or USB drives on Android 6.
        // Only invoke `sm` (which spawns an ART VM) on initial connect / manual refresh.
        let smLine = useSM ? "sm list-volumes public 2>/dev/null" : ""
        let script = """
        \(smLine)
        echo "---STORAGE---"
        for d in /storage/* /mnt/media_rw/* /mnt/extsd /mnt/usbhost*; do
          [ -d "$d" ] || continue
          b="${d##*/}"
          case "$b" in emulated|self|usbotg|.) continue ;; esac
          if [ -r "$d" ]; then echo "$d"; fi
        done
        """

        var foundExternalPaths: [(label: String, path: String, kind: FrameStorage.Kind)] = []
        var seenUUIDs: Set<String> = []

        if let res = try? runADB(["shell", script], serial: serial), res.status == 0 {
            let output = res.stdout.replacingOccurrences(of: "\r", with: "")
            let sections = output.components(separatedBy: "---STORAGE---")

            if let smSection = sections.first {
                for line in smSection.components(separatedBy: "\n") {
                    let parts = line.split(whereSeparator: { $0.isWhitespace })
                    // e.g. "public:179,65 mounted 1234-5678"
                    if parts.count >= 3 && parts[1] == "mounted" {
                        let volId = String(parts[0])
                        let uuid = String(parts[2])
                        if uuid != "null" && !seenUUIDs.contains(uuid) {
                            seenUUIDs.insert(uuid)
                            let isUSB = volId.contains("8,")
                            let path = "/storage/\(uuid)"
                            let label = isUSB ? "USB (\(uuid))" : "SD Card (\(uuid))"
                            foundExternalPaths.append((label, path, isUSB ? .usbDrive : .externalSD))
                        }
                    }
                }
            }

            if sections.count > 1 {
                for rawLine in sections[1].components(separatedBy: "\n") {
                    let path = rawLine.trimmingCharacters(in: .whitespacesAndNewlines)
                    guard !path.isEmpty else { continue }
                    let base = (path as NSString).lastPathComponent
                    if seenUUIDs.contains(base) { continue }
                    // Avoid duplicating /mnt/media_rw/<uuid> if /storage/<uuid> already found
                    if path.hasPrefix("/mnt/media_rw/") && seenUUIDs.contains(base) { continue }
                    seenUUIDs.insert(base)
                    let isUSB = base.lowercased().contains("usb")
                    let label = isUSB ? "USB (\(base))" : "SD Card (\(base))"
                    foundExternalPaths.append((label, path, isUSB ? .usbDrive : .externalSD))
                }
            }
        }

        if foundExternalPaths.isEmpty {
            storages.append(
                FrameStorage(id: "sd-none", label: "SD Card (not inserted)", path: "/storage", kind: .externalSD, isAvailable: false)
            )
        } else {
            for item in foundExternalPaths {
                storages.append(
                    FrameStorage(id: "ext-\(item.path)", label: item.label, path: item.path, kind: item.kind, isAvailable: true)
                )
            }
        }

        return storages
    }

    func diskUsage(serial: String, path: String) -> DiskUsageInfo? {
        let qPath = Formatters.shellQuote(path)
        guard let res = try? runADB(["shell", "df \(qPath) 2>/dev/null"], serial: serial),
              res.status == 0 else {
            return nil
        }
        let lines = res.stdout
            .replacingOccurrences(of: "\r", with: "")
            .components(separatedBy: "\n")
            .map { $0.trimmingCharacters(in: .whitespaces) }
            .filter { !$0.isEmpty && !$0.hasPrefix("Filesystem") }

        guard let line = lines.last else { return nil }
        let parts = line.split(whereSeparator: { $0.isWhitespace })
        // Android 6 toolbox df: Filesystem Size Used Free Blksize
        if parts.count >= 4 {
            return DiskUsageInfo(total: String(parts[1]), free: String(parts[3]))
        }
        return nil
    }

    func listDirectory(serial: String, path: String, showHidden: Bool) throws -> [FileEntry] {
        let cleanPath = path.isEmpty ? "/" : path
        let qPath = Formatters.shellQuote(cleanPath)

        let globExpr = showHidden ? "\"$DIR\"/* \"$DIR\"/.*" : "\"$DIR\"/*"
        let script = """
        DIR=\(qPath)
        [ -d "$DIR" ] || { echo "__NOT_A_DIR__"; exit 1; }
        for f in \(globExpr); do
          [ -e "$f" ] || [ -L "$f" ] || continue
          b="${f##*/}"
          [ "$b" = "." ] || [ "$b" = ".." ] && continue
          if [ -d "$f" ]; then t="D"; else t="F"; fi
          stat -L -c "${t}|%s|%Y|%n" "$f" 2>/dev/null || stat -c "${t}|%s|%Y|%n" "$f" 2>/dev/null
        done
        """

        let res = try runADB(["shell", script], serial: serial)
        let out = res.stdout.replacingOccurrences(of: "\r", with: "")
        if out.contains("__NOT_A_DIR__") {
            throw ADBError.commandFailed("Directory not found on frame: \(cleanPath)")
        }

        var entries: [FileEntry] = []
        for line in out.components(separatedBy: "\n") {
            guard !line.isEmpty else { continue }
            // Split into at most 4 fields: type|size|mtime|fullpath (so '|' in filenames is preserved)
            let parts = line.split(separator: "|", maxSplits: 3, omittingEmptySubsequences: false)
            guard parts.count == 4 else { continue }
            let isDir = (parts[0] == "D")
            let size = Int64(parts[1]) ?? 0
            let mtime = Double(parts[2])
            let rawFullPath = String(parts[3])
            // Normalize double slashes like //sdcard
            let fullPath = rawFullPath.replacingOccurrences(of: "//", with: "/")
            let name = (fullPath as NSString).lastPathComponent
            if name.isEmpty || name == "." || name == ".." { continue }
            let date = mtime.map { Date(timeIntervalSince1970: $0) }
            entries.append(FileEntry(name: name, path: fullPath, isDirectory: isDir, size: size, modifiedDate: date))
        }
        return entries
    }

    /// Recursively counts all regular non-hidden files under the given local URLs,
    /// matching the exact traversal used by `push(...)`.
    func countLocalFiles(at urls: [URL]) -> Int {
        var total = 0
        for url in urls {
            var isDir: ObjCBool = false
            guard FileManager.default.fileExists(atPath: url.path, isDirectory: &isDir) else { continue }
            if isDir.boolValue {
                if let children = try? FileManager.default.contentsOfDirectory(
                    at: url,
                    includingPropertiesForKeys: nil,
                    options: [.skipsHiddenFiles]
                ) {
                    total += countLocalFiles(at: children)
                }
            } else {
                total += 1
            }
        }
        return total
    }

    func push(
        serial: String,
        localURL: URL,
        remoteDir: String,
        resizeImages: Bool,
        sharpenImages: Bool = false,
        transcodeVideos: Bool = false,
        ffmpegPath: String? = nil,
        isCancelled: @escaping () -> Bool = { false },
        onPhaseProgress: ((String, Double?) -> Void)? = nil,
        onFileEvent: ((PushFileEvent) -> Void)? = nil
    ) throws {
        if isCancelled() {
            throw VideoTranscodeError.cancelled
        }

        var isDir: ObjCBool = false
        guard FileManager.default.fileExists(atPath: localURL.path, isDirectory: &isDir) else {
            throw ADBError.commandFailed("Local file not found: \(localURL.path)")
        }

        if isDir.boolValue {
            // Create destination subfolder and push recursively
            let destSubdir = Formatters.joinPOSIX(remoteDir, localURL.lastPathComponent)
            try mkdir(serial: serial, remotePath: destSubdir)

            let children = try FileManager.default.contentsOfDirectory(
                at: localURL,
                includingPropertiesForKeys: nil,
                options: [.skipsHiddenFiles]
            ).sorted { $0.lastPathComponent.localizedCaseInsensitiveCompare($1.lastPathComponent) == .orderedAscending }
            for child in children {
                if isCancelled() { throw VideoTranscodeError.cancelled }
                try push(
                    serial: serial,
                    localURL: child,
                    remoteDir: destSubdir,
                    resizeImages: resizeImages,
                    sharpenImages: sharpenImages,
                    transcodeVideos: transcodeVideos,
                    ffmpegPath: ffmpegPath,
                    isCancelled: isCancelled,
                    onPhaseProgress: onPhaseProgress,
                    onFileEvent: onFileEvent
                )
            }
            return
        }

        var tempToCleanup: URL?
        let sourcePath: String
        let destName: String
        let fileName = localURL.lastPathComponent
        let ext = localURL.pathExtension.lowercased()

        if transcodeVideos && FileEntry.videoExtensions.contains(ext) {
            guard let ffmpeg = ffmpegPath ?? VideoTranscoder.shared.findFFmpegPath() else {
                throw VideoTranscodeError.ffmpegNotFound
            }
            onPhaseProgress?("Transcoding \(fileName)… 0%", 0.0)
            onFileEvent?(.preparing(fileName: fileName, action: "Transcoding", subFraction: 0.0))
            let transcoded = try VideoTranscoder.shared.transcodeForFrame(
                sourceURL: localURL,
                ffmpegPath: ffmpeg,
                isCancelled: isCancelled
            ) { fraction in
                let pct = Int(round(fraction * 100))
                onPhaseProgress?("Transcoding \(fileName)… \(pct)%", fraction)
                onFileEvent?(.preparing(fileName: fileName, action: "Transcoding", subFraction: fraction))
            }
            sourcePath = transcoded.url.path
            destName = transcoded.destName
            tempToCleanup = transcoded.url
            onPhaseProgress?("Uploading \(destName) to frame…", nil)
        } else if (resizeImages || sharpenImages) && FileEntry.imageExtensions.contains(ext) {
            let prepAction = resizeImages ? (sharpenImages ? "Resizing & sharpening" : "Resizing") : "Sharpening"
            onFileEvent?(.preparing(fileName: fileName, action: prepAction, subFraction: nil))
            if let prepared = ImageResizer.prepareForFrameIfNeeded(
                sourceURL: localURL,
                resize: resizeImages,
                sharpen: sharpenImages
            ) {
                sourcePath = prepared.url.path
                destName = prepared.destName
                tempToCleanup = prepared.url
            } else {
                sourcePath = localURL.path
                destName = fileName
            }
        } else {
            sourcePath = localURL.path
            destName = fileName
        }

        defer {
            if let temp = tempToCleanup {
                try? FileManager.default.removeItem(at: temp)
            }
        }

        if isCancelled() {
            throw VideoTranscodeError.cancelled
        }

        onFileEvent?(.uploading(fileName: destName))

        let remoteTarget = Formatters.joinPOSIX(remoteDir, destName)
        let res = try runADB(["push", sourcePath, remoteTarget], serial: serial)
        if res.status != 0 {
            throw ADBError.commandFailed(res.stderr.isEmpty ? res.stdout : res.stderr)
        }

        // Notify Android MediaScanner so the frame gallery discovers the photo/video immediately
        triggerMediaScan(serial: serial, remotePath: remoteTarget)
        onFileEvent?(.finished(fileName: destName))
    }

    func pull(serial: String, remotePath: String, localDir: URL) throws {
        let name = (remotePath as NSString).lastPathComponent
        let destURL = localDir.appendingPathComponent(name)
        let res = try runADB(["pull", remotePath, destURL.path], serial: serial)
        if res.status != 0 {
            throw ADBError.commandFailed(res.stderr.isEmpty ? res.stdout : res.stderr)
        }
    }

    func mkdir(serial: String, remotePath: String) throws {
        let q = Formatters.shellQuote(remotePath)
        let res = try runADB(["shell", "mkdir -p \(q)"], serial: serial)
        if res.status != 0 {
            throw ADBError.commandFailed(res.stderr.isEmpty ? res.stdout : res.stderr)
        }
    }

    func delete(serial: String, remotePath: String) throws {
        // Safety guard against accidentally deleting root or /sdcard itself
        let trimmed = remotePath.trimmingCharacters(in: CharacterSet(charactersIn: "/"))
        guard !trimmed.isEmpty && trimmed != "sdcard" && trimmed != "storage" && trimmed != "system" && trimmed != "data" else {
            throw ADBError.commandFailed("Refusing to delete protected path: \(remotePath)")
        }
        let q = Formatters.shellQuote(remotePath)
        let res = try runADB(["shell", "rm -rf \(q)"], serial: serial)
        if res.status != 0 {
            throw ADBError.commandFailed(res.stderr.isEmpty ? res.stdout : res.stderr)
        }

        // If deleting from /sdcard/aimor/image, also remove matching thumbnail in /sdcard/aimor/thumbnail
        let canonical = canonicalEmulatedPath(remotePath)
        if canonical.hasPrefix("/storage/emulated/0/aimor/image/") {
            let fileName = (canonical as NSString).lastPathComponent
            let thumbPath = "/storage/emulated/0/aimor/thumbnail/\(fileName).jpg"
            let qThumb = Formatters.shellQuote(thumbPath)
            _ = try? runADB(["shell", "rm -f \(qThumb)"], serial: serial)
            removeFromMediaStore(serial: serial, canonicalPath: thumbPath)
        }

        removeFromMediaStore(serial: serial, canonicalPath: canonical)
        triggerMediaScan(serial: serial, remotePath: remotePath)
    }

    func rename(serial: String, oldPath: String, newPath: String) throws {
        let qOld = Formatters.shellQuote(oldPath)
        let qNew = Formatters.shellQuote(newPath)
        let res = try runADB(["shell", "mv \(qOld) \(qNew)"], serial: serial)
        if res.status != 0 {
            throw ADBError.commandFailed(res.stderr.isEmpty ? res.stdout : res.stderr)
        }
        removeFromMediaStore(serial: serial, canonicalPath: canonicalEmulatedPath(oldPath))
        triggerMediaScan(serial: serial, remotePath: oldPath)
        triggerMediaScan(serial: serial, remotePath: newPath)
    }

    func canonicalEmulatedPath(_ path: String) -> String {
        if path == "/sdcard" {
            return "/storage/emulated/0"
        }
        if path.hasPrefix("/sdcard/") {
            return "/storage/emulated/0/" + path.dropFirst("/sdcard/".count)
        }
        return path
    }

    func removeFromMediaStore(serial: String, canonicalPath: String) {
        let sqlSafe = canonicalPath.replacingOccurrences(of: "'", with: "''")
        let whereClause = "_data='\(sqlSafe)' OR _data LIKE '\(sqlSafe)/%'"
        let qWhere = Formatters.shellQuote(whereClause)
        _ = try? runADB(
            ["shell", "content delete --uri content://media/external/file --where \(qWhere) 2>/dev/null"],
            serial: serial
        )
    }

    /// Keeps AiMor's internal SQLite database (`db_aimor.db`), thumbnail cache, and live slideshow
    /// in sync after files are pushed, deleted, moved, or renamed on the frame.
    func syncAiMorGallery(serial: String) {
        // 1. Clean orphaned AiMor thumbnails and stale MediaStore thumbnail entries (pure sh, no sed)
        let cleanupScript = #"""
        for t in /sdcard/aimor/thumbnail/*.jpg; do
          [ -f "$t" ] || continue
          base="${t##*/}"
          img="/sdcard/aimor/image/${base%.jpg}"
          if [ ! -f "$img" ]; then
            rm -f "$t"
          fi
        done

        content query --uri content://media/external/file --projection _data --where "_data LIKE '%/aimor/thumbnail/%'" 2>/dev/null | \
        while IFS= read -r line; do
          case "$line" in
            Row:*)
              p="${line#*_data=}"
              p="${p%% *}"
              if [ -n "$p" ] && [ ! -f "$p" ]; then
                content delete --uri content://media/external/file --where "_data='$p'" >/dev/null 2>&1
              fi
              ;;
          esac
        done
        """#
        _ = try? runADB(["shell", cleanupScript], serial: serial)

        // 2. Query MediaStore images & videos and parse safely in Swift
        var mediaInsertSQL: [String] = []
        let nowMs = Int64(Date().timeIntervalSince1970 * 1000)
        let df = DateFormatter()
        df.dateFormat = "yyyy/MM/dd HH:mm"
        let nowStr = df.string(from: Date())
        let sqlNowStr = nowStr.replacingOccurrences(of: "'", with: "''")

        // 2a. Register any images from MediaStore missing in MEDIA_BEAN (e.g. .jpeg files AiMor skips)
        if let imgRes = try? runADB([
            "shell",
            "content query --uri content://media/external/images/media --projection _id:_data:width:height 2>/dev/null"
        ], serial: serial), imgRes.status == 0 {
            let lines = imgRes.stdout
                .replacingOccurrences(of: "\r", with: "")
                .components(separatedBy: "\n")

            for line in lines where line.hasPrefix("Row:") {
                guard let idRange = line.range(of: "_id="),
                      let dataRange = line.range(of: ", _data="),
                      let widthRange = line.range(of: ", width="),
                      let heightRange = line.range(of: ", height=") else {
                    continue
                }

                let imgId = Int64(line[idRange.upperBound..<dataRange.lowerBound]) ?? 0
                let imgPath = String(line[dataRange.upperBound..<widthRange.lowerBound])
                let widthStr = String(line[widthRange.upperBound..<heightRange.lowerBound])
                let heightStr = String(line[heightRange.upperBound...]).trimmingCharacters(in: .whitespacesAndNewlines)

                guard !imgPath.isEmpty else { continue }
                if imgPath.contains("/aimor/thumbnail/") || imgPath.contains("/.thumbnails/") || imgPath.contains("/Android/") {
                    continue
                }

                let width = Double(widthStr) ?? 1280.0
                let height = Double(heightStr) ?? 800.0
                let fileName = (imgPath as NSString).lastPathComponent

                let sqlPath = imgPath.replacingOccurrences(of: "'", with: "''")
                let sqlName = fileName.replacingOccurrences(of: "'", with: "''")

                let sql = """
                INSERT INTO MEDIA_BEAN (DEST_FILE_NAME, MEDIA_TYPE, IS_DISPLAY, TITLE, U_ID, MEDIA_PATH, IS_AUTO_PLAY, DURATION, MUTE, SCALE_TYPE, MAX_SCALE, MIN_SCALE, M_MULTIPLE, FOCUS_X, FOCUS_Y, TAKEN_PIC_TIME, UPLOAD_TIME, UPLOAD_TIME_LONG, PHOTO_WIDTH, PHOTOHEIGHT, LIKED, GROUP_LABEL, MEDIA_STORE_ID) \
                SELECT '\(sqlName)', 0, 0, '\(sqlName)', 0, '\(sqlPath)', 0, 0.0, 0, 1, 1.0, 1.0, 1.0, 0.5, 0.5, '\(nowMs)', '\(sqlNowStr)', \(nowMs), \(width), \(height), 0, '', \(imgId) \
                WHERE NOT EXISTS (SELECT 1 FROM MEDIA_BEAN WHERE MEDIA_PATH='\(sqlPath)');
                """
                mediaInsertSQL.append(sql)
            }
        }

        // 2b. Register any videos from MediaStore missing in MEDIA_BEAN
        if let vidRes = try? runADB([
            "shell",
            "content query --uri content://media/external/video/media --projection _id:_data:duration:width:height 2>/dev/null"
        ], serial: serial), vidRes.status == 0 {
            let lines = vidRes.stdout
                .replacingOccurrences(of: "\r", with: "")
                .components(separatedBy: "\n")

            for line in lines where line.hasPrefix("Row:") {
                guard let idRange = line.range(of: "_id="),
                      let dataRange = line.range(of: ", _data="),
                      let durRange = line.range(of: ", duration="),
                      let widthRange = line.range(of: ", width="),
                      let heightRange = line.range(of: ", height=") else {
                    continue
                }

                let vidId = Int64(line[idRange.upperBound..<dataRange.lowerBound]) ?? 0
                let vidPath = String(line[dataRange.upperBound..<durRange.lowerBound])
                let durStr = String(line[durRange.upperBound..<widthRange.lowerBound])
                let widthStr = String(line[widthRange.upperBound..<heightRange.lowerBound])
                let heightStr = String(line[heightRange.upperBound...]).trimmingCharacters(in: .whitespacesAndNewlines)

                guard !vidPath.isEmpty else { continue }
                let dur = Double(durStr) ?? 0.0
                let width = Double(widthStr) ?? 1280.0
                let height = Double(heightStr) ?? 720.0
                let fileName = (vidPath as NSString).lastPathComponent

                let sqlPath = vidPath.replacingOccurrences(of: "'", with: "''")
                let sqlName = fileName.replacingOccurrences(of: "'", with: "''")

                let sql = """
                INSERT INTO MEDIA_BEAN (DEST_FILE_NAME, MEDIA_TYPE, IS_DISPLAY, TITLE, U_ID, MEDIA_PATH, IS_AUTO_PLAY, DURATION, MUTE, SCALE_TYPE, MAX_SCALE, MIN_SCALE, M_MULTIPLE, FOCUS_X, FOCUS_Y, TAKEN_PIC_TIME, UPLOAD_TIME, UPLOAD_TIME_LONG, PHOTO_WIDTH, PHOTOHEIGHT, LIKED, GROUP_LABEL, MEDIA_STORE_ID) \
                SELECT '\(sqlName)', 1, 0, '\(sqlName)', 0, '\(sqlPath)', 1, \(dur), 0, 1, 1.0, 1.0, 1.0, 0.5, 0.5, '\(nowMs)', '\(sqlNowStr)', \(nowMs), \(width), \(height), 0, '', \(vidId) \
                WHERE NOT EXISTS (SELECT 1 FROM MEDIA_BEAN WHERE MEDIA_PATH='\(sqlPath)');
                """
                mediaInsertSQL.append(sql)
            }
        }

        // 3. Stop AiMor, prune missing MEDIA_BEAN rows, register any new images/videos, fix DB ownership, and relaunch
        var insertCommands = ""
        for sql in mediaInsertSQL {
            let qSql = Formatters.shellQuote(sql)
            insertCommands += "  /system/xbin/sqlite3 \"$DB\" \(qSql)\n"
        }

        let dbScript = """
        DB="/data/data/com.efercro.os.aimor/databases/db_aimor.db"
        if [ -f "$DB" ] && [ -x /system/xbin/sqlite3 ]; then
          am force-stop com.efercro.os.aimor
          sleep 1
          /system/xbin/sqlite3 "$DB" "SELECT _id, MEDIA_PATH FROM MEDIA_BEAN;" | while IFS="|" read -r id path; do
            if [ -n "$path" ] && [ ! -f "$path" ]; then
              /system/xbin/sqlite3 "$DB" "DELETE FROM MEDIA_BEAN WHERE _id=$id;"
            fi
          done
        \(insertCommands)
          chown system:system /data/data/com.efercro.os.aimor/databases/db_aimor.db* 2>/dev/null || true
          am start -n com.efercro.os.aimor/cn.nineox.robot.aimor.activity.MainActivity >/dev/null 2>&1
        fi
        """
        _ = try? runADB(["shell", dbScript], serial: serial)
    }

    func triggerMediaScan(serial: String, remotePath: String) {
        let canonical = canonicalEmulatedPath(remotePath)
        let escaped = canonical.addingPercentEncoding(withAllowedCharacters: .urlPathAllowed) ?? canonical
        let qUri = Formatters.shellQuote("file://\(escaped)")
        _ = try? runADB(
            ["shell", "am broadcast -a android.intent.action.MEDIA_SCANNER_SCAN_FILE -d \(qUri)"],
            serial: serial
        )
    }

    func fetchPreviewFile(serial: String, entry: FileEntry) throws -> URL {
        let mtimeInt = Int(entry.modifiedDate?.timeIntervalSince1970 ?? 0)
        let safeHash = abs(entry.path.hashValue)
        let ext = entry.fileExtension.isEmpty ? "bin" : entry.fileExtension
        let cachedURL = previewCacheDir.appendingPathComponent("\(safeHash)_\(entry.size)_\(mtimeInt).\(ext)")

        if FileManager.default.fileExists(atPath: cachedURL.path) {
            return cachedURL
        }

        let res = try runADB(["pull", entry.path, cachedURL.path], serial: serial)
        if res.status != 0 {
            throw ADBError.commandFailed(res.stderr.isEmpty ? res.stdout : res.stderr)
        }
        return cachedURL
    }
}
