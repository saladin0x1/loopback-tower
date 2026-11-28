#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
gen_cmas_pdu.py

Build a GSM-format SMS-CB (Cell Broadcast) PDU for a Morocco CMAS SEVERE alert,
message identifier / service category 0x1118, body in Arabic + French, body MUST
begin with the literal "TEST".

The produced byte array is exactly what
    IRadioMessagingIndication.newBroadcastSms(byte[] pdu)
must carry so that AOSP CellBroadcastService decodes it natively and
com.google.android.cellbroadcastreceiver shows the alert. Emulator / MockModem
test path only. No RF, no hardware.

Wire format (3GPP TS 23.041 section 9.4.1.2, "GSM" CBS page) exactly as parsed by
AOSP packages/modules/CellBroadcastService SmsCbHeader / GsmSmsCbMessage:

  Octet 0-1  Serial Number   = GS(2) | Message Code(10) | Update Number(4)
  Octet 2-3  Message Id       = 0x1118  (service category)
  Octet 4    Data Coding Scheme (DCS) = 0x48 (UCS2, no language indicator)
  Octet 5    Page Parameter   = page_k(4 high bits) | page_m(4 low bits)
  Octet 6-87 Content          = 82 octets, body in UTF-16BE, padded with 0x000D (CR)

Total page length = 6 + 82 = 88 octets (SmsCbHeader.PDU_LENGTH_GSM).

Verified against AOSP source (refs/heads/main):
  packages/modules/CellBroadcastService/src/com/android/cellbroadcastservice/
    SmsCbHeader.java      (header + DataCodingScheme parse)
    GsmSmsCbMessage.java  (parseGsmBody -> unpackBody, ENCODING_16BIT/UTF-16, CR trim)
    SmsCbConstants.java   (0x1118 = MESSAGE_ID_CMAS_ALERT_SEVERE_IMMEDIATE_LIKELY)
