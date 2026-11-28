import SwiftUI
import AppKit
import Foundation

// MARK: - Host orchestration helpers (safe off the main thread)

/// The mock modem service the framework binds as the radio.
let MOCK_SERVICE = "su.saladin.loopbacktower/android.telephony.mockmodem.MockModemService"

/// Run a host executable synchronously; return combined stdout+stderr.
func runProcess(_ path: String, _ args: [String]) -> String {
    guard FileManager.default.fileExists(atPath: path) else { return "ERR not found: \(path)" }
    let p = Process()
    p.executableURL = URL(fileURLWithPath: path)
    p.arguments = args
    let pipe = Pipe()
    p.standardOutput = pipe
    p.standardError = pipe
    do { try p.run() } catch { return "ERR " + error.localizedDescription }
    // Drain the pipe BEFORE waiting: a large output (e.g. dumpsys) fills the ~64KB
    // pipe buffer and the child blocks on write, deadlocking waitUntilExit() forever.
    let data = pipe.fileHandleForReading.readDataToEndOfFile()
    p.waitUntilExit()
    return String(data: data, encoding: .utf8) ?? ""
}

/// Arm the mock radio: root, open hidden API, then poll set-modem-service until the
/// framework accepts it (telephony needs ~30-60s to settle after a cold boot), restart
/// the modem, and confirm the phone is now attached to the mock. Returns true if bound.
func armCore(_ adb: String, log: @escaping (String) -> Void) -> Bool {
    _ = runProcess(adb, ["root"])
    _ = runProcess(adb, ["wait-for-device"])
    let prop = { (name: String) -> String in
        runProcess(adb, ["shell", "getprop", name]).trimmingCharacters(in: .whitespacesAndNewlines)
    }
    // Safety gate: this lab only ever arms an emulator running a debuggable build.
    // A physical phone is refused here, before anything on it is changed.
    guard prop("ro.kernel.qemu") == "1" || prop("ro.boot.qemu") == "1" else {
        log("refused: this device is not an Android emulator")
        return false
    }
    guard prop("ro.debuggable") == "1" else {
        log("refused: this build is not debuggable (use a google_apis image, not google_apis_playstore)")
        return false
    }
    // Android's own mock-modem gate; the framework honours it only on debuggable builds.
    if prop("persist.radio.allow_mock_modem") != "1" {
        _ = runProcess(adb, ["shell", "setprop", "persist.radio.allow_mock_modem", "1"])
        log("opened the mock-modem gate: persist.radio.allow_mock_modem = \(prop("persist.radio.allow_mock_modem"))")
    }
    _ = runProcess(adb, ["shell", "settings", "put", "global", "hidden_api_policy", "0"])
    for attempt in 1...20 {
        let out = runProcess(adb, ["shell", "cmd", "phone", "radio", "set-modem-service", "-s", MOCK_SERVICE])
            .trimmingCharacters(in: .whitespacesAndNewlines)
        log("set-modem-service [\(attempt)] -> \(out.isEmpty ? "(no output)" : out)")
        if out.contains("true") { break }
        Thread.sleep(forTimeInterval: 3)   // telephony settle
    }
    _ = runProcess(adb, ["shell", "cmd", "phone", "restart-modem"])   // "false" here is harmless
    Thread.sleep(forTimeInterval: 4)
    let svc = runProcess(adb, ["shell", "cmd", "phone", "radio", "get-modem-service"])
        .trimmingCharacters(in: .whitespacesAndNewlines)
    log("modem service = \(svc)")
    return svc.contains("MockModemService")
}

/// Is the phone currently camped on the (mock) network? Reads the authoritative live
/// service state (telephony.registry's current mServiceState block, not the sysprop,
/// which blanks for a few seconds whenever the radio is poked). Short retry rides the
/// OUT_OF_SERVICE blip that follows arm / bring-up / restart-modem. Returns (reg, name).
func currentlyRegistered(_ adb: String) -> (Bool, String) {
    for _ in 0..<5 {
        // device-side grep returns only the current mServiceState line (small),
        // never the whole multi-KB dump + history.
        let line = runProcess(adb, ["shell", "dumpsys telephony.registry | grep -m1 mServiceState="])
        if line.contains("mVoiceRegState=0(IN_SERVICE)") || line.contains("mDataRegState=0(IN_SERVICE)") {
            let op = runProcess(adb, ["shell", "getprop", "gsm.operator.alpha"])
                .trimmingCharacters(in: .whitespacesAndNewlines)
            return (true, op.isEmpty ? "registered" : op)
        }
        Thread.sleep(forTimeInterval: 1)
    }
    return (false, "")
}

