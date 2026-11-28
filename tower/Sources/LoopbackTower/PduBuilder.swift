import Foundation

// Moroccan "MAROC ALERT" levels, as defined by Android's Morocco profile:
// CellBroadcastReceiver res/values-mcc604/config.xml on android17-release
// (commit c303219d, 2026-03-24). Each level also has an "additional language"
// twin channel (+13: 4383, 4384, 4388, 4397, 4393) that the tower does not use.
// Message ids are 3GPP TS 23.041 section 9.4.1.2.2 CMAS identifiers.
enum CmasChannel: Int, CaseIterable, Identifiable {
    case red = 4370      // 0x1112 - Very severe alert (presidential class, always on)
    case orange = 4371   // 0x1113 - Severe alert
    case yellow = 4375   // 0x1117 - Very important alert
    case green = 4396    // 0x112C - Important alert
    case test = 4380     // 0x111C - Test alert
    var id: Int { rawValue }

    var label: String {
        switch self {
        case .red: return "Red - Very severe alert (4370 / 0x1112)"
        case .orange: return "Orange - Severe alert (4371 / 0x1113)"
        case .yellow: return "Yellow - Very important alert (4375 / 0x1117)"
        case .green: return "Green - Important alert (4396 / 0x112C)"
        case .test: return "Test alert (4380 / 0x111C)"
        }
    }

    /// A phone without the Morocco profile runs Android's platform default plan.
    /// Levels that plan may not display get a warning; nil means it displays.
    var defaultPlanCaveat: String? {
        switch self {
        case .red, .orange, .yellow: return nil
        case .green: return "4396 is not defined in Android's default plan: a phone without the Morocco profile drops it."
        case .test: return "Test alerts are off in Android's default plan: dropped unless test alerts are enabled on the phone."
        }
    }

    /// Lookup by level name (red, orange, yellow, green, test) for the CLI.
    init?(name: String) {
        guard let match = Self.allCases.first(where: { "\($0)" == name.lowercased() }) else { return nil }
        self = match
    }
}

/// Builds one 88-octet GSM/3GPP SMS-CB page (TS 23.041 section 9.4.1.2),
/// the exact byte format a real baseband hands to Android via
/// IRadioMessagingIndication.newBroadcastSms().
enum PduBuilder {
    static let infoFieldOctets = 82

    /// Safety guard: every page this lab sends must announce itself as a test.
    /// The GUI and the CLI refuse to send a body that does not start with "TEST".
    static func hasTestMarker(_ body: String) -> Bool { body.hasPrefix("TEST") }
    static let dcsUcs2: UInt8 = 0x48        // UCS-2, no language indicator
    static let page1of1: UInt8 = 0x11        // page 1 of 1

    /// Serial number: GS(2b) | message code(10b) | update number(4b).
    static func serialNumber(geoScope: Int = 1, messageCode: Int = 0, update: Int) -> UInt16 {
        UInt16((geoScope << 14) | ((messageCode & 0x3FF) << 4) | (update & 0xF))
    }

    /// UTF-16BE body padded to 82 octets with CR (0x000D) units - the padding
    /// must itself be valid UTF-16, or the receiving parser would see garbage;
    /// this matches the verified reference PDU byte-for-byte. Overlong bodies
    /// are truncated to 41 UTF-16 units (the 23.041 single-page maximum).
    static func informationField(_ body: String) -> [UInt8] {
        var units = Array(body.utf16)
        if units.count > 41 { units = Array(units[0..<41]) }
        while units.count < 41 { units.append(0x000D) }
        var field = [UInt8]()
        for u in units {
            field.append(UInt8((u >> 8) & 0xFF))
            field.append(UInt8(u & 0xFF))
        }
        return field
    }

    /// Full 88-octet page.
    static func build(update: Int, messageId: Int, body: String) -> [UInt8] {
        let serial = serialNumber(update: update)
        var pdu: [UInt8] = [
            UInt8((serial >> 8) & 0xFF), UInt8(serial & 0xFF),
            UInt8((messageId >> 8) & 0xFF), UInt8(messageId & 0xFF),
            dcsUcs2, page1of1,
        ]
        pdu.append(contentsOf: informationField(body))
        return pdu
    }

    static func hex(_ bytes: [UInt8]) -> String {
        bytes.map { String(format: "%02x", $0) }.joined()
    }
}
