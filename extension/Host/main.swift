// Slate Finder companion app.
//
// Final Cut workflow extensions are sandboxed and cannot run Python, ffmpeg or
// Whisper. This small app is the unsandboxed half: it starts the existing
// Slate Finder server (run_server.py) and keeps it running while the panel
// inside Final Cut Pro talks to it on http://127.0.0.1:5050.

import Cocoa

private let healthURL = URL(string: "http://127.0.0.1:5050/health")!

final class AppDelegate: NSObject, NSApplicationDelegate {
    private var window: NSWindow!
    private let statusLabel = NSTextField(labelWithString: "Checking…")
    private let pathLabel = NSTextField(labelWithString: "")
    private let toggleButton = NSButton(title: "Start Server", target: nil, action: nil)
    private let logView = NSTextView()
    private var server: Process?
    private var externalServer = false
    private var timer: Timer?
    private let updateBanner = NSStackView()
    private let updateLabel = NSTextField(labelWithString: "")
    private lazy var updates = Updates(
        onAvailable: { [weak self] version in self?.showUpdate(version) },
        onMessage: { [weak self] text in self?.appendLog(text + "\n") })

    // MARK: Backend location

    /// A self-contained backend shipped inside the app (Resources/backend):
    /// its own Python, the Slate Finder source and ffmpeg.  Present in a
    /// distribution build; absent in a development build, which runs the
    /// project folder with the Mac's own python3 instead.
    private var bundledBackend: URL? {
        guard let url = Bundle.main.resourceURL?.appendingPathComponent("backend") else { return nil }
        let fm = FileManager.default
        guard fm.isExecutableFile(atPath: url.path + "/python/bin/python3"),
              fm.fileExists(atPath: url.path + "/app/run_server.py") else { return nil }
        return url
    }


    private var projectURL: URL? {
        let saved = UserDefaults.standard.string(forKey: "ProjectPath")
        let baked = Bundle.main.object(forInfoDictionaryKey: "SlateFinderProjectPath") as? String
        for candidate in [saved, baked] {
            if let p = candidate, !p.isEmpty,
               FileManager.default.fileExists(atPath: p + "/run_server.py") {
                return URL(fileURLWithPath: p)
            }
        }
        return nil
    }

    // MARK: Lifecycle

    func applicationDidFinishLaunching(_ notification: Notification) {
        buildWindow()
        refreshPathLabel()
        if Welcome.needsShowing {
            // The first check waits until the welcome screen, which explains it
            // and offers to turn it off, has been read.
            Welcome.present(on: window) { [weak self] in self?.updates.checkIfDue() }
        } else {
            updates.checkIfDue()
        }
        checkHealth { [weak self] up in
            guard let self else { return }
            if up {
                self.externalServer = true
                self.appendLog("A Slate Finder server is already running on port 5050; using it.\n")
            } else {
                self.startServer()
            }
            self.refreshStatus(up: up)
        }
        timer = Timer.scheduledTimer(withTimeInterval: 2.0, repeats: true) { [weak self] _ in
            self?.checkHealth { up in self?.refreshStatus(up: up) }
        }
    }

    func applicationWillTerminate(_ notification: Notification) {
        stopServer()
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { false }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        window.makeKeyAndOrderFront(nil)
        return true
    }

    // MARK: UI

