import AppKit
import AVFoundation
import ApplicationServices
import ScreenCaptureKit
import ImageIO
import UniformTypeIdentifiers
import Vision

struct DesktopError: LocalizedError {
    let message: String
    init(_ value: String) { message = value }
    var errorDescription: String? { message }
}

private typealias Object = [String: Any]

/// Called only from the capture worker. Never wait on Qt's GUI thread.
private final class Capture: @unchecked Sendable {
    private let ready = DispatchSemaphore(value: 0)
    private var imageResult: Result<CGImage, Error>?

    func cgImage(full: Bool) throws -> CGImage {
        guard !Thread.isMainThread else { throw DesktopError("请从采集线程调用 ScreenCaptureKit") }
        guard CGPreflightScreenCaptureAccess() else {
            throw DesktopError("请允许千跃访问屏幕录制并重新打开应用")
        }
        let task = Task.detached {
            do {
                let content = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: true)
                guard let display = content.displays.first(where: { $0.displayID == CGMainDisplayID() }) else {
                    throw DesktopError("未找到主显示器")
                }
                let ownApps = content.applications.filter { $0.processID == getpid() }
                let ownWindows = content.windows.filter { $0.owningApplication?.processID == getpid() }
                let filter = ownApps.isEmpty
                    ? SCContentFilter(display: display, excludingWindows: ownWindows)
                    : SCContentFilter(display: display, excludingApplications: ownApps, exceptingWindows: [])
                let config = SCStreamConfiguration()
                if full, let mode = CGDisplayCopyDisplayMode(CGMainDisplayID()) {
                    config.width = mode.pixelWidth
                    config.height = mode.pixelHeight
                } else {
                    // Match the main display's exact aspect ratio (even dimensions for H.264 yuv420p)
                    // so ScreenCaptureKit never inserts pillarbox/letterbox margins that shift 0..1000 coordinates.
                    let bounds = CGDisplayBounds(CGMainDisplayID())
                    let aspect = (bounds.width > 0 && bounds.height > 0) ? (bounds.width / bounds.height) : (16.0 / 9.0)
                    let w1080 = max(2, Int(round(1080.0 * aspect)) & ~1)
                    if w1080 <= 1920 {
                        config.width = w1080
                        config.height = 1080
                    } else {
                        config.width = 1920
                        config.height = max(2, Int(round(1920.0 / aspect)) & ~1)
                    }
                }
                config.scalesToFit = true
                config.showsCursor = true
                try Task.checkCancellation()
                let image = try await SCScreenshotManager.captureImage(contentFilter: filter, configuration: config)
                self.imageResult = .success(image)
            } catch { self.imageResult = .failure(error) }
            self.ready.signal()
        }
        guard ready.wait(timeout: .now() + 3) == .success, let imageResult else {
            task.cancel()
            throw DesktopError("屏幕采集超时")
        }
        return try imageResult.get()
    }

    func frame(full: Bool) throws -> String {
        let image = try cgImage(full: full)
        let data = NSMutableData()
        guard let dst = CGImageDestinationCreateWithData(data, UTType.jpeg.identifier as CFString, 1, nil)
        else { throw DesktopError("无法创建 JPEG 编码器") }
        CGImageDestinationAddImage(dst, image, [kCGImageDestinationLossyCompressionQuality: 0.90] as CFDictionary)
        guard CGImageDestinationFinalize(dst) else { throw DesktopError("窗口图像编码失败") }
        return data.base64EncodedString(options: [])
    }
}

private func read(_ element: AXUIElement, _ key: String) -> CFTypeRef? {
    var value: CFTypeRef?
    guard AXUIElementCopyAttributeValue(element, key as CFString, &value) == .success else { return nil }
    return value
}

private let wokenLock = NSLock()
private var wokenPids = Set<pid_t>()

