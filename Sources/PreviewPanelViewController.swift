import Cocoa
import UniformTypeIdentifiers

final class PreviewPanelViewController: NSViewController {
    private let headerLabel = NSTextField(labelWithString: "Quick Preview")
    private let closeButton = NSButton(title: "✕", target: nil, action: nil)
    private let imageView = NSImageView()
    private let spinner = NSProgressIndicator()
    private let placeholderLabel = NSTextField(wrappingLabelWithString: "Select a photo to preview\n(Space or F3)")
    private let titleLabel = NSTextField(wrappingLabelWithString: "")
    private let metaLabel = NSTextField(wrappingLabelWithString: "")
    private let openExternalButton = NSButton(title: "Open in Preview", target: nil, action: nil)

    private var currentPreviewURL: URL?
    private var requestToken = UUID()
    var onClose: (() -> Void)?

    override func loadView() {
        let root = NSView(frame: NSRect(x: 0, y: 0, width: 320, height: 600))
        root.wantsLayer = true
        self.view = root
        setupUI()
    }

    private func setupUI() {
        headerLabel.font = NSFont.systemFont(ofSize: 12, weight: .semibold)
        headerLabel.textColor = .secondaryLabelColor
        headerLabel.translatesAutoresizingMaskIntoConstraints = false

        closeButton.bezelStyle = .inline
        closeButton.isBordered = false
        closeButton.font = NSFont.systemFont(ofSize: 12, weight: .medium)
        closeButton.target = self
        closeButton.action = #selector(closeClicked)
        closeButton.translatesAutoresizingMaskIntoConstraints = false

        let headerBar = NSView()
        headerBar.wantsLayer = true
        headerBar.layer?.backgroundColor = NSColor.controlBackgroundColor.cgColor
        headerBar.translatesAutoresizingMaskIntoConstraints = false
        headerBar.addSubview(headerLabel)
        headerBar.addSubview(closeButton)

        let imageContainer = NSView()
        imageContainer.wantsLayer = true
        imageContainer.layer?.backgroundColor = NSColor.textBackgroundColor.withAlphaComponent(0.6).cgColor
        imageContainer.layer?.cornerRadius = 6
        imageContainer.layer?.borderWidth = 1
        imageContainer.layer?.borderColor = NSColor.separatorColor.cgColor
        imageContainer.translatesAutoresizingMaskIntoConstraints = false

        imageView.imageScaling = .scaleProportionallyDown
        imageView.imageAlignment = .alignCenter
        imageView.translatesAutoresizingMaskIntoConstraints = false
        imageContainer.addSubview(imageView)

        spinner.style = .spinning
        spinner.controlSize = .regular
        spinner.isDisplayedWhenStopped = false
        spinner.translatesAutoresizingMaskIntoConstraints = false
        imageContainer.addSubview(spinner)

        placeholderLabel.alignment = .center
        placeholderLabel.font = NSFont.systemFont(ofSize: 13)
        placeholderLabel.textColor = .secondaryLabelColor
        placeholderLabel.translatesAutoresizingMaskIntoConstraints = false
        imageContainer.addSubview(placeholderLabel)

        titleLabel.font = NSFont.systemFont(ofSize: 13, weight: .semibold)
        titleLabel.lineBreakMode = .byTruncatingMiddle
        titleLabel.maximumNumberOfLines = 2
        titleLabel.translatesAutoresizingMaskIntoConstraints = false

        metaLabel.font = NSFont.monospacedSystemFont(ofSize: 11, weight: .regular)
        metaLabel.textColor = .secondaryLabelColor
        metaLabel.translatesAutoresizingMaskIntoConstraints = false

        openExternalButton.bezelStyle = .rounded
        openExternalButton.target = self
        openExternalButton.action = #selector(openInExternalPreview)
        openExternalButton.isEnabled = false
        openExternalButton.translatesAutoresizingMaskIntoConstraints = false

        view.addSubview(headerBar)
        view.addSubview(imageContainer)
        view.addSubview(titleLabel)
        view.addSubview(metaLabel)
        view.addSubview(openExternalButton)

        NSLayoutConstraint.activate([
            headerBar.topAnchor.constraint(equalTo: view.topAnchor),
            headerBar.leadingAnchor.constraint(equalTo: view.leadingAnchor),
            headerBar.trailingAnchor.constraint(equalTo: view.trailingAnchor),
            headerBar.heightAnchor.constraint(equalToConstant: 28),

            headerLabel.leadingAnchor.constraint(equalTo: headerBar.leadingAnchor, constant: 10),
            headerLabel.centerYAnchor.constraint(equalTo: headerBar.centerYAnchor),

            closeButton.trailingAnchor.constraint(equalTo: headerBar.trailingAnchor, constant: -8),
            closeButton.centerYAnchor.constraint(equalTo: headerBar.centerYAnchor),

            imageContainer.topAnchor.constraint(equalTo: headerBar.bottomAnchor, constant: 10),
            imageContainer.leadingAnchor.constraint(equalTo: view.leadingAnchor, constant: 10),
            imageContainer.trailingAnchor.constraint(equalTo: view.trailingAnchor, constant: -10),
            imageContainer.heightAnchor.constraint(greaterThanOrEqualToConstant: 220),

            imageView.topAnchor.constraint(equalTo: imageContainer.topAnchor, constant: 8),
            imageView.bottomAnchor.constraint(equalTo: imageContainer.bottomAnchor, constant: -8),
            imageView.leadingAnchor.constraint(equalTo: imageContainer.leadingAnchor, constant: 8),
            imageView.trailingAnchor.constraint(equalTo: imageContainer.trailingAnchor, constant: -8),

            spinner.centerXAnchor.constraint(equalTo: imageContainer.centerXAnchor),
            spinner.centerYAnchor.constraint(equalTo: imageContainer.centerYAnchor),

            placeholderLabel.centerXAnchor.constraint(equalTo: imageContainer.centerXAnchor),
            placeholderLabel.centerYAnchor.constraint(equalTo: imageContainer.centerYAnchor),
            placeholderLabel.leadingAnchor.constraint(greaterThanOrEqualTo: imageContainer.leadingAnchor, constant: 12),
            placeholderLabel.trailingAnchor.constraint(lessThanOrEqualTo: imageContainer.trailingAnchor, constant: -12),

            titleLabel.topAnchor.constraint(equalTo: imageContainer.bottomAnchor, constant: 12),
            titleLabel.leadingAnchor.constraint(equalTo: view.leadingAnchor, constant: 12),
            titleLabel.trailingAnchor.constraint(equalTo: view.trailingAnchor, constant: -12),

            metaLabel.topAnchor.constraint(equalTo: titleLabel.bottomAnchor, constant: 6),
            metaLabel.leadingAnchor.constraint(equalTo: view.leadingAnchor, constant: 12),
            metaLabel.trailingAnchor.constraint(equalTo: view.trailingAnchor, constant: -12),

            openExternalButton.topAnchor.constraint(equalTo: metaLabel.bottomAnchor, constant: 12),
            openExternalButton.leadingAnchor.constraint(equalTo: view.leadingAnchor, constant: 12),
            openExternalButton.bottomAnchor.constraint(lessThanOrEqualTo: view.bottomAnchor, constant: -14)
        ])
    }