"""

import argparse

# ---- Constants mirrored from AOSP ------------------------------------------
PDU_HEADER_LENGTH = 6      # SmsCbHeader.PDU_HEADER_LENGTH
PDU_BODY_PAGE_LENGTH = 82  # GsmSmsCbMessage.PDU_BODY_PAGE_LENGTH
PDU_LENGTH_GSM = 88        # SmsCbHeader.PDU_LENGTH_GSM (6 + 82)
UCS2_CR = b"\x00\x0d"      # UCS2 carriage return used as CBS pad (TS 23.041 9.3.19)
MAX_UNITS_PER_PAGE = PDU_BODY_PAGE_LENGTH // 2  # 41 UTF-16 code units per page

# Geographical Scope values (TS 23.041 9.4.1.2.1)
GS_CELL_IMMEDIATE = 0b00   # Cell wide, immediate display
GS_PLMN_WIDE      = 0b01   # PLMN (nationwide) wide
GS_SA_WIDE        = 0b10   # Service / Location Area wide
GS_CELL_NORMAL    = 0b11   # Cell wide, normal display

DCS_UCS2_NO_LANG = 0x48    # 0100 1000 -> general group, UCS2, no msg class/lang
MSG_ID_CMAS_SEVERE_IMMEDIATE_LIKELY = 0x1118


def build_serial_number(gs: int, message_code: int, update_number: int) -> int:
    """Serial Number = GS(2) | Message Code(10) | Update Number(4). TS 23.041 9.4.1.2.1."""
    if not 0 <= gs <= 0b11:
        raise ValueError("gs must be 0..3")
    if not 0 <= message_code <= 0x3FF:
        raise ValueError("message_code must be 0..1023 (10 bits)")
    if not 0 <= update_number <= 0xF:
        raise ValueError("update_number must be 0..15 (4 bits)")
    return ((gs & 0x3) << 14) | ((message_code & 0x3FF) << 4) | (update_number & 0xF)


def _utf16be_units(text: str) -> list:
    """Return the list of 16-bit UTF-16BE code units (2-byte chunks) of text."""
    raw = text.encode("utf-16-be")
    return [raw[i:i + 2] for i in range(0, len(raw), 2)]


def paginate(body: str, max_units: int = MAX_UNITS_PER_PAGE) -> list:
    """Split body into pages of <= max_units UTF-16 code units, not splitting a
    surrogate pair. Returns a list of lists-of-2-byte-units."""
    units = _utf16be_units(body)
    pages = []
    i = 0
    n = len(units)
    while i < n:
        end = min(i + max_units, n)
        # do not split a UTF-16 surrogate pair at a page boundary
        last = units[end - 1]
        hi = last[0]
        if 0xD8 <= hi <= 0xDB and end < n:  # high surrogate at boundary
            end -= 1
        pages.append(units[i:end])
        i = end
    if not pages:
        pages = [[]]
    return pages


def build_page_pdu(message_id: int, dcs: int, serial: int,
                   page_k: int, page_m: int, page_units: list) -> bytes:
    """Build one 88-octet GSM SMS-CB page PDU."""
    if not 1 <= page_k <= 15 or not 1 <= page_m <= 15 or page_k > page_m:
        raise ValueError("page index/count must satisfy 1<=k<=m<=15")
    body = b"".join(page_units)
    if len(body) > PDU_BODY_PAGE_LENGTH:
        raise ValueError("page body exceeds 82 octets; paginate first")
    # pad unused octets with UCS2 CR (0x000D) per TS 23.041 9.3.19
    pad_units = (PDU_BODY_PAGE_LENGTH - len(body)) // 2
    body = body + (UCS2_CR * pad_units)
    assert len(body) == PDU_BODY_PAGE_LENGTH

    header = bytes([
        (serial >> 8) & 0xFF,          # octet 0: serial high (GS + msg code hi)
        serial & 0xFF,                 # octet 1: serial low  (msg code lo + update)
        (message_id >> 8) & 0xFF,      # octet 2: message id high
        message_id & 0xFF,             # octet 3: message id low
        dcs & 0xFF,                    # octet 4: DCS
        ((page_k & 0xF) << 4) | (page_m & 0xF),  # octet 5: page k of m
    ])
    pdu = header + body
    assert len(pdu) == PDU_LENGTH_GSM, len(pdu)
    return pdu


def build_cmas(body: str,
               message_id: int = MSG_ID_CMAS_SEVERE_IMMEDIATE_LIKELY,
               dcs: int = DCS_UCS2_NO_LANG,
               gs: int = GS_PLMN_WIDE,
               message_code: int = 0,
               update_number: int = 0) -> list:
    """Return a list of 88-octet page PDUs encoding body. Body must start with TEST."""
    if not body.startswith("TEST"):
        raise ValueError('body MUST begin with the literal "TEST"')
    serial = build_serial_number(gs, message_code, update_number)
    pages = paginate(body)
    m = len(pages)
    if m > 15:
        raise ValueError("body needs more than 15 pages; shorten it")
    return [build_page_pdu(message_id, dcs, serial, k + 1, m, pages[k])
            for k in range(m)]


# Default canonical body: starts with TEST, Arabic + French, Morocco severe alert.
# "TEST tajribi: Morocco Warning / Alerte Maroc"
DEFAULT_BODY = "TEST تجريبي: " \
               "إنذار المغرب " \
               "/ Alerte Maroc"


def main():
    ap = argparse.ArgumentParser(description="Build Morocco CMAS SEVERE (0x1118) SMS-CB PDU(s)")
    ap.add_argument("--body", default=DEFAULT_BODY,
                    help='message body, must start with "TEST"')
    ap.add_argument("--gs", type=int, default=GS_PLMN_WIDE, help="geographical scope 0..3")
    ap.add_argument("--code", type=int, default=0, help="message code 0..1023")
    ap.add_argument("--update", type=int, default=0, help="update number 0..15")
    ap.add_argument("--message-id", type=lambda x: int(x, 0),
                    default=MSG_ID_CMAS_SEVERE_IMMEDIATE_LIKELY, help="message identifier")
    ap.add_argument("--dcs", type=lambda x: int(x, 0), default=DCS_UCS2_NO_LANG, help="DCS")
    args = ap.parse_args()

    pages = build_cmas(args.body, message_id=args.message_id, dcs=args.dcs,
                       gs=args.gs, message_code=args.code, update_number=args.update)
    print("body            : %r" % args.body)
    print("utf-16 units    : %d  (max %d/page)" % (len(_utf16be_units(args.body)),
                                                   MAX_UNITS_PER_PAGE))
    print("pages           : %d" % len(pages))
    for idx, pdu in enumerate(pages, 1):
        print("page %d of %d  (%d octets)" % (idx, len(pages), len(pdu)))
        print("  hex : %s" % pdu.hex())
    # convenience: primary (first) page as a single line for newBroadcastSms
    print("PRIMARY_PDU_HEX=%s" % pages[0].hex())


if __name__ == "__main__":
    main()