/// Wait for sys.boot_completed = 1 (up to `timeout` seconds).
func waitForBoot(_ adb: String, timeout: Int = 180, log: @escaping (String) -> Void) -> Bool {
    _ = runProcess(adb, ["wait-for-device"])
    var waited = 0
    while waited < timeout {
        let bc = runProcess(adb, ["shell", "getprop", "sys.boot_completed"])
            .trimmingCharacters(in: .whitespacesAndNewlines)
        if bc == "1" { return true }
        Thread.sleep(forTimeInterval: 3)
        waited += 3
        if waited % 15 == 0 { log("booting... \(waited)s") }
    }
    return false
}

@main
struct LoopbackTowerApp: App {
    @StateObject private var model = TowerModel()

    init() {
        // Bare (non-.app-bundle) binaries need this to get a Dock presence.
        NSApplication.shared.setActivationPolicy(.regular)
    }

    var body: some Scene {
        WindowGroup("Loopback Tower") {
            TowerView(model: model)
                .frame(minWidth: 940, minHeight: 640)
                .preferredColorScheme(.dark)
                .onAppear { NSApp.activate(ignoringOtherApps: true) }
        }
    }
}

@MainActor
final class TowerModel: ObservableObject {
    @Published var host = "127.0.0.1"
    @Published var port = 6042
    @Published var avdName = ProcessInfo.processInfo.environment["AVD"].flatMap { $0.isEmpty ? nil : $0 } ?? "loopback_tower"
    @Published var avds: [String] = []

    // Parody carrier labels (clearly fake, each keeps a recognizable root):
    //   Maroc Telecom -> Maroc Teleflop,  Orange -> Lemon,  inwi -> Outwi
    static let parodyCarriers = ["Maroc Teleflop", "Lemon", "Outwi"]
    @Published var carrierName = "Maroc Teleflop"
    @Published var messageBody = "TEST تجريبي: إنذار المغرب / Alerte Maroc"
    @Published var channel: CmasChannel = .yellow
    @Published var updateNumber = 0
    @Published var slot = 0
    @Published var log: [String] = []
    @Published var busy = false
    @Published var pulseID = 0          // increments on each broadcast -> drives the animation

    // Readiness (nil = unknown, true = ok, false = not ready)
    // -- ADB / host side (the Mac link into the emulator)
    @Published var deviceConnected: Bool? = nil
    @Published var tunnelOpen: Bool? = nil
    @Published var socketReachable: Bool? = nil
    // -- phone (receiver) side
    @Published var radioBound: Bool? = nil        // phone attached to the mock radio
    @Published var registered: Bool? = nil        // camped on the (mock) network

    // Resolve the SDK from the environment (ANDROID_HOME / ANDROID_SDK_ROOT), or a direct
    // $ADB / $EMULATOR override, falling back to the default macOS SDK location.
    // Launch the app from a terminal so it inherits these vars.
    private let env = ProcessInfo.processInfo.environment
    private var sdkRoot: String {
        if let h = env["ANDROID_HOME"], !h.isEmpty { return h }
        if let h = env["ANDROID_SDK_ROOT"], !h.isEmpty { return h }
        return NSHomeDirectory() + "/Library/Android/sdk"
    }
    private var adbPath: String {
        if let a = env["ADB"], !a.isEmpty { return a }
        return sdkRoot + "/platform-tools/adb"
    }
    private var emuPath: String {
        if let e = env["EMULATOR"], !e.isEmpty { return e }
        return sdkRoot + "/emulator/emulator"
    }

    init() {
        stamp("adb = \(adbPath)  (sdk = \(sdkRoot))")
        detectAvds()
    }

    /// Discover installed AVDs so the name is not hardcoded to one machine.
    func detectAvds() {
        let emu = emuPath
        bg { [weak self] in
            let out = runProcess(emu, ["-list-avds"])
            let list = out.split(separator: "\n")
                .map { String($0).trimmingCharacters(in: .whitespaces) }
                .filter { !$0.isEmpty && !$0.contains(" ") }
            self?.onMain {
                self?.avds = list
                if let cur = self?.avdName, !list.contains(cur), let first = list.first {
                    self?.avdName = first
                }
            }
        }
    }

    var payloadOctets: Int { min(Array(messageBody.utf16).count, 41) * 2 }
    var ready: Bool { (radioBound ?? false) && (socketReachable ?? false) }

    func stamp(_ line: String) {
        let df = DateFormatter(); df.dateFormat = "HH:mm:ss"
        log.append("[\(df.string(from: Date()))] \(line)")
    }

