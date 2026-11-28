# Provenance Tools

Not needed to build. These record how `modem/app` and `modem/shim/hidden` were
derived from upstream, so anyone can check or redo the port.

- `port_app.py` applies the three port edits (see `docs/HOW-IT-WORKS.md`) to a
  fresh copy of the CTS MockModem sources and writes the result to `tools/app/`.
  Every edit is an exact-match replacement, so upstream drift fails loudly instead
  of silently. Compare its output with `modem/app/`.
- `gen_shims.py` regenerates the signature-only stand-ins in `modem/shim/hidden`
  from the SDK's `sources/android-36` (install with
  `sdkmanager "sources;android-36"`).

Upstream sources (gitiles archive URLs, download and unpack by hand):

- CTS MockModem:
  `https://android.googlesource.com/platform/cts/+archive/refs/heads/main/tests/tests/telephony/current/mockmodem.tar.gz`
  -> unpack into `tools/src/cts-mockmodem/`
- Radio HAL AIDL, one per module (`config modem sim network data messaging voice ims`, plus the common package):
  `https://android.googlesource.com/platform/hardware/interfaces/+archive/refs/heads/main/radio/aidl/aidl_api/android.hardware.radio.<module>.tar.gz`
  -> versions `3/` (ims `2/`) became `modem/aidl/frozen`, `current/` became `modem/aidl/current`.
