import Foundation

enum PaneSide {
    case mac
    case frame

    var opposite: PaneSide {
        self == .mac ? .frame : .mac
    }
}

enum SortColumn {
    case name
    case size
    case date
}

struct FileEntry: Equatable, Hashable {
    let name: String
    let path: String
    let isDirectory: Bool
    let size: Int64
    let modifiedDate: Date?
    let isParentLink: Bool

    init(
        name: String,
        path: String,
        isDirectory: Bool,
        size: Int64,
        modifiedDate: Date?,
        isParentLink: Bool = false
    ) {
        self.name = name
        self.path = path
        self.isDirectory = isDirectory
        self.size = size
        self.modifiedDate = modifiedDate
        self.isParentLink = isParentLink
    }

    var fileExtension: String {
        (name as NSString).pathExtension.lowercased()
    }

    var isImage: Bool {
        guard !isDirectory && !isParentLink else { return false }
        return Self.imageExtensions.contains(fileExtension)
    }

    var isVideo: Bool {
        guard !isDirectory && !isParentLink else { return false }
        return Self.videoExtensions.contains(fileExtension)
    }

    static let imageExtensions: Set<String> = [
        "jpg", "jpeg", "png", "gif", "bmp", "webp", "heic", "heif", "tif", "tiff"
    ]

    static let videoExtensions: Set<String> = [
        "mp4", "m4v", "mov", "mkv", "avi", "3gp", "webm", "flv", "wmv"
    ]
}

struct FrameStorage: Equatable {
    enum Kind: Equatable {
        case internalPictures
        case wifiPhotos
        case internalRoot
        case externalSD
        case usbDrive
    }

    let id: String
    let label: String
    let path: String
    let kind: Kind
    let isAvailable: Bool
}

struct DeviceInfo: Equatable {
    let serial: String
    let model: String
    let androidVersion: String
    let product: String
    let isAsleep: Bool

    init(serial: String, model: String, androidVersion: String, product: String, isAsleep: Bool = false) {
        self.serial = serial
        self.model = model
        self.androidVersion = androidVersion
        self.product = product
        self.isAsleep = isAsleep
    }
}

struct DiskUsageInfo: Equatable {
    let total: String
    let free: String
}

enum Formatters {
    static let byteFormatter: ByteCountFormatter = {
        let f = ByteCountFormatter()
        f.countStyle = .file
        f.allowedUnits = [.useBytes, .useKB, .useMB, .useGB, .useTB]
        return f
    }()

    static let dateFormatter: DateFormatter = {
        let f = DateFormatter()
        f.dateFormat = "yyyy-MM-dd HH:mm"
        return f
    }()

    static func formatSize(_ bytes: Int64) -> String {
        if bytes < 1024 {
            return "\(bytes) B"
        }
        return byteFormatter.string(fromByteCount: bytes)
    }

    static func formatDate(_ date: Date?) -> String {
        guard let date = date, date.timeIntervalSince1970 > 86400 else {
            return "—"
        }
        return dateFormatter.string(from: date)
    }

    static func shellQuote(_ value: String) -> String {
        "'" + value.replacingOccurrences(of: "'", with: "'\\''") + "'"
    }

    static func joinPOSIX(_ base: String, _ name: String) -> String {
        if base == "/" {
            return "/" + name
        }
        let trimmed = base.hasSuffix("/") ? String(base.dropLast()) : base
        return trimmed + "/" + name
    }

    static func parentPOSIX(_ path: String) -> String {
        if path == "/" || path.isEmpty {
            return "/"
        }
        let trimmed = path.hasSuffix("/") ? String(path.dropLast()) : path
        let parent = (trimmed as NSString).deletingLastPathComponent
        return parent.isEmpty ? "/" : parent
    }
}