    private func bg(_ work: @escaping () -> Void) {
        DispatchQueue.global(qos: .userInitiated).async(execute: work)
    }
    private func onMain(_ work: @escaping () -> Void) { DispatchQueue.main.async(execute: work) }

    // MARK: socket commands

    func send(_ line: String, label: String) {
        busy = true
        stamp(">> \(label)")
        let client = TowerClient(host: host, port: port)
        bg { [weak self] in
            let reply = client.send(line)
            self?.onMain {
                self?.stamp("<< \(reply)")
                self?.socketReachable = reply.contains("OK")
                self?.busy = false
            }
        }
    }

    func status() { send("status", label: "status") }

    func bringup() {
        send("bringup \(slot) 4", label: "bring up radio (slot \(slot), profile 4 = Maroc Teleflop, MCC 604)")
    }

    func broadcast() {
        guard PduBuilder.hasTestMarker(messageBody) else {
            stamp("!! refused: the alert body must start with TEST (safety guard)")
            return
        }
        let pdu = PduBuilder.build(update: updateNumber,
                                   messageId: channel.rawValue,
                                   body: messageBody)
        let hex = PduBuilder.hex(pdu)
        send("pdu \(hex) \(slot)",
             label: "broadcast: \(pdu.count) octets, id \(channel.rawValue), update \(updateNumber)")
        pulseID &+= 1                       // fire the sonar
        updateNumber = (updateNumber + 1) % 16
    }

    // MARK: host orchestration (all driven from this UI, no scripts)

    func ensureTunnel() {
        busy = true
        stamp(">> adb forward tcp:\(port) tcp:6041")
        let adb = adbPath, pt = port
        bg { [weak self] in
            let out = runProcess(adb, ["forward", "tcp:\(pt)", "tcp:6041"])
            self?.onMain {
                self?.stamp("<< tunnel \(pt) -> guest 6041 \(out.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ? "(ok)" : out)")
                self?.busy = false
            }
        }
    }

    /// (Re)attach the mock radio so the phone talks to the mock instead of the real RIL.
    func armRadio() {
        busy = true
        stamp(">> arm radio (attach mock modem)")
        let adb = adbPath
        bg { [weak self] in
            let bound = armCore(adb) { m in self?.onMain { self?.stamp("   " + m) } }
            self?.onMain {
                self?.radioBound = bound
                self?.stamp(bound ? "<< radio ARMED - phone sees the mock radio attached"
                                  : "<< arm FAILED - still on the default radio (try again)")
                self?.busy = false
            }
        }
    }