/// Enable lazy Chromium/Electron Accessibility trees once per target PID.
private func wakeAccessibility(_ pid: pid_t, _ app: AXUIElement) {
    wokenLock.lock()
    let fresh = wokenPids.insert(pid).inserted
    wokenLock.unlock()
    guard fresh else { return }
    _ = AXUIElementSetAttributeValue(app, "AXEnhancedUserInterface" as CFString, kCFBooleanTrue)
    _ = AXUIElementSetAttributeValue(app, "AXManualAccessibility" as CFString, kCFBooleanTrue)
}

/// The short control names that uia_inspector.py uses on Windows.
private let kinds = ["AXButton": "Btn", "AXLink": "Link", "AXCheckBox": "Chk", "AXRadioButton": "Radio",
                     "AXPopUpButton": "Combo", "AXComboBox": "Combo", "AXTextField": "Input",
                     "AXTextArea": "Input", "AXTab": "Tab", "AXMenuButton": "Menu", "AXMenuItem": "Menu"]

private let batchAttrs: CFArray = [
    kAXRoleAttribute,
    kAXSubroleAttribute,
    kAXEnabledAttribute,
    kAXTitleAttribute,
    kAXDescriptionAttribute,
    kAXPlaceholderValueAttribute,
    kAXIdentifierAttribute,
    kAXPositionAttribute,
    kAXSizeAttribute,
    kAXChildrenAttribute,
] as CFArray

private func hasPressAction(_ el: AXUIElement) -> Bool {
    var names: CFArray?
    guard AXUIElementCopyActionNames(el, &names) == .success,
          let list = names as? [String] else { return false }
    return list.contains(kAXPressAction as String)
}

private func controls(_ root: AXUIElement, _ screen: CGRect) -> (items: [Object], complete: Bool) {
    var queue = [(el: root, page: false)], items = [Object](), index = 0
    let maxItems = 80
    let maxNodes = 1100
    let deadline = ContinuousClock.now + .milliseconds(350)
    while index < queue.count && items.count < maxItems && .now < deadline {
        let (el, inPage) = queue[index]
        index += 1
        AXUIElementSetMessagingTimeout(el, 0.06)
        var rawValues: CFArray?
        guard AXUIElementCopyMultipleAttributeValues(el, batchAttrs, [], &rawValues) == .success,
              let arr = rawValues as? [AnyObject], arr.count >= 10 else { continue }
        let role = arr[0] as? String ?? ""
        let page = inPage || role == "AXWebArea"
        if let children = arr[9] as? [AXUIElement], !children.isEmpty {
            let room = max(0, maxNodes - queue.count)
            if room > 0 {
                queue.append(contentsOf: children.prefix(room).map { ($0, page) })
            }
        }
        let kind: String
        if let mapped = kinds[role] {
            kind = mapped
        } else if (role == "AXGroup" || role == "AXStaticText" || role == "AXCell") && hasPressAction(el) {
            kind = "Btn"
        } else {
            continue
        }
        if (arr[1] as? String) == "AXSecureTextField" { continue }
        if (arr[2] as? Bool) == false { continue }
        var pos = CGPoint.zero, size = CGSize.zero
        let p = arr[7] as CFTypeRef, s = arr[8] as CFTypeRef
        guard CFGetTypeID(p) == AXValueGetTypeID(), CFGetTypeID(s) == AXValueGetTypeID(),
              AXValueGetValue(p as! AXValue, .cgPoint, &pos), AXValueGetValue(s as! AXValue, .cgSize, &size)
        else { continue }
        let box = CGRect(origin: pos, size: size)
        guard !box.isEmpty, box.width >= 4, box.height >= 4, screen.contains(box) else { continue }
        let name = [arr[3] as? String, arr[4] as? String, arr[5] as? String]
            .compactMap { $0?.trimmingCharacters(in: .whitespacesAndNewlines) }
            .first { !$0.isEmpty } ?? ""
        if name.isEmpty && kind == "Btn" && (role == "AXGroup" || role == "AXStaticText") { continue }
        items.append(["id": "u\(index)", "t": kind, "n": String(name.prefix(60)),
                      "doc": page && ["Input", "Combo"].contains(kind),
                      "aid": String((arr[6] as? String ?? "").prefix(48)),
                      "x": Int(1000 * (box.midX - screen.minX) / screen.width),
                      "y": Int(1000 * (box.midY - screen.minY) / screen.height)])
    }
    return (items, index == queue.count && queue.count < maxNodes)
}

