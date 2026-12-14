import Cocoa

// AGY Switch AppIcon — macOS 26+ Liquid Glass Design Spec Edition
// Tokens aligned with Duoasa/Liquid-Glass-Design-Spec (tokens.json):
// - Concentric hardware geometry: R_inner = max(0, R_outer - inset)
// - Dark micro-aurora (brandBlue + violet + emerald accent)
// - Top-lit specular glass rim & refractive inner lens plate

let size: CGFloat = 1024
let colorSpace = CGColorSpaceCreateDeviceRGB()

func rgba(_ r: CGFloat, _ g: CGFloat, _ b: CGFloat, _ a: CGFloat) -> CGColor {
    return NSColor(calibratedRed: r, green: g, blue: b, alpha: a).cgColor
}

func makeContinuousRoundedRect(_ rect: CGRect, radius: CGFloat) -> CGPath {
    // NSBezierPath roundedRect approximates Apple continuous curvature cleanly in CoreGraphics
    let path = CGMutablePath()
    let r = min(radius, min(rect.width, rect.height) / 2)
    let minX = rect.minX, maxX = rect.maxX
    let minY = rect.minY, maxY = rect.maxY
    // Superellipse-like smooth cubic corners (k ≈ 1.28 * r handle pull)
    let k: CGFloat = 0.55228475
    let c = r * k

    path.move(to: CGPoint(x: minX + r, y: minY))
    path.addLine(to: CGPoint(x: maxX - r, y: minY))
    path.addCurve(to: CGPoint(x: maxX, y: minY + r),
                  control1: CGPoint(x: maxX - r + c, y: minY),
                  control2: CGPoint(x: maxX, y: minY + r - c))
    path.addLine(to: CGPoint(x: maxX, y: maxY - r))
    path.addCurve(to: CGPoint(x: maxX - r, y: maxY),
                  control1: CGPoint(x: maxX, y: maxY - r + c),
                  control2: CGPoint(x: maxX - r + c, y: maxY))
    path.addLine(to: CGPoint(x: minX + r, y: maxY))
    path.addCurve(to: CGPoint(x: minX, y: maxY - r),
                  control1: CGPoint(x: minX + r - c, y: maxY),
                  control2: CGPoint(x: minX, y: maxY - r + c))
    path.addLine(to: CGPoint(x: minX, y: minY + r))
    path.addCurve(to: CGPoint(x: minX + r, y: minY),
                  control1: CGPoint(x: minX, y: minY + r - c),
                  control2: CGPoint(x: minX + r - c, y: minY))
    path.closeSubpath()
    return path
}

func drawStrokeGradient(
    ctx: CGContext,
    path: CGPath,
    lineWidth: CGFloat,
    colors: [CGColor],
    locations: [CGFloat],
    start: CGPoint,
    end: CGPoint
) {
    ctx.saveGState()
    ctx.addPath(path)
    ctx.setLineWidth(lineWidth)
    ctx.replacePathWithStrokedPath()
    ctx.clip()
    let grad = CGGradient(colorsSpace: colorSpace, colors: colors as CFArray, locations: locations)!
    ctx.drawLinearGradient(grad, start: start, end: end, options: [.drawsBeforeStartLocation, .drawsAfterEndLocation])
    ctx.restoreGState()
}

let image = NSImage(size: NSSize(width: size, height: size))
image.lockFocus()

guard let ctx = NSGraphicsContext.current?.cgContext else {
    exit(1)
}
ctx.setAllowsAntialiasing(true)
ctx.setShouldAntialias(true)

// 1. Outer macOS Squircle Geometry (10% safe margin)
let outerInset: CGFloat = 96
let outerRect = CGRect(x: outerInset, y: outerInset, width: size - outerInset * 2, height: size - outerInset * 2)
let outerRadius: CGFloat = 188
let outerPath = makeContinuousRoundedRect(outerRect, radius: outerRadius)

// Soft ambient icon shadow
ctx.saveGState()
ctx.setShadow(offset: CGSize(width: 0, height: -18), blur: 36, color: rgba(0, 0, 0, 0.42))
ctx.addPath(outerPath)
ctx.setFillColor(rgba(0.04, 0.05, 0.09, 1.0))
ctx.fillPath()
ctx.restoreGState()

// Clip to outer squircle
ctx.saveGState()
ctx.addPath(outerPath)
ctx.clip()

