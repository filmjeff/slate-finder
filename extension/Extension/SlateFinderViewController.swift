// Slate Finder workflow extension panel.
//
// Runs sandboxed inside Final Cut Pro. It does no analysis itself: clips
// dragged from the browser arrive as FCPXML, which is posted to the local
// Slate Finder server (started by the companion app). The server adds slate
// markers, Scene/Take metadata and reject ranges, then opens the result in
// Final Cut Pro. The result can also be dragged out of the panel by hand.

import Cocoa
import Security

private let serverBase = URL(string: "http://127.0.0.1:5050")!

/// Pasteboard types Final Cut Pro uses when dragging browser items.
/// The suffix is the FCPXML version, so cover a generous range.
private let fcpxmlDragTypes: [NSPasteboard.PasteboardType] = {
    var types = [NSPasteboard.PasteboardType("com.apple.finalcutpro.xml")]
    for minor in stride(from: 20, through: 8, by: -1) {
        types.append(NSPasteboard.PasteboardType("com.apple.finalcutpro.xml.v1-\(minor)"))
    }
    return types
}()

// MARK: - API key storage

/// API keys are kept in the login Keychain, one item per provider, never in
/// preferences.  If the Keychain is unavailable the key is held for this
/// session only.
enum APIKeyStore {
    private static let service = "Jeff-Asher.SlateFinder.api-key"
    private static var sessionOnly: [String: String] = [:]

    static func load(_ provider: String) -> String {
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: provider,
            kSecReturnData as String: true,
            kSecMatchLimit as String: kSecMatchLimitOne,
        ]
        var item: CFTypeRef?
        if SecItemCopyMatching(query as CFDictionary, &item) == errSecSuccess,
           let data = item as? Data, let key = String(data: data, encoding: .utf8) {
            return key
        }
        return sessionOnly[provider] ?? ""
    }

    /// Returns false if the key could only be kept for this session.
    @discardableResult
    static func save(_ key: String, for provider: String) -> Bool {
        let base: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: provider,
        ]
        SecItemDelete(base as CFDictionary)
        sessionOnly[provider] = key.isEmpty ? nil : key
        guard !key.isEmpty else { return true }
        var add = base
        add[kSecValueData as String] = Data(key.utf8)
        return SecItemAdd(add as CFDictionary, nil) == errSecSuccess
    }
}

// MARK: - Drop zone

final class DropZoneView: NSView {
    var onDrop: ((Data, String) -> Void)?
    var onError: ((String) -> Void)?
    var isEnabled = true { didSet { needsDisplay = true } }
    private var highlighted = false { didSet { needsDisplay = true } }
    private let label = NSTextField(wrappingLabelWithString: "")

    override init(frame: NSRect) {
        super.init(frame: frame)
        registerForDraggedTypes(fcpxmlDragTypes + [.fileURL])
        label.alignment = .center
        label.textColor = .secondaryLabelColor
        label.font = .systemFont(ofSize: 12)
        label.translatesAutoresizingMaskIntoConstraints = false
        addSubview(label)
        NSLayoutConstraint.activate([
            label.centerYAnchor.constraint(equalTo: centerYAnchor),
            label.leadingAnchor.constraint(equalTo: leadingAnchor, constant: 12),
            label.trailingAnchor.constraint(equalTo: trailingAnchor, constant: -12),
        ])
        setIdleText()
    }

    required init?(coder: NSCoder) { fatalError("init(coder:) is not used") }

    func setIdleText() {
        label.stringValue = "Drag clips or an event here from the Final Cut browser\n(or drop an .fcpxml / .fcpxmld file)"
    }

    func setText(_ text: String) { label.stringValue = text }

    override func draw(_ dirtyRect: NSRect) {
        let rect = bounds.insetBy(dx: 2, dy: 2)
        let path = NSBezierPath(roundedRect: rect, xRadius: 10, yRadius: 10)
        (highlighted ? NSColor.controlAccentColor.withAlphaComponent(0.18)
                     : NSColor.labelColor.withAlphaComponent(0.04)).setFill()
        path.fill()
        path.lineWidth = 1.5
        path.setLineDash([6, 4], count: 2, phase: 0)
        (highlighted ? NSColor.controlAccentColor : NSColor.tertiaryLabelColor).setStroke()
        path.stroke()
    }

