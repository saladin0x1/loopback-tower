# How It Works

## The Idea

Android's telephony stack never talks to radio hardware directly. It talks to a
modem through eight radio HAL interfaces: config, modem, sim, network, data,
messaging, voice and ims. When a real baseband hears a cell-broadcast page, it
raises one call on the messaging interface, `newBroadcastSms(byte[] pdu)`.
Everything after that call is ordinary Android code.

Android's compatibility test suite (CTS) ships a software modem that implements
all eight interfaces: the MockModem. Android also ships a test hook,
`cmd phone radio set-modem-service`, that lets a debuggable build swap its modem
for that mock. Loopback Tower uses both, unchanged in spirit:

![The chain](diagrams/png/schematics-01-chain.png)

![One broadcast](diagrams/png/schematics-02-sequence.png)

## The Port: Three Edits

The CTS MockModem is a test helper, built inside the Android source tree and
started by the test runner. Three edits turn it into a standalone app you can
build with the public SDK. Every edit is an exact-match replacement; see
`modem/tools/port_app.py`.

1. **De-instrument the service context.** The CTS code asks the test runner for
   its context. A plain service has no test runner, so it would crash at bind
   time: the bind "succeeds" and the phone silently keeps its own modem. The port
   uses the service's own context.
2. **Drop test-only dependencies.** Test utilities, annotations and feature-flag
   branches are replaced with small local equivalents or the non-flagged path.
   None of them is modem behaviour.
3. **Add the tower entry points.**
   - `bringUpForCb(slot, profile)` inserts a present SIM, connects the radio and
     registers on the network. A phone with no subscription never enables its
     alert channels.
   - A newline-delimited command listener on `127.0.0.1:6041` takes `status`,
     `bringup <slot> <profile>` and `pdu <hex> <slot>`, and calls
     `newBroadcastSms` with the page.

## Building Without the Android Source Tree

- **Stable binders.** The framework only accepts radio binders marked "vintf
  stable", so the stubs are generated with `aidl --stability=vintf`. Two methods
  that requires are hidden from the public `android.jar`; `shim/vintf` supplies
  compile-time stand-ins.
- **Two interface generations.** The shipped stubs come from the released
  interfaces (`aidl/frozen`: V3, ims V2), which is what the emulator's framework
  expects. The ported code compiles against the current definitions
  (`aidl/current`) with version stamps, so its `getInterfaceVersion` and
  `getInterfaceHash` answers line up when the framework binds.
- **Hidden framework classes.** The ported code imports a few classes that exist on
  the device but not in the SDK (`AsyncResult`, `RegistrantList`, ...).
  `shim/hidden` holds signature-only stand-ins. They are used to compile, then
  deleted before packaging; the device supplies the real ones at runtime.
- **No platform key.** The mock-modem bind path binds by explicit component name
  and does no signature check. Any valid signature works, so the guide has you
  make a throwaway key. Do not add `sharedUserId="android.uid.phone"`: the install
  would fail against the system's own phone packages.

## The Moroccan Part

- `app/assets/mock_sim_ma_tf.xml` and `mock_network_ma_tf.xml` define **Maroc
  Teleflop**: MCC 604, MNC 990, operator names "Maroc Teleflop" / "Teleflop". This
  is profile 4 in `bringup`.
- The phone takes its country from that SIM. With MCC 604 it applies Morocco's
  cell-broadcast configuration: Android's Morocco profile if its alert module has
  one (`values-mcc604`, Android 17 branch), otherwise the platform default plan.

## The Page

One GSM cell-broadcast page is 88 octets (3GPP TS 23.041 section 9.4.1). The towers
build it the same way:

![The page](diagrams/png/schematics-03-datagram-sms-cb.png)

- Serial number, 16 bits: geographic scope (2), message code (10), update
  number (4). Android de-duplicates on it, so the Tower bumps the update number
  on every send.
- Message identifier, 16 bits: the channel, e.g. 4375 for yellow.
- Data coding scheme `0x48`: UCS-2, so Arabic and French fit on one page.
- Page parameter `0x11`: page 1 of 1.
- 82 octets of content, padded with UCS-2 carriage returns.

`pdu/primary_pdu.hex` is the exact page behind the article's receipts (channel
4376, the default plan's severe range), and `pdu/decode_check.py` decodes any page
back to its fields.