    /// Read-only readiness across both sides (ADB / host and phone / receiver).
    func preflight() {
        busy = true
        stamp(">> check")
        let adb = adbPath, h = host, pt = port
        bg { [weak self] in
            // ADB / host
            let devs = runProcess(adb, ["devices"])
            let connected = devs.range(of: #"emulator-\d+\s+device"#, options: .regularExpression) != nil
                || devs.contains("\tdevice")
            let tun = runProcess(adb, ["forward", "--list"]).contains("tcp:\(pt) tcp:6041")
            let reply = TowerClient(host: h, port: pt, timeoutSeconds: 3).send("status")
            let sockOK = reply.contains("OK")
            // phone / receiver
            let svc = runProcess(adb, ["shell", "cmd", "phone", "radio", "get-modem-service"])
                .trimmingCharacters(in: .whitespacesAndNewlines)
            let attached = svc.contains("MockModemService")
            let (reg, op) = currentlyRegistered(adb)
            self?.onMain {
                self?.deviceConnected = connected
                self?.tunnelOpen = tun
                self?.socketReachable = sockOK
                self?.radioBound = attached
                self?.registered = reg
                self?.stamp("<< ADB: device=\(connected ? "yes" : "no") tunnel=\(tun ? "open" : "no") socket=\(sockOK ? "ok" : "no")  |  phone: mock radio=\(attached ? "attached" : "NO") registered=\(reg ? op : "no")")
                self?.busy = false
            }
        }
    }

    /// One click: arm the mock radio, open the tunnel, bring up the SIM + registration.
    func prepare() {
        busy = true
        stamp(">> PREPARE: arm radio -> tunnel -> bring up")
        let adb = adbPath, h = host, pt = port, sl = slot
        bg { [weak self] in
            let logm: (String) -> Void = { m in self?.onMain { self?.stamp("   " + m) } }
            let bound = armCore(adb, log: logm)
            self?.onMain { self?.radioBound = bound; self?.deviceConnected = true }
            _ = runProcess(adb, ["forward", "tcp:\(pt)", "tcp:6041"])
            let tun = runProcess(adb, ["forward", "--list"]).contains("tcp:\(pt) tcp:6041")
            logm("tunnel tcp:\(pt) -> guest 6041 \(tun ? "(open)" : "(failed)")")
            self?.onMain { self?.tunnelOpen = tun }
            var sockOK = false
            if bound {
                let r = TowerClient(host: h, port: pt, timeoutSeconds: 5).send("bringup \(sl) 4")
                logm("bring up (profile 4 = Maroc Teleflop) -> \(r)")
                sockOK = r.contains("OK")
            } else {
                logm("skipped bring up - radio not armed")
            }
            let (reg, _) = currentlyRegistered(adb)
            self?.onMain {
                self?.socketReachable = sockOK
                self?.registered = reg
                self?.stamp(bound && sockOK ? "<< READY - type a message and hit BROADCAST"
                                            : "<< not fully ready - see log above")
                self?.busy = false
            }
        }
    }

    /// Apply the selected parody status-bar carrier label (resets each cold boot).
    func applyCarrierName() {
        let name = carrierName.trimmingCharacters(in: .whitespaces)
        guard !name.isEmpty else { return }
        busy = true
        stamp(">> set carrier label '\(name)'")
        let adb = adbPath
        bg { [weak self] in
            _ = runProcess(adb, ["shell", "cmd", "phone", "cc", "set-value", "-p", "carrier_name_override_bool", "true"])
            _ = runProcess(adb, ["shell", "cmd", "phone", "cc", "set-value", "-p", "carrier_name_string", "\"\(name)\""])
            self?.onMain { self?.stamp("<< carrier label set to '\(name)' (open quick settings to see it)"); self?.busy = false }
        }
    }

    /// Relaunch the AVD so it binds the Mac's CURRENT audio output (fixes "no sound"),
    /// then auto re-arm + tunnel. Set your Mac output device BEFORE pressing this.
    func restartEmulator() {
        busy = true
        stamp(">> RESTART emulator '\(avdName)' (binds current Mac audio output)")
        let adb = adbPath, emu = emuPath, avd = avdName, pt = port
        bg { [weak self] in
            let logm: (String) -> Void = { m in self?.onMain { self?.stamp("   " + m) } }
            self?.onMain { self?.radioBound = nil; self?.socketReachable = nil; self?.deviceConnected = nil }
            _ = runProcess(adb, ["emu", "kill"])
            logm("stopped running emulator")
            Thread.sleep(forTimeInterval: 3)
            guard FileManager.default.fileExists(atPath: emu) else {
                logm("emulator binary not found: \(emu)")
                self?.onMain { self?.busy = false }
                return
            }
            let p = Process()
            p.executableURL = URL(fileURLWithPath: emu)
            p.arguments = ["-avd", avd, "-no-snapshot", "-no-boot-anim", "-netdelay", "none", "-netspeed", "full"]
            p.standardOutput = FileHandle.nullDevice
            p.standardError = FileHandle.nullDevice
            do { try p.run(); logm("launched \(avd)") }
            catch { logm("launch failed: \(error.localizedDescription)"); self?.onMain { self?.busy = false }; return }
            let booted = waitForBoot(adb, log: logm)
            logm(booted ? "boot complete" : "boot wait timed out")
            if booted {
                let bound = armCore(adb, log: logm)
                _ = runProcess(adb, ["forward", "tcp:\(pt)", "tcp:6041"])
                logm("tunnel restored")
                self?.onMain { self?.deviceConnected = true; self?.radioBound = bound }
            }
            self?.onMain {
                self?.stamp(booted ? "<< emulator back up and armed - Prepare/Check, then BROADCAST"
                                   : "<< emulator did not report boot in time")
                self?.busy = false
            }
        }
    }
}

// MARK: - Sonar / AirDrop-style broadcast animation

/// Continuously expanding concentric rings - the "armed / emitting" idle state.
struct SonarRings: View {
    var color: Color
    var ringCount = 4
    var duration: Double = 2.8
    @State private var go = false

    var body: some View {
        ZStack {
            ForEach(0..<ringCount, id: \.self) { i in
                Circle()
                    .stroke(color.opacity(0.75), lineWidth: 1.5)
                    .scaleEffect(go ? 1.0 : 0.12)
                    .opacity(go ? 0.0 : 0.6)
                    .animation(
                        .easeOut(duration: duration)
                            .repeatForever(autoreverses: false)
                            .delay(Double(i) * (duration / Double(ringCount))),
                        value: go)
            }
        }
        .onAppear { go = true }
    }
}

/// The hero: antenna emits sonar, a red burst fires per broadcast, the phone
/// flashes "EMERGENCY ALERT" a beat later as it "catches" the page.
struct BroadcastHero: View {
    @ObservedObject var model: TowerModel
    @State private var burstScale: CGFloat = 0.12
    @State private var burstOpacity: Double = 0
    @State private var phoneHot = false
    @State private var showAlert = false