    override func draggingEntered(_ sender: NSDraggingInfo) -> NSDragOperation {
        guard isEnabled else { return [] }
        highlighted = true
        return .copy
    }

    override func draggingExited(_ sender: NSDraggingInfo?) { highlighted = false }
    override func draggingEnded(_ sender: NSDraggingInfo) { highlighted = false }

    override func performDragOperation(_ sender: NSDraggingInfo) -> Bool {
        highlighted = false
        guard isEnabled else { return false }
        let pb = sender.draggingPasteboard

        // 1. FCPXML placed on the pasteboard by Final Cut Pro.
        for type in fcpxmlDragTypes {
            if let data = pb.data(forType: type), !data.isEmpty {
                onDrop?(data, "Final Cut Selection")
                return true
            }
        }

        // 2. An .fcpxml file or .fcpxmld package dropped from Finder.
        if let urls = pb.readObjects(forClasses: [NSURL.self]) as? [URL], let url = urls.first {
            var fileURL = url
            var isDir: ObjCBool = false
            if FileManager.default.fileExists(atPath: url.path, isDirectory: &isDir), isDir.boolValue {
                fileURL = url.appendingPathComponent("Info.fcpxml")
            }
            if let data = try? Data(contentsOf: fileURL), !data.isEmpty {
                onDrop?(data, url.deletingPathExtension().lastPathComponent)
                return true
            }
            onError?("Could not read \(url.lastPathComponent) as FCPXML.")
            return false
        }

        let found = (pb.types ?? []).map(\.rawValue).joined(separator: ", ")
        onError?("That drag did not contain Final Cut XML. Types offered: \(found)")
        return false
    }
}

// MARK: - Draggable result

/// A chip the finished FCPXML can be dragged out of, onto an event or library
/// in Final Cut Pro. This is the manual alternative to automatic import.
final class ResultDragView: NSView, NSDraggingSource {
    var xml: Data? { didSet { needsDisplay = true; updateLabel() } }
    private let label = NSTextField(labelWithString: "")

    override init(frame: NSRect) {
        super.init(frame: frame)
        label.font = .systemFont(ofSize: 11.5, weight: .medium)
        label.alignment = .center
        label.translatesAutoresizingMaskIntoConstraints = false
        addSubview(label)
        NSLayoutConstraint.activate([
            label.centerYAnchor.constraint(equalTo: centerYAnchor),
            label.leadingAnchor.constraint(equalTo: leadingAnchor, constant: 8),
            label.trailingAnchor.constraint(equalTo: trailingAnchor, constant: -8),
        ])
        updateLabel()
    }

    required init?(coder: NSCoder) { fatalError("init(coder:) is not used") }

    private func updateLabel() {
        label.stringValue = xml == nil ? "No result yet" : "⠿  Drag result onto an event in Final Cut"
        label.textColor = xml == nil ? .tertiaryLabelColor : .labelColor
    }

    override func draw(_ dirtyRect: NSRect) {
        let path = NSBezierPath(roundedRect: bounds.insetBy(dx: 1, dy: 1), xRadius: 7, yRadius: 7)
        (xml == nil ? NSColor.labelColor.withAlphaComponent(0.04)
                    : NSColor.controlAccentColor.withAlphaComponent(0.22)).setFill()
        path.fill()
    }

    override func mouseDragged(with event: NSEvent) {
        guard let xml else { return }
        let item = NSPasteboardItem()
        item.setData(xml, forType: NSPasteboard.PasteboardType("com.apple.finalcutpro.xml"))
        let dragItem = NSDraggingItem(pasteboardWriter: item)
        let image = NSImage(size: bounds.size)
        image.lockFocus()
        NSColor.controlAccentColor.withAlphaComponent(0.5).setFill()
        NSBezierPath(roundedRect: NSRect(origin: .zero, size: bounds.size), xRadius: 7, yRadius: 7).fill()
        image.unlockFocus()
        dragItem.setDraggingFrame(bounds, contents: image)
        beginDraggingSession(with: [dragItem], event: event, source: self)
    }

    func draggingSession(_ session: NSDraggingSession,
                         sourceOperationMaskFor context: NSDraggingContext) -> NSDragOperation { .copy }
}

// MARK: - Panel

