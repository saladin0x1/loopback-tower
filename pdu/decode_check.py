#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
decode_check.py

Faithful re-implementation of the AOSP decode path for GSM-format SMS-CB, used to
validate the PDU produced by gen_cmas_pdu.py. Logic mirrors (line references are to
packages/modules/CellBroadcastService refs/heads/main):

  SmsCbHeader(byte[] pdu)            -- header fields, GSM branch   (lines 136-213)
  SmsCbHeader.DataCodingScheme(dcs)  -- encoding/lang from DCS      (lines 520-606)
  GsmSmsCbMessage.parseGsmBody       -- offset=6, length=len-6      (lines 353-359)
  GsmSmsCbMessage.unpackBody         -- ENCODING_16BIT utf-16 + CR trim (lines 370-427)
  SmsCbConstants                     -- 0x1118 classification       (lines 83-89)

This file depends on nothing but gen_cmas_pdu in the same directory.
"""

import sys
import os

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gen_cmas_pdu as gen

CARRIAGE_RETURN = 0x0D
ENCODING_7BIT, ENCODING_8BIT, ENCODING_16BIT = 1, 2, 3  # SmsMessage.ENCODING_* ordinals


def dcs_structured(dcs):
    """Mirror SmsCbHeader.DataCodingScheme. Returns (encoding, language, hasLangInd)."""
    group = (dcs & 0xF0) >> 4
    encoding, language, has_lang = 0, None, False
    if group == 0x00:
        encoding = ENCODING_7BIT  # language group 0 (French at 0x03, etc.)
    elif group == 0x01:
        has_lang = True
        encoding = ENCODING_16BIT if (dcs & 0x0F) == 0x01 else ENCODING_7BIT
    elif group == 0x02:
        encoding = ENCODING_16BIT if (dcs & 0x0F) in (0x01, 0x02, 0x03) else ENCODING_7BIT
    elif group == 0x03:
        encoding = ENCODING_7BIT
    elif group in (0x04, 0x05):
        sub = (dcs & 0x0C) >> 2
        encoding = {0x01: ENCODING_8BIT, 0x02: ENCODING_16BIT}.get(sub, ENCODING_7BIT)
    elif group in (0x06, 0x07, 0x09, 0x0E):
        raise ValueError("Unsupported GSM dataCodingScheme %d" % dcs)
    elif group == 0x0F:
        encoding = ENCODING_8BIT if ((dcs & 0x04) >> 2) == 0x01 else ENCODING_7BIT
    else:
        encoding = ENCODING_7BIT
    return encoding, language, has_lang


def parse_header(pdu):
    if pdu is None or len(pdu) < gen.PDU_HEADER_LENGTH:
        raise ValueError("Illegal PDU")
    if len(pdu) > gen.PDU_LENGTH_GSM:
        raise ValueError("this validator only covers GSM-format pages (<=88 octets)")
    gsc = (pdu[0] & 0xC0) >> 6
    serial = ((pdu[0] & 0xFF) << 8) | (pdu[1] & 0xFF)
    message_id = ((pdu[2] & 0xFF) << 8) | (pdu[3] & 0xFF)
    etws_type = (message_id & 0xFFF8) == 0x1100
    if etws_type and len(pdu) <= 56:
        raise ValueError("parsed as ETWS primary; not expected for 0x1118")
    dcs = pdu[4] & 0xFF
    page_k = (pdu[5] & 0xF0) >> 4
    page_m = pdu[5] & 0x0F
    if page_k == 0 or page_m == 0 or page_k > page_m:
        page_k, page_m = 1, 1
    return {
        "geographical_scope": gsc,
        "serial_number": serial,
        "message_code": (serial >> 4) & 0x3FF,
        "update_number": serial & 0x0F,
        "message_id": message_id,
        "dcs": dcs,
        "page_k": page_k,
        "page_m": page_m,
    }


def unpack_body(pdu, offset, length, dcs):
    encoding, language, has_lang = dcs_structured(dcs)
    body = None
    if encoding == ENCODING_16BIT:
        if has_lang and len(pdu) >= offset + 2:
            offset += 2
            length -= 2
        body = pdu[offset:offset + (length & 0xFFFE)].decode("utf-16-be")
    elif encoding == ENCODING_8BIT:
        body = pdu[offset:offset + length].decode("latin-1")
    else:
        raise ValueError("this validator implements UCS2/8bit only (DCS under test is UCS2)")
    # trailing carriage-return trim (GsmSmsCbMessage.unpackBody lines 414-421)
    if body is not None:
        i = len(body) - 1
        while i >= 0:
            if body[i] != chr(CARRIAGE_RETURN):
                body = body[:i + 1]
                break
            i -= 1
    else:
        body = ""
    return language, body


def classify(message_id):
    ranges = {
        "PWS/emergency (priority EMERGENCY)": 0x1100 <= message_id <= 0x18FF,
        "CMAS": 0x1112 <= message_id <= 0x1130,
    }
    name = {
        0x1118: "MESSAGE_ID_CMAS_ALERT_SEVERE_IMMEDIATE_LIKELY "
                "(class SEVERE_THREAT, severity SEVERE, urgency IMMEDIATE, certainty LIKELY)",
    }.get(message_id, "unknown")
    return ranges, name


def decode(pdu):
    h = parse_header(pdu)
    offset = gen.PDU_HEADER_LENGTH
    length = len(pdu) - offset
    language, body = unpack_body(pdu, offset, length, h["dcs"])
    ranges, name = classify(h["message_id"])
    return h, language, body, ranges, name


def main():
    if len(sys.argv) > 1:
        pdu = bytes.fromhex(sys.argv[1])
        pages = [pdu]
    else:
        pages = gen.build_cmas(gen.DEFAULT_BODY)

    full = ""
    for idx, pdu in enumerate(pages, 1):
        h, language, body, ranges, name = decode(pdu)
        full += body
        print("=== page %d (%d octets) ===" % (idx, len(pdu)))
        print("  hex            : %s" % pdu.hex())
        print("  GS             : %d" % h["geographical_scope"])
        print("  serial number  : 0x%04x (code=%d, update=%d)"
              % (h["serial_number"], h["message_code"], h["update_number"]))
        print("  message id     : 0x%04x  -> %s" % (h["message_id"], name))
        print("  DCS            : 0x%02x  (encoding UCS2/UTF-16BE, no language indicator)"
              % h["dcs"])
        print("  page           : %d of %d" % (h["page_k"], h["page_m"]))
        for k, v in ranges.items():
            print("  in-range %-35s: %s" % (k, v))
        print("  decoded body   : %r" % body)
    print()
    print("REASSEMBLED BODY : %r" % full)
    print("starts with TEST : %s" % full.startswith("TEST"))

    if len(sys.argv) == 1:
        # round-trip assertion against the source text
        src = gen.DEFAULT_BODY
        ok = (full == src)
        print("round-trip exact : %s" % ok)
        if not ok:
            print("  SOURCE  : %r" % src)
            print("  DECODED : %r" % full)
            sys.exit(1)


if __name__ == "__main__":
    main()