    private var accent: Color {
        switch model.channel {
        case .red: return .red
        case .orange: return .orange
        case .yellow: return .yellow
        case .green: return .green
        case .test: return .gray
        }
    }

    var body: some View {
        VStack(spacing: 10) {
            ZStack {
                SonarRings(color: .teal).frame(width: 230, height: 230)
                Circle()                                   // one-shot broadcast burst
                    .stroke(accent, lineWidth: 3)
                    .frame(width: 230, height: 230)
                    .scaleEffect(burstScale)
                    .opacity(burstOpacity)
                Circle()
                    .fill(Color.teal.opacity(0.10))
                    .frame(width: 92, height: 92)
                Image(systemName: "antenna.radiowaves.left.and.right")
                    .font(.system(size: 42, weight: .semibold))
                    .foregroundStyle(.teal)
                    .shadow(color: .teal.opacity(0.6), radius: 8)
            }
            .frame(height: 236)

            Image(systemName: "chevron.compact.down")
                .font(.system(size: 22)).foregroundStyle(.secondary.opacity(0.4))

            ZStack {
                if showAlert {
                    Text("EMERGENCY ALERT")
                        .font(.system(size: 11, weight: .bold, design: .rounded))
                        .foregroundStyle(.white)
                        .padding(.horizontal, 8).padding(.vertical, 3)
                        .background(Capsule().fill(accent))
                        .offset(y: -48)
                        .transition(.scale.combined(with: .opacity))
                }
                Image(systemName: "iphone")
                    .font(.system(size: 52, weight: .regular))
                    .foregroundStyle(phoneHot ? accent : .secondary)
                    .scaleEffect(phoneHot ? 1.07 : 1.0)
                    .shadow(color: phoneHot ? accent.opacity(0.7) : .clear, radius: 12)
            }
            .frame(height: 76)

            Text(model.busy ? "working ..." : (model.ready ? "ready - armed on 127.0.0.1:\(model.port)" : "not ready - press Prepare radio"))
                .font(.system(size: 11, design: .monospaced))
                .foregroundStyle(.secondary)
        }
        .padding(.vertical, 8)
        .onChange(of: model.pulseID) { _ in fire() }
    }

    private func fire() {
        burstScale = 0.12; burstOpacity = 0.95
        withAnimation(.easeOut(duration: 1.15)) { burstScale = 1.3; burstOpacity = 0 }
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.55) {
            withAnimation(.spring(response: 0.25, dampingFraction: 0.5)) {
                phoneHot = true; showAlert = true
            }
            DispatchQueue.main.asyncAfter(deadline: .now() + 1.7) {
                withAnimation(.easeInOut(duration: 0.45)) {
                    phoneHot = false; showAlert = false
                }
            }
        }
    }
}

// MARK: - Readiness dot

struct StatusDot: View {
    var label: String
    var state: Bool?
    var body: some View {
        HStack(spacing: 7) {
            Circle().fill(color).frame(width: 9, height: 9)
                .shadow(color: color.opacity(0.7), radius: state == true ? 4 : 0)
            Text(label).font(.system(size: 11))
            Spacer()
            Text(text).font(.system(size: 10, weight: .semibold, design: .monospaced)).foregroundStyle(color)
        }
    }
    private var color: Color { state == nil ? .gray : (state! ? .green : .red) }
    private var text: String { state == nil ? "?" : (state! ? "OK" : "NO") }
}

// MARK: - Main view

struct TowerView: View {
    @ObservedObject var model: TowerModel
    @State private var showGuide = false
    @State private var showMaint = false

    var body: some View {
        HSplitView {
            ScrollView { controls.padding(18) }
                .frame(minWidth: 380, idealWidth: 420, maxWidth: 480)
            VStack(spacing: 0) {
                BroadcastHero(model: model)
                    .frame(maxWidth: .infinity)
                    .padding(.top, 12)
                Divider().padding(.horizontal, 12)
                logPane.padding(14)
            }
            .frame(minWidth: 360, maxWidth: .infinity, maxHeight: .infinity)
            .background(Color.black.opacity(0.18))
        }
        .background(Color(red: 0.06, green: 0.07, blue: 0.09))
        .sheet(isPresented: $showGuide) { GuideSheet(isPresented: $showGuide) }
    }