@objc(SlateFinderViewController)
final class SlateFinderViewController: NSViewController {
    private let serverStatus = NSTextField(labelWithString: "● Checking server…")
    private let startButton = NSButton(title: "Start Server", target: nil, action: nil)
    private let dropZone = DropZoneView(frame: .zero)
    private let readMetadataBox = NSButton(checkboxWithTitle: "Read scene / take from the slate", target: nil, action: nil)
    private let rejectBox = NSButton(checkboxWithTitle: "Reject before “Action” and after “Cut”", target: nil, action: nil)
    private let resetPopup = NSPopUpButton()
    private let autoImportBox = NSButton(checkboxWithTitle: "Import the result into Final Cut automatically", target: nil, action: nil)
    private let methodPopup = NSPopUpButton()
    private let readerPopup = NSPopUpButton()
    private let keyField = NSSecureTextField()
    private let keyStatus = NSTextField(labelWithString: "")
    private var keyRow: NSStackView!
    private let whisperPopup = NSPopUpButton()
    private let progress = NSProgressIndicator()
    private let logView = NSTextView()
    private let resultChip = ResultDragView(frame: .zero)

    private var serverUp = false
    private var busy = false
    private var healthTimer: Timer?
    private let defaults = UserDefaults.standard

    private let methods = [("Clap sound + picture", "both"), ("Clap sound only", "audio"), ("Picture only", "visual")]
    /// Who reads the slate.  The second value is sent to the server as `ocr_provider`.
    private let readers = [("Apple Vision (on this Mac, free)", "apple"),
                           ("Claude (Anthropic API key)", "claude"),
                           ("OpenAI (API key)", "openai")]
    private var currentReader: String { readers[max(readerPopup.indexOfSelectedItem, 0)].1 }
    /// What to do when a take restarts without a new slate.  Sent as `reset_action`.
    private let resetActions = [("Do nothing", "none"), ("Add a marker", "marker"),
                                ("Reject between the reset and the restart", "reject")]
    private var currentResetAction: String { resetActions[max(resetPopup.indexOfSelectedItem, 0)].1 }
    private let whisperModels = [("Tiny (fastest)", "tiny"), ("Base", "base"), ("Small (most accurate)", "small")]

    // MARK: View

