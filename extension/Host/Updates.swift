// Tells the user when a newer Slate Finder has been released.
//
// It asks GitHub for the number of the latest release and compares it with
// this copy's.  Nothing about the user, the Mac or the footage is sent: the
// request is the same one a browser makes when it opens the releases page.
// It never downloads or installs anything; it only offers to open the page.

import Cocoa

final class Updates {
    private static let latestAPI = URL(string: "https://api.github.com/repos/filmjeff/slate-finder/releases/latest")!
    private static let releasesPage = URL(string: "https://github.com/filmjeff/slate-finder/releases/latest")!
    private static let autoKey = "CheckForUpdates"
    private static let lastKey = "LastUpdateCheck"

    /// On unless the user turns it off (welcome screen or the app menu).
    static var automatic: Bool {
        get { UserDefaults.standard.object(forKey: autoKey) as? Bool ?? true }
        set { UserDefaults.standard.set(newValue, forKey: autoKey) }
    }

    private let onAvailable: (String) -> Void
    private let onMessage: (String) -> Void
    private var downloadPage = Updates.releasesPage
    private var checking = false

    init(onAvailable: @escaping (String) -> Void, onMessage: @escaping (String) -> Void) {
        self.onAvailable = onAvailable
        self.onMessage = onMessage
    }

    /// This copy's version.  `-UpdateCurrentVersion 1.0` on the command line
    /// overrides it, to try the "update available" path.
    private var currentVersion: String {
        UserDefaults.standard.string(forKey: "UpdateCurrentVersion")
            ?? (Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "0")
    }

    /// The automatic check: at most once a day, and only if it is switched on.
    func checkIfDue() {
        guard Updates.automatic else { return }
        let last = UserDefaults.standard.double(forKey: Updates.lastKey)
        guard Date().timeIntervalSince1970 - last > 24 * 60 * 60 else { return }
        check(userAsked: false)
    }

    func openDownloadPage() { NSWorkspace.shared.open(downloadPage) }

    func check(userAsked: Bool) {
        guard !checking else { return }
        checking = true
        var request = URLRequest(url: Updates.latestAPI)
        request.timeoutInterval = 10
        request.setValue("application/vnd.github+json", forHTTPHeaderField: "Accept")
        request.setValue("SlateFinder", forHTTPHeaderField: "User-Agent")
        // No cookies, no cache, nothing kept between checks.
        let session = URLSession(configuration: .ephemeral)
        session.dataTask(with: request) { [weak self] data, response, _ in
            var latest: String?
            var page: URL?
            if (response as? HTTPURLResponse)?.statusCode == 200, let data,
               let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any] {
                latest = json["tag_name"] as? String
                if let text = json["html_url"] as? String, let url = URL(string: text),
                   url.scheme == "https", url.host == "github.com",
                   url.path.hasPrefix("/filmjeff/slate-finder/releases/") {
                    page = url
                }
            }
            session.finishTasksAndInvalidate()
            DispatchQueue.main.async { self?.finish(latest: latest, page: page, userAsked: userAsked) }
        }.resume()
    }

    private func finish(latest: String?, page: URL?, userAsked: Bool) {
        checking = false
        guard let latest else {
            if userAsked {
                alert("Couldn’t check for updates",
                      "GitHub could not be reached. Check your internet connection and try again.")
            }
            return
        }
        UserDefaults.standard.set(Date().timeIntervalSince1970, forKey: Updates.lastKey)
        let shown = latest.hasPrefix("v") ? String(latest.dropFirst()) : latest
        guard Updates.isNewer(latest, than: currentVersion) else {
            if userAsked { alert("Slate Finder is up to date", "Version \(currentVersion) is the newest version.") }
            return
        }
        if let page { downloadPage = page }
        onAvailable(shown)
        onMessage("Slate Finder \(shown) is available (this is \(currentVersion)).")
        if userAsked {
            let box = NSAlert()
            box.messageText = "Slate Finder \(shown) is available"
            box.informativeText = "You have \(currentVersion). The download page opens in your browser."
            box.addButton(withTitle: "Download…")
            box.addButton(withTitle: "Later")
            if box.runModal() == .alertFirstButtonReturn { openDownloadPage() }
        }
    }

    private func alert(_ title: String, _ detail: String) {
        let box = NSAlert()
        box.messageText = title
        box.informativeText = detail
        box.runModal()
    }

    /// "v1.10" is newer than "1.9.3": compared number by number.
    static func isNewer(_ candidate: String, than current: String) -> Bool {
        func parts(_ text: String) -> [Int] {
            text.trimmingCharacters(in: CharacterSet(charactersIn: "vV "))
                .split(separator: ".").map { Int($0.prefix { $0.isNumber }) ?? 0 }
        }
        let a = parts(candidate), b = parts(current)
        for i in 0..<max(a.count, b.count) {
            let x = i < a.count ? a[i] : 0, y = i < b.count ? b[i] : 0
            if x != y { return x > y }
        }
        return false
    }
}
