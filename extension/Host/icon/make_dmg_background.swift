// Draws the disk image's window background: an arrow from the app to the
// Applications folder and one line of instruction.  Writes a 1x or 2x PNG.
//   swift make_dmg_background.swift <scale> <output.png>
import AppKit

let scale = CGFloat(Double(CommandLine.arguments[1]) ?? 1)
let output = CommandLine.arguments[2]
let width: CGFloat = 660, height: CGFloat = 400

let space = CGColorSpaceCreateDeviceRGB()
let ctx = CGContext(data: nil, width: Int(width * scale), height: Int(height * scale), bitsPerComponent: 8,
                    bytesPerRow: 0, space: space, bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
ctx.scaleBy(x: scale, y: scale)

func color(_ hex: UInt32, _ alpha: CGFloat = 1) -> CGColor {
    CGColor(red: CGFloat((hex >> 16) & 0xFF) / 255, green: CGFloat((hex >> 8) & 0xFF) / 255,
            blue: CGFloat(hex & 0xFF) / 255, alpha: alpha)
}

// A mid-tone wash in the icon's indigo: Finder draws the icon names in black
// or white depending on the Mac's appearance, and both must stay readable.
let wash = CGGradient(colorsSpace: space, colors: [color(0xC3CCF7), color(0xA5AFEA)] as CFArray, locations: [0, 1])!
ctx.drawLinearGradient(wash, start: CGPoint(x: 0, y: height), end: CGPoint(x: 0, y: 0), options: [])

// Finder positions icons from the top-left; this canvas is bottom-left.
let iconY = height - 180
let ink = color(0x3A2BB8, 0.75)

// Arrow from the app (x 180) to Applications (x 480).
ctx.setStrokeColor(ink)
ctx.setLineWidth(7)
ctx.setLineCap(.round)
ctx.setLineJoin(.round)
ctx.move(to: CGPoint(x: 282, y: iconY))
ctx.addLine(to: CGPoint(x: 376, y: iconY))
ctx.move(to: CGPoint(x: 356, y: iconY + 20))
ctx.addLine(to: CGPoint(x: 378, y: iconY))
ctx.addLine(to: CGPoint(x: 356, y: iconY - 20))
ctx.strokePath()

let paragraph = NSMutableParagraphStyle()
paragraph.alignment = .center
let text = NSAttributedString(string: "Drag Slate Finder to Applications", attributes: [
    .font: NSFont.systemFont(ofSize: 17, weight: .semibold),
    .foregroundColor: NSColor(cgColor: color(0x2B1E86))!,
    .paragraphStyle: paragraph,
])
NSGraphicsContext.current = NSGraphicsContext(cgContext: ctx, flipped: false)
text.draw(in: CGRect(x: 0, y: 44, width: width, height: 26))

let rep = NSBitmapImageRep(cgImage: ctx.makeImage()!)
rep.size = NSSize(width: width, height: height)
try! rep.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: output))
