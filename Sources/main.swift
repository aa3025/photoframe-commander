import Cocoa

final class AppDelegate: NSObject, NSApplicationDelegate {
    private var mainWindowController: MainWindowController?

    func applicationDidFinishLaunching(_ notification: Notification) {
        setupMainMenu()
        let controller = MainWindowController()
        mainWindowController = controller
        controller.showWindow(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        return true
    }

    func applicationWillTerminate(_ notification: Notification) {
        mainWindowController = nil
        ADBClient.shared.shutdownADBServer()
    }

    private func setupMainMenu() {
        let mainMenu = NSMenu()

        // App menu
        let appMenuItem = NSMenuItem()
        let appMenu = NSMenu(title: "FrameCommander")
        appMenu.addItem(withTitle: "About FrameCommander", action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)), keyEquivalent: "")
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: "Hide FrameCommander", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        appMenu.addItem(withTitle: "Quit FrameCommander", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        appMenuItem.submenu = appMenu
        mainMenu.addItem(appMenuItem)

        // Edit menu (so Copy/Paste/Select All work in path bar & rename fields)
        let editMenuItem = NSMenuItem()
        let editMenu = NSMenu(title: "Edit")
        editMenu.addItem(withTitle: "Cut", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        editMenu.addItem(withTitle: "Copy", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        editMenu.addItem(withTitle: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        editMenu.addItem(withTitle: "Select All", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        editMenuItem.submenu = editMenu
        mainMenu.addItem(editMenuItem)

        // Commands menu (Total Commander actions)
        let cmdMenuItem = NSMenuItem()
        let cmdMenu = NSMenu(title: "Commands")
        cmdMenu.addItem(withTitle: "Refresh Both Panes", action: #selector(cmdRefresh), keyEquivalent: "r")
        cmdMenu.addItem(withTitle: "Connect via Wi-Fi…", action: #selector(cmdConnectWifi), keyEquivalent: "k")
        cmdMenu.addItem(withTitle: "Enable Persistent Wi-Fi ADB (USB)", action: #selector(cmdEnablePersistentWifi), keyEquivalent: "")
        cmdMenu.addItem(withTitle: "Disconnect Wi-Fi ADB", action: #selector(cmdDisconnectWifi), keyEquivalent: "")
        cmdMenu.addItem(withTitle: "Sync Frame Gallery", action: #selector(cmdSyncGallery), keyEquivalent: "s")
        cmdMenu.addItem(withTitle: "Sleep Frame Screen", action: #selector(cmdSleepScreen), keyEquivalent: "")
        cmdMenu.addItem(withTitle: "Wake Frame Screen", action: #selector(cmdWakeScreen), keyEquivalent: "")
        cmdMenu.addItem(withTitle: "Power / Sleep Control…", action: #selector(cmdPower), keyEquivalent: "")
        cmdMenu.addItem(withTitle: "Toggle Photo Preview", action: #selector(cmdTogglePreview), keyEquivalent: "p")
        cmdMenu.addItem(withTitle: "Set FFmpeg Executable…", action: #selector(cmdSetFFmpeg), keyEquivalent: "")
        cmdMenu.addItem(.separator())
        cmdMenu.addItem(withTitle: "Copy Selected (F5)", action: #selector(cmdCopy), keyEquivalent: "")
        cmdMenu.addItem(withTitle: "Move Selected (F6)", action: #selector(cmdMove), keyEquivalent: "")
        cmdMenu.addItem(withTitle: "New Folder… (F7)", action: #selector(cmdNewFolder), keyEquivalent: "n")
        cmdMenu.addItem(withTitle: "Rename… (F2)", action: #selector(cmdRename), keyEquivalent: "")
        cmdMenu.addItem(withTitle: "Delete… (F8)", action: #selector(cmdDelete), keyEquivalent: "\u{8}")
        cmdMenuItem.submenu = cmdMenu
        mainMenu.addItem(cmdMenuItem)

        // Window menu
        let winMenuItem = NSMenuItem()
        let winMenu = NSMenu(title: "Window")
        winMenu.addItem(withTitle: "Minimize", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        winMenu.addItem(withTitle: "Close", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        winMenuItem.submenu = winMenu
        mainMenu.addItem(winMenuItem)

        NSApp.mainMenu = mainMenu
    }

    @objc private func cmdRefresh() { mainWindowController?.refreshAll() }
    @objc private func cmdConnectWifi() { mainWindowController?.connectWifiAction() }
    @objc private func cmdEnablePersistentWifi() { mainWindowController?.enablePersistentWifiAction() }
    @objc private func cmdDisconnectWifi() { mainWindowController?.disconnectWifiAction() }
    @objc private func cmdSyncGallery() { mainWindowController?.syncGalleryClicked() }
    @objc private func cmdSleepScreen() { mainWindowController?.sleepScreenAction() }
    @objc private func cmdWakeScreen() { mainWindowController?.wakeScreenAction() }
    @objc private func cmdPower() { mainWindowController?.powerMenuAction() }
    @objc private func cmdTogglePreview() { mainWindowController?.togglePreviewAction() }
    @objc private func cmdSetFFmpeg() { mainWindowController?.chooseFFmpegPathAction() }
    @objc private func cmdCopy() { mainWindowController?.copyAction() }
    @objc private func cmdMove() { mainWindowController?.moveAction() }
    @objc private func cmdNewFolder() { mainWindowController?.newFolderAction() }
    @objc private func cmdRename() { mainWindowController?.renameAction() }
    @objc private func cmdDelete() { mainWindowController?.deleteAction() }
}

let app = NSApplication.shared
app.setActivationPolicy(.regular)
let delegate = AppDelegate()
app.delegate = delegate
app.run()