private func context(_ inspect: Bool) -> Object {
    let screen = CGDisplayBounds(CGMainDisplayID())
    let front = NSWorkspace.shared.frontmostApplication
    let pid = front?.processIdentifier ?? 0
    let name = front?.localizedName ?? ""
    let window = activeWindow()
    var title = name
    var items = [Object](), complete = false
    if pid > 0 && pid != getpid() && AXIsProcessTrusted() {
        let app = AXUIElementCreateApplication(pid)
        AXUIElementSetMessagingTimeout(app, 0.1)
        wakeAccessibility(pid, app)
        if let raw = read(app, kAXFocusedWindowAttribute), CFGetTypeID(raw) == AXUIElementGetTypeID() {
            let window = raw as! AXUIElement
            AXUIElementSetMessagingTimeout(window, 0.1)
            if let caption = read(window, kAXTitleAttribute) as? String { title += " | " + caption }
            if inspect { (items, complete) = controls(window, screen) }
        }
    }
    // Never pair one window's controls with another window's ID.
    if activeWindow() != window { (items, complete) = ([], false) }
    let names = NSWorkspace.shared.runningApplications.compactMap { app in
        app.activationPolicy == .regular && app.processIdentifier != getpid() ? app.localizedName : nil
    }
    return ["screen_w": Int(screen.width), "screen_h": Int(screen.height), "foreground_title": title,
            "foreground_process": name, "foreground_id": String(window),
            "foreground_app": front?.bundleURL?.deletingPathExtension().lastPathComponent ?? "",
            "open_windows": names, "uia": items, "uia_complete": complete, "platform": "macOS"]
}

private func activeWindow() -> Int {
    guard let pid = NSWorkspace.shared.frontmostApplication?.processIdentifier, pid != getpid() else { return 0 }
    let options: CGWindowListOption = [.optionOnScreenOnly, .excludeDesktopElements]
    let windows = CGWindowListCopyWindowInfo(options, kCGNullWindowID) as? [Object] ?? []
    let match = windows.first { ($0[kCGWindowOwnerPID as String] as? pid_t) == pid &&
                                ($0[kCGWindowLayer as String] as? Int) == 0 }
    return match?[kCGWindowNumber as String] as? Int ?? 0
}

/// The app that a click at this point brings to the front, or 0 for the menu bar and the bare desktop.
private func clickOwner(_ point: CGPoint) -> Int {
    let front = NSWorkspace.shared.frontmostApplication?.processIdentifier
    let options: CGWindowListOption = [.optionOnScreenOnly, .excludeDesktopElements]
    for window in CGWindowListCopyWindowInfo(options, kCGNullWindowID) as? [Object] ?? [] {
        // The Dock and other helpers keep invisible windows across the whole screen, so skip their layers.
        guard let pid = window[kCGWindowOwnerPID as String] as? pid_t, pid != getpid(),
              window[kCGWindowLayer as String] as? Int == 0 || pid == front,
              let bounds = window[kCGWindowBounds as String] as? NSDictionary,
              CGRect(dictionaryRepresentation: bounds)?.contains(point) == true else { continue }
        return Int(pid)
    }
    return 0
}

