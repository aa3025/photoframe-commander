import Cocoa

final class MainWindowController: NSWindowController, FilePaneDelegate, NSSplitViewDelegate {
    private let macPane: FilePaneViewController
    private let framePane: FilePaneViewController
    private let previewPanel = PreviewPanelViewController()

    private let mainSplitView = NSSplitView()
    private let panesSplitView = NSSplitView()

    // Top bar
    private let deviceDot = NSTextField(labelWithString: "●")
    private let deviceStatusLabel = NSTextField(labelWithString: "Checking USB photo frame…")
    private let resizeCheckbox = NSButton(checkboxWithTitle: "Resize photos (1280×800)", target: nil, action: nil)
    private let sharpenCheckbox = NSButton(checkboxWithTitle: "Sharpen", target: nil, action: nil)
    private let transcodeCheckbox = NSButton(checkboxWithTitle: "Transcode videos (H.264)", target: nil, action: nil)
    private let hiddenCheckbox = NSButton(checkboxWithTitle: "Hidden", target: nil, action: nil)
    private let previewToggleButton = NSButton(title: "Preview (F3)", target: nil, action: nil)
    private let wifiButton = NSButton(title: "Wi-Fi…", target: nil, action: nil)
    private let syncGalleryButton = NSButton(title: "Sync Gallery", target: nil, action: nil)
    private let powerButton = NSButton(title: "Power…", target: nil, action: nil)
    private let refreshAllButton = NSButton(title: "Refresh (⌘R)", target: nil, action: nil)

    // Transfer progress bar
    private let progressContainer = NSView()
    private let progressLabel = NSTextField(labelWithString: "")
    private let progressIndicator = NSProgressIndicator()
    private let cancelTransferButton = NSButton(title: "Cancel", target: nil, action: nil)

    // Bottom Total Commander function-key bar
    private let f2Button = NSButton(title: "F2 Rename", target: nil, action: nil)
    private let f3Button = NSButton(title: "F3 Preview", target: nil, action: nil)
    private let f5Button = NSButton(title: "F5 Copy →", target: nil, action: nil)
    private let f6Button = NSButton(title: "F6 Move →", target: nil, action: nil)
    private let f7Button = NSButton(title: "F7 New Folder", target: nil, action: nil)
    private let f8Button = NSButton(title: "F8 Delete", target: nil, action: nil)

    private var activeSide: PaneSide = .mac {
        didSet { updateActivePaneState() }
    }
    private var connectedDevice: DeviceInfo?
    private var isPreviewVisible: Bool = false
    private var isTransferring: Bool = false
    private var cancelRequested: Bool = false
    private var pollTimer: Timer?

    init() {
        let picturesPath = NSHomeDirectory() + "/Pictures"
        let initialMacPath = FileManager.default.fileExists(atPath: picturesPath) ? picturesPath : NSHomeDirectory()
        self.macPane = FilePaneViewController(side: .mac, initialPath: initialMacPath)
        self.framePane = FilePaneViewController(side: .frame, initialPath: "/sdcard/Pictures")

        let window = NSWindow(
            contentRect: NSRect(x: 0, y: 0, width: 1280, height: 760),
            styleMask: [.titled, .closable, .miniaturizable, .resizable],
            backing: .buffered,
            defer: false
        )
        window.title = "FrameCommander — PF1001 Photo Frame File Manager"
        window.minSize = NSSize(width: 860, height: 520)
        window.center()

        super.init(window: window)

        macPane.delegate = self
        framePane.delegate = self
        previewPanel.onClose = { [weak self] in
            self?.setPreviewVisible(false)
        }

        setupUI()
        updateActivePaneState()
        macPane.reload()
        pollDevice(initialLoad: true)

        pollTimer = Timer.scheduledTimer(withTimeInterval: 4.0, repeats: true) { [weak self] _ in
            self?.pollDevice(initialLoad: false)
        }
    }

    required init?(coder: NSCoder) {
        fatalError("init(coder:) not supported")
    }

    deinit {
        pollTimer?.invalidate()
    }