    override func loadView() {
        let root = NSView(frame: NSRect(x: 0, y: 0, width: 440, height: 640))

        let title = NSTextField(labelWithString: "Slate Finder")
        title.font = .systemFont(ofSize: 15, weight: .semibold)

        serverStatus.font = .systemFont(ofSize: 11.5)
        startButton.target = self
        startButton.action = #selector(startServer)
        startButton.bezelStyle = .rounded
        startButton.controlSize = .small
        startButton.isHidden = true
        let header = NSStackView(views: [title, NSView(), serverStatus, startButton])

        dropZone.onDrop = { [weak self] data, name in self?.process(xml: data, name: name) }
        dropZone.onError = { [weak self] message in self?.log("[WARN] \(message)") }
        dropZone.heightAnchor.constraint(equalToConstant: 68).isActive = true

        for (label, _) in methods { methodPopup.addItem(withTitle: label) }
        for (label, _) in whisperModels { whisperPopup.addItem(withTitle: label) }
        for (label, _) in readers { readerPopup.addItem(withTitle: label) }
        for (label, _) in resetActions { resetPopup.addItem(withTitle: label) }
        for control in [methodPopup, whisperPopup, readerPopup, resetPopup] as [NSControl] { control.controlSize = .small }
        readerPopup.target = self
        readerPopup.action = #selector(readerChanged)
        keyField.controlSize = .small
        keyField.placeholderString = "Paste API key"
        keyField.target = self
        keyField.action = #selector(keyEdited)
        keyField.widthAnchor.constraint(equalToConstant: 230).isActive = true
        keyStatus.font = .systemFont(ofSize: 10.5)
        keyStatus.textColor = .secondaryLabelColor
        let readerRow = NSStackView(views: [small("Slate reader"), readerPopup])
        readerRow.edgeInsets = NSEdgeInsets(top: 0, left: 20, bottom: 0, right: 0)
        keyRow = NSStackView(views: [small("API key"), keyField, keyStatus])
        keyRow.edgeInsets = NSEdgeInsets(top: 0, left: 20, bottom: 0, right: 0)

        let detectRow = NSStackView(views: [small("Find slate by"), methodPopup])
        // No search window to set: the server looks across the whole clip for
        // the slate and positions the Action/Cut search from where it finds it.
        let autoNote = small("The slate, “Action” and “Cut” are located automatically in each clip.")
        autoNote.textColor = .secondaryLabelColor
        let resetRow = NSStackView(views: [small("When a take resets"), resetPopup])
        let whisperRow = NSStackView(views: [small("Speech model"), whisperPopup])
        whisperRow.edgeInsets = NSEdgeInsets(top: 0, left: 20, bottom: 0, right: 0)

        progress.style = .bar
        progress.isIndeterminate = true
        progress.isDisplayedWhenStopped = false
        progress.controlSize = .small

        logView.isEditable = false
        logView.drawsBackground = false
        logView.textContainerInset = NSSize(width: 4, height: 4)
        logView.autoresizingMask = [.width]
        let scroll = NSScrollView()
        scroll.documentView = logView
        scroll.hasVerticalScroller = true
        scroll.borderType = .bezelBorder
        scroll.setContentHuggingPriority(.defaultLow, for: .vertical)
        scroll.heightAnchor.constraint(greaterThanOrEqualToConstant: 56).isActive = true

        resultChip.heightAnchor.constraint(equalToConstant: 30).isActive = true

        let rows: [NSView] = [header, dropZone, readMetadataBox, readerRow, keyRow, rejectBox, resetRow, whisperRow,
                              detectRow, autoNote, autoImportBox, progress, scroll, resultChip]
        let stack = NSStackView(views: rows)
        stack.orientation = .vertical
        stack.alignment = .leading
        stack.spacing = 9
        stack.translatesAutoresizingMaskIntoConstraints = false
        root.addSubview(stack)
        NSLayoutConstraint.activate([
            stack.leadingAnchor.constraint(equalTo: root.leadingAnchor, constant: 14),
            stack.trailingAnchor.constraint(equalTo: root.trailingAnchor, constant: -14),
            stack.topAnchor.constraint(equalTo: root.topAnchor, constant: 14),
            stack.bottomAnchor.constraint(equalTo: root.bottomAnchor, constant: -14),
        ])
        for row in [header, dropZone, progress, scroll, resultChip] as [NSView] {
            row.widthAnchor.constraint(equalTo: stack.widthAnchor).isActive = true
        }

        rejectBox.target = self
        rejectBox.action = #selector(optionChanged)
        readMetadataBox.target = self
        readMetadataBox.action = #selector(optionChanged)
        view = root
    }

    private func small(_ text: String) -> NSTextField {
        let field = NSTextField(labelWithString: text)
        field.font = .systemFont(ofSize: 11.5)
        return field
    }

    override func viewDidLoad() {
        super.viewDidLoad()
        defaults.register(defaults: [
            "readMetadata": true, "rejectRanges": true, "findResets": true, "autoImport": true,
            "method": "both", "whisperModel": "base", "slateReader": "apple",
        ])
        readMetadataBox.state = defaults.bool(forKey: "readMetadata") ? .on : .off
        rejectBox.state = defaults.bool(forKey: "rejectRanges") ? .on : .off
        autoImportBox.state = defaults.bool(forKey: "autoImport") ? .on : .off
        // Carry over the old on/off setting: off stays "Do nothing".
        let savedReset = defaults.string(forKey: "resetAction")
            ?? (defaults.bool(forKey: "findResets") ? "reject" : "none")
        resetPopup.selectItem(at: resetActions.firstIndex { $0.1 == savedReset } ?? 2)
        resetPopup.target = self
        resetPopup.action = #selector(optionChanged)
        methodPopup.selectItem(at: methods.firstIndex { $0.1 == defaults.string(forKey: "method") } ?? 0)
        whisperPopup.selectItem(at: whisperModels.firstIndex { $0.1 == defaults.string(forKey: "whisperModel") } ?? 1)
        readerPopup.selectItem(at: readers.firstIndex { $0.1 == defaults.string(forKey: "slateReader") } ?? 0)
        readerChanged()
        optionChanged()
        log("Ready. Drag clips from the browser onto the box above.")
    }

    override func viewWillAppear() {
        super.viewWillAppear()
        checkHealth()
        healthTimer?.invalidate()
        healthTimer = Timer.scheduledTimer(withTimeInterval: 3.0, repeats: true) { [weak self] _ in
            self?.checkHealth()
        }
    }

    override func viewDidDisappear() {
        super.viewDidDisappear()
        healthTimer?.invalidate()
        healthTimer = nil
    }

