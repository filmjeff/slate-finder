// "Buy me a coffee": the link, and the small cup button in the app window.
// Once per launch a band of light sweeps across the cup and it swells a
// little, so people notice it without it ever nagging.

import AppKit
import SwiftUI

enum Support {
    static let coffeeURL = URL(string: "https://buymeacoffee.com/b2fhmmps6yc")!
    static let hiddenKey = "HideCoffee"

    static func openCoffee() { NSWorkspace.shared.open(coffeeURL) }

    /// The cup button, ready to drop into an AppKit layout.
    static func makeCupButton() -> NSView {
        let host = NSHostingView(rootView: CoffeeCupButton())
        host.setContentHuggingPriority(.required, for: .horizontal)
        return host
    }
}

private extension View {
    /// Liquid Glass where the system has it, a plain round button elsewhere.
    @ViewBuilder func glassCircle() -> some View {
        if #available(macOS 26.0, *) {
            self.buttonStyle(.glass).buttonBorderShape(.circle)
        } else if #available(macOS 14.0, *) {
            self.buttonStyle(.bordered).buttonBorderShape(.circle)
        } else {
            self.buttonStyle(.bordered)
        }
    }
}

struct CoffeeCupButton: View {
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @AppStorage(Support.hiddenKey) private var hidden = false
    @State private var sweep: CGFloat = -1
    @State private var lifted = false
    @State private var warm = false
    private static var played = false

    var body: some View {
        if hidden {
            EmptyView()
        } else {
            button
        }
    }

    private var button: some View {
        Button(action: Support.openCoffee) {
            Image(systemName: "cup.and.saucer.fill")
                .font(.system(size: 13))
                .foregroundStyle(warm ? Color(red: 1.0, green: 0.78, blue: 0.1) : Color.primary)
                .frame(width: 22, height: 22)
        }
        .glassCircle()
        .overlay {
            LinearGradient(colors: [.clear, .white.opacity(0.9), .clear], startPoint: .leading, endPoint: .trailing)
                .frame(width: 16)
                .rotationEffect(.degrees(22))
                .offset(x: sweep * 34)
                .blendMode(.plusLighter)
                .frame(maxWidth: .infinity, maxHeight: .infinity)
                .clipShape(Circle())
                .allowsHitTesting(false)
        }
        .scaleEffect(lifted ? 1.18 : 1)
        .shadow(color: Color(red: 1.0, green: 0.8, blue: 0.2).opacity(lifted ? 0.55 : 0), radius: 8)
        .padding(6)   // room for the swell and the glow
        .help("Buy me a coffee")
        .accessibilityLabel("Buy Me a Coffee")
        .contextMenu {
            Button("Buy Me a Coffee…") { Support.openCoffee() }
            Button("Hide This Button") { hidden = true }
        }
        .task {
            guard !Self.played, !reduceMotion else { return }
            // Wait for the welcome sheet to be out of the way.
            while NSApp.windows.contains(where: { $0.attachedSheet != nil }) {
                try? await Task.sleep(for: .seconds(0.5))
                if Task.isCancelled { return }
            }
            try? await Task.sleep(for: .seconds(1.5))
            guard !Task.isCancelled, !Self.played else { return }
            Self.played = true
            withAnimation(.spring(response: 0.45, dampingFraction: 0.6)) { lifted = true; warm = true }
            for _ in 0..<2 {
                sweep = -1
                withAnimation(.easeInOut(duration: 0.8)) { sweep = 1 }
                try? await Task.sleep(for: .seconds(0.95))
            }
            withAnimation(.easeOut(duration: 0.6)) { lifted = false; warm = false }
        }
    }
}
