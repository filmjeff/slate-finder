// Draws the Slate Finder icons.  Run through make_icon.sh.
//
//   swift make_icon.swift                 app icon: a clapperboard on a macOS-style
//                                         rounded square → icon_1024.png
//   swift make_icon.swift glyph           extension icon: the clapperboard alone, in
//                                         grey on a clear background → glyph_1024.png
import AppKit

let glyphOnly = CommandLine.arguments.contains("glyph")
let size: CGFloat = 1024
let space = CGColorSpaceCreateDeviceRGB()
let ctx = CGContext(data: nil, width: Int(size), height: Int(size), bitsPerComponent: 8, bytesPerRow: 0,
                    space: space, bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!

func color(_ hex: UInt32, _ alpha: CGFloat = 1) -> CGColor {
    CGColor(red: CGFloat((hex >> 16) & 0xFF) / 255, green: CGFloat((hex >> 8) & 0xFF) / 255,
            blue: CGFloat(hex & 0xFF) / 255, alpha: alpha)
}
func rounded(_ rect: CGRect, _ radius: CGFloat) -> CGPath {
    CGPath(roundedRect: rect, cornerWidth: radius, cornerHeight: radius, transform: nil)
}

if !glyphOnly {
// Background: the standard macOS icon shape, 824 pt in a 1024 pt canvas.
let plate = CGRect(x: 100, y: 100, width: 824, height: 824)
let platePath = rounded(plate, 186)
ctx.saveGState()
ctx.setShadow(offset: CGSize(width: 0, height: -12), blur: 28, color: color(0x000000, 0.32))
ctx.addPath(platePath)
ctx.setFillColor(color(0x3A2BB8))
ctx.fillPath()
ctx.restoreGState()

ctx.saveGState()
ctx.addPath(platePath)
ctx.clip()
let gradient = CGGradient(colorsSpace: space, colors: [color(0x6C8CFF), color(0x4A3FD6), color(0x2E1F8F)] as CFArray,
                          locations: [0, 0.55, 1])!
ctx.drawLinearGradient(gradient, start: CGPoint(x: 512, y: 924), end: CGPoint(x: 512, y: 100), options: [])
// A soft highlight across the top, as on Apple's own icons.
let sheen = CGGradient(colorsSpace: space, colors: [color(0xFFFFFF, 0.22), color(0xFFFFFF, 0)] as CFArray,
                       locations: [0, 1])!
ctx.drawLinearGradient(sheen, start: CGPoint(x: 512, y: 924), end: CGPoint(x: 512, y: 560), options: [])
ctx.restoreGState()

// Centre the clapperboard optically on the plate.
ctx.translateBy(x: 0, y: -46)
} else {
    // No plate: enlarge the clapperboard to fill the canvas.
    ctx.translateBy(x: 512, y: 512)
    ctx.scaleBy(x: 1.45, y: 1.45)
    ctx.translateBy(x: -504, y: -566)
}

let ink = color(0x2B1E86)
let paper = glyphOnly ? color(0x98989D) : color(0xFFFFFF)
let left: CGFloat = 252, width: CGFloat = 520

// One arm of the clapper: a white bar with slanted stripes.
func arm(y: CGFloat, height: CGFloat) {
    let bar = CGRect(x: left, y: y, width: width, height: height)
    ctx.saveGState()
    ctx.addPath(rounded(bar, 20))
    ctx.clip()
    ctx.setFillColor(paper)
    ctx.fill(bar)
    ctx.setFillColor(ink)
    if glyphOnly { ctx.setBlendMode(.clear) }   // stripes are cut out
    let step: CGFloat = 104, slant: CGFloat = 46
    var x = left - 20
    while x < left + width {
        ctx.beginPath()
        ctx.move(to: CGPoint(x: x, y: y))
        ctx.addLine(to: CGPoint(x: x + 52, y: y))
        ctx.addLine(to: CGPoint(x: x + 52 + slant, y: y + height))
        ctx.addLine(to: CGPoint(x: x + slant, y: y + height))
        ctx.closePath()
        ctx.fillPath()
        x += step
    }
    ctx.restoreGState()
}

ctx.saveGState()
if !glyphOnly {
    ctx.setShadow(offset: CGSize(width: 0, height: -10), blur: 24, color: color(0x140A50, 0.45))
    ctx.beginTransparencyLayer(auxiliaryInfo: nil)
}

// The board.
ctx.addPath(rounded(CGRect(x: left, y: 256, width: width, height: 300), 46))
ctx.setFillColor(paper)
ctx.fillPath()

// Fixed arm, then the raised one hinged at its left end.
arm(y: 574, height: 84)
ctx.saveGState()
ctx.translateBy(x: left + 14, y: 672)
ctx.rotate(by: 15 * .pi / 180)
ctx.translateBy(x: -(left + 14), y: -672)
arm(y: 668, height: 84)
ctx.restoreGState()

if !glyphOnly { ctx.endTransparencyLayer() }
ctx.restoreGState()

// What Slate Finder reads: the written fields on the board.
if glyphOnly { ctx.setBlendMode(.clear) }   // the fields are cut out too
ctx.setFillColor(color(0x4A3FD6, 0.30))
ctx.addPath(rounded(CGRect(x: left + 52, y: 456, width: 250, height: 34), 17))
ctx.addPath(rounded(CGRect(x: left + 52, y: 388, width: 416, height: 34), 17))
ctx.addPath(rounded(CGRect(x: left + 52, y: 320, width: 180, height: 34), 17))
ctx.fillPath()
ctx.setFillColor(color(0x4A3FD6, 0.85))
ctx.addPath(rounded(CGRect(x: left + 342, y: 456, width: 126, height: 34), 17))
ctx.fillPath()

let image = ctx.makeImage()!
let rep = NSBitmapImageRep(cgImage: image)
try! rep.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: glyphOnly ? "glyph_1024.png" : "icon_1024.png"))