    /// Show the key field only for readers that need one, loaded from the Keychain.
    @objc private func readerChanged() {
        let needsKey = currentReader != "apple"
        keyRow.isHidden = !needsKey
        if needsKey {
            keyField.stringValue = APIKeyStore.load(currentReader)
            keyStatus.stringValue = keyField.stringValue.isEmpty ? "Needed for this reader" : "Saved in Keychain"
        }
        defaults.set(currentReader, forKey: "slateReader")
    }

    /// Store whatever is in the key field for the selected reader.
    @objc private func keyEdited() {
        guard currentReader != "apple" else { return }
        let key = keyField.stringValue.trimmingCharacters(in: .whitespacesAndNewlines)
        guard key != APIKeyStore.load(currentReader) else { return }
        let kept = APIKeyStore.save(key, for: currentReader)
        keyStatus.stringValue = key.isEmpty ? "Needed for this reader"
            : (kept ? "Saved in Keychain" : "Kept for this session only")
    }

    @objc private func optionChanged() {
        readerPopup.isEnabled = readMetadataBox.state == .on
        keyField.isEnabled = readMetadataBox.state == .on
        whisperPopup.isEnabled = rejectBox.state == .on || currentResetAction != "none"
    }

    private func saveOptions() {
        defaults.set(readMetadataBox.state == .on, forKey: "readMetadata")
        defaults.set(rejectBox.state == .on, forKey: "rejectRanges")
        defaults.set(autoImportBox.state == .on, forKey: "autoImport")
        defaults.set(currentResetAction, forKey: "resetAction")
        defaults.set(methods[max(methodPopup.indexOfSelectedItem, 0)].1, forKey: "method")
        defaults.set(whisperModels[max(whisperPopup.indexOfSelectedItem, 0)].1, forKey: "whisperModel")
    }

    // MARK: Log

    private func log(_ message: String) {
        var color = NSColor.labelColor
        if message.hasPrefix("[WARN]") { color = .systemOrange }
        if message.hasPrefix("[ERROR]") { color = .systemRed }
        if message.hasPrefix("[DONE]") || message.hasPrefix("[IMPORT]") { color = .systemGreen }
        logView.textStorage?.append(NSAttributedString(string: message + "\n", attributes: [
            .font: NSFont.monospacedSystemFont(ofSize: 10.5, weight: .regular),
            .foregroundColor: color,
        ]))
        logView.scrollToEndOfDocument(nil)
    }

    // MARK: Server

    private func checkHealth() {
        var req = URLRequest(url: serverBase.appendingPathComponent("health"))
        req.timeoutInterval = 1.5
        URLSession.shared.dataTask(with: req) { [weak self] _, response, _ in
            let up = (response as? HTTPURLResponse)?.statusCode == 200
            DispatchQueue.main.async { self?.setServer(up: up) }
        }.resume()
    }

    private func setServer(up: Bool) {
        serverUp = up
        serverStatus.stringValue = up ? "● Server running" : "● Server not running"
        serverStatus.textColor = up ? .systemGreen : .systemRed
        startButton.isHidden = up
        dropZone.isEnabled = up && !busy
    }

    /// The panel is sandboxed and cannot run Python itself, so it launches the
    /// companion app that contains it; that app starts the server.
    @objc private func startServer() {
        // …/Slate Finder.app/Contents/PlugIns/SlateFinderExtension.appex
        let hostApp = Bundle.main.bundleURL
            .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
        let config = NSWorkspace.OpenConfiguration()
        config.activates = false
        log("Starting the Slate Finder companion app…")
        NSWorkspace.shared.openApplication(at: hostApp, configuration: config) { [weak self] _, error in
            DispatchQueue.main.async {
                if let error {
                    self?.log("[ERROR] Could not open \(hostApp.lastPathComponent): \(error.localizedDescription)")
                    self?.log("Open the Slate Finder app from Finder instead.")
                }
            }
        }
    }

    /// Bundle identifier of the Final Cut Pro this panel is running in, so the
    /// server sends the result to the same copy when several are installed.
    private var hostBundleID: String {
        if let host = ProExtensionHostSingleton() as? NSObject,
           host.responds(to: NSSelectorFromString("bundleIdentifier")),
           let id = host.value(forKey: "bundleIdentifier") as? String, !id.isEmpty {
            return id
        }
        return "com.apple.FinalCut"
    }