private func windowOp(_ op: String) throws {
    guard AXIsProcessTrusted() else { throw DesktopError("需要在系统设置中允许辅助功能") }
    guard let pid = NSWorkspace.shared.frontmostApplication?.processIdentifier, pid != getpid(),
          let raw = read(AXUIElementCreateApplication(pid), kAXFocusedWindowAttribute),
          CFGetTypeID(raw) == AXUIElementGetTypeID() else { throw DesktopError("未找到前台窗口") }
    let window = raw as! AXUIElement
    var status = AXError.failure
    if op == "minimize" {
        status = AXUIElementSetAttributeValue(window, kAXMinimizedAttribute as CFString, kCFBooleanTrue)
    } else if op == "close" {
        if let button = read(window, kAXCloseButtonAttribute), CFGetTypeID(button) == AXUIElementGetTypeID() {
            status = AXUIElementPerformAction(button as! AXUIElement, kAXPressAction as CFString)
        }
    } else if let screen = NSScreen.screens.first {
        // AppKit measures from the bottom left, accessibility from the top left.
        let area = screen.visibleFrame
        var size = area.size, origin = CGPoint(x: area.minX, y: screen.frame.height - area.maxY)
        if op != "maximize" { size.width /= 2 }
        if op == "snap_right" { origin.x += size.width }
        if let place = AXValueCreate(.cgPoint, &origin), let extent = AXValueCreate(.cgSize, &size) {
            status = AXUIElementSetAttributeValue(window, kAXPositionAttribute as CFString, place)
            let resized = AXUIElementSetAttributeValue(window, kAXSizeAttribute as CFString, extent)
            if status == .success { status = resized }
        }
    }
    guard status == .success else { throw DesktopError("前台窗口不支持此操作") }
}

/// Word boxes in image pixels, in the line format of win_ocr.py.
private func recognize(_ encoded: String) throws -> [Object] {
    guard let data = Data(base64Encoded: encoded), let source = CGImageSourceCreateWithData(data as CFData, nil),
          let image = CGImageSourceCreateImageAtIndex(source, 0, nil) else { throw DesktopError("无效图像") }
    let width = CGFloat(image.width), height = CGFloat(image.height)
    let search = VNRecognizeTextRequest()
    search.recognitionLanguages = ["zh-Hans", "en-US"]
    search.usesLanguageCorrection = false
    try VNImageRequestHandler(cgImage: image).perform([search])
    let latin = { (c: Character) in c.isASCII && (c.isLetter || c.isNumber) }
    return (search.results ?? []).compactMap { $0.topCandidates(1).first }.map { line in
        let text = line.string
        var words = [Object](), start = text.startIndex
        while start < text.endIndex {
            // A Latin word is one box. Every Chinese character gets its own.
            var end = text.index(after: start)
            while latin(text[start]), end < text.endIndex, latin(text[end]) { end = text.index(after: end) }
            if !text[start].isWhitespace, let box = try? line.boundingBox(for: start..<end)?.boundingBox {
                words.append(["t": String(text[start..<end]), "x": Int(box.minX * width),
                              "y": Int((1 - box.maxY) * height), "w": Int(box.width * width),
                              "h": Int(box.height * height)])
            }
            start = end
        }
        return ["words": words]
    }
}

private func normText(_ raw: String) -> String {
    let scalars = raw.lowercased().unicodeScalars.filter {
        CharacterSet.alphanumerics.contains($0) || ($0.value >= 0x4E00 && $0.value <= 0x9FFF)
    }
    return String(String.UnicodeScalarView(scalars))
}

