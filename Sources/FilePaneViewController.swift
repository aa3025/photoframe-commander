import Cocoa

protocol CommanderTableViewDelegate: AnyObject {
    func tableViewDidBecomeActive(_ tableView: CommanderTableView)
    func tableViewDidPressTab(_ tableView: CommanderTableView)
    func tableViewDidPressReturn(_ tableView: CommanderTableView)
    func tableViewDidPressBackspace(_ tableView: CommanderTableView, commandKey: Bool)
    func tableViewDidPressSpace(_ tableView: CommanderTableView)
    func tableViewDidPressFunctionKey(_ tableView: CommanderTableView, fKey: Int)
    func tableView(_ tableView: CommanderTableView, didReceiveDroppedFileURLs urls: [URL])
}

final class CommanderTableView: NSTableView {
    weak var commanderDelegate: CommanderTableViewDelegate?

    override func becomeFirstResponder() -> Bool {
        let ok = super.becomeFirstResponder()
        if ok {
            commanderDelegate?.tableViewDidBecomeActive(self)
        }
        return ok
    }

    override func mouseDown(with event: NSEvent) {
        commanderDelegate?.tableViewDidBecomeActive(self)
        super.mouseDown(with: event)
    }

    override func rightMouseDown(with event: NSEvent) {
        commanderDelegate?.tableViewDidBecomeActive(self)
        let point = convert(event.locationInWindow, from: nil)
        let clickedRow = row(at: point)
        if clickedRow >= 0 && !selectedRowIndexes.contains(clickedRow) {
            selectRowIndexes(IndexSet(integer: clickedRow), byExtendingSelection: false)
        }
        super.rightMouseDown(with: event)
    }

    override func keyDown(with event: NSEvent) {
        let mods = event.modifierFlags.intersection(.deviceIndependentFlagsMask)

        switch event.keyCode {
        case 48: // Tab
            commanderDelegate?.tableViewDidPressTab(self)
            return
        case 36, 76: // Return / Enter
            commanderDelegate?.tableViewDidPressReturn(self)
            return
        case 51: // Backspace / Delete
            commanderDelegate?.tableViewDidPressBackspace(self, commandKey: mods.contains(.command))
            return
        case 126 where mods.contains(.command): // Cmd + Up Arrow -> Parent folder
            commanderDelegate?.tableViewDidPressBackspace(self, commandKey: false)
            return
        case 49: // Space
            commanderDelegate?.tableViewDidPressSpace(self)
            return
        case 120: // F2
            commanderDelegate?.tableViewDidPressFunctionKey(self, fKey: 2)
            return
        case 99: // F3
            commanderDelegate?.tableViewDidPressFunctionKey(self, fKey: 3)
            return
        case 96: // F5
            commanderDelegate?.tableViewDidPressFunctionKey(self, fKey: 5)
            return
        case 97: // F6
            commanderDelegate?.tableViewDidPressFunctionKey(self, fKey: 6)
            return
        case 98: // F7
            commanderDelegate?.tableViewDidPressFunctionKey(self, fKey: 7)
            return
        case 100: // F8
            commanderDelegate?.tableViewDidPressFunctionKey(self, fKey: 8)
            return
        default:
            super.keyDown(with: event)
        }
    }
}

protocol FilePaneDelegate: AnyObject {
    func filePaneDidActivate(_ pane: FilePaneViewController)
    func filePaneDidRequestSwitchPane(_ pane: FilePaneViewController)
    func filePane(_ pane: FilePaneViewController, didSelectEntry entry: FileEntry?)
    func filePane(_ pane: FilePaneViewController, didRequestPreview entry: FileEntry)
    func filePane(_ pane: FilePaneViewController, didRequestAction fKey: Int)
    func filePane(_ pane: FilePaneViewController, didReceiveFinderDrop urls: [URL])
    func filePaneDidRequestRescanStorages(_ pane: FilePaneViewController)
}

final class FilePaneViewController: NSViewController, NSTableViewDataSource, NSTableViewDelegate, NSTextFieldDelegate, CommanderTableViewDelegate {
    let side: PaneSide
    weak var delegate: FilePaneDelegate?

    private(set) var currentPath: String
    private(set) var entries: [FileEntry] = []
    private(set) var isActivePane: Bool = false {
        didSet { updateHeaderAppearance() }
    }

    var showHiddenFiles: Bool = false
    var deviceSerial: String?

    private var sortColumn: SortColumn = .name
    private var sortAscending: Bool = true
    private var diskUsageText: String = ""
    private var loadGeneration: Int = 0
    private var frameStorages: [FrameStorage] = []

