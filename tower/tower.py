#!/usr/bin/env python3
"""Loopback Tower, command-line client (macOS, Linux, anything with Python 3).

Talks to the mock modem's "emulated RF" socket. Inside the emulator the mock
listens on 127.0.0.1:6041 only; `adb forward tcp:6042 tcp:6041` maps a host
port onto it. Nothing here touches a radio: the "air" is that one socket.

Usage:
  tower.py status
  tower.py bringup [slot] [profile]        profile 4 = Maroc Teleflop (MCC 604), default
  tower.py alert <level> [--update N] [--slot S] [text...]
                                           level: red | orange | yellow | green | test
  tower.py hex <level> [--update N] [text...]   print the 88-octet page, send nothing
  tower.py pdu <hex> [slot]                send a pre-built page (still TEST-guarded)

Environment: TOWER_PORT (default 6042). The host is always 127.0.0.1.

Safety guard: every body must start with the literal "TEST". This client
refuses anything else, including raw pages whose decoded text does not.
"""
import os
import socket
import sys

HOST = "127.0.0.1"
PORT = int(os.environ.get("TOWER_PORT", "6042"))

DEFAULT_BODY = "TEST تجريبي: إنذار المغرب / Alerte Maroc"

# MAROC ALERT levels: Android's Morocco profile (CellBroadcastReceiver
# res/values-mcc604, android17-release, commit c303219d). 3GPP TS 23.041
# section 9.4.1.2.2 CMAS message identifiers.
LEVELS = {
    "red":    (4370, "Very severe alert"),
    "orange": (4371, "Severe alert"),
    "yellow": (4375, "Very important alert"),
    "green":  (4396, "Important alert"),
    "test":   (4380, "Test alert"),
}
DEFAULT_PLAN_CAVEAT = {
    "green": "4396 is not defined in Android's default plan; a phone without the Morocco profile drops it.",
    "test": "Test alerts are off in Android's default plan; dropped unless enabled on the phone.",
}

PAGE_OCTETS, CONTENT_OCTETS = 88, 82
DCS_UCS2 = 0x48          # UCS-2, no language indicator
PAGE_1_OF_1 = 0x11


def build_page(message_id: int, body: str, update: int = 0, geo_scope: int = 1) -> bytes:
    """One GSM SMS-CB page, TS 23.041 section 9.4.1.2. Same bytes as the Swift PduBuilder."""
    serial = (geo_scope << 14) | (0 << 4) | (update & 0xF)
    units = body.encode("utf-16-be")[:CONTENT_OCTETS]
    units = units[: len(units) - (len(units) % 2)]
    content = units + b"\x00\x0d" * ((CONTENT_OCTETS - len(units)) // 2)   # CR padding
    page = (serial.to_bytes(2, "big") + message_id.to_bytes(2, "big")
            + bytes([DCS_UCS2, PAGE_1_OF_1]) + content)
    assert len(page) == PAGE_OCTETS
    return page


def page_text(page: bytes) -> str:
    return page[6:].decode("utf-16-be", errors="replace").rstrip("\r")


def require_test_marker(text: str):
    if not text.startswith("TEST"):
        sys.exit('refused: the alert body must start with "TEST" (safety guard)')


def send(line: str) -> str:
    with socket.create_connection((HOST, PORT), timeout=10) as s:
        s.settimeout(10)
        s.sendall((line + "\n").encode())
        buf = b""
        while not buf.endswith(b"\n"):
            chunk = s.recv(4096)
            if not chunk:
                break
            buf += chunk
    return buf.decode().strip()


def parse_alert_args(args):
    if not args or args[0] not in LEVELS:
        sys.exit(f"level must be one of: {', '.join(LEVELS)}")
    level, rest = args[0], args[1:]
    update, slot, words = 0, 0, []
    i = 0
    while i < len(rest):
        if rest[i] == "--update":
            update = int(rest[i + 1])
            i += 2
        elif rest[i] == "--slot":
            slot = int(rest[i + 1])
            i += 2
        else:
            words.append(rest[i])
            i += 1
    body = " ".join(words) if words else DEFAULT_BODY
    return level, update, slot, body


def main(argv):
    if len(argv) < 2:
        print(__doc__)
        return 1
    cmd, args = argv[1], argv[2:]
    if cmd == "status":
        print(send("status"))
    elif cmd == "bringup":
        slot = args[0] if args else "0"
        profile = args[1] if len(args) > 1 else "4"
        print(send(f"bringup {slot} {profile}"))
    elif cmd in ("alert", "hex"):
        level, update, slot, body = parse_alert_args(args)
        require_test_marker(body)
        msg_id, name = LEVELS[level]
        page = build_page(msg_id, body, update)
        print(f"{level} ({name}, {msg_id} / 0x{msg_id:04X}), update {update}: {page.hex()}")
        if level in DEFAULT_PLAN_CAVEAT:
            print("note:", DEFAULT_PLAN_CAVEAT[level])
        if cmd == "alert":
            print(send(f"pdu {page.hex()} {slot}"))
    elif cmd == "pdu":
        hexstr = args[0].replace(" ", "").strip()
        page = bytes.fromhex(hexstr)
        if len(page) != PAGE_OCTETS:
            sys.exit(f"refused: a page must be {PAGE_OCTETS} octets, got {len(page)}")
        require_test_marker(page_text(page))
        slot = args[1] if len(args) > 1 else "0"
        print(send(f"pdu {hexstr} {slot}"))
    else:
        print("unknown command:", cmd)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