    func showEmpty(message: String = "Select a photo to preview\n(Space or F3)") {
        requestToken = UUID()
        currentPreviewURL = nil
        spinner.stopAnimation(nil)
        imageView.image = nil
        placeholderLabel.stringValue = message
        placeholderLabel.isHidden = false
        titleLabel.stringValue = ""
        metaLabel.stringValue = ""
        openExternalButton.isEnabled = false
    }

    func preview(entry: FileEntry, side: PaneSide, deviceSerial: String?) {
        let token = UUID()
        requestToken = token

        if entry.isParentLink || entry.isDirectory {
            showEmpty(message: entry.isParentLink ? "Parent folder" : "Folder: \(entry.name)")
            titleLabel.stringValue = entry.name
            metaLabel.stringValue = "Path: \(entry.path)"
            return
        }

        titleLabel.stringValue = entry.name
        let baseMeta = [
            "Side: \(side == .mac ? "Mac" : "Photo Frame")",
            "Size: \(Formatters.formatSize(entry.size))",
            "Date: \(Formatters.formatDate(entry.modifiedDate))",
            "Path: \(entry.path)"
        ]

        if !entry.isImage {
            currentPreviewURL = side == .mac ? URL(fileURLWithPath: entry.path) : nil
            spinner.stopAnimation(nil)
            let utType = UTType(filenameExtension: entry.fileExtension) ?? .data
            imageView.image = NSWorkspace.shared.icon(for: utType)
            placeholderLabel.isHidden = true
            metaLabel.stringValue = baseMeta.joined(separator: "\n")
            openExternalButton.isEnabled = (currentPreviewURL != nil)
            return
        }

        if side == .mac {
            let url = URL(fileURLWithPath: entry.path)
            loadImage(from: url, baseMeta: baseMeta, token: token)
        } else {
            guard let serial = deviceSerial else {
                showEmpty(message: "Photo frame disconnected")
                return
            }
            imageView.image = nil
            placeholderLabel.stringValue = "Loading from frame…"
            placeholderLabel.isHidden = false
            spinner.startAnimation(nil)
            metaLabel.stringValue = baseMeta.joined(separator: "\n")
            openExternalButton.isEnabled = false

            DispatchQueue.global(qos: .userInitiated).async { [weak self] in
                do {
                    let cachedURL = try ADBClient.shared.fetchPreviewFile(serial: serial, entry: entry)
                    DispatchQueue.main.async {
                        guard let self = self, self.requestToken == token else { return }
                        self.loadImage(from: cachedURL, baseMeta: baseMeta, token: token)
                    }
                } catch {
                    DispatchQueue.main.async {
                        guard let self = self, self.requestToken == token else { return }
                        self.spinner.stopAnimation(nil)
                        self.placeholderLabel.stringValue = "Preview failed:\n\(error.localizedDescription)"
                        self.placeholderLabel.isHidden = false
                    }
                }
            }
        }
    }

    private func loadImage(from url: URL, baseMeta: [String], token: UUID) {
        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            let image = NSImage(contentsOf: url)
            let dims = ImageResizer.imageDimensions(at: url)

            DispatchQueue.main.async {
                guard let self = self, self.requestToken == token else { return }
                self.spinner.stopAnimation(nil)
                if let image = image {
                    self.currentPreviewURL = url
                    self.imageView.image = image
                    self.placeholderLabel.isHidden = true
                    var lines = baseMeta
                    if let dims = dims {
                        let ratio = String(format: "%.2f", Double(dims.width) / Double(max(1, dims.height)))
                        lines.insert("Dimensions: \(dims.width) × \(dims.height) (\(ratio):1)", at: 1)
                    }
                    self.metaLabel.stringValue = lines.joined(separator: "\n")
                    self.openExternalButton.isEnabled = true
                } else {
                    self.currentPreviewURL = nil
                    self.imageView.image = nil
                    self.placeholderLabel.stringValue = "Unable to decode image"
                    self.placeholderLabel.isHidden = false
                    self.openExternalButton.isEnabled = false
                }
            }
        }
    }

    @objc private func openInExternalPreview() {
        guard let url = currentPreviewURL else { return }
        NSWorkspace.shared.open(url)
    }

    @objc private func closeClicked() {
        onClose?()
    }
}