    private func setupUI() {
        guard let contentView = window?.contentView else { return }

        // Top toolbar
        let topBar = NSView()
        topBar.wantsLayer = true
        topBar.layer?.backgroundColor = NSColor.windowBackgroundColor.cgColor
        topBar.translatesAutoresizingMaskIntoConstraints = false

        deviceDot.font = NSFont.systemFont(ofSize: 13)
        deviceDot.textColor = .systemOrange
        deviceDot.translatesAutoresizingMaskIntoConstraints = false

        deviceStatusLabel.font = NSFont.systemFont(ofSize: 12, weight: .medium)
        deviceStatusLabel.lineBreakMode = .byTruncatingMiddle
        deviceStatusLabel.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
        deviceStatusLabel.translatesAutoresizingMaskIntoConstraints = false

        resizeCheckbox.state = .off
        resizeCheckbox.font = NSFont.systemFont(ofSize: 12)
        resizeCheckbox.toolTip = "When copying Mac → Frame, center-crops to 16:10 (landscape) or 10:16 (portrait), scales to exact 1280×800 or 800×1280, and converts all non-.jpg image formats (HEIC, JPEG, PNG, WebP, TIFF, etc.) to .jpg at 95% quality."
        resizeCheckbox.translatesAutoresizingMaskIntoConstraints = false

        sharpenCheckbox.state = .off
        sharpenCheckbox.font = NSFont.systemFont(ofSize: 12)
        sharpenCheckbox.toolTip = "When copying Mac → Frame, applies subtle luminance sharpening to photos (works with or without Resize photos)."
        sharpenCheckbox.translatesAutoresizingMaskIntoConstraints = false

        transcodeCheckbox.state = .off
        transcodeCheckbox.font = NSFont.systemFont(ofSize: 12)
        transcodeCheckbox.toolTip = "When copying Mac → Frame, transcodes videos via ffmpeg to PF1001-compatible H.264/AAC MP4 (max 1280×800) with live progress."
        transcodeCheckbox.target = self
        transcodeCheckbox.action = #selector(transcodeCheckboxToggled)
        transcodeCheckbox.translatesAutoresizingMaskIntoConstraints = false

        hiddenCheckbox.state = .off
        hiddenCheckbox.font = NSFont.systemFont(ofSize: 12)
        hiddenCheckbox.target = self
        hiddenCheckbox.action = #selector(toggleHiddenFiles)
        hiddenCheckbox.translatesAutoresizingMaskIntoConstraints = false

        previewToggleButton.bezelStyle = .rounded
        previewToggleButton.controlSize = .regular
        previewToggleButton.target = self
        previewToggleButton.action = #selector(togglePreviewAction)
        previewToggleButton.translatesAutoresizingMaskIntoConstraints = false

        wifiButton.bezelStyle = .rounded
        wifiButton.controlSize = .regular
        wifiButton.toolTip = "Connect to the photo frame over Wi-Fi ADB (port 5555) or auto-scan your local network."
        wifiButton.target = self
        wifiButton.action = #selector(connectWifiAction)
        wifiButton.translatesAutoresizingMaskIntoConstraints = false

        syncGalleryButton.bezelStyle = .rounded
        syncGalleryButton.controlSize = .regular
        syncGalleryButton.toolTip = "Prune deleted photos/thumbnails from AiMor's database and reload the frame slideshow."
        syncGalleryButton.target = self
        syncGalleryButton.action = #selector(syncGalleryClicked)
        syncGalleryButton.translatesAutoresizingMaskIntoConstraints = false

        powerButton.bezelStyle = .rounded
        powerButton.controlSize = .regular
        powerButton.image = NSImage(systemSymbolName: "power", accessibilityDescription: "Power")
        powerButton.imagePosition = .imageLeading
        powerButton.toolTip = "Sleep/wake the display, reboot, or gracefully power off the connected photo frame."
        powerButton.target = self
        powerButton.action = #selector(powerMenuAction)
        powerButton.translatesAutoresizingMaskIntoConstraints = false

        refreshAllButton.bezelStyle = .rounded
        refreshAllButton.controlSize = .regular
        refreshAllButton.target = self
        refreshAllButton.action = #selector(refreshAll)
        refreshAllButton.translatesAutoresizingMaskIntoConstraints = false

        topBar.addSubview(deviceDot)
        topBar.addSubview(deviceStatusLabel)
        topBar.addSubview(resizeCheckbox)
        topBar.addSubview(sharpenCheckbox)
        topBar.addSubview(transcodeCheckbox)
        topBar.addSubview(hiddenCheckbox)
        topBar.addSubview(previewToggleButton)
        topBar.addSubview(wifiButton)
        topBar.addSubview(syncGalleryButton)
        topBar.addSubview(powerButton)
        topBar.addSubview(refreshAllButton)

        // Panes split view (Left Mac | Right Frame)
        panesSplitView.isVertical = true
        panesSplitView.dividerStyle = .thin
        panesSplitView.delegate = self
        panesSplitView.translatesAutoresizingMaskIntoConstraints = false
        panesSplitView.addArrangedSubview(macPane.view)
        panesSplitView.addArrangedSubview(framePane.view)

        // Outer split view (Dual Panes | Collapsible Preview Panel)
        mainSplitView.isVertical = true
        mainSplitView.dividerStyle = .thin
        mainSplitView.delegate = self
        mainSplitView.translatesAutoresizingMaskIntoConstraints = false
        mainSplitView.addArrangedSubview(panesSplitView)
        mainSplitView.addArrangedSubview(previewPanel.view)
        previewPanel.view.isHidden = true

        // Progress overlay bar (hidden when idle)
        progressContainer.wantsLayer = true
        progressContainer.layer?.backgroundColor = NSColor.controlBackgroundColor.cgColor
        progressContainer.isHidden = true
        progressContainer.translatesAutoresizingMaskIntoConstraints = false

        progressLabel.font = NSFont.systemFont(ofSize: 12)
        progressLabel.lineBreakMode = .byTruncatingMiddle
        progressLabel.translatesAutoresizingMaskIntoConstraints = false

        progressIndicator.style = .bar
        progressIndicator.isIndeterminate = false
        progressIndicator.minValue = 0
        progressIndicator.maxValue = 1
        progressIndicator.translatesAutoresizingMaskIntoConstraints = false

        cancelTransferButton.bezelStyle = .rounded
        cancelTransferButton.controlSize = .small
        cancelTransferButton.target = self
        cancelTransferButton.action = #selector(cancelTransferClicked)
        cancelTransferButton.translatesAutoresizingMaskIntoConstraints = false

        progressContainer.addSubview(progressLabel)
        progressContainer.addSubview(progressIndicator)
        progressContainer.addSubview(cancelTransferButton)

        // Bottom Total Commander Function-Key Bar
        let fBar = NSStackView(views: [f2Button, f3Button, f5Button, f6Button, f7Button, f8Button])
        fBar.orientation = .horizontal
        fBar.distribution = .fillEqually
        fBar.spacing = 6
        fBar.edgeInsets = NSEdgeInsets(top: 6, left: 8, bottom: 6, right: 8)
        fBar.translatesAutoresizingMaskIntoConstraints = false

        for (btn, tag) in [(f2Button, 2), (f3Button, 3), (f5Button, 5), (f6Button, 6), (f7Button, 7), (f8Button, 8)] {
            btn.bezelStyle = .rounded
            btn.font = NSFont.systemFont(ofSize: 12, weight: .medium)
            btn.tag = tag
            btn.target = self
            btn.action = #selector(functionKeyButtonClicked(_:))
        }

        let fBarContainer = NSView()
        fBarContainer.wantsLayer = true
        fBarContainer.layer?.backgroundColor = NSColor.windowBackgroundColor.cgColor
        fBarContainer.translatesAutoresizingMaskIntoConstraints = false
        fBarContainer.addSubview(fBar)

        contentView.addSubview(topBar)
        contentView.addSubview(mainSplitView)
        contentView.addSubview(progressContainer)
        contentView.addSubview(fBarContainer)

        NSLayoutConstraint.activate([
            topBar.topAnchor.constraint(equalTo: contentView.topAnchor),
            topBar.leadingAnchor.constraint(equalTo: contentView.leadingAnchor),
            topBar.trailingAnchor.constraint(equalTo: contentView.trailingAnchor),
            topBar.heightAnchor.constraint(equalToConstant: 40),

            deviceDot.leadingAnchor.constraint(equalTo: topBar.leadingAnchor, constant: 12),
            deviceDot.centerYAnchor.constraint(equalTo: topBar.centerYAnchor),

            deviceStatusLabel.leadingAnchor.constraint(equalTo: deviceDot.trailingAnchor, constant: 6),
            deviceStatusLabel.trailingAnchor.constraint(lessThanOrEqualTo: resizeCheckbox.leadingAnchor, constant: -12),
            deviceStatusLabel.centerYAnchor.constraint(equalTo: topBar.centerYAnchor),

            refreshAllButton.trailingAnchor.constraint(equalTo: topBar.trailingAnchor, constant: -12),
            refreshAllButton.centerYAnchor.constraint(equalTo: topBar.centerYAnchor),

            powerButton.trailingAnchor.constraint(equalTo: refreshAllButton.leadingAnchor, constant: -6),
            powerButton.centerYAnchor.constraint(equalTo: topBar.centerYAnchor),

            syncGalleryButton.trailingAnchor.constraint(equalTo: powerButton.leadingAnchor, constant: -6),
            syncGalleryButton.centerYAnchor.constraint(equalTo: topBar.centerYAnchor),

            wifiButton.trailingAnchor.constraint(equalTo: syncGalleryButton.leadingAnchor, constant: -6),
            wifiButton.centerYAnchor.constraint(equalTo: topBar.centerYAnchor),

            previewToggleButton.trailingAnchor.constraint(equalTo: wifiButton.leadingAnchor, constant: -6),
            previewToggleButton.centerYAnchor.constraint(equalTo: topBar.centerYAnchor),

            hiddenCheckbox.trailingAnchor.constraint(equalTo: previewToggleButton.leadingAnchor, constant: -10),
            hiddenCheckbox.centerYAnchor.constraint(equalTo: topBar.centerYAnchor),

            transcodeCheckbox.trailingAnchor.constraint(equalTo: hiddenCheckbox.leadingAnchor, constant: -10),
            transcodeCheckbox.centerYAnchor.constraint(equalTo: topBar.centerYAnchor),

            sharpenCheckbox.trailingAnchor.constraint(equalTo: transcodeCheckbox.leadingAnchor, constant: -10),
            sharpenCheckbox.centerYAnchor.constraint(equalTo: topBar.centerYAnchor),

            resizeCheckbox.trailingAnchor.constraint(equalTo: sharpenCheckbox.leadingAnchor, constant: -10),
            resizeCheckbox.centerYAnchor.constraint(equalTo: topBar.centerYAnchor),

            mainSplitView.topAnchor.constraint(equalTo: topBar.bottomAnchor),
            mainSplitView.leadingAnchor.constraint(equalTo: contentView.leadingAnchor),
            mainSplitView.trailingAnchor.constraint(equalTo: contentView.trailingAnchor),
            mainSplitView.bottomAnchor.constraint(equalTo: progressContainer.topAnchor),

            progressContainer.leadingAnchor.constraint(equalTo: contentView.leadingAnchor),
            progressContainer.trailingAnchor.constraint(equalTo: contentView.trailingAnchor),
            progressContainer.bottomAnchor.constraint(equalTo: fBarContainer.topAnchor),
            progressContainer.heightAnchor.constraint(equalToConstant: 34),

            progressLabel.leadingAnchor.constraint(equalTo: progressContainer.leadingAnchor, constant: 12),
            progressLabel.centerYAnchor.constraint(equalTo: progressContainer.centerYAnchor),
            progressLabel.widthAnchor.constraint(lessThanOrEqualToConstant: 420),

            progressIndicator.leadingAnchor.constraint(equalTo: progressLabel.trailingAnchor, constant: 12),
            progressIndicator.trailingAnchor.constraint(equalTo: cancelTransferButton.leadingAnchor, constant: -12),
            progressIndicator.centerYAnchor.constraint(equalTo: progressContainer.centerYAnchor),

            cancelTransferButton.trailingAnchor.constraint(equalTo: progressContainer.trailingAnchor, constant: -12),
            cancelTransferButton.centerYAnchor.constraint(equalTo: progressContainer.centerYAnchor),

            fBarContainer.leadingAnchor.constraint(equalTo: contentView.leadingAnchor),
            fBarContainer.trailingAnchor.constraint(equalTo: contentView.trailingAnchor),
            fBarContainer.bottomAnchor.constraint(equalTo: contentView.bottomAnchor),
            fBarContainer.heightAnchor.constraint(equalToConstant: 40),

            fBar.topAnchor.constraint(equalTo: fBarContainer.topAnchor),
            fBar.bottomAnchor.constraint(equalTo: fBarContainer.bottomAnchor),
            fBar.leadingAnchor.constraint(equalTo: fBarContainer.leadingAnchor),
            fBar.trailingAnchor.constraint(equalTo: fBarContainer.trailingAnchor)
        ])

        DispatchQueue.main.async { [weak self] in
            guard let self = self else { return }
            self.panesSplitView.setPosition(self.panesSplitView.bounds.width / 2.0, ofDividerAt: 0)
            self.macPane.focusTable()
        }
    }