// 2. Dark Obsidian Glass Scrim Base (tokens.json darkSurface)
let baseGrad = CGGradient(
    colorsSpace: colorSpace,
    colors: [
        rgba(0.035, 0.045, 0.085, 1.0), // bottom deep obsidian
        rgba(0.055, 0.075, 0.145, 1.0), // mid indigo-slate
        rgba(0.070, 0.105, 0.200, 1.0), // top-lit midnight
    ] as CFArray,
    locations: [0.0, 0.55, 1.0]
)!
ctx.drawLinearGradient(
    baseGrad,
    start: CGPoint(x: outerRect.midX, y: outerRect.minY),
    end: CGPoint(x: outerRect.midX, y: outerRect.maxY),
    options: []
)

// 3. Dark Micro-Aurora Layers (tokens.json auroraPresets.brandBlue + violet + emerald)
// 3a. Top-left Brand Blue & Ice Cyan Aurora (#2663EB -> #52D1EB)
let blueAurora = CGGradient(
    colorsSpace: colorSpace,
    colors: [
        rgba(0.32, 0.82, 0.92, 0.55), // accent.cyan
        rgba(0.15, 0.39, 0.92, 0.38), // brandBlue.stop0
        rgba(0.15, 0.39, 0.92, 0.00),
    ] as CFArray,
    locations: [0.0, 0.48, 1.0]
)!
ctx.drawRadialGradient(
    blueAurora,
    startCenter: CGPoint(x: outerRect.minX + 180, y: outerRect.maxY - 120),
    startRadius: 0,
    endCenter: CGPoint(x: outerRect.minX + 260, y: outerRect.maxY - 180),
    endRadius: 580,
    options: [.drawsBeforeStartLocation]
)

// 3b. Bottom-right Violet Aurora (#4F45E6 -> #AD8FFF)
let violetAurora = CGGradient(
    colorsSpace: colorSpace,
    colors: [
        rgba(0.68, 0.56, 1.00, 0.46), // accent.violet
        rgba(0.31, 0.27, 0.90, 0.28), // brandBlue.stop2
        rgba(0.31, 0.27, 0.90, 0.00),
    ] as CFArray,
    locations: [0.0, 0.5, 1.0]
)!
ctx.drawRadialGradient(
    violetAurora,
    startCenter: CGPoint(x: outerRect.maxX - 130, y: outerRect.minY + 140),
    startRadius: 0,
    endCenter: CGPoint(x: outerRect.maxX - 160, y: outerRect.minY + 180),
    endRadius: 500,
    options: [.drawsBeforeStartLocation]
)

// 3c. Bottom-left Subtle Emerald Relay Glow (#4CDB90)
let emeraldAurora = CGGradient(
    colorsSpace: colorSpace,
    colors: [
        rgba(0.30, 0.86, 0.56, 0.34), // accent.emerald
        rgba(0.18, 0.86, 0.48, 0.12),
        rgba(0.18, 0.86, 0.48, 0.00),
    ] as CFArray,
    locations: [0.0, 0.52, 1.0]
)!
ctx.drawRadialGradient(
    emeraldAurora,
    startCenter: CGPoint(x: outerRect.minX + 170, y: outerRect.minY + 150),
    startRadius: 0,
    endCenter: CGPoint(x: outerRect.minX + 170, y: outerRect.minY + 150),
    endRadius: 400,
    options: [.drawsBeforeStartLocation]
)

// 4. Concentric Inner Liquid Glass Plate (R_inner = R_outer - 74 = 114)
let glassInset: CGFloat = 74
let glassRect = outerRect.insetBy(dx: glassInset, dy: glassInset)
let glassRadius: CGFloat = max(0, outerRadius - glassInset)
let glassPath = makeContinuousRoundedRect(glassRect, radius: glassRadius)

// Subtle dark recessed depth behind glass plate
ctx.saveGState()
ctx.setShadow(offset: CGSize(width: 0, height: -10), blur: 28, color: rgba(0, 0, 0, 0.34))
ctx.addPath(glassPath)
ctx.setFillColor(rgba(1.0, 1.0, 1.0, 0.055))
ctx.fillPath()
ctx.restoreGState()

// Refractive frosted fill + diagonal specular sheen inside concentric glass plate
ctx.saveGState()
ctx.addPath(glassPath)
ctx.clip()

let glassFill = CGGradient(
    colorsSpace: colorSpace,
    colors: [
        rgba(1.0, 1.0, 1.0, 0.025),
        rgba(0.85, 0.94, 1.0, 0.065),
        rgba(1.0, 1.0, 1.0, 0.140),
    ] as CFArray,
    locations: [0.0, 0.55, 1.0]
)!
ctx.drawLinearGradient(
    glassFill,
    start: CGPoint(x: glassRect.maxX, y: glassRect.minY),
    end: CGPoint(x: glassRect.minX, y: glassRect.maxY),
    options: []
)