    private var controls: some View {
        VStack(alignment: .leading, spacing: 16) {
            // Header
            HStack(alignment: .top) {
                VStack(alignment: .leading, spacing: 2) {
                    HStack(spacing: 8) {
                        Image(systemName: "dot.radiowaves.up.forward").foregroundStyle(.teal)
                        Text("Loopback Tower").font(.title2.bold())
                    }
                    Text("Emulated base station - MockModem radio path")
                        .font(.caption).foregroundStyle(.secondary)
                }
                Spacer()
                Button { showGuide = true } label: {
                    Label("Guide", systemImage: "questionmark.circle")
                }
                .buttonStyle(.bordered).controlSize(.small)
            }

            // One click: does the ADB/host + phone/receiver bring-up together.
            Button { model.prepare() } label: {
                HStack {
                    Image(systemName: "bolt.horizontal.circle")
                    Text("Prepare radio").bold()
                    Spacer()
                    Text("ADB + phone + tunnel").font(.caption2).foregroundStyle(.secondary)
                }
                .frame(maxWidth: .infinity).padding(.vertical, 5)
            }
            .buttonStyle(.borderedProminent).tint(.teal).disabled(model.busy)

            // --- ADB / host (the Mac side link into the emulator) ---
            roleCard("ADB / host", system: "desktopcomputer", tint: .blue) {
                dotStack([
                    ("Device connected", model.deviceConnected),
                    ("Tunnel open (6042 -> 6041)", model.tunnelOpen),
                    ("Socket reachable", model.socketReachable),
                ])
                HStack(spacing: 8) {
                    Button("Check") { model.preflight() }.disabled(model.busy)
                    Button("Tunnel") { model.ensureTunnel() }.disabled(model.busy)
                    if model.busy { ProgressView().controlSize(.small) }
                }.controlSize(.small)
            }

            // --- Phone (receiver) ---
            roleCard("Phone (receiver)", system: "iphone", tint: .green) {
                dotStack([
                    ("Mock radio attached", model.radioBound),
                    ("Registered on network", model.registered),
                ])
                HStack(spacing: 8) {
                    Button("Arm radio") { model.armRadio() }.disabled(model.busy)
                    Button("Bring up") { model.bringup() }.disabled(model.busy)
                }.controlSize(.small)
                Text("Arm = attach the mock radio. Bring up = present SIM (profile 4 = Maroc Teleflop) + register.")
                    .font(.caption2).foregroundStyle(.secondary)

                Divider().opacity(0.35)
                HStack(spacing: 8) {
                    Text("Carrier").font(.caption).foregroundStyle(.secondary)
                    Picker("", selection: $model.carrierName) {
                        ForEach(TowerModel.parodyCarriers, id: \.self) { Text($0).tag($0) }
                    }.labelsHidden().frame(width: 150)
                    Button("Apply") { model.applyCarrierName() }.disabled(model.busy)
                }.controlSize(.small)
                Text("Parody status-bar label (Maroc Teleflop / Lemon / Outwi). Resets on cold boot.")
                    .font(.caption2).foregroundStyle(.secondary)
            }

            // --- Tower (sender) ---
            roleCard("Tower (sender)", system: "antenna.radiowaves.left.and.right", tint: .red) {
                Picker("", selection: $model.channel) {
                    ForEach(CmasChannel.allCases) { c in Text(c.label).tag(c) }
                }.labelsHidden()
                if let caveat = model.channel.defaultPlanCaveat {
                    Text(caveat).font(.caption2).foregroundStyle(.orange)
                }
                TextEditor(text: $model.messageBody)
                    .font(.system(size: 14))
                    .frame(height: 84)
                    .scrollContentBackground(.hidden)
                    .padding(6)
                    .background(RoundedRectangle(cornerRadius: 7).fill(Color.white.opacity(0.05)))
                    .overlay(RoundedRectangle(cornerRadius: 7).stroke(Color.white.opacity(0.12)))
                HStack {
                    Stepper("update \(model.updateNumber)", value: $model.updateNumber, in: 0...15).frame(width: 148)
                    Stepper("slot \(model.slot)", value: $model.slot, in: 0...2).frame(width: 108)
                }
                Text("payload \(model.payloadOctets)/82 octets - UCS-2, one 88-octet page")
                    .font(.caption2).foregroundStyle(.secondary)

                Button { model.broadcast() } label: {
                    HStack {
                        Image(systemName: "antenna.radiowaves.left.and.right")
                        Text("BROADCAST").font(.title3.bold())
                    }
                    .frame(maxWidth: .infinity).padding(.vertical, 7)
                }
                .buttonStyle(.borderedProminent).tint(.red)
                .disabled(model.busy || !model.ready)
                .padding(.top, 2)

                if !model.ready {
                    Text("BROADCAST unlocks once Mock radio attached + Socket reachable are green.")
                        .font(.caption2).foregroundStyle(.orange.opacity(0.9))
                }
            }

            // Maintenance (less-common host ops - still all from the UI)
            DisclosureGroup(isExpanded: $showMaint) {
                VStack(alignment: .leading, spacing: 10) {
                    HStack {
                        Text("AVD").font(.caption).foregroundStyle(.secondary)
                        if model.avds.isEmpty {
                            TextField("avd name", text: $model.avdName).frame(width: 140)
                        } else {
                            Picker("", selection: $model.avdName) {
                                ForEach(model.avds, id: \.self) { Text($0).tag($0) }
                            }.labelsHidden().frame(width: 150)
                        }
                        Button("Detect") { model.detectAvds() }.controlSize(.small)
                    }
                    HStack {
                        Text("host").font(.caption).foregroundStyle(.secondary)
                        TextField("host", text: $model.host).frame(width: 110)
                        Text("port").font(.caption).foregroundStyle(.secondary)
                        TextField("port", value: $model.port, formatter: NumberFormatter()).frame(width: 60)
                    }
                    HStack(spacing: 8) {
                        Button("Restart emulator") { model.restartEmulator() }.disabled(model.busy)
                    }.controlSize(.small)
                    HStack(spacing: 8) {
                        Text("Custom carrier").font(.caption).foregroundStyle(.secondary)
                        TextField("name", text: $model.carrierName).frame(width: 150)
                        Button("Apply") { model.applyCarrierName() }.disabled(model.busy)
                    }.controlSize(.small)
                    Text("Restart emulator fixes 'no sound': set your Mac output device first, then press it - the AVD rebinds that device, re-arms, and re-opens the tunnel.")
                        .font(.caption2).foregroundStyle(.secondary)
                }
                .padding(.top, 6)
            } label: {
                Label("Maintenance", systemImage: "wrench.and.screwdriver").font(.caption)
            }
        }
    }

