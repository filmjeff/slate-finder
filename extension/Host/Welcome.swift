// First-run welcome: what Slate Finder does, that it works locally by default,
// what it puts on the Mac and the only times it goes online.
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
        Item(symbol: "puzzlepiece.extension", title: "A Final Cut Pro extension and a folder in Movies",
             detail: "Open it from Window ▸ Extensions ▸ Slate Finder and keep this app running. Results are also saved in Movies ▸ Slate Finder."),
    ]

    /// The only times anything leaves or reaches this Mac.
    private static let online: [Item] = [
        Item(symbol: "hand.tap", title: "Only if you choose it",
             detail: "Pick Claude or OpenAI to read slates and still frames of the slate go to that service. No audio or video. The Tiny and Small speech models download once; Base is built in."),
        Item(symbol: "arrow.triangle.2.circlepath", title: "To look for a new version",
             detail: "Once a day it asks GitHub for the latest version number. Nothing about you or your footage is sent, and nothing is installed."),
    ]

    static func present(on window: NSWindow, completion: (() -> Void)? = nil) {
        let sheet = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 500, height: 10),
                             styleMask: [.titled, .fullSizeContentView], backing: .buffered, defer: false)
        sheet.titleVisibility = .hidden
        sheet.titlebarAppearsTransparent = true
        let closer = SheetCloser(sheet: sheet, parent: window)
        objc_setAssociatedObject(sheet, &closerKey, closer, .OBJC_ASSOCIATION_RETAIN)
        let content = makeContent(closer: closer)
        sheet.contentView = content
        sheet.setContentSize(content.fittingSize)
        window.beginSheet(sheet) { _ in
            UserDefaults.standard.set(true, forKey: seenKey)
            completion?()
        }
    }

    /// The welcome screen's contents.  *closer* receives the button presses.
    static func makeContent(closer: NSObject) -> NSView {
        let icon = NSImageView(image: NSApp.applicationIconImage)
        icon.imageScaling = .scaleProportionallyUpOrDown
        icon.widthAnchor.constraint(equalToConstant: 64).isActive = true
        icon.heightAnchor.constraint(equalToConstant: 64).isActive = true

        let title = NSTextField(labelWithString: "Welcome to Slate Finder")
        title.font = .systemFont(ofSize: 26, weight: .bold)
        title.alignment = .center

        let subtitle = NSTextField(wrappingLabelWithString: "Logs your takes inside Final Cut Pro, so you don’t have to.")
        subtitle.font = .systemFont(ofSize: 13)
        subtitle.textColor = .secondaryLabelColor
        subtitle.alignment = .center

        let button = NSButton(title: "Continue", target: closer, action: #selector(SheetCloser.close))
        button.bezelStyle = .rounded
        button.controlSize = .large
        button.keyEquivalent = "\r"
        button.widthAnchor.constraint(greaterThanOrEqualToConstant: 220).isActive = true

        let updates = NSButton(checkboxWithTitle: "Check for updates automatically",
                               target: closer, action: #selector(SheetCloser.toggleUpdates(_:)))
        updates.state = Updates.automatic ? .on : .off
        updates.font = .systemFont(ofSize: 12)
        let updatesRow = NSStackView(views: [updates, NSView()])
        updatesRow.edgeInsets = NSEdgeInsets(top: 0, left: 46, bottom: 0, right: 0)

        let local = localCallout()
        var rows: [NSView] = [icon, title, subtitle, local]
        rows += does.map(row)
        rows += [heading("What it adds to your Mac")]
        rows += adds.map(row)
        rows += [heading("When it goes online")]
        rows += online.map(row)
        rows += [updatesRow]
        // One quiet line: the app is free, and here is how to say thanks.
        let coffee = NSButton(title: "", target: closer, action: #selector(SheetCloser.coffee))
        coffee.isBordered = false
        coffee.attributedTitle = NSAttributedString(
            string: "Slate Finder is free. If it saves you time, buy me a coffee ☕",
            attributes: [.font: NSFont.systemFont(ofSize: 11), .foregroundColor: NSColor.secondaryLabelColor])
        coffee.toolTip = "Opens buymeacoffee.com in your browser"
        rows += [spacer(2), button, coffee]

        let stack = NSStackView(views: rows)
        stack.orientation = .vertical
        stack.alignment = .centerX
        stack.spacing = 10
        stack.setCustomSpacing(4, after: title)
        stack.setCustomSpacing(14, after: subtitle)
        stack.setCustomSpacing(14, after: local)
        stack.setCustomSpacing(4, after: rows[rows.count - 5])   // the checkbox sits under its row
        stack.edgeInsets = NSEdgeInsets(top: 28, left: 40, bottom: 22, right: 40)
        stack.translatesAutoresizingMaskIntoConstraints = false
        for view in rows where !(view === icon || view === button || view === coffee) {
            view.widthAnchor.constraint(equalTo: stack.widthAnchor, constant: -80).isActive = true
        }

        let content = NSView()
        content.addSubview(stack)
        NSLayoutConstraint.activate([
            stack.leadingAnchor.constraint(equalTo: content.leadingAnchor),
            stack.trailingAnchor.constraint(equalTo: content.trailingAnchor),
            stack.topAnchor.constraint(equalTo: content.topAnchor),
            stack.bottomAnchor.constraint(equalTo: content.bottomAnchor),
            content.widthAnchor.constraint(equalToConstant: 500),
        ])
        return content
    }

    /// The headline promise, set apart from the rest: local unless you say otherwise.
    private static func localCallout() -> NSView {
        let image = NSImage(systemSymbolName: "lock.shield.fill", accessibilityDescription: nil) ?? NSImage()
        let symbol = NSImageView(image: image)
        symbol.symbolConfiguration = NSImage.SymbolConfiguration(pointSize: 26, weight: .regular)
        symbol.contentTintColor = .systemGreen
        symbol.widthAnchor.constraint(equalToConstant: 34).isActive = true

        let title = NSTextField(labelWithString: "Everything runs on this Mac")
        title.font = .systemFont(ofSize: 14, weight: .semibold)
        let detail = NSTextField(wrappingLabelWithString:
            "As it comes, Slate Finder reads slates, listens for “Action” and “Cut” and marks your clips "
            + "right here. No account, no internet needed, and your footage is never uploaded.")
        detail.font = .systemFont(ofSize: 12)
        detail.textColor = .labelColor
        let text = NSStackView(views: [title, detail])
        text.orientation = .vertical
        text.alignment = .leading
        text.spacing = 2

        let inner = NSStackView(views: [symbol, text])
        inner.orientation = .horizontal
        inner.alignment = .centerY
        inner.spacing = 12
        inner.translatesAutoresizingMaskIntoConstraints = false

        let box = NSView()
        box.wantsLayer = true
        box.layer?.cornerRadius = 12
        box.layer?.backgroundColor = NSColor.systemGreen.withAlphaComponent(0.13).cgColor
        box.layer?.borderWidth = 1
        box.layer?.borderColor = NSColor.systemGreen.withAlphaComponent(0.35).cgColor
        box.addSubview(inner)
        NSLayoutConstraint.activate([
            inner.leadingAnchor.constraint(equalTo: box.leadingAnchor, constant: 12),
            inner.trailingAnchor.constraint(equalTo: box.trailingAnchor, constant: -14),
            inner.topAnchor.constraint(equalTo: box.topAnchor, constant: 12),
            inner.bottomAnchor.constraint(equalTo: box.bottomAnchor, constant: -12),
        ])
        return box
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

final class SheetCloser: NSObject {
    private weak var sheet: NSWindow?
    private weak var parent: NSWindow?
    init(sheet: NSWindow, parent: NSWindow) {
        self.sheet = sheet
        self.parent = parent
    }
    @objc func coffee() { Support.openCoffee() }

    @objc func toggleUpdates(_ sender: NSButton) { Updates.automatic = sender.state == .on }

    @objc func close() {
        guard let sheet, let parent else { return }
        parent.endSheet(sheet)
    }
}