    // MARK: Processing

    private func process(xml: Data, name: String) {
        guard !busy else { return }
        guard serverUp else {
            log("[WARN] The server is not running. Click Start Server first.")
            return
        }
        saveOptions()
        keyEdited()
        let reader = currentReader
        let apiKey = reader == "apple" ? "" : APIKeyStore.load(reader)
        if reader != "apple" && apiKey.isEmpty && readMetadataBox.state == .on {
            log("[WARN] No API key entered for the selected slate reader; Apple Vision will be used.")
        }
        busy = true
        dropZone.isEnabled = false
        dropZone.setText("Working on \(name)…")
        resultChip.xml = nil
        progress.startAnimation(nil)
        log("—— \(name) (\(ByteCountFormatter.string(fromByteCount: Int64(xml.count), countStyle: .file)) of FCPXML) ——")

        let fields: [(String, String)] = [
            ("method", defaults.string(forKey: "method") ?? "both"),
            ("auto_search", "true"),
            ("ocr_provider", apiKey.isEmpty ? "apple" : reader),
            ("api_key", apiKey),
            ("reset_action", defaults.string(forKey: "resetAction") ?? "reject"),
            ("read_metadata", defaults.bool(forKey: "readMetadata") ? "true" : "false"),
            ("reject_ranges", defaults.bool(forKey: "rejectRanges") ? "true" : "false"),
            ("whisper_model", defaults.string(forKey: "whisperModel") ?? "base"),
            ("output_name", name),
            ("open_in_fcp", defaults.bool(forKey: "autoImport") ? "true" : "false"),
            ("host_bundle_id", hostBundleID),
        ]

        let boundary = "SlateFinder-\(UUID().uuidString)"
        var body = Data()
        for (key, value) in fields {
            body.append("--\(boundary)\r\nContent-Disposition: form-data; name=\"\(key)\"\r\n\r\n\(value)\r\n".data(using: .utf8)!)
        }
        body.append("--\(boundary)\r\nContent-Disposition: form-data; name=\"fcpxml\"; filename=\"selection.fcpxml\"\r\nContent-Type: application/xml\r\n\r\n".data(using: .utf8)!)
        body.append(xml)
        body.append("\r\n--\(boundary)--\r\n".data(using: .utf8)!)

        var request = URLRequest(url: serverBase.appendingPathComponent("process"))
        request.httpMethod = "POST"
        request.setValue("multipart/form-data; boundary=\(boundary)", forHTTPHeaderField: "Content-Type")
        request.timeoutInterval = 700  // the server itself gives up after 600 s of silence
        request.httpBody = body

        Task { @MainActor [weak self] in
            do {
                let (bytes, response) = try await URLSession.shared.bytes(for: request)
                let status = (response as? HTTPURLResponse)?.statusCode ?? 0
                if status != 200 {
                    var text = ""
                    for try await line in bytes.lines { text += line }
                    let message = (try? JSONSerialization.jsonObject(with: Data(text.utf8)) as? [String: Any])?["error"] as? String
                    self?.log("[ERROR] \(message ?? "Server returned HTTP \(status)")")
                } else {
                    for try await line in bytes.lines where line.hasPrefix("data: ") {
                        self?.handleEvent(Data(line.dropFirst(6).utf8))
                    }
                }
            } catch {
                self?.log("[ERROR] \(error.localizedDescription)")
            }
            self?.finish()
        }
    }

    private func handleEvent(_ data: Data) {
        guard let event = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let type = event["type"] as? String else { return }
        switch type {
        case "log":
            if let message = event["msg"] as? String { log(message) }
        case "error":
            log("[ERROR] \(event["msg"] as? String ?? "Unknown error")")
        case "result":
            let count = event["markers_count"] as? Int ?? 0
            if let xml = event["fcpxml"] as? String { resultChip.xml = Data(xml.utf8) }
            log("[DONE] \(count) slate marker(s) added.")
            if let path = event["saved_path"] as? String { log("Saved to \(path)") }
            if event["opened_in_fcp"] as? Bool == false {
                log("[WARN] Automatic import failed; drag the result chip below onto an event instead.")
            }
        default:
            break
        }
    }

    private func finish() {
        busy = false
        progress.stopAnimation(nil)
        dropZone.setIdleText()
        dropZone.isEnabled = serverUp
    }
}
