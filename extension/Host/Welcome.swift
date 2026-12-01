// First-run welcome: what Slate Finder does and what it puts on the Mac.
// Shown once as a sheet on the main window, and again from the app menu.

import Cocoa

enum Welcome {
    private static let seenKey = "WelcomeShown"

    static var needsShowing: Bool { !UserDefaults.standard.bool(forKey: seenKey) }

    private struct Item {
        let symbol: String
        let title: String
        let detail: String
    }

    private static let does: [Item] = [
        Item(symbol: "text.viewfinder", title: "Reads the slate",
             detail: "Finds the clapperboard in each clip and fills in Scene, Take and Reel."),
        Item(symbol: "scissors", title: "Sets aside the dead time",
             detail: "Listens for “Action” and “Cut” and marks everything outside them as rejected. Nothing is deleted."),
        Item(symbol: "arrow.counterclockwise", title: "Spots resets",
             detail: "Marks where a take starts over without a new slate."),
    ]

    private static let adds: [Item] = [
        Item(symbol: "puzzlepiece.extension", title: "A Final Cut Pro extension",
             detail: "Open it from Window ▸ Extensions ▸ Slate Finder. Keep this app running while you use it."),
        Item(symbol: "arrow.down.circle", title: "A speech model, the first time you use it",
             detail: "Downloaded once to your home folder: 75 MB to 460 MB, depending on the model you pick."),
        Item(symbol: "folder", title: "A Slate Finder folder in Movies",
             detail: "A copy of each result is saved there before it goes back to Final Cut Pro."),
        Item(symbol: "lock", title: "Your footage stays on this Mac",
             detail: "Unless you choose Claude or OpenAI to read slates. Then single frames are sent to that service with your own API key, which is kept in your Keychain."),
    ]

    static func present(on window: NSWindow) {
        let sheet = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 480, height: 10),
                             styleMask: [.titled, .fullSizeContentView], backing: .buffered, defer: false)
        sheet.titleVisibility = .hidden
        sheet.titlebarAppearsTransparent = true

        let icon = NSImageView(image: NSApp.applicationIconImage)
        icon.imageScaling = .scaleProportionallyUpOrDown
        icon.widthAnchor.constraint(equalToConstant: 72).isActive = true
        icon.heightAnchor.constraint(equalToConstant: 72).isActive = true

        let title = NSTextField(labelWithString: "Welcome to Slate Finder")
        title.font = .systemFont(ofSize: 26, weight: .bold)
        title.alignment = .center

        let subtitle = NSTextField(wrappingLabelWithString: "Logs your takes inside Final Cut Pro, so you don’t have to.")
        subtitle.font = .systemFont(ofSize: 13)
        subtitle.textColor = .secondaryLabelColor
        subtitle.alignment = .center

        let button = NSButton(title: "Continue", target: nil, action: nil)
        button.bezelStyle = .rounded
        button.controlSize = .large
        button.keyEquivalent = "\r"
        button.widthAnchor.constraint(greaterThanOrEqualToConstant: 220).isActive = true
        let closer = SheetCloser(sheet: sheet, parent: window)
        button.target = closer
        button.action = #selector(SheetCloser.close)
        objc_setAssociatedObject(sheet, &closerKey, closer, .OBJC_ASSOCIATION_RETAIN)

        var rows: [NSView] = [icon, title, subtitle, spacer(6)]
        rows += does.map(row)
        rows += [spacer(2), heading("What it adds to your Mac")]
        rows += adds.map(row)
        // One quiet line: the app is free, and here is how to say thanks.
        let coffee = NSButton(title: "", target: closer, action: #selector(SheetCloser.coffee))
        coffee.isBordered = false
        coffee.attributedTitle = NSAttributedString(
            string: "Slate Finder is free. If it saves you time, buy me a coffee ☕",
            attributes: [.font: NSFont.systemFont(ofSize: 11), .foregroundColor: NSColor.secondaryLabelColor])
        coffee.toolTip = "Opens buymeacoffee.com in your browser"
        rows += [spacer(6), button, coffee]

        let stack = NSStackView(views: rows)
        stack.orientation = .vertical
        stack.alignment = .centerX
        stack.spacing = 12
        stack.setCustomSpacing(4, after: title)
        stack.edgeInsets = NSEdgeInsets(top: 34, left: 44, bottom: 28, right: 44)
        stack.translatesAutoresizingMaskIntoConstraints = false
        for view in rows where !(view === icon || view === button || view === coffee) {
            view.widthAnchor.constraint(equalTo: stack.widthAnchor, constant: -88).isActive = true
        }

        let content = NSView()
        content.addSubview(stack)
        NSLayoutConstraint.activate([
            stack.leadingAnchor.constraint(equalTo: content.leadingAnchor),
            stack.trailingAnchor.constraint(equalTo: content.trailingAnchor),
            stack.topAnchor.constraint(equalTo: content.topAnchor),
            stack.bottomAnchor.constraint(equalTo: content.bottomAnchor),
            content.widthAnchor.constraint(equalToConstant: 480),
        ])
        sheet.contentView = content
        sheet.setContentSize(content.fittingSize)
        window.beginSheet(sheet) { _ in
            UserDefaults.standard.set(true, forKey: seenKey)
        }
    }

    private static func spacer(_ height: CGFloat) -> NSView {
        let view = NSView()
        view.heightAnchor.constraint(equalToConstant: height).isActive = true
        return view
    }

    private static func heading(_ text: String) -> NSView {
        let label = NSTextField(labelWithString: text.uppercased())
        label.font = .systemFont(ofSize: 11, weight: .semibold)
        label.textColor = .secondaryLabelColor
        return label
    }

    private static func row(_ item: Item) -> NSView {
        let image = NSImage(systemSymbolName: item.symbol, accessibilityDescription: nil) ?? NSImage()
        let symbol = NSImageView(image: image)
        symbol.symbolConfiguration = NSImage.SymbolConfiguration(pointSize: 22, weight: .regular)
        symbol.contentTintColor = .controlAccentColor
        symbol.widthAnchor.constraint(equalToConstant: 34).isActive = true

        let title = NSTextField(labelWithString: item.title)
        title.font = .systemFont(ofSize: 13, weight: .semibold)
        let detail = NSTextField(wrappingLabelWithString: item.detail)
        detail.font = .systemFont(ofSize: 12)
        detail.textColor = .secondaryLabelColor
        let text = NSStackView(views: [title, detail])
        text.orientation = .vertical
        text.alignment = .leading
        text.spacing = 2

        let row = NSStackView(views: [symbol, text])
        row.orientation = .horizontal
        row.alignment = .centerY
        row.spacing = 12
        return row
    }
}

private var closerKey: UInt8 = 0

private final class SheetCloser: NSObject {
    private weak var sheet: NSWindow?
    private weak var parent: NSWindow?
    init(sheet: NSWindow, parent: NSWindow) {
        self.sheet = sheet
        self.parent = parent
    }
    @objc func coffee() { Support.openCoffee() }

    @objc func close() {
        guard let sheet, let parent else { return }
        parent.endSheet(sheet)
    }
}