/// Crop a local Retina region around normalized (nx, ny) and snap to exact Vision OCR text center.
private func roiSnap(label: String, nx: Int, ny: Int) -> [Int]? {
    let target = normText(label)
    guard !target.isEmpty, target.count <= 40 else { return nil }
    guard let fullImg = try? Capture().cgImage(full: true) else { return nil }
    let imgW = CGFloat(fullImg.width), imgH = CGFloat(fullImg.height)
    guard imgW > 0, imgH > 0 else { return nil }

    let cx = CGFloat(max(0, min(1000, nx))) / 1000.0 * imgW
    let cy = CGFloat(max(0, min(1000, ny))) / 1000.0 * imgH
    let halfW = imgW * 0.15
    let halfH = imgH * 0.13
    let rx = max(0, cx - halfW)
    let ry = max(0, cy - halfH)
    let rw = min(imgW - rx, halfW * 2)
    let rh = min(imgH - ry, halfH * 2)
    guard rw >= 32, rh >= 32 else { return nil }
    let cropRect = CGRect(x: rx, y: ry, width: rw, height: rh).integral
    guard let crop = fullImg.cropping(to: cropRect) else { return nil }

    let req = VNRecognizeTextRequest()
    req.recognitionLevel = .accurate
    req.recognitionLanguages = ["zh-Hans", "en-US"]
    req.usesLanguageCorrection = false
    do {
        try VNImageRequestHandler(cgImage: crop).perform([req])
    } catch { return nil }

    var bestExact: (dist: Double, x: Int, y: Int)?
    var bestSub: (dist: Double, x: Int, y: Int)?

    for obs in req.results ?? [] {
        guard let cand = obs.topCandidates(1).first else { continue }
        let lineNorm = normText(cand.string)
        guard !lineNorm.isEmpty else { continue }
        let isExact = lineNorm == target
        let isSub = !isExact && (lineNorm.contains(target) || (target.count >= 2 && target.contains(lineNorm)))
        guard isExact || isSub else { continue }

        var box = obs.boundingBox
        if isSub, let range = cand.string.range(of: label, options: [.caseInsensitive, .diacriticInsensitive]),
           let subBox = try? cand.boundingBox(for: range)?.boundingBox {
            box = subBox
        }
        // Vision box is normalized bottom-left inside cropRect -> map back to full-screen top-left 0..1000
        let absX = cropRect.minX + box.midX * cropRect.width
        let absY = cropRect.minY + (1.0 - box.midY) * cropRect.height
        let outX = max(0, min(1000, Int(round(absX * 1000.0 / imgW))))
        let outY = max(0, min(1000, Int(round(absY * 1000.0 / imgH))))
        let dist = hypot(Double(outX - nx), Double(outY - ny))
        if isExact {
            if bestExact == nil || dist < bestExact!.dist { bestExact = (dist, outX, outY) }
        } else {
            if bestSub == nil || dist < bestSub!.dist { bestSub = (dist, outX, outY) }
        }
    }
    if let hit = bestExact ?? bestSub {
        return [hit.x, hit.y]
    }
    return nil
}

private func installedApps() -> [[String]] {
    let files = FileManager.default
    return ["/Applications", "/Applications/Utilities", "/System/Applications", "/System/Applications/Utilities",
            NSHomeDirectory() + "/Applications"].flatMap { folder in
        ((try? files.contentsOfDirectory(atPath: folder)) ?? []).filter { $0.hasSuffix(".app") }
            .map { [files.displayName(atPath: folder + "/" + $0), folder + "/" + $0] }
    }
}