// Top caustic specular lens highlight
let topCaustic = CGGradient(
    colorsSpace: colorSpace,
    colors: [
        rgba(1.0, 1.0, 1.0, 0.24),
        rgba(0.82, 0.95, 1.0, 0.06),
        rgba(1.0, 1.0, 1.0, 0.00),
    ] as CFArray,
    locations: [0.0, 0.45, 1.0]
)!
ctx.drawRadialGradient(
    topCaustic,
    startCenter: CGPoint(x: glassRect.midX - 40, y: glassRect.maxY + 40),
    startRadius: 0,
    endCenter: CGPoint(x: glassRect.midX - 40, y: glassRect.maxY + 40),
    endRadius: 340,
    options: [.drawsBeforeStartLocation]
)
ctx.restoreGState()

// Concentric glass plate top-lit hairline rim
drawStrokeGradient(
    ctx: ctx,
    path: glassPath,
    lineWidth: 3.5,
    colors: [
        rgba(1.0, 1.0, 1.0, 0.06),
        rgba(0.76, 0.90, 1.0, 0.16),
        rgba(1.0, 1.0, 1.0, 0.44),
    ],
    locations: [0.0, 0.52, 1.0],
    start: CGPoint(x: glassRect.midX, y: glassRect.minY),
    end: CGPoint(x: glassRect.midX, y: glassRect.maxY)
)

// 5. AGY Relay Dual Concentric Orbit Arcs
let center = CGPoint(x: size / 2, y: size / 2)
let orbitR: CGFloat = 236
let gapAngle: CGFloat = 0.42

// Upper arc (ice-cyan to pure white refraction)
let topArc = CGMutablePath()
topArc.addArc(center: center, radius: orbitR, startAngle: gapAngle, endAngle: CGFloat.pi - gapAngle, clockwise: false)
ctx.saveGState()
ctx.setLineCap(.round)
let topArcStroked = topArc.copy(strokingWithWidth: 22, lineCap: .round, lineJoin: .round, miterLimit: 10)
ctx.addPath(topArcStroked)
ctx.clip()
let topArcGrad = CGGradient(
    colorsSpace: colorSpace,
    colors: [
        rgba(0.32, 0.82, 0.92, 0.92), // cyan
        rgba(0.92, 0.97, 1.00, 0.95), // white-ice
        rgba(0.36, 0.58, 0.98, 0.80), // brand blue
    ] as CFArray,
    locations: [0.0, 0.5, 1.0]
)!
ctx.drawLinearGradient(
    topArcGrad,
    start: CGPoint(x: center.x - orbitR, y: center.y + orbitR),
    end: CGPoint(x: center.x + orbitR, y: center.y + 40),
    options: []
)
ctx.restoreGState()

// Lower arc (violet-blue to emerald-tinted glass refraction)
let bottomArc = CGMutablePath()
bottomArc.addArc(center: center, radius: orbitR, startAngle: CGFloat.pi + gapAngle, endAngle: CGFloat.pi * 2 - gapAngle, clockwise: false)
ctx.saveGState()
let bottomArcStroked = bottomArc.copy(strokingWithWidth: 22, lineCap: .round, lineJoin: .round, miterLimit: 10)
ctx.addPath(bottomArcStroked)
ctx.clip()
let bottomArcGrad = CGGradient(
    colorsSpace: colorSpace,
    colors: [
        rgba(0.30, 0.86, 0.56, 0.85), // emerald
        rgba(0.86, 0.94, 1.00, 0.72), // soft white
        rgba(0.68, 0.56, 1.00, 0.85), // violet
    ] as CFArray,
    locations: [0.0, 0.52, 1.0]
)!
ctx.drawLinearGradient(
    bottomArcGrad,
    start: CGPoint(x: center.x - orbitR, y: center.y - 40),
    end: CGPoint(x: center.x + orbitR, y: center.y - orbitR),
    options: []
)
ctx.restoreGState()