    private func buildWindow() {
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 560, height: 380),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable],
                          backing: .buffered, defer: false)
        window.title = "Slate Finder"
        window.isReleasedWhenClosed = false
        window.center()

        statusLabel.font = .systemFont(ofSize: 13, weight: .semibold)
        pathLabel.font = .systemFont(ofSize: 11)
        pathLabel.textColor = .secondaryLabelColor
        pathLabel.lineBreakMode = .byTruncatingMiddle
        pathLabel.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)

        toggleButton.target = self
        toggleButton.action = #selector(toggleServer)
        toggleButton.bezelStyle = .rounded
        let chooseButton = NSButton(title: "Choose Project Folder…", target: self, action: #selector(chooseFolder))
        chooseButton.bezelStyle = .rounded
        chooseButton.isHidden = bundledBackend != nil

        let hint = NSTextField(wrappingLabelWithString:
            "Leave this app running while you use the Slate Finder panel in Final Cut Pro "
            + "(Window ▸ Extensions ▸ Slate Finder). Quitting it stops the server.")
        hint.font = .systemFont(ofSize: 11)
        hint.textColor = .secondaryLabelColor

        logView.isEditable = false
        logView.font = .monospacedSystemFont(ofSize: 10.5, weight: .regular)
        logView.textContainerInset = NSSize(width: 6, height: 6)
        logView.autoresizingMask = [.width]
        let scroll = NSScrollView()
        scroll.documentView = logView
        scroll.hasVerticalScroller = true
        scroll.borderType = .bezelBorder

        let topRow = NSStackView(views: [statusLabel, NSView(), Support.makeCupButton(), toggleButton])
        let pathRow = NSStackView(views: [pathLabel, NSView(), chooseButton])

        // Shown only when a newer version has been found.
        updateLabel.font = .systemFont(ofSize: 12, weight: .medium)
        let getButton = NSButton(title: "Download…", target: self, action: #selector(openUpdate))
        getButton.bezelStyle = .rounded
        getButton.controlSize = .small
        let arrow = NSImageView(image: NSImage(systemSymbolName: "arrow.down.circle.fill", accessibilityDescription: nil) ?? NSImage())
        arrow.contentTintColor = .controlAccentColor
        for view in [arrow, updateLabel, NSView(), getButton] as [NSView] { updateBanner.addArrangedSubview(view) }
        updateBanner.isHidden = true

        let stack = NSStackView(views: [topRow, pathRow, updateBanner, hint, scroll])
        stack.orientation = .vertical
        stack.alignment = .leading
        stack.spacing = 10
        stack.edgeInsets = NSEdgeInsets(top: 16, left: 16, bottom: 16, right: 16)
        stack.translatesAutoresizingMaskIntoConstraints = false
        for row in [topRow, pathRow, updateBanner, hint, scroll] as [NSView] {
            row.widthAnchor.constraint(equalTo: stack.widthAnchor, constant: -32).isActive = true
        }
        scroll.heightAnchor.constraint(greaterThanOrEqualToConstant: 160).isActive = true

        let content = NSView()
        content.addSubview(stack)
        NSLayoutConstraint.activate([
            stack.leadingAnchor.constraint(equalTo: content.leadingAnchor),
            stack.trailingAnchor.constraint(equalTo: content.trailingAnchor),
            stack.topAnchor.constraint(equalTo: content.topAnchor),
            stack.bottomAnchor.constraint(equalTo: content.bottomAnchor),
        ])
        window.contentView = content
        window.makeKeyAndOrderFront(nil)
    }

    private func refreshPathLabel() {
        if bundledBackend != nil {
            pathLabel.stringValue = "Using the built-in Slate Finder engine."
            return
        }
        pathLabel.stringValue = projectURL?.path ?? "Project folder not found — choose the slate-finder folder."
    }

    private func refreshStatus(up: Bool) {
        let mine = server?.isRunning == true
        if up {
            statusLabel.stringValue = "● Server running"
            statusLabel.textColor = .systemGreen
        } else if mine {
            statusLabel.stringValue = "● Starting…"
            statusLabel.textColor = .systemOrange
        } else {
            statusLabel.stringValue = "● Server stopped"
            statusLabel.textColor = .systemRed
        }
        toggleButton.title = mine ? "Stop Server" : "Start Server"
        toggleButton.isEnabled = mine || !up
    }

    private func appendLog(_ text: String) {
        logView.textStorage?.append(NSAttributedString(string: text, attributes: [
            .font: NSFont.monospacedSystemFont(ofSize: 10.5, weight: .regular),
            .foregroundColor: NSColor.labelColor,
        ]))
        logView.scrollToEndOfDocument(nil)
    }

    // MARK: Actions

    @objc func showAcknowledgements() {
        if let url = Bundle.main.url(forResource: "Acknowledgements", withExtension: "txt") {
            NSWorkspace.shared.open(url)
        }
    }

    @objc func buyCoffee() { Support.openCoffee() }

    private func showUpdate(_ version: String) {
        updateLabel.stringValue = "Slate Finder \(version) is available."
        updateBanner.isHidden = false
    }

    @objc func openUpdate() { updates.openDownloadPage() }

    @objc func checkForUpdates() {
        window.makeKeyAndOrderFront(nil)
        updates.check(userAsked: true)
    }

    @objc func toggleAutomaticUpdates(_ sender: NSMenuItem) {
        Updates.automatic.toggle()
        sender.state = Updates.automatic ? .on : .off
    }

    @objc func showWelcome() {
        window.makeKeyAndOrderFront(nil)
        if window.attachedSheet == nil { Welcome.present(on: window) { autoItem.state = Updates.automatic ? .on : .off } }
    }

    @objc private func toggleServer() {
        if server?.isRunning == true { stopServer() } else { startServer() }
        refreshStatus(up: false)
    }

    @objc private func chooseFolder() {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.message = "Choose the slate-finder folder (the one containing run_server.py)."
        guard panel.runModal() == .OK, let url = panel.url else { return }
        guard FileManager.default.fileExists(atPath: url.path + "/run_server.py") else {
            let alert = NSAlert()
            alert.messageText = "run_server.py was not found in that folder."
            alert.runModal()
            return
        }
        UserDefaults.standard.set(url.path, forKey: "ProjectPath")
        refreshPathLabel()
    }

    // MARK: Server process

    private func startServer() {
        guard server?.isRunning != true else { return }
        let p = Process()
        var env = ProcessInfo.processInfo.environment
        let workingDirectory: URL
        if let backend = bundledBackend {
            // Everything comes from inside the app; nothing on the Mac is assumed.
            p.executableURL = backend.appendingPathComponent("python/bin/python3")
            // Python must not write its compiled-file cache inside the app: that
            // would alter a signed bundle.  Keep it in the user's Caches folder.
            let caches = FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask).first
                ?? URL(fileURLWithPath: NSTemporaryDirectory())
            let pycache = caches.appendingPathComponent("Slate Finder/pycache").path
            // -I: ignore PYTHON* variables and the user's own site-packages.
            p.arguments = ["-I", "-X", "pycache_prefix=" + pycache, "-u", backend.path + "/app/run_server.py"]
            workingDirectory = backend.appendingPathComponent("app")
            env["PATH"] = backend.path + "/bin:/usr/bin:/bin:/usr/sbin:/sbin"
            env["FFMPEG_PATH"] = backend.path + "/bin/ffmpeg"
            // The Base speech model travels with the app, so nothing is downloaded.
            env["SLATE_FINDER_MODELS"] = backend.path + "/models"
            let certs = backend.path + "/cacert.pem"
            if FileManager.default.fileExists(atPath: certs) { env["SSL_CERT_FILE"] = certs }
        } else {
            guard let project = projectURL else {
                appendLog("Cannot start: slate-finder project folder not found.\n")
                return
            }
            p.executableURL = URL(fileURLWithPath: "/usr/bin/env")
            p.arguments = ["python3", "-u", "run_server.py"]
            workingDirectory = project
            // Same search path as "Slate Finder.command", so the same python3 and ffmpeg are used.
            env["PATH"] = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
        }
        p.currentDirectoryURL = workingDirectory
        env["SLATE_FINDER_NO_BROWSER"] = "1"
        env["PYTHONUNBUFFERED"] = "1"
        p.environment = env
        let pipe = Pipe()
        p.standardOutput = pipe
        p.standardError = pipe
        pipe.fileHandleForReading.readabilityHandler = { [weak self] handle in
            let data = handle.availableData
            guard !data.isEmpty, let text = String(data: data, encoding: .utf8) else { return }
            DispatchQueue.main.async { self?.appendLog(text) }
        }
        p.terminationHandler = { [weak self] proc in
            DispatchQueue.main.async {
                pipe.fileHandleForReading.readabilityHandler = nil
                self?.appendLog("Server exited (status \(proc.terminationStatus)).\n")
                self?.server = nil
                self?.refreshStatus(up: false)
            }
        }
        do {
            try p.run()
            server = p
            externalServer = false
            appendLog("Starting server in \(workingDirectory.path)…\n")
        } catch {
            appendLog("Could not start python3: \(error.localizedDescription)\n")
        }
    }

    private func stopServer() {
        guard let p = server, p.isRunning else { return }
        p.terminate()
    }

    private func checkHealth(_ completion: @escaping (Bool) -> Void) {
        var req = URLRequest(url: healthURL)
        req.timeoutInterval = 1.5
        URLSession.shared.dataTask(with: req) { _, response, _ in
            let up = (response as? HTTPURLResponse)?.statusCode == 200
            DispatchQueue.main.async { completion(up) }
        }.resume()
    }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(.regular)

