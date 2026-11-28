import Foundation

// CLI for the Loopback Tower. Shares PduBuilder + TowerClient with the GUI app,
// so testing this path proves the exact code the GUI runs.
//
// Usage:
//   tower-cli status
//   tower-cli bringup [slot] [profile]     (profile 3 = US_FI)
//   tower-cli broadcast [updateNumber] [body...]
//   tower-cli adb-forward
//   tower-cli hex [updateNumber] [body...]   (print the PDU, send nothing)
//
// The MAROC ALERT level comes from $TOWER_CHANNEL: red, orange, yellow
// (default), green or test.

let defaultBody = "TEST تجريبي: إنذار المغرب / Alerte Maroc"

let env = ProcessInfo.processInfo.environment
func envNonEmpty(_ key: String) -> String? {
    if let v = env[key], !v.isEmpty { return v }
    return nil
}

// Host/port overridable via env; nothing hardcoded to one machine.
let host = envNonEmpty("TOWER_HOST") ?? "127.0.0.1"
let port = Int(envNonEmpty("TOWER_PORT") ?? "") ?? 6042

// MAROC ALERT level for hex/broadcast; unknown names fall back to yellow.
let channel = envNonEmpty("TOWER_CHANNEL").flatMap { CmasChannel(name: $0) } ?? .yellow

// SDK resolution: $ANDROID_HOME / $ANDROID_SDK_ROOT (or a direct $ADB), else default.
let sdkRoot = envNonEmpty("ANDROID_HOME")
    ?? envNonEmpty("ANDROID_SDK_ROOT")
    ?? NSString(string: NSHomeDirectory()).appendingPathComponent("Library/Android/sdk")
let adb = envNonEmpty("ADB")
    ?? NSString(string: sdkRoot).appendingPathComponent("platform-tools/adb")

let args = CommandLine.arguments
guard args.count > 1 else {
    print("usage: tower-cli status | bringup [slot] [profile] | broadcast [update] [body...] | hex [update] [body...] | adb-forward")
    exit(1)
}

func runAdb(_ arguments: [String]) {
    let p = Process()
    p.executableURL = URL(fileURLWithPath: adb)
    p.arguments = arguments
    p.standardOutput = Pipe()
    p.standardError = Pipe()
    try? p.run()
    p.waitUntilExit()
    print("adb \(arguments.joined(separator: " ")) -> exit \(p.terminationStatus)")
}

let client = TowerClient(host: host, port: port)
let cmd = args[1]

switch cmd {
case "status":
    print(client.send("status"))

case "bringup":
    let slot = args.count > 2 ? args[2] : "0"
    let profile = args.count > 3 ? args[3] : "4"   // 4 = Maroc Teleflop (MCC 604)
    print(client.send("bringup \(slot) \(profile)"))

case "adb-forward":
    runAdb(["forward", "tcp:\(port)", "tcp:6041"])
    runAdb(["forward", "--list"])

case "hex", "broadcast":
    let update = args.count > 2 ? Int(args[2]) ?? 0 : 0
    let body = args.count > 3 ? args[3...].joined(separator: " ") : defaultBody
    guard PduBuilder.hasTestMarker(body) else {
        print("refused: the alert body must start with TEST (safety guard)")
        exit(2)
    }
    let pdu = PduBuilder.build(update: update, messageId: channel.rawValue, body: body)
    let hex = PduBuilder.hex(pdu)
    print("pdu (\(pdu.count) octets, update=\(update), \(channel.label)): \(hex)")
    if let caveat = channel.defaultPlanCaveat { print("note: \(caveat)") }
    if cmd == "broadcast" {
        print(client.send("pdu \(hex) 0"))
    }

default:
    print("unknown command: \(cmd)")
    exit(1)
}