    private var activePane: FilePaneViewController {
        activeSide == .mac ? macPane : framePane
    }

    private var inactivePane: FilePaneViewController {
        activeSide == .mac ? framePane : macPane
    }

    private func updateActivePaneState() {
        macPane.setActive(activeSide == .mac)
        framePane.setActive(activeSide == .frame)

        let arrow = activeSide == .mac ? "→ Frame" : "← Mac"
        f5Button.title = "F5 Copy \(arrow)"
        f6Button.title = "F6 Move \(arrow)"
    }

    // MARK: - Device Detection

    private func pollDevice(initialLoad: Bool) {
        if isTransferring { return }

        DispatchQueue.global(qos: .utility).async { [weak self] in
            do {
                let device = try ADBClient.shared.detectDevice()
                let storages = device.map { ADBClient.shared.listStorages(serial: $0.serial, useSM: initialLoad) } ?? []

                DispatchQueue.main.async {
                    guard let self = self else { return }
                    let previousSerial = self.connectedDevice?.serial
                    self.connectedDevice = device
                    self.framePane.deviceSerial = device?.serial

                    if let dev = device {
                        self.deviceDot.textColor = .systemGreen
                        let isWifi = dev.serial.contains(":")
                        let transport = isWifi ? "Wi-Fi" : "USB"
                        if isWifi, let ip = dev.serial.split(separator: ":").first {
                            ADBClient.shared.lastWifiHost = String(ip)
                        }
                        let verStr = dev.androidVersion.isEmpty ? "" : " Android \(dev.androidVersion)"
                        let hasSD = storages.contains { ($0.kind == .externalSD || $0.kind == .usbDrive) && $0.isAvailable }
                        let sdBadge = hasSD ? " • SD" : ""
                        let sleepBadge = dev.isAsleep ? " • Sleeping" : ""
                        self.deviceStatusLabel.stringValue = "\(dev.model)\(verStr) (\(transport): \(dev.serial))\(sdBadge)\(sleepBadge)"
                        self.framePane.updateFrameStorages(storages)

                        if previousSerial != dev.serial || initialLoad {
                            self.framePane.reload()
                        }
                    } else {
                        self.deviceDot.textColor = .systemRed
                        self.deviceStatusLabel.stringValue = "Disconnected — plug USB or click Wi-Fi…"
                        if previousSerial != nil || initialLoad {
                            self.framePane.reload()
                        }
                    }
                }
            } catch {
                DispatchQueue.main.async {
                    guard let self = self else { return }
                    self.deviceDot.textColor = .systemRed
                    self.deviceStatusLabel.stringValue = error.localizedDescription
                    if initialLoad {
                        self.framePane.reload()
                    }
                }
            }
        }
    }