// 6. Luminous Emerald Glass Relay Nodes (tokens.json accent.emerald + emeraldGlassTint)
for angle in [gapAngle, CGFloat.pi + gapAngle] {
    let px = center.x + cos(angle) * orbitR
    let py = center.y + sin(angle) * orbitR

    // Outer luminous emerald halo
    let haloGrad = CGGradient(
        colorsSpace: colorSpace,
        colors: [
            rgba(0.30, 0.86, 0.56, 0.65),
            rgba(0.18, 0.86, 0.48, 0.22),
            rgba(0.18, 0.86, 0.48, 0.00),
        ] as CFArray,
        locations: [0.0, 0.5, 1.0]
    )!
    ctx.drawRadialGradient(
        haloGrad,
        startCenter: CGPoint(x: px, y: py),
        startRadius: 0,
        endCenter: CGPoint(x: px, y: py),
        endRadius: 62,
        options: [.drawsBeforeStartLocation]
    )

    // Solid luminous glass bead
    let beadRect = CGRect(x: px - 23, y: py - 23, width: 46, height: 46)
    ctx.saveGState()
    ctx.setFillColor(rgba(0.30, 0.86, 0.56, 1.0))
    ctx.fillEllipse(in: beadRect)
    // Specular catchlight inside bead
    ctx.setFillColor(rgba(1.0, 1.0, 1.0, 0.75))
    ctx.fillEllipse(in: CGRect(x: px - 10, y: py + 4, width: 14, height: 10))
    // Subtle white glass rim
    ctx.setStrokeColor(rgba(1.0, 1.0, 1.0, 0.55))
    ctx.setLineWidth(2.5)
    ctx.strokeEllipse(in: beadRect)
    ctx.restoreGState()
}

// 7. Center Sculpted Liquid Glass Lightning Bolt (AGY Switch Emblem)
let bolt = CGMutablePath()
bolt.move(to: CGPoint(x: 540, y: 676))
bolt.addLine(to: CGPoint(x: 406, y: 502))
bolt.addLine(to: CGPoint(x: 500, y: 502))
bolt.addLine(to: CGPoint(x: 480, y: 348))
bolt.addLine(to: CGPoint(x: 618, y: 522))
bolt.addLine(to: CGPoint(x: 524, y: 522))
bolt.closeSubpath()

// Deep glass shadow + subtle cyan glow behind bolt
ctx.saveGState()
ctx.setShadow(offset: CGSize(width: 0, height: -14), blur: 32, color: rgba(0.0, 0.05, 0.16, 0.55))
ctx.addPath(bolt)
ctx.setFillColor(rgba(1.0, 1.0, 1.0, 0.96))
ctx.fillPath()
ctx.restoreGState()

// Crisp white-to-ice-cyan luminous gradient on bolt
ctx.saveGState()
ctx.addPath(bolt)
ctx.clip()
let boltGrad = CGGradient(
    colorsSpace: colorSpace,
    colors: [
        rgba(0.76, 0.93, 1.00, 1.0), // bottom cool crystal tint
        rgba(0.95, 0.98, 1.00, 1.0), // mid pure bright
        rgba(1.00, 1.00, 1.00, 1.0), // top specular white
    ] as CFArray,
    locations: [0.0, 0.45, 1.0]
)!
ctx.drawLinearGradient(
    boltGrad,
    start: CGPoint(x: 512, y: 306),
    end: CGPoint(x: 512, y: 718),
    options: []
)
ctx.restoreGState()

// Crisp 2px bright specular outline on bolt
ctx.saveGState()
ctx.addPath(bolt)
ctx.setStrokeColor(rgba(1.0, 1.0, 1.0, 0.85))
ctx.setLineWidth(2.5)
ctx.setLineJoin(.round)
ctx.strokePath()
ctx.restoreGState()

// Restore outer clip
ctx.restoreGState()

// 8. Outer Squircle Top-Lit Specular Rim (tokens.json darkBorder.windowTopLitGradient)
drawStrokeGradient(
    ctx: ctx,
    path: outerPath,
    lineWidth: 6.0,
    colors: [
        rgba(1.0, 1.0, 1.0, 0.06),
        rgba(0.72, 0.88, 1.0, 0.18),
        rgba(1.0, 1.0, 1.0, 0.48),
    ],
    locations: [0.0, 0.50, 1.0],
    start: CGPoint(x: outerRect.midX, y: outerRect.minY),
    end: CGPoint(x: outerRect.midX, y: outerRect.maxY)
)

image.unlockFocus()

guard let tiff = image.tiffRepresentation,
      let rep = NSBitmapImageRep(data: tiff),
      let png = rep.representation(using: .png, properties: [:]) else {
    exit(2)
}

let outPath = CommandLine.arguments.count > 1 ? CommandLine.arguments[1] : "icon_1024.png"
try png.write(to: URL(fileURLWithPath: outPath))
print("ICON_OK:", outPath)