    private func roleCard<Content: View>(_ title: String, system: String, tint: Color,
                                         @ViewBuilder _ content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 7) {
                Image(systemName: system).foregroundStyle(tint)
                Text(title).font(.system(size: 12, weight: .semibold))
            }
            content()
        }
        .padding(12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(RoundedRectangle(cornerRadius: 10).fill(Color.white.opacity(0.04)))
        .overlay(RoundedRectangle(cornerRadius: 10).stroke(tint.opacity(0.25)))
    }

    private func dotStack(_ items: [(String, Bool?)]) -> some View {
        VStack(spacing: 6) {
            ForEach(Array(items.enumerated()), id: \.offset) { _, it in
                StatusDot(label: it.0, state: it.1)
            }
        }
        .padding(8)
        .frame(maxWidth: .infinity)
        .background(RoundedRectangle(cornerRadius: 7).fill(Color.black.opacity(0.22)))
    }

    private var logPane: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Text("Tower log").font(.headline)
                Spacer()
                Button("Clear") { model.log.removeAll() }.controlSize(.small)
            }
            ScrollViewReader { proxy in
                ScrollView {
                    VStack(alignment: .leading, spacing: 2) {
                        ForEach(Array(model.log.enumerated()), id: \.offset) { idx, line in
                            Text(line)
                                .font(.system(size: 11, design: .monospaced))
                                .foregroundStyle(line.contains(">>") ? .teal : .primary)
                                .textSelection(.enabled)
                                .frame(maxWidth: .infinity, alignment: .leading)
                                .id(idx)
                        }
                    }
                }
                .onChange(of: model.log.count) { _ in
                    if let last = model.log.indices.last { proxy.scrollTo(last, anchor: .bottom) }
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .padding(8)
            .background(RoundedRectangle(cornerRadius: 8).fill(Color.black.opacity(0.25)))
        }
    }
}

// MARK: - In-app guide (shareable)