    // MARK: - Toolbar & Menu Actions

    @objc func refreshAll() {
        macPane.reload()
        pollDevice(initialLoad: true)
    }

    @objc func connectWifiAction() {
        guard !isTransferring else { return }
        let alert = NSAlert()
        alert.messageText = "Connect to Photo Frame via Wi-Fi"
        alert.informativeText = """
        Enter the frame's IP address (port 5555 is added automatically), or click Auto-Find to scan your local Wi-Fi subnets.

        First-time setup: Connect the frame via USB once and click "Enable Persistent Wi-Fi (USB)" to keep port 5555 enabled permanently across reboots (so you can power it from a wall charger).
        """
        alert.addButton(withTitle: "Connect")
        alert.addButton(withTitle: "Auto-Find on Wi-Fi")
        alert.addButton(withTitle: "Enable Persistent Wi-Fi (USB)")
        alert.addButton(withTitle: "Cancel")

        let input = NSTextField(frame: NSRect(x: 0, y: 0, width: 320, height: 24))
        input.placeholderString = "e.g. 10.42.0.155"
        input.stringValue = ADBClient.shared.lastWifiHost ?? ""
        alert.accessoryView = input
        alert.window.initialFirstResponder = input

        let response = alert.runModal()
        switch response {
        case .alertFirstButtonReturn:
            let host = input.stringValue.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !host.isEmpty else { return }
            connectWifiHost(host)
        case .alertSecondButtonReturn:
            autoFindWifiFrame()
        case .alertThirdButtonReturn:
            enablePersistentWifiAction()
        default:
            break
        }
    }