let mainMenu = NSMenu()
let appItem = NSMenuItem()
mainMenu.addItem(appItem)
let appMenu = NSMenu()
let welcomeItem = appMenu.addItem(withTitle: "Welcome to Slate Finder…", action: #selector(AppDelegate.showWelcome), keyEquivalent: "")
welcomeItem.target = delegate
let updateItem = appMenu.addItem(withTitle: "Check for Updates…", action: #selector(AppDelegate.checkForUpdates), keyEquivalent: "")
updateItem.target = delegate
let autoItem = appMenu.addItem(withTitle: "Check for Updates Automatically", action: #selector(AppDelegate.toggleAutomaticUpdates(_:)), keyEquivalent: "")
autoItem.target = delegate
autoItem.state = Updates.automatic ? .on : .off
appMenu.addItem(.separator())
let coffeeItem = appMenu.addItem(withTitle: "Buy Me a Coffee…", action: #selector(AppDelegate.buyCoffee), keyEquivalent: "")
coffeeItem.target = delegate
if Bundle.main.url(forResource: "Acknowledgements", withExtension: "txt") != nil {
    let ackItem = appMenu.addItem(withTitle: "Acknowledgements…", action: #selector(AppDelegate.showAcknowledgements), keyEquivalent: "")
    ackItem.target = delegate
}
appMenu.addItem(.separator())
appMenu.addItem(withTitle: "Hide Slate Finder", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
appMenu.addItem(.separator())
appMenu.addItem(withTitle: "Quit Slate Finder", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
appItem.submenu = appMenu
app.mainMenu = mainMenu

app.run()