struct GuideSheet: View {
    @Binding var isPresented: Bool

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack {
                Image(systemName: "dot.radiowaves.up.forward").foregroundStyle(.teal)
                Text("Loopback Tower - guide").font(.title3.bold())
                Spacer()
                Button("Done") { isPresented = false }.keyboardShortcut(.defaultAction)
            }
            .padding(16)
            Divider()
            ScrollView {
                VStack(alignment: .leading, spacing: 18) {
                    section("What this is") {
                        para("An emulated cell-broadcast \"tower\". It injects a Moroccan emergency alert (CMAS) into an Android emulator through a mock radio (MockModem). Nothing goes over the air - the alert travels over a local socket (127.0.0.1) into the emulator's fake modem, which hands it to stock Android. Android then shows the real emergency-alert screen and plays the native warning tone. The carrier is a parody (Maroc Teleflop). Lab use only.")
                    }
                    section("Before you start (once per host)") {
                        bullet("An Android emulator (AVD) with the su.saladin.loopbacktower app installed, a userdebug build, and persist.radio.allow_mock_modem = 1.")
                        bullet("adb + emulator reachable. The app finds them via $ANDROID_HOME / $ANDROID_SDK_ROOT (or a direct $ADB / $EMULATOR), else the default ~/Library/Android/sdk. Launch the app from a terminal so it inherits these.")
                        para("Everything below is driven from this app - no terminal or scripts needed after launch. Paths are not hardcoded; the AVD is auto-detected (override with $AVD or the Maintenance picker).")
                    }
                    section("How to use") {
                        step(1, "Prepare radio",
                             "Click Prepare radio. It attaches the mock modem (so the phone uses the mock radio instead of the real one), opens the tunnel, and registers the Moroccan SIM. Right after a cold boot this can take ~30-60s while telephony settles - the app retries automatically. Watch the \"Mock radio attached\" dot turn green: that is the phone seeing the mocked radio attached.")
                        step(2, "Check",
                             "Click Check any time. Dots should be green in both groups - ADB / host (device, tunnel, socket) and Phone (receiver) (mock radio attached, registered). BROADCAST unlocks once the mock radio is attached and the socket is reachable.")
                        step(3, "Broadcast",
                             "Type your alert text (keep the TEST marker), pick a MAROC ALERT level (red / orange / yellow / green / test), and click BROADCAST. The emulator pops the Android emergency alert and plays the native tone. Each click bumps the update number so repeats are not ignored.")
                        para("The levels are the channels of Android's Morocco profile (values-mcc604). A phone whose alert module predates that profile runs Android's default plan instead: red, orange and yellow display; green may be dropped; test is off unless test alerts are enabled. Yellow is the safe default.")
                    }
                    section("If you hear no sound") {
                        para("The emulator binds your Mac's audio output at launch. Set your output device (speakers or headphones) FIRST, then open Maintenance and click Restart emulator - it relaunches the AVD so it grabs the current output, then re-arms the radio and re-opens the tunnel.")
                    }
                    section("What each button does") {
                        bullet("Prepare radio - arm + tunnel + bring up, in one go (use this first).")
                        bullet("Arm radio - (re)attach the mock radio only.")
                        bullet("Tunnel - open adb forward 6042 -> guest 6041.")
                        bullet("Bring up - present the SIM (profile 4 = Maroc Teleflop) and register.")
                        bullet("Check - read-only readiness.")
                        bullet("Restart emulator - relaunch the AVD (fixes audio), then auto re-arm.")
                        bullet("Carrier (Phone card) - pick the parody status-bar label (Maroc Teleflop / Lemon / Outwi) and Apply; Maintenance has a custom field.")
                    }
                    section("Safety") {
                        para("Emulated only. No radio hardware, no transmission, local socket only. Carrier names are parody. Keep \"TEST\" in the message.")
                    }
                }
                .padding(20)
                .frame(maxWidth: .infinity, alignment: .leading)
            }
        }
        .frame(width: 580, height: 640)
    }

    private func section<C: View>(_ title: String, @ViewBuilder _ content: () -> C) -> some View {
        VStack(alignment: .leading, spacing: 7) {
            Text(title).font(.headline).foregroundStyle(.teal)
            content()
        }
    }
    private func para(_ s: String) -> some View {
        Text(s).font(.system(size: 13)).foregroundStyle(.primary.opacity(0.9)).fixedSize(horizontal: false, vertical: true)
    }
    private func bullet(_ s: String) -> some View {
        HStack(alignment: .top, spacing: 7) {
            Text("-").foregroundStyle(.secondary)
            Text(s).font(.system(size: 13)).foregroundStyle(.primary.opacity(0.9)).fixedSize(horizontal: false, vertical: true)
        }
    }
    private func step(_ n: Int, _ title: String, _ body: String) -> some View {
        HStack(alignment: .top, spacing: 10) {
            Text("\(n)")
                .font(.system(size: 12, weight: .bold)).foregroundStyle(.white)
                .frame(width: 22, height: 22)
                .background(Circle().fill(Color.teal))
            VStack(alignment: .leading, spacing: 3) {
                Text(title).font(.system(size: 13, weight: .semibold))
                Text(body).font(.system(size: 13)).foregroundStyle(.primary.opacity(0.85)).fixedSize(horizontal: false, vertical: true)
            }
        }
    }
}