    @objc func enablePersistentWifiAction() {
        guard !isTransferring else { return }
        isTransferring = true
        progressContainer.isHidden = false
        progressIndicator.isIndeterminate = true
        progressIndicator.startAnimation(nil)
        progressLabel.stringValue = "Enabling persistent Wi-Fi ADB (port 5555) over USB…"
        setControlsEnabled(false)

        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            do {
                let result = try ADBClient.shared.enablePersistentWifiADB()
                DispatchQueue.main.async {
                    guard let self = self else { return }
                    self.finishWifiProgress()
                    self.pollDevice(initialLoad: true)
                    let info = NSAlert()
                    info.alertStyle = .informational
                    info.messageText = "Persistent Wi-Fi ADB Enabled"
                    info.informativeText = result.details
                    info.addButton(withTitle: "OK")
                    info.runModal()
                }
            } catch {
                DispatchQueue.main.async {
                    guard let self = self else { return }
                    self.finishWifiProgress()
                    self.showError(error.localizedDescription)
                }
            }
        }
    }

    @objc func disconnectWifiAction() {
        guard !isTransferring else { return }
        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            ADBClient.shared.disconnectWifi()
            DispatchQueue.main.async {
                self?.pollDevice(initialLoad: true)
            }
        }
    }

    private func connectWifiHost(_ host: String) {
        isTransferring = true
        progressContainer.isHidden = false
        progressIndicator.isIndeterminate = true
        progressIndicator.startAnimation(nil)
        progressLabel.stringValue = "Connecting to \(host) over Wi-Fi…"
        setControlsEnabled(false)

        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            do {
                _ = try ADBClient.shared.connectWifi(host: host)
                DispatchQueue.main.async {
                    guard let self = self else { return }
                    self.finishWifiProgress()
                    self.pollDevice(initialLoad: true)
                }
            } catch {
                DispatchQueue.main.async {
                    guard let self = self else { return }
                    self.finishWifiProgress()
                    self.showError(error.localizedDescription)
                }
            }
        }
    }

    private func autoFindWifiFrame() {
        isTransferring = true
        progressContainer.isHidden = false
        progressIndicator.isIndeterminate = true
        progressIndicator.startAnimation(nil)
        let subnets = ADBClient.shared.localPrivateSubnets()
        let subnetDesc = subnets.isEmpty ? "local network" : subnets.map { "\($0).x" }.joined(separator: ", ")
        progressLabel.stringValue = "Scanning \(subnetDesc) for ADB port 5555…"
        setControlsEnabled(false)

        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            let hosts = ADBClient.shared.scanForWifiFrames(port: 5555)
            guard !hosts.isEmpty else {
                DispatchQueue.main.async {
                    guard let self = self else { return }
                    self.finishWifiProgress()
                    self.showError("No photo frame found listening on port 5555 across \(subnetDesc).\n\nMake sure the frame is powered on and connected to the same Wi-Fi network.")
                }
                return
            }

            var connectedHost: String?
            var lastError: Error?
            for ip in hosts {
                do {
                    _ = try ADBClient.shared.connectWifi(host: ip)
                    connectedHost = ip
                    break
                } catch {
                    lastError = error
                }
            }

            DispatchQueue.main.async {
                guard let self = self else { return }
                self.finishWifiProgress()
                if connectedHost != nil {
                    self.pollDevice(initialLoad: true)
                } else {
                    self.showError(lastError?.localizedDescription ?? "Found \(hosts.joined(separator: ", ")) but ADB connection failed.")
                }
            }
        }
    }

    private func finishWifiProgress() {
        progressIndicator.stopAnimation(nil)
        progressIndicator.isIndeterminate = false
        progressContainer.isHidden = true
        isTransferring = false
        setControlsEnabled(true)
    }

    @objc func syncGalleryClicked() {
        guard !isTransferring else { return }
        guard let serial = connectedDevice?.serial else {
            showError("No photo frame connected.")
            return
        }
        isTransferring = true
        progressContainer.isHidden = false
        progressIndicator.isIndeterminate = true
        progressIndicator.startAnimation(nil)
        progressLabel.stringValue = "Syncing AiMor gallery & reloading frame slideshow…"
        setControlsEnabled(false)

        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            ADBClient.shared.syncAiMorGallery(serial: serial)
            DispatchQueue.main.async {
                guard let self = self else { return }
                self.progressIndicator.stopAnimation(nil)
                self.progressIndicator.isIndeterminate = false
                self.progressContainer.isHidden = true
                self.isTransferring = false
                self.setControlsEnabled(true)
                self.framePane.reload()
            }
        }
    }

    @objc func sleepScreenAction() {
        guard !isTransferring else { return }
        guard let device = connectedDevice else {
            showError("No photo frame connected.")
            return
        }
        executeScreenPower(serial: device.serial, sleep: true)
    }

    @objc func wakeScreenAction() {
        guard !isTransferring else { return }
        guard let device = connectedDevice else {
            showError("No photo frame connected.")
            return
        }
        executeScreenPower(serial: device.serial, sleep: false)
    }

    private func executeScreenPower(serial: String, sleep: Bool) {
        isTransferring = true
        progressContainer.isHidden = false
        progressIndicator.isIndeterminate = true
        progressIndicator.startAnimation(nil)
        progressLabel.stringValue = sleep ? "Putting frame screen to sleep…" : "Waking frame screen…"
        setControlsEnabled(false)

        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            do {
                if sleep {
                    try ADBClient.shared.sleepScreen(serial: serial)
                } else {
                    try ADBClient.shared.wakeScreen(serial: serial)
                }
                DispatchQueue.main.async {
                    guard let self = self else { return }
                    self.finishWifiProgress()
                    self.pollDevice(initialLoad: false)
                }
            } catch {
                DispatchQueue.main.async {
                    guard let self = self else { return }
                    self.finishWifiProgress()
                    self.showError(error.localizedDescription)
                }
            }
        }
    }

    @objc func powerMenuAction() {
        guard !isTransferring else { return }
        guard let device = connectedDevice else {
            showError("No photo frame connected.")
            return
        }

        let screenBtn = device.isAsleep ? "Wake Screen" : "Sleep Screen"
        let stateDesc = device.isAsleep ? "currently asleep (Wi-Fi active)" : "currently awake"

        let alert = NSAlert()
        alert.alertStyle = .warning
        alert.messageText = "Power Control — \(device.model)"
        alert.informativeText = "Frame (\(device.serial)) is \(stateDesc).\n\nSleep turns the display off while keeping Wi-Fi active so you can wake it remotely later."
        alert.addButton(withTitle: screenBtn)
        alert.addButton(withTitle: "Reboot")
        alert.addButton(withTitle: "Power Off")
        alert.addButton(withTitle: "Cancel")

        let response = alert.runModal()
        switch response {
        case .alertFirstButtonReturn:
            executeScreenPower(serial: device.serial, sleep: !device.isAsleep)
        case .alertSecondButtonReturn:
            executePowerCommand(serial: device.serial, reboot: true)
        case .alertThirdButtonReturn:
            executePowerCommand(serial: device.serial, reboot: false)
        default:
            break
        }
    }

    private func executePowerCommand(serial: String, reboot: Bool) {
        isTransferring = true
        progressContainer.isHidden = false
        progressIndicator.isIndeterminate = true
        progressIndicator.startAnimation(nil)
        progressLabel.stringValue = reboot ? "Rebooting photo frame…" : "Powering off photo frame…"
        setControlsEnabled(false)

        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            do {
                if reboot {
                    try ADBClient.shared.reboot(serial: serial)
                } else {
                    try ADBClient.shared.powerOff(serial: serial)
                }
                if serial.contains(":") {
                    ADBClient.shared.disconnectWifi()
                }
                DispatchQueue.main.async {
                    guard let self = self else { return }
                    self.finishWifiProgress()
                    self.connectedDevice = nil
                    self.framePane.deviceSerial = nil
                    self.deviceDot.textColor = .systemOrange
                    self.deviceStatusLabel.stringValue = reboot ? "Frame rebooting…" : "Frame powered off"
                    self.framePane.reload()
                }
            } catch {
                DispatchQueue.main.async {
                    guard let self = self else { return }
                    self.finishWifiProgress()
                    self.showError(error.localizedDescription)
                }
            }
        }
    }

    @objc func toggleHiddenFiles() {
        let show = (hiddenCheckbox.state == .on)
        macPane.showHiddenFiles = show
        framePane.showHiddenFiles = show
        macPane.reload()
        framePane.reload()
    }

    @objc private func transcodeCheckboxToggled() {
        if transcodeCheckbox.state == .on {
            if ensureFFmpegPath(promptIfMissing: true) == nil {
                transcodeCheckbox.state = .off
            }
        }
    }

    @objc func chooseFFmpegPathAction() {
        if let picked = promptForFFmpegExecutable(showNotFoundAlert: false) {
            VideoTranscoder.shared.savedFFmpegPath = picked
            let alert = NSAlert()
            alert.messageText = "FFmpeg Configured"
            alert.informativeText = "Using ffmpeg at:\n\(picked)"
            alert.addButton(withTitle: "OK")
            alert.runModal()
        }
    }

    private func ensureFFmpegPath(promptIfMissing: Bool) -> String? {
        if let found = VideoTranscoder.shared.findFFmpegPath() {
            return found
        }
        guard promptIfMissing else { return nil }
        if let picked = promptForFFmpegExecutable(showNotFoundAlert: true) {
            VideoTranscoder.shared.savedFFmpegPath = picked
            return picked
        }
        return nil
    }

    private func promptForFFmpegExecutable(showNotFoundAlert: Bool) -> String? {
        if showNotFoundAlert {
            let alert = NSAlert()
            alert.messageText = "ffmpeg Not Found"
            alert.informativeText = "Could not find ffmpeg in /opt/local/bin, /opt/homebrew/bin, /usr/local/bin, or PATH.\n\nPlease locate your ffmpeg executable to enable video transcoding."
            alert.addButton(withTitle: "Locate ffmpeg…")
            alert.addButton(withTitle: "Cancel")
            if alert.runModal() != .alertFirstButtonReturn {
                return nil
            }
        }

        let panel = NSOpenPanel()
        panel.title = "Select ffmpeg Executable"
        panel.message = "Choose the ffmpeg binary (e.g. /opt/local/bin/ffmpeg or /usr/local/bin/ffmpeg)"
        panel.canChooseFiles = true
        panel.canChooseDirectories = false
        panel.allowsMultipleSelection = false
        panel.showsHiddenFiles = true
        if FileManager.default.fileExists(atPath: "/opt/local/bin") {
            panel.directoryURL = URL(fileURLWithPath: "/opt/local/bin")
        } else if FileManager.default.fileExists(atPath: "/usr/local/bin") {
            panel.directoryURL = URL(fileURLWithPath: "/usr/local/bin")
        }

        guard panel.runModal() == .OK, let url = panel.url else {
            return nil
        }

        guard FileManager.default.isExecutableFile(atPath: url.path) else {
            showError("The selected file is not executable:\n\(url.path)")
            return nil
        }
        return url.path
    }

    @objc func togglePreviewAction() {
        setPreviewVisible(!isPreviewVisible)
    }

    func setPreviewVisible(_ visible: Bool) {
        isPreviewVisible = visible
        previewPanel.view.isHidden = !visible
        mainSplitView.adjustSubviews()
        if visible {
            let totalW = mainSplitView.bounds.width
            if totalW > 500 {
                mainSplitView.setPosition(totalW - 320, ofDividerAt: 0)
            }
            if let entry = activePane.primarySelectedEntry() {
                previewPanel.preview(entry: entry, side: activeSide, deviceSerial: connectedDevice?.serial)
            } else {
                previewPanel.showEmpty()
            }
        }
    }

    @objc func switchPaneAction() {
        activeSide = activeSide.opposite
        activePane.focusTable()
    }

    @objc func copyAction() { performTransfer(move: false) }
    @objc func moveAction() { performTransfer(move: true) }
    @objc func newFolderAction() { performNewFolder() }
    @objc func deleteAction() { performDelete() }
    @objc func renameAction() { performRename() }

    @objc private func functionKeyButtonClicked(_ sender: NSButton) {
        handleFunctionKey(sender.tag)
    }

    @objc private func cancelTransferClicked() {
        cancelRequested = true
        VideoTranscoder.shared.cancelActiveTranscode()
        progressLabel.stringValue = "Cancelling…"
    }

    private func handleFunctionKey(_ fKey: Int) {
        switch fKey {
        case 2: performRename()
        case 3:
            if !isPreviewVisible {
                setPreviewVisible(true)
            } else if let entry = activePane.primarySelectedEntry() {
                previewPanel.preview(entry: entry, side: activeSide, deviceSerial: connectedDevice?.serial)
            }
        case 5: performTransfer(move: false)
        case 6: performTransfer(move: true)
        case 7: performNewFolder()
        case 8: performDelete()
        default: break
        }
    }

    // MARK: - File Operations

    private func performTransfer(move: Bool) {
        guard !isTransferring else { return }
        let items = activePane.selectedEntries(excludingParent: true)
        guard !items.isEmpty else {
            NSSound.beep()
            return
        }
        guard let serial = connectedDevice?.serial else {
            showError("No photo frame connected over USB.")
            return
        }

        let sourceSide = activeSide
        let destPath = inactivePane.currentPath
        let resize = (sourceSide == .mac) && (resizeCheckbox.state == .on)
        let sharpen = (sourceSide == .mac) && (sharpenCheckbox.state == .on)
        let transcode = (sourceSide == .mac) && (transcodeCheckbox.state == .on)

        var ffmpegPath: String?
        if transcode && items.contains(where: { $0.isVideo || $0.isDirectory }) {
            guard let resolved = ensureFFmpegPath(promptIfMissing: true) else {
                return
            }
            ffmpegPath = resolved
        }

        // Confirm Move or batch Copy
        let verb = move ? "Move" : "Copy"
        let destLabel = sourceSide == .mac ? "Frame: \(destPath)" : "Mac: \(destPath)"
        var notes: [String] = []
        if resize && sharpen {
            notes.append("• Photos will be center-cropped, resized to 1280×800 (or 800×1280), sharpened, and saved as .jpg (95%).")
        } else if resize {
            notes.append("• Photos will be center-cropped, resized to 1280×800 (or 800×1280), and saved as .jpg (95%).")
        } else if sharpen {
            notes.append("• Photos will be sharpened and saved as .jpg (95%).")
        }
        if transcode {
            notes.append("• Videos will be transcoded with ffmpeg to H.264/AAC MP4 (max 1280×800).")
        }
        let noteText = notes.isEmpty ? "" : "\n\n" + notes.joined(separator: "\n")

        let alert = NSAlert()
        alert.messageText = "\(verb) \(items.count) item(s)?"
        alert.informativeText = "Destination: \(destLabel)\(noteText)"
        alert.addButton(withTitle: verb)
        alert.addButton(withTitle: "Cancel")
        if alert.runModal() != .alertFirstButtonReturn {
            return
        }

        executeTransfer(
            items: items,
            sourceSide: sourceSide,
            destPath: destPath,
            serial: serial,
            move: move,
            resize: resize,
            sharpen: sharpen,
            transcode: transcode,
            ffmpegPath: ffmpegPath
        )
    }

    private func executeTransfer(
        items: [FileEntry],
        sourceSide: PaneSide,
        destPath: String,
        serial: String,
        move: Bool,
        resize: Bool,
        sharpen: Bool = false,
        transcode: Bool = false,
        ffmpegPath: String? = nil
    ) {
        isTransferring = true
        cancelRequested = false
        progressContainer.isHidden = false
        progressIndicator.isIndeterminate = false
        progressIndicator.doubleValue = 0
        progressLabel.stringValue = "Starting…"
        setControlsEnabled(false)

        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            var errors: [String] = []
            var pushedAnyVideo = false
            let verb = move ? "Moving" : "Copying"

            var totalFiles = items.count
            if sourceSide == .mac {
                DispatchQueue.main.async {
                    self?.progressLabel.stringValue = "Counting files in \(items.count) item(s)…"
                    self?.progressIndicator.isIndeterminate = true
                    self?.progressIndicator.startAnimation(nil)
                }
                let localURLs = items.map { URL(fileURLWithPath: $0.path) }
                totalFiles = ADBClient.shared.countLocalFiles(at: localURLs)
            }

            let denom = Double(max(1, totalFiles))
            var completedFiles = 0

            for (index, item) in items.enumerated() {
                if self?.cancelRequested == true { break }
                if item.isVideo || item.isDirectory { pushedAnyVideo = true }

                if sourceSide != .mac || totalFiles == 0 {
                    DispatchQueue.main.async {
                        self?.progressIndicator.stopAnimation(nil)
                        self?.progressIndicator.isIndeterminate = false
                        self?.progressLabel.stringValue = "\(verb) (\(index + 1)/\(items.count)): \(item.name)"
                        self?.progressIndicator.doubleValue = Double(index) / Double(max(1, items.count))
                    }
                }

                do {
                    if sourceSide == .mac {
                        let localURL = URL(fileURLWithPath: item.path)
                        try ADBClient.shared.push(
                            serial: serial,
                            localURL: localURL,
                            remoteDir: destPath,
                            resizeImages: resize,
                            sharpenImages: sharpen,
                            transcodeVideos: transcode,
                            ffmpegPath: ffmpegPath,
                            isCancelled: { [weak self] in self?.cancelRequested == true },
                            onFileEvent: { [weak self] event in
                                switch event {
                                case .preparing(let fileName, let action, let subFraction):
                                    let current = min(completedFiles + 1, max(1, totalFiles))
                                    let pctText = subFraction.map { " — \(Int(round($0 * 100)))%" } ?? ""
                                    let frac = (Double(completedFiles) + (subFraction ?? 0.0) * 0.75) / denom
                                    DispatchQueue.main.async {
                                        guard let self = self else { return }
                                        self.progressIndicator.stopAnimation(nil)
                                        self.progressIndicator.isIndeterminate = false
                                        self.progressLabel.stringValue = "\(action) (\(current)/\(totalFiles)): \(fileName)\(pctText)"
                                        self.progressIndicator.doubleValue = frac
                                    }
                                case .uploading(let fileName):
                                    let current = min(completedFiles + 1, max(1, totalFiles))
                                    let frac = (Double(completedFiles) + 0.5) / denom
                                    DispatchQueue.main.async {
                                        guard let self = self else { return }
                                        self.progressIndicator.stopAnimation(nil)
                                        self.progressIndicator.isIndeterminate = false
                                        self.progressLabel.stringValue = "\(verb) (\(current)/\(totalFiles)): \(fileName)"
                                        self.progressIndicator.doubleValue = frac
                                    }
                                case .finished(let fileName):
                                    completedFiles += 1
                                    let done = completedFiles
                                    let frac = Double(done) / denom
                                    DispatchQueue.main.async {
                                        guard let self = self else { return }
                                        self.progressIndicator.stopAnimation(nil)
                                        self.progressIndicator.isIndeterminate = false
                                        self.progressLabel.stringValue = "\(verb) (\(done)/\(totalFiles)): \(fileName)"
                                        self.progressIndicator.doubleValue = frac
                                    }
                                }
                            }
                        )
                        if move {
                            try FileManager.default.trashItem(at: localURL, resultingItemURL: nil)
                        }
                    } else {
                        let localDir = URL(fileURLWithPath: destPath)
                        try ADBClient.shared.pull(serial: serial, remotePath: item.path, localDir: localDir)
                        if move {
                            try ADBClient.shared.delete(serial: serial, remotePath: item.path)
                        }
                    }
                } catch VideoTranscodeError.cancelled {
                    break
                } catch {
                    errors.append("\(item.name): \(error.localizedDescription)")
                }
            }

            if sourceSide == .mac || move {
                DispatchQueue.main.async {
                    self?.progressLabel.stringValue = "Syncing frame gallery…"
                    self?.progressIndicator.isIndeterminate = true
                    self?.progressIndicator.startAnimation(nil)
                }
                // Give MediaScanner time to index newly pushed photos/videos before syncing AiMor
                Thread.sleep(forTimeInterval: pushedAnyVideo ? 2.0 : 0.8)
                ADBClient.shared.syncAiMorGallery(serial: serial)
            }

            DispatchQueue.main.async {
                guard let self = self else { return }
                self.isTransferring = false
                self.progressIndicator.stopAnimation(nil)
                self.progressIndicator.isIndeterminate = false
                self.progressIndicator.doubleValue = 1.0
                self.progressContainer.isHidden = true
                self.setControlsEnabled(true)
                self.macPane.reload()
                self.framePane.reload()

                if !errors.isEmpty {
                    self.showError("Some items failed:\n\n" + errors.prefix(8).joined(separator: "\n"))
                }
            }
        }
    }

    private func performNewFolder() {
        guard !isTransferring else { return }
        let side = activeSide
        if side == .frame && connectedDevice == nil {
            showError("No photo frame connected.")
            return
        }

        let alert = NSAlert()
        alert.messageText = "New Folder"
        alert.informativeText = "Create folder in \(side == .mac ? "Mac" : "Frame"): \(activePane.currentPath)"
        alert.addButton(withTitle: "Create")
        alert.addButton(withTitle: "Cancel")

        let input = NSTextField(frame: NSRect(x: 0, y: 0, width: 280, height: 24))
        input.placeholderString = "Folder name"
        alert.accessoryView = input
        alert.window.initialFirstResponder = input

        guard alert.runModal() == .alertFirstButtonReturn else { return }
        let name = input.stringValue.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !name.isEmpty, !name.contains("/") else {
            showError("Invalid folder name.")
            return
        }

        let targetPath = Formatters.joinPOSIX(activePane.currentPath, name)
        if side == .mac {
            do {
                try FileManager.default.createDirectory(atPath: targetPath, withIntermediateDirectories: true)
                macPane.reload(selectItemNamed: name)
            } catch {
                showError(error.localizedDescription)
            }
        } else if let serial = connectedDevice?.serial {
            DispatchQueue.global(qos: .userInitiated).async { [weak self] in
                do {
                    try ADBClient.shared.mkdir(serial: serial, remotePath: targetPath)
                    DispatchQueue.main.async {
                        self?.framePane.reload(selectItemNamed: name)
                    }
                } catch {
                    DispatchQueue.main.async {
                        self?.showError(error.localizedDescription)
                    }
                }
            }
        }
    }

    private func performRename() {
        guard !isTransferring else { return }
        let sel = activePane.selectedEntries(excludingParent: true)
        guard let item = sel.first, sel.count == 1 else {
            NSSound.beep()
            return
        }
        let side = activeSide
        if side == .frame && connectedDevice == nil {
            showError("No photo frame connected.")
            return
        }

        let alert = NSAlert()
        alert.messageText = "Rename"
        alert.informativeText = "Enter a new name for \"\(item.name)\":"
        alert.addButton(withTitle: "Rename")
        alert.addButton(withTitle: "Cancel")

        let input = NSTextField(frame: NSRect(x: 0, y: 0, width: 300, height: 24))
        input.stringValue = item.name
        alert.accessoryView = input
        alert.window.initialFirstResponder = input

        guard alert.runModal() == .alertFirstButtonReturn else { return }
        let newName = input.stringValue.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !newName.isEmpty, !newName.contains("/"), newName != item.name else { return }

        let newPath = Formatters.joinPOSIX(activePane.currentPath, newName)
        if side == .mac {
            do {
                try FileManager.default.moveItem(atPath: item.path, toPath: newPath)
                macPane.reload(selectItemNamed: newName)
            } catch {
                showError(error.localizedDescription)
            }
        } else if let serial = connectedDevice?.serial {
            DispatchQueue.global(qos: .userInitiated).async { [weak self] in
                do {
                    try ADBClient.shared.rename(serial: serial, oldPath: item.path, newPath: newPath)
                    ADBClient.shared.syncAiMorGallery(serial: serial)
                    DispatchQueue.main.async {
                        self?.framePane.reload(selectItemNamed: newName)
                    }
                } catch {
                    DispatchQueue.main.async {
                        self?.showError(error.localizedDescription)
                    }
                }
            }
        }
    }

    private func performDelete() {
        guard !isTransferring else { return }
        let items = activePane.selectedEntries(excludingParent: true)
        guard !items.isEmpty else {
            NSSound.beep()
            return
        }

        let side = activeSide
        if side == .frame && connectedDevice == nil {
            showError("No photo frame connected.")
            return
        }

        let alert = NSAlert()
        alert.alertStyle = .warning
        if side == .mac {
            alert.messageText = "Move \(items.count) local item(s) to Trash?"
            alert.informativeText = items.prefix(5).map(\.name).joined(separator: "\n")
                + (items.count > 5 ? "\n…and \(items.count - 5) more" : "")
            alert.addButton(withTitle: "Move to Trash")
        } else {
            alert.messageText = "Permanently delete \(items.count) item(s) from Photo Frame?"
            alert.informativeText = "This cannot be undone:\n" + items.prefix(5).map(\.name).joined(separator: "\n")
                + (items.count > 5 ? "\n…and \(items.count - 5) more" : "")
            alert.addButton(withTitle: "Delete")
        }
        alert.addButton(withTitle: "Cancel")

        guard alert.runModal() == .alertFirstButtonReturn else { return }

        isTransferring = true
        progressContainer.isHidden = false
        progressIndicator.doubleValue = 0
        setControlsEnabled(false)

        let serial = connectedDevice?.serial
        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            var errors: [String] = []
            for (idx, item) in items.enumerated() {
                DispatchQueue.main.async {
                    self?.progressLabel.stringValue = "Deleting (\(idx + 1)/\(items.count)): \(item.name)"
                    self?.progressIndicator.doubleValue = Double(idx) / Double(max(1, items.count))
                }
                do {
                    if side == .mac {
                        try FileManager.default.trashItem(at: URL(fileURLWithPath: item.path), resultingItemURL: nil)
                    } else if let serial = serial {
                        try ADBClient.shared.delete(serial: serial, remotePath: item.path)
                    }
                } catch {
                    errors.append("\(item.name): \(error.localizedDescription)")
                }
            }

            if side == .frame, let serial = serial {
                DispatchQueue.main.async {
                    self?.progressLabel.stringValue = "Syncing frame gallery…"
                    self?.progressIndicator.doubleValue = 1.0
                }
                ADBClient.shared.syncAiMorGallery(serial: serial)
            }

            DispatchQueue.main.async {
                guard let self = self else { return }
                self.isTransferring = false
                self.progressContainer.isHidden = true
                self.setControlsEnabled(true)
                self.activePane.reload()
                if !errors.isEmpty {
                    self.showError("Delete errors:\n" + errors.joined(separator: "\n"))
                }
            }
        }
    }

    private func setControlsEnabled(_ enabled: Bool) {
        for btn in [f2Button, f3Button, f5Button, f6Button, f7Button, f8Button, wifiButton, syncGalleryButton, powerButton, refreshAllButton] {
            btn.isEnabled = enabled
        }
    }

    private func showError(_ message: String) {
        let alert = NSAlert()
        alert.alertStyle = .warning
        alert.messageText = "FrameCommander"
        alert.informativeText = message
        alert.addButton(withTitle: "OK")
        alert.runModal()
    }

    // MARK: - FilePaneDelegate

    func filePaneDidActivate(_ pane: FilePaneViewController) {
        if activeSide != pane.side {
            activeSide = pane.side
        }
    }

    func filePaneDidRequestSwitchPane(_ pane: FilePaneViewController) {
        switchPaneAction()
    }

    func filePane(_ pane: FilePaneViewController, didSelectEntry entry: FileEntry?) {
        guard isPreviewVisible, pane.side == activeSide else { return }
        if let entry = entry {
            previewPanel.preview(entry: entry, side: pane.side, deviceSerial: connectedDevice?.serial)
        } else {
            previewPanel.showEmpty()
        }
    }

    func filePane(_ pane: FilePaneViewController, didRequestPreview entry: FileEntry) {
        activeSide = pane.side
        if !isPreviewVisible {
            setPreviewVisible(true)
        }
        previewPanel.preview(entry: entry, side: pane.side, deviceSerial: connectedDevice?.serial)
    }

    func filePane(_ pane: FilePaneViewController, didRequestAction fKey: Int) {
        activeSide = pane.side
        handleFunctionKey(fKey)
    }

    func filePane(_ pane: FilePaneViewController, didReceiveFinderDrop urls: [URL]) {
        guard !isTransferring, let serial = connectedDevice?.serial else { return }
        let entries: [FileEntry] = urls.map { url in
            var isDir: ObjCBool = false
            FileManager.default.fileExists(atPath: url.path, isDirectory: &isDir)
            let attrs = try? FileManager.default.attributesOfItem(atPath: url.path)
            let size = (attrs?[.size] as? Int64) ?? 0
            return FileEntry(name: url.lastPathComponent, path: url.path, isDirectory: isDir.boolValue, size: size, modifiedDate: nil)
        }
        let resize = (resizeCheckbox.state == .on)
        let sharpen = (sharpenCheckbox.state == .on)
        let transcode = (transcodeCheckbox.state == .on)
        var ffmpegPath: String?
        if transcode && entries.contains(where: { $0.isVideo || $0.isDirectory }) {
            guard let resolved = ensureFFmpegPath(promptIfMissing: true) else { return }
            ffmpegPath = resolved
        }
        executeTransfer(
            items: entries,
            sourceSide: .mac,
            destPath: framePane.currentPath,
            serial: serial,
            move: false,
            resize: resize,
            sharpen: sharpen,
            transcode: transcode,
            ffmpegPath: ffmpegPath
        )
    }

    func filePaneDidRequestRescanStorages(_ pane: FilePaneViewController) {
        pollDevice(initialLoad: true)
    }

    // MARK: - NSSplitViewDelegate

    func splitView(_ splitView: NSSplitView, constrainMinCoordinate proposedMinimumPosition: CGFloat, ofSubviewAt dividerIndex: Int) -> CGFloat {
        return splitView == panesSplitView ? 300 : 620
    }

    func splitView(_ splitView: NSSplitView, constrainMaxCoordinate proposedMaximumPosition: CGFloat, ofSubviewAt dividerIndex: Int) -> CGFloat {
        return splitView == panesSplitView ? splitView.bounds.width - 300 : splitView.bounds.width - 240
    }
}