    // UI elements
    private let headerBar = NSView()
    private let titleLabel = NSTextField(labelWithString: "")
    private let spinner = NSProgressIndicator()
    private let quickBarStack = NSStackView()
    private let upButton = NSButton(title: "↑", target: nil, action: nil)
    private let pathField = NSTextField()
    private let refreshButton = NSButton(title: "↻", target: nil, action: nil)
    private let scrollView = NSScrollView()
    private let tableView = CommanderTableView()
    private let statusLabel = NSTextField(labelWithString: "")
    private let emptyOverlayLabel = NSTextField(wrappingLabelWithString: "")

    init(side: PaneSide, initialPath: String) {
        self.side = side
        self.currentPath = initialPath
        super.init(nibName: nil, bundle: nil)
    }

    required init?(coder: NSCoder) {
        fatalError("init(coder:) not supported")
    }

    override func loadView() {
        let root = NSView(frame: NSRect(x: 0, y: 0, width: 520, height: 600))
        root.wantsLayer = true
        self.view = root
        setupUI()
        rebuildQuickBar()
    }

    private func setupUI() {
        // Header bar (Total Commander active/inactive banner)
        headerBar.wantsLayer = true
        headerBar.translatesAutoresizingMaskIntoConstraints = false

        titleLabel.font = NSFont.systemFont(ofSize: 12, weight: .bold)
        titleLabel.stringValue = side == .mac ? "MAC (LOCAL)" : "PHOTO FRAME (ADB)"
        titleLabel.translatesAutoresizingMaskIntoConstraints = false
        headerBar.addSubview(titleLabel)

        spinner.style = .spinning
        spinner.controlSize = .small
        spinner.isDisplayedWhenStopped = false
        spinner.translatesAutoresizingMaskIntoConstraints = false
        headerBar.addSubview(spinner)

        // Quick jump buttons bar
        quickBarStack.orientation = .horizontal
        quickBarStack.alignment = .centerY
        quickBarStack.spacing = 4
        quickBarStack.edgeInsets = NSEdgeInsets(top: 2, left: 6, bottom: 2, right: 6)
        quickBarStack.translatesAutoresizingMaskIntoConstraints = false

        let quickScroll = NSScrollView()
        quickScroll.hasHorizontalScroller = false
        quickScroll.hasVerticalScroller = false
        quickScroll.drawsBackground = false
        quickScroll.documentView = quickBarStack
        quickScroll.translatesAutoresizingMaskIntoConstraints = false

        // Path navigation bar
        upButton.bezelStyle = .rounded
        upButton.controlSize = .small
        upButton.toolTip = "Parent directory (Backspace)"
        upButton.target = self
        upButton.action = #selector(goUp)
        upButton.translatesAutoresizingMaskIntoConstraints = false

        pathField.font = NSFont.monospacedSystemFont(ofSize: 12, weight: .regular)
        pathField.stringValue = currentPath
        pathField.delegate = self
        pathField.lineBreakMode = .byTruncatingHead
        pathField.translatesAutoresizingMaskIntoConstraints = false

        refreshButton.bezelStyle = .rounded
        refreshButton.controlSize = .small
        refreshButton.toolTip = "Refresh pane"
        refreshButton.target = self
        refreshButton.action = #selector(refreshClicked)
        refreshButton.translatesAutoresizingMaskIntoConstraints = false

        let navRow = NSView()
        navRow.translatesAutoresizingMaskIntoConstraints = false
        navRow.addSubview(upButton)
        navRow.addSubview(pathField)
        navRow.addSubview(refreshButton)

        // TableView
        tableView.commanderDelegate = self
        tableView.dataSource = self
        tableView.delegate = self
        tableView.usesAlternatingRowBackgroundColors = true
        tableView.allowsMultipleSelection = true
        tableView.rowHeight = 22
        tableView.intercellSpacing = NSSize(width: 6, height: 1)
        tableView.columnAutoresizingStyle = .firstColumnOnlyAutoresizingStyle
        tableView.doubleAction = #selector(tableDoubleClicked)
        tableView.target = self
        tableView.menu = buildContextMenu()

        if side == .frame {
            tableView.registerForDraggedTypes([.fileURL])
        }

        let nameCol = NSTableColumn(identifier: NSUserInterfaceItemIdentifier("name"))
        nameCol.title = "Name"
        nameCol.width = 280
        nameCol.minWidth = 140
        nameCol.sortDescriptorPrototype = NSSortDescriptor(key: "name", ascending: true)

        let sizeCol = NSTableColumn(identifier: NSUserInterfaceItemIdentifier("size"))
        sizeCol.title = "Size"
        sizeCol.width = 85
        sizeCol.minWidth = 65
        sizeCol.maxWidth = 130
        sizeCol.sortDescriptorPrototype = NSSortDescriptor(key: "size", ascending: true)

        let dateCol = NSTableColumn(identifier: NSUserInterfaceItemIdentifier("date"))
        dateCol.title = "Modified"
        dateCol.width = 125
        dateCol.minWidth = 105
        dateCol.maxWidth = 165
        dateCol.sortDescriptorPrototype = NSSortDescriptor(key: "date", ascending: true)

        tableView.addTableColumn(nameCol)
        tableView.addTableColumn(sizeCol)
        tableView.addTableColumn(dateCol)

        scrollView.documentView = tableView
        scrollView.hasVerticalScroller = true
        scrollView.hasHorizontalScroller = false
        scrollView.borderType = .bezelBorder
        scrollView.translatesAutoresizingMaskIntoConstraints = false

        // Empty / disconnected overlay
        emptyOverlayLabel.alignment = .center
        emptyOverlayLabel.font = NSFont.systemFont(ofSize: 13)
        emptyOverlayLabel.textColor = .secondaryLabelColor
        emptyOverlayLabel.isHidden = true
        emptyOverlayLabel.translatesAutoresizingMaskIntoConstraints = false

        // Status strip
        statusLabel.font = NSFont.systemFont(ofSize: 11)
        statusLabel.textColor = .secondaryLabelColor
        statusLabel.lineBreakMode = .byTruncatingTail
        statusLabel.translatesAutoresizingMaskIntoConstraints = false

        let statusBar = NSView()
        statusBar.wantsLayer = true
        statusBar.layer?.backgroundColor = NSColor.controlBackgroundColor.cgColor
        statusBar.translatesAutoresizingMaskIntoConstraints = false
        statusBar.addSubview(statusLabel)

        view.addSubview(headerBar)
        view.addSubview(quickScroll)
        view.addSubview(navRow)
        view.addSubview(scrollView)
        view.addSubview(emptyOverlayLabel)
        view.addSubview(statusBar)

        NSLayoutConstraint.activate([
            headerBar.topAnchor.constraint(equalTo: view.topAnchor),
            headerBar.leadingAnchor.constraint(equalTo: view.leadingAnchor),
            headerBar.trailingAnchor.constraint(equalTo: view.trailingAnchor),
            headerBar.heightAnchor.constraint(equalToConstant: 26),

            titleLabel.leadingAnchor.constraint(equalTo: headerBar.leadingAnchor, constant: 10),
            titleLabel.centerYAnchor.constraint(equalTo: headerBar.centerYAnchor),

            spinner.trailingAnchor.constraint(equalTo: headerBar.trailingAnchor, constant: -10),
            spinner.centerYAnchor.constraint(equalTo: headerBar.centerYAnchor),

            quickScroll.topAnchor.constraint(equalTo: headerBar.bottomAnchor, constant: 2),
            quickScroll.leadingAnchor.constraint(equalTo: view.leadingAnchor),
            quickScroll.trailingAnchor.constraint(equalTo: view.trailingAnchor),
            quickScroll.heightAnchor.constraint(equalToConstant: 28),

            navRow.topAnchor.constraint(equalTo: quickScroll.bottomAnchor, constant: 2),
            navRow.leadingAnchor.constraint(equalTo: view.leadingAnchor, constant: 6),
            navRow.trailingAnchor.constraint(equalTo: view.trailingAnchor, constant: -6),
            navRow.heightAnchor.constraint(equalToConstant: 26),

            upButton.leadingAnchor.constraint(equalTo: navRow.leadingAnchor),
            upButton.centerYAnchor.constraint(equalTo: navRow.centerYAnchor),
            upButton.widthAnchor.constraint(equalToConstant: 28),

            pathField.leadingAnchor.constraint(equalTo: upButton.trailingAnchor, constant: 4),
            pathField.trailingAnchor.constraint(equalTo: refreshButton.leadingAnchor, constant: -4),
            pathField.centerYAnchor.constraint(equalTo: navRow.centerYAnchor),

            refreshButton.trailingAnchor.constraint(equalTo: navRow.trailingAnchor),
            refreshButton.centerYAnchor.constraint(equalTo: navRow.centerYAnchor),
            refreshButton.widthAnchor.constraint(equalToConstant: 28),

            scrollView.topAnchor.constraint(equalTo: navRow.bottomAnchor, constant: 4),
            scrollView.leadingAnchor.constraint(equalTo: view.leadingAnchor, constant: 6),
            scrollView.trailingAnchor.constraint(equalTo: view.trailingAnchor, constant: -6),
            scrollView.bottomAnchor.constraint(equalTo: statusBar.topAnchor, constant: -2),

            emptyOverlayLabel.centerXAnchor.constraint(equalTo: scrollView.centerXAnchor),
            emptyOverlayLabel.centerYAnchor.constraint(equalTo: scrollView.centerYAnchor),
            emptyOverlayLabel.leadingAnchor.constraint(greaterThanOrEqualTo: scrollView.leadingAnchor, constant: 24),
            emptyOverlayLabel.trailingAnchor.constraint(lessThanOrEqualTo: scrollView.trailingAnchor, constant: -24),

            statusBar.leadingAnchor.constraint(equalTo: view.leadingAnchor),
            statusBar.trailingAnchor.constraint(equalTo: view.trailingAnchor),
            statusBar.bottomAnchor.constraint(equalTo: view.bottomAnchor),
            statusBar.heightAnchor.constraint(equalToConstant: 22),

            statusLabel.leadingAnchor.constraint(equalTo: statusBar.leadingAnchor, constant: 8),
            statusLabel.trailingAnchor.constraint(equalTo: statusBar.trailingAnchor, constant: -8),
            statusLabel.centerYAnchor.constraint(equalTo: statusBar.centerYAnchor)
        ])

        updateHeaderAppearance()
    }