private func request(_ args: Object) throws -> Any {
    let cmd = args["cmd"] as? String ?? ""
    if cmd == "permissions" {
        let mic: String
        switch AVCaptureDevice.authorizationStatus(for: .audio) {
        case .authorized: mic = "authorized"
        case .notDetermined: mic = "notDetermined"
        case .denied: mic = "denied"
        case .restricted: mic = "restricted"
        @unknown default: mic = "unknown"
        }
        return ["screen": CGPreflightScreenCaptureAccess(), "ax": AXIsProcessTrusted(), "mic": mic]
    }
    if cmd == "requestScreen" {
        let ok = CGRequestScreenCaptureAccess()
        if !ok {
            Task.detached {
                _ = try? await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: true)
            }
            if let url = URL(string: "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture") {
                DispatchQueue.main.async { NSWorkspace.shared.open(url) }
            }
        }
        return ok
    }
    if cmd == "requestAX" {
        return AXIsProcessTrustedWithOptions([kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String: true] as CFDictionary)
    }
    if cmd == "requestMic" {
        AVCaptureDevice.requestAccess(for: .audio) { _ in }
        return true
    }
    if cmd == "frame" { return try Capture().frame(full: args["full"] as? Bool == true) }
    if cmd == "context" { return context(args["inspect"] as? Bool == true) }
    if cmd == "window" { return activeWindow() }
    if cmd == "front" {
        return [Int(NSWorkspace.shared.frontmostApplication?.processIdentifier ?? 0), activeWindow()]
    }
    if cmd == "owner" { return clickOwner(CGPoint(x: args["x"] as? Int ?? 0, y: args["y"] as? Int ?? 0)) }
    if cmd == "window_op" { try windowOp(args["op"] as? String ?? ""); return true }
    if cmd == "ocr" { return try recognize(args["image"] as? String ?? "") }
    if cmd == "roiSnap" {
        if let hit = roiSnap(label: args["label"] as? String ?? "",
                             nx: args["x"] as? Int ?? 0,
                             ny: args["y"] as? Int ?? 0) {
            return hit
        }
        return NSNull()
    }
    if cmd == "apps" { return installedApps() }
    if cmd == "dismiss" {
        // NSApp.deactivate() leaves this app frontmost. Activate the owner of the window behind it.
        guard NSWorkspace.shared.frontmostApplication?.processIdentifier == getpid() else { return true }
        if args["keep"] as? Bool == true { return false }
        let windows = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID) as? [Object] ?? []
        let owners = windows.filter { ($0[kCGWindowLayer as String] as? Int) == 0 }
            .compactMap { $0[kCGWindowOwnerPID as String] as? pid_t }
        guard let next = owners.first(where: { $0 != getpid() }),
              NSRunningApplication(processIdentifier: next)?.activate(options: []) == true else { return false }
        // NSWorkspace only refreshes while the main run loop turns.
        for _ in 0..<20 where !Thread.isMainThread {
            if NSWorkspace.shared.frontmostApplication?.processIdentifier == next { return true }
            Thread.sleep(forTimeInterval: 0.025)
        }
        return Thread.isMainThread
    }
    if cmd == "size" {
        let bounds = CGDisplayBounds(CGMainDisplayID())
        return [Int(bounds.width), Int(bounds.height)]
    }
    if cmd == "focus" {
        let name = (args["name"] as? String ?? "").lowercased()
        let query = (args["query"] as? String ?? "").lowercased()
        let candidates = NSWorkspace.shared.runningApplications.filter {
            $0.processIdentifier != getpid() && $0.activationPolicy == .regular &&
            ($0.localizedName?.lowercased() == name || $0.localizedName?.lowercased() == query ||
             $0.bundleURL?.deletingPathExtension().lastPathComponent.lowercased() == name ||
             $0.bundleIdentifier?.lowercased() == name)
        }
        guard candidates.count == 1, let match = candidates.first else { return false }
        guard match.activate(options: []) else { return false }
        for _ in 0..<20 {
            if NSWorkspace.shared.frontmostApplication?.processIdentifier == match.processIdentifier { return true }
            Thread.sleep(forTimeInterval: 0.025)
        }
        return false
    }
    return try inputOrSpeech(cmd, args)
}

@_cdecl("qd_request")
public func qdRequest(_ data: UnsafePointer<CChar>) -> UnsafeMutablePointer<CChar>? {
    autoreleasepool {
        let reply: Object
        do {
            guard let args = try JSONSerialization.jsonObject(with: Data(String(cString: data).utf8)) as? Object
            else { throw DesktopError("无效请求") }
            reply = ["result": try request(args)]
        } catch { reply = ["error": error.localizedDescription] }
        guard let bytes = try? JSONSerialization.data(withJSONObject: reply) else { return nil }
        return strdup(String(decoding: bytes, as: UTF8.self))
    }
}

@_cdecl("qd_free")
public func qdFree(_ ptr: UnsafeMutablePointer<CChar>) { free(ptr) }