    private func buildContextMenu() -> NSMenu {
        let menu = NSMenu()
        menu.addItem(withTitle: "Preview (F3 / Space)", action: #selector(ctxPreview), keyEquivalent: "")
        menu.addItem(.separator())
        let copyTitle = side == .mac ? "Copy to Photo Frame (F5)" : "Copy to Mac (F5)"
        let moveTitle = side == .mac ? "Move to Photo Frame (F6)" : "Move to Mac (F6)"
        menu.addItem(withTitle: copyTitle, action: #selector(ctxCopy), keyEquivalent: "")
        menu.addItem(withTitle: moveTitle, action: #selector(ctxMove), keyEquivalent: "")
        menu.addItem(.separator())
        menu.addItem(withTitle: "Rename… (F2)", action: #selector(ctxRename), keyEquivalent: "")
        menu.addItem(withTitle: "New Folder… (F7)", action: #selector(ctxNewFolder), keyEquivalent: "")
        menu.addItem(withTitle: "Delete… (F8)", action: #selector(ctxDelete), keyEquivalent: "")
        if side == .mac {
            menu.addItem(.separator())
            menu.addItem(withTitle: "Reveal in Finder", action: #selector(ctxRevealInFinder), keyEquivalent: "")
        }
        for item in menu.items {
            item.target = self
        }
        return menu
    }

    func setActive(_ active: Bool) {
        isActivePane = active
    }

    func focusTable() {
        view.window?.makeFirstResponder(tableView)
        if tableView.selectedRowIndexes.isEmpty && !entries.isEmpty {
            tableView.selectRowIndexes(IndexSet(integer: 0), byExtendingSelection: false)
        }
    }

    private func updateHeaderAppearance() {
        if isActivePane {
            headerBar.layer?.backgroundColor = NSColor.controlAccentColor.cgColor
            titleLabel.textColor = .white
        } else {
            headerBar.layer?.backgroundColor = NSColor.controlBackgroundColor.cgColor
            titleLabel.textColor = .secondaryLabelColor
        }
    }

    func updateFrameStorages(_ storages: [FrameStorage]) {
        guard side == .frame else { return }
        if storages != frameStorages {
            frameStorages = storages
            rebuildQuickBar()
        }
    }

    private func rebuildQuickBar() {
        for sub in quickBarStack.arrangedSubviews {
            quickBarStack.removeArrangedSubview(sub)
            sub.removeFromSuperview()
        }

        if side == .mac {
            let home = NSHomeDirectory()
            let items: [(String, String)] = [
                ("Home", home),
                ("Pictures", home + "/Pictures"),
                ("Desktop", home + "/Desktop"),
                ("Downloads", home + "/Downloads"),
                ("Volumes", "/Volumes")
            ]
            for (title, path) in items {
                let btn = makeQuickButton(title: title, path: path, enabled: true)
                quickBarStack.addArrangedSubview(btn)
            }
        } else {
            let storages = frameStorages.isEmpty ? [
                FrameStorage(id: "pictures", label: "Pictures", path: "/sdcard/Pictures", kind: .internalPictures, isAvailable: true),
                FrameStorage(id: "aimor", label: "Wi-Fi Photos", path: "/sdcard/aimor/image", kind: .wifiPhotos, isAvailable: true),
                FrameStorage(id: "internal", label: "Internal (/sdcard)", path: "/sdcard", kind: .internalRoot, isAvailable: true),
                FrameStorage(id: "sd-none", label: "SD Card (none)", path: "/storage", kind: .externalSD, isAvailable: false)
            ] : frameStorages

            for storage in storages {
                let btn = makeQuickButton(title: storage.label, path: storage.path, enabled: true)
                if !storage.isAvailable {
                    btn.contentTintColor = .secondaryLabelColor
                    btn.toolTip = "No external SD card detected. Insert an SD card and click to rescan."
                    btn.action = #selector(rescanStoragesClicked)
                }
                quickBarStack.addArrangedSubview(btn)
            }
        }
    }

    private func makeQuickButton(title: String, path: String, enabled: Bool) -> NSButton {
        let btn = NSButton(title: title, target: self, action: #selector(quickJumpClicked(_:)))
        btn.bezelStyle = .recessed
        btn.controlSize = .small
        btn.font = NSFont.systemFont(ofSize: 11, weight: .medium)
        btn.identifier = NSUserInterfaceItemIdentifier(path)
        btn.isEnabled = enabled
        return btn
    }

    @objc private func quickJumpClicked(_ sender: NSButton) {
        delegate?.filePaneDidActivate(self)
        guard let targetPath = sender.identifier?.rawValue else { return }
        navigate(to: targetPath)
    }

    @objc private func rescanStoragesClicked() {
        delegate?.filePaneDidActivate(self)
        delegate?.filePaneDidRequestRescanStorages(self)
    }

    func navigate(to path: String, selectItemNamed: String? = nil) {
        currentPath = path.isEmpty ? "/" : path
        pathField.stringValue = currentPath
        reload(selectItemNamed: selectItemNamed)
    }

    func reload(selectItemNamed: String? = nil) {
        loadGeneration += 1
        let gen = loadGeneration
        let targetPath = currentPath
        let hidden = showHiddenFiles

        if side == .mac {
            spinner.startAnimation(nil)
            DispatchQueue.global(qos: .userInitiated).async { [weak self] in
                let result = self?.loadLocalDirectory(path: targetPath, showHidden: hidden)
                let usage = self?.localDiskUsage(path: targetPath)
                DispatchQueue.main.async {
                    guard let self = self, self.loadGeneration == gen else { return }
                    self.spinner.stopAnimation(nil)
                    switch result {
                    case .success(let list):
                        self.diskUsageText = usage ?? ""
                        self.applyEntries(list, selectItemNamed: selectItemNamed)
                        self.emptyOverlayLabel.isHidden = !list.isEmpty
                        if list.isEmpty {
                            self.emptyOverlayLabel.stringValue = "Folder is empty"
                        }
                    case .failure(let err):
                        self.applyEntries([], selectItemNamed: nil)
                        self.emptyOverlayLabel.stringValue = err.localizedDescription
                        self.emptyOverlayLabel.isHidden = false
                    case .none:
                        break
                    }
                }
            }
        } else {
            guard let serial = deviceSerial else {
                entries = []
                tableView.reloadData()
                diskUsageText = ""
                emptyOverlayLabel.stringValue = "Photo frame not connected.\nPlug in PF1001 via USB or click Wi-Fi… to connect wirelessly."
                emptyOverlayLabel.isHidden = false
                updateStatusBar()
                return
            }

            spinner.startAnimation(nil)
            DispatchQueue.global(qos: .userInitiated).async { [weak self] in
                do {
                    let list = try ADBClient.shared.listDirectory(serial: serial, path: targetPath, showHidden: hidden)
                    let usageInfo = ADBClient.shared.diskUsage(serial: serial, path: targetPath)
                    let usageStr = usageInfo.map { "Free: \($0.free) / \($0.total)" } ?? ""
                    DispatchQueue.main.async {
                        guard let self = self, self.loadGeneration == gen else { return }
                        self.spinner.stopAnimation(nil)
                        self.diskUsageText = usageStr
                        self.applyEntries(list, selectItemNamed: selectItemNamed)
                        self.emptyOverlayLabel.isHidden = !list.isEmpty
                        if list.isEmpty {
                            self.emptyOverlayLabel.stringValue = "Folder is empty"
                        }
                    }
                } catch {
                    DispatchQueue.main.async {
                        guard let self = self, self.loadGeneration == gen else { return }
                        self.spinner.stopAnimation(nil)
                        self.applyEntries([], selectItemNamed: nil)
                        self.emptyOverlayLabel.stringValue = error.localizedDescription
                        self.emptyOverlayLabel.isHidden = false
                    }
                }
            }
        }
    }

    private func loadLocalDirectory(path: String, showHidden: Bool) -> Result<[FileEntry], Error> {
        let fm = FileManager.default
        let url = URL(fileURLWithPath: path)
        do {
            let keys: [URLResourceKey] = [.isDirectoryKey, .fileSizeKey, .contentModificationDateKey, .isHiddenKey]
            var options: FileManager.DirectoryEnumerationOptions = []
            if !showHidden {
                options.insert(.skipsHiddenFiles)
            }
            let urls = try fm.contentsOfDirectory(at: url, includingPropertiesForKeys: keys, options: options)
            let result: [FileEntry] = urls.compactMap { itemURL in
                let vals = try? itemURL.resourceValues(forKeys: Set(keys))
                let isDir = vals?.isDirectory ?? false
                let size = Int64(vals?.fileSize ?? 0)
                let date = vals?.contentModificationDate
                return FileEntry(
                    name: itemURL.lastPathComponent,
                    path: itemURL.path,
                    isDirectory: isDir,
                    size: size,
                    modifiedDate: date
                )
            }
            return .success(result)
        } catch {
            return .failure(error)
        }
    }

    private func localDiskUsage(path: String) -> String? {
        let url = URL(fileURLWithPath: path)
        if let vals = try? url.resourceValues(forKeys: [.volumeAvailableCapacityKey, .volumeTotalCapacityKey]),
           let avail = vals.volumeAvailableCapacity,
           let total = vals.volumeTotalCapacity {
            return "Free: \(Formatters.formatSize(Int64(avail))) / \(Formatters.formatSize(Int64(total)))"
        }
        return nil
    }

    private func applyEntries(_ raw: [FileEntry], selectItemNamed: String?) {
        var sorted = raw.sorted { a, b in
            if a.isDirectory != b.isDirectory {
                return a.isDirectory && !b.isDirectory
            }
            let comparison: ComparisonResult
            switch sortColumn {
            case .name:
                comparison = a.name.localizedStandardCompare(b.name)
            case .size:
                if a.size == b.size {
                    comparison = a.name.localizedStandardCompare(b.name)
                } else {
                    comparison = a.size < b.size ? .orderedAscending : .orderedDescending
                }
            case .date:
                let da = a.modifiedDate?.timeIntervalSince1970 ?? 0
                let db = b.modifiedDate?.timeIntervalSince1970 ?? 0
                if da == db {
                    comparison = a.name.localizedStandardCompare(b.name)
                } else {
                    comparison = da < db ? .orderedAscending : .orderedDescending
                }
            }
            return sortAscending ? (comparison == .orderedAscending) : (comparison == .orderedDescending)
        }

        if currentPath != "/" {
            let parent = Formatters.parentPOSIX(currentPath)
            sorted.insert(
                FileEntry(name: "..", path: parent, isDirectory: true, size: 0, modifiedDate: nil, isParentLink: true),
                at: 0
            )
        }

        entries = sorted
        tableView.reloadData()

        if let targetName = selectItemNamed,
           let idx = entries.firstIndex(where: { $0.name == targetName }) {
            tableView.selectRowIndexes(IndexSet(integer: idx), byExtendingSelection: false)
            tableView.scrollRowToVisible(idx)
        } else if !entries.isEmpty {
            tableView.selectRowIndexes(IndexSet(integer: 0), byExtendingSelection: false)
        }

        updateStatusBar()
    }

    func selectedEntries(excludingParent: Bool = true) -> [FileEntry] {
        let rows = tableView.selectedRowIndexes
        return rows.compactMap { idx -> FileEntry? in
            guard idx >= 0 && idx < entries.count else { return nil }
            let entry = entries[idx]
            if excludingParent && entry.isParentLink { return nil }
            return entry
        }
    }

    func primarySelectedEntry() -> FileEntry? {
        let row = tableView.selectedRow
        guard row >= 0 && row < entries.count else { return nil }
        return entries[row]
    }

    private func updateStatusBar() {
        let realEntries = entries.filter { !$0.isParentLink }
        let fileCount = realEntries.filter { !$0.isDirectory }.count
        let dirCount = realEntries.filter { $0.isDirectory }.count
        let totalSize = realEntries.filter { !$0.isDirectory }.reduce(Int64(0)) { $0 + $1.size }

        let sel = selectedEntries(excludingParent: true)
        var text = "\(fileCount) files, \(dirCount) folders (\(Formatters.formatSize(totalSize)))"
        if !sel.isEmpty {
            let selSize = sel.filter { !$0.isDirectory }.reduce(Int64(0)) { $0 + $1.size }
            text += " • \(sel.count) selected (\(Formatters.formatSize(selSize)))"
        }
        if !diskUsageText.isEmpty {
            text += "  |  \(diskUsageText)"
        }
        statusLabel.stringValue = text
    }

    // MARK: - Actions

    @objc func goUp() {
        delegate?.filePaneDidActivate(self)
        guard currentPath != "/" else { return }
        let oldName = (currentPath as NSString).lastPathComponent
        let parent = Formatters.parentPOSIX(currentPath)
        navigate(to: parent, selectItemNamed: oldName)
    }

    @objc private func refreshClicked() {
        delegate?.filePaneDidActivate(self)
        reload()
    }

    @objc private func tableDoubleClicked() {
        delegate?.filePaneDidActivate(self)
        activateSelectedItem()
    }

    private func activateSelectedItem() {
        guard let entry = primarySelectedEntry() else { return }
        if entry.isParentLink {
            goUp()
        } else if entry.isDirectory {
            navigate(to: entry.path)
        } else {
            delegate?.filePane(self, didRequestPreview: entry)
        }
    }

    @objc private func ctxPreview() {
        if let entry = primarySelectedEntry() {
            delegate?.filePane(self, didRequestPreview: entry)
        }
    }
    @objc private func ctxCopy() { delegate?.filePane(self, didRequestAction: 5) }
    @objc private func ctxMove() { delegate?.filePane(self, didRequestAction: 6) }
    @objc private func ctxRename() { delegate?.filePane(self, didRequestAction: 2) }
    @objc private func ctxNewFolder() { delegate?.filePane(self, didRequestAction: 7) }
    @objc private func ctxDelete() { delegate?.filePane(self, didRequestAction: 8) }

    @objc private func ctxRevealInFinder() {
        guard side == .mac else { return }
        let sel = selectedEntries(excludingParent: true)
        if let first = sel.first {
            NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: first.path)])
        } else {
            NSWorkspace.shared.open(URL(fileURLWithPath: currentPath))
        }
    }

    // MARK: - NSTextFieldDelegate (Editable path bar)

    func control(_ control: NSControl, textView: NSTextView, doCommandBy commandSelector: Selector) -> Bool {
        if commandSelector == #selector(NSResponder.insertNewline(_:)) {
            let entered = pathField.stringValue.trimmingCharacters(in: .whitespacesAndNewlines)
            if !entered.isEmpty {
                let expanded = side == .mac ? (entered as NSString).expandingTildeInPath : entered
                navigate(to: expanded)
                focusTable()
            }
            return true
        }
        return false
    }

    // MARK: - NSTableViewDataSource / Delegate

    func numberOfRows(in tableView: NSTableView) -> Int {
        entries.count
    }

    func tableView(_ tableView: NSTableView, viewFor tableColumn: NSTableColumn?, row: Int) -> NSView? {
        guard row >= 0 && row < entries.count, let colId = tableColumn?.identifier else { return nil }
        let entry = entries[row]

        if colId.rawValue == "name" {
            let cellId = NSUserInterfaceItemIdentifier("NameCell")
            let cell: NSTableCellView
            if let reused = tableView.makeView(withIdentifier: cellId, owner: self) as? NSTableCellView {
                cell = reused
            } else {
                cell = NSTableCellView()
                cell.identifier = cellId

                let iv = NSImageView()
                iv.translatesAutoresizingMaskIntoConstraints = false
                iv.imageScaling = .scaleProportionallyDown

                let tf = NSTextField(labelWithString: "")
                tf.translatesAutoresizingMaskIntoConstraints = false
                tf.lineBreakMode = .byTruncatingMiddle
                tf.font = NSFont.systemFont(ofSize: 12.5)

                cell.addSubview(iv)
                cell.addSubview(tf)
                cell.imageView = iv
                cell.textField = tf

                NSLayoutConstraint.activate([
                    iv.leadingAnchor.constraint(equalTo: cell.leadingAnchor, constant: 2),
                    iv.centerYAnchor.constraint(equalTo: cell.centerYAnchor),
                    iv.widthAnchor.constraint(equalToConstant: 16),
                    iv.heightAnchor.constraint(equalToConstant: 16),

                    tf.leadingAnchor.constraint(equalTo: iv.trailingAnchor, constant: 6),
                    tf.trailingAnchor.constraint(equalTo: cell.trailingAnchor, constant: -4),
                    tf.centerYAnchor.constraint(equalTo: cell.centerYAnchor)
                ])
            }

            cell.textField?.stringValue = entry.name
            if entry.isParentLink {
                cell.imageView?.image = NSImage(systemSymbolName: "arrow.uturn.left", accessibilityDescription: "Parent")
                cell.imageView?.contentTintColor = .secondaryLabelColor
                cell.textField?.font = NSFont.systemFont(ofSize: 12.5, weight: .semibold)
            } else if entry.isDirectory {
                cell.imageView?.image = NSImage(systemSymbolName: "folder.fill", accessibilityDescription: "Folder")
                cell.imageView?.contentTintColor = .systemBlue
                cell.textField?.font = NSFont.systemFont(ofSize: 12.5, weight: .medium)
            } else if entry.isImage {
                cell.imageView?.image = NSImage(systemSymbolName: "photo", accessibilityDescription: "Image")
                cell.imageView?.contentTintColor = .systemGreen
                cell.textField?.font = NSFont.systemFont(ofSize: 12.5, weight: .regular)
            } else if entry.isVideo {
                cell.imageView?.image = NSImage(systemSymbolName: "film", accessibilityDescription: "Video")
                cell.imageView?.contentTintColor = .systemPurple
                cell.textField?.font = NSFont.systemFont(ofSize: 12.5, weight: .regular)
            } else {
                cell.imageView?.image = NSImage(systemSymbolName: "doc", accessibilityDescription: "File")
                cell.imageView?.contentTintColor = .secondaryLabelColor
                cell.textField?.font = NSFont.systemFont(ofSize: 12.5, weight: .regular)
            }
            return cell
        } else {
            let cellId = NSUserInterfaceItemIdentifier("TextCell_\(colId.rawValue)")
            let cell: NSTableCellView
            if let reused = tableView.makeView(withIdentifier: cellId, owner: self) as? NSTableCellView {
                cell = reused
            } else {
                cell = NSTableCellView()
                cell.identifier = cellId
                let tf = NSTextField(labelWithString: "")
                tf.translatesAutoresizingMaskIntoConstraints = false
                tf.lineBreakMode = .byTruncatingTail
                tf.font = NSFont.monospacedDigitSystemFont(ofSize: 11.5, weight: .regular)
                tf.textColor = .secondaryLabelColor
                if colId.rawValue == "size" {
                    tf.alignment = .right
                }
                cell.addSubview(tf)
                cell.textField = tf
                NSLayoutConstraint.activate([
                    tf.leadingAnchor.constraint(equalTo: cell.leadingAnchor, constant: 2),
                    tf.trailingAnchor.constraint(equalTo: cell.trailingAnchor, constant: -4),
                    tf.centerYAnchor.constraint(equalTo: cell.centerYAnchor)
                ])
            }

            if colId.rawValue == "size" {
                cell.textField?.stringValue = entry.isDirectory ? "<DIR>" : Formatters.formatSize(entry.size)
            } else {
                cell.textField?.stringValue = entry.isParentLink ? "" : Formatters.formatDate(entry.modifiedDate)
            }
            return cell
        }
    }

    func tableView(_ tableView: NSTableView, sortDescriptorsDidChange oldDescriptors: [NSSortDescriptor]) {
        guard let desc = tableView.sortDescriptors.first else { return }
        switch desc.key {
        case "size": sortColumn = .size
        case "date": sortColumn = .date
        default: sortColumn = .name
        }
        sortAscending = desc.ascending
        let raw = entries.filter { !$0.isParentLink }
        applyEntries(raw, selectItemNamed: primarySelectedEntry()?.name)
    }

    func tableViewSelectionDidChange(_ notification: Notification) {
        updateStatusBar()
        delegate?.filePane(self, didSelectEntry: primarySelectedEntry())
    }

    // Drag & Drop from Finder into Frame pane
    func tableView(_ tableView: NSTableView, validateDrop info: NSDraggingInfo, proposedRow row: Int, proposedDropOperation dropOperation: NSTableView.DropOperation) -> NSDragOperation {
        guard side == .frame, deviceSerial != nil else { return [] }
        tableView.setDropRow(-1, dropOperation: .on)
        return .copy
    }

    func tableView(_ tableView: NSTableView, acceptDrop info: NSDraggingInfo, row: Int, dropOperation: NSTableView.DropOperation) -> Bool {
        guard side == .frame else { return false }
        let urls = info.draggingPasteboard.readObjects(forClasses: [NSURL.self], options: [.urlReadingFileURLsOnly: true]) as? [URL] ?? []
        guard !urls.isEmpty else { return false }
        delegate?.filePane(self, didReceiveFinderDrop: urls)
        return true
    }

    // MARK: - CommanderTableViewDelegate

    func tableViewDidBecomeActive(_ tableView: CommanderTableView) {
        delegate?.filePaneDidActivate(self)
    }

    func tableViewDidPressTab(_ tableView: CommanderTableView) {
        delegate?.filePaneDidRequestSwitchPane(self)
    }

    func tableViewDidPressReturn(_ tableView: CommanderTableView) {
        activateSelectedItem()
    }

    func tableViewDidPressBackspace(_ tableView: CommanderTableView, commandKey: Bool) {
        if commandKey {
            delegate?.filePane(self, didRequestAction: 8)
        } else {
            goUp()
        }
    }

    func tableViewDidPressSpace(_ tableView: CommanderTableView) {
        if let entry = primarySelectedEntry() {
            delegate?.filePane(self, didRequestPreview: entry)
        }
    }

    func tableViewDidPressFunctionKey(_ tableView: CommanderTableView, fKey: Int) {
        delegate?.filePane(self, didRequestAction: fKey)
    }

    func tableView(_ tableView: CommanderTableView, didReceiveDroppedFileURLs urls: [URL]) {
        delegate?.filePane(self, didReceiveFinderDrop: urls)
    }
}
