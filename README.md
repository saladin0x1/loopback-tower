# Loopback Tower

*A cell tower whose whole sky is 127.0.0.1.*

A safe, emulator-only rebuild of what your phone does when a national
cell-broadcast alert arrives. Morocco's MA-INDAR system is the case study. This is
the lab twin from the article
**[What Is MA-INDAR, and Can Its Alerts Be Faked?](https://saladin.su/articles/can-ma-indar-alerts-be-faked/)**.

The real system's name appears here only as context. This is independent work,
not affiliated with or endorsed by any government or operator, and it never
touches a real network.

![Real network versus the lab](docs/diagrams/png/schematics-05-ours-vs-real-tower.png)

## What It Is

A national alert reaches your phone through a long chain of handshakes:
designated authorities, certificates, signed messages, carrier allowlists. The
last hop, tower to phone, is unsigned by design, because it has to reach phones
with no SIM. The article explains why. This repo lets you watch the phone's side
of that contract with your own eyes.

- **The modem** is Google's own CTS MockModem, the software radio Android's
  compatibility tests use. It is ported out of the test suite into a standalone
  app and bound to an emulator through Android's own test hook.
- **The tower** runs on your computer. It builds one 88-octet 3GPP TS 23.041
  cell-broadcast page and hands it to the modem over a loopback socket. The modem
  raises `newBroadcastSms`, the same call a real baseband makes when a page comes
  off the air.
- **Everything after that is stock Android, untouched.** Decoding,
  de-duplication, the channel filter, the full-screen alert and the alarm tone.

The phone registers to **Maroc Teleflop** (MCC 604, a parody network), so Android
treats the alert as Moroccan. The tower speaks the five levels of Android's
Morocco profile ("MAROC ALERT", red to green, plus test).

## Safety First

Read [SAFETY.md](SAFETY.md). In short:

- **Nothing transmits.** There is no radio code here. The modem's socket binds to
  `127.0.0.1` inside the emulator; `adb forward` is the only "air".
- **Emulators only.** The Tower refuses to arm anything but an emulator running a
  debuggable build. Android itself only honours the mock-modem hook on such builds.
- **Every alert says TEST.** Both towers refuse to send a body that does not start
  with `TEST`. It is not security, just one small obstacle so the lab is not a
  one-click generator of fake alert screenshots.
- **No keys ship.** You sign the modem with a throwaway key you make yourself.

## Rebuild It

There is no one-click script. The step-by-step guide shows every command and why
it exists: **[docs/REBUILD.md](docs/REBUILD.md)**. The outline:

1. Create an API 36 **Google APIs** emulator (not Google Play).
2. Build the modem APK with the SDK's own `aidl`, `javac`, `d8`, `aapt2`.
3. Install it as an ordinary app.
4. Arm and broadcast from the **Tower app** (macOS), or by hand with
   `tower/tower.py` (Linux or macOS).
5. Read the receipts in logcat, and watch the phone's two checks: de-duplication
   and the channel filter.

## MAROC ALERT Levels

| Level | Channel | Name in Android's Morocco profile |
|---|---|---|
| Red | 4370 (`0x1112`) | Very severe alert |
| Orange | 4371 (`0x1113`) | Severe alert |
| Yellow | 4375 (`0x1117`) | Very important alert (the default) |
| Green | 4396 (`0x112C`) | Important alert |
| Test | 4380 (`0x111C`) | Test alert |

Source: AOSP `packages/apps/CellBroadcastReceiver`, `res/values-mcc604`, branch
`android17-release`, commit `c303219d` (March 2026). Most current emulators run an
alert module older than that and use Android's default plan. There, green may be
dropped and test is off. [REBUILD.md](docs/REBUILD.md#which-levels-display) has
the table.

## What You Will See

A yellow page on a factory-fresh API 36 emulator, following the guide:

```
MRMSG-0 : newBroadcastSms
GsmCellBroadcastHandler: Not a duplicate message. SmsCbMessage{geographicalScope=1,
    serialNumber=16384, location=[604990,8514,421], serviceCategory=4375,
    body=TEST تجريبي: إنذار المغرب / Alerte Maroc, ...}
GsmCellBroadcastHandler: Dispatching emergency SMS CB
CBChannelManager: isEmergencyMessage: true, message id = 4375
ActivityTaskManager: START ... cellbroadcastreceiver.CellBroadcastAlertDialog
```

Send the same page again and the phone answers `Duplicate message detected`. Send
green (4396) on the default plan and the alert app logs
`received undefined channels: 4396` and drops it.

| The yellow alert (default plan, generic title) | Over the parody carrier |
|---|---|
| ![Yellow alert](docs/evidence/alert-yellow-default-plan.png) | ![Maroc Teleflop](docs/evidence/alert-maroc-teleflop.png) |

## Repository Layout

```
modem/
  app/           the ported CTS MockModem: sources, manifest, SIM + network profiles
  aidl/frozen/   radio HAL interfaces as released (V3, ims V2): shipped as stubs
  aidl/current/  current interface definitions: compile-time only
  shim/          compile-only stand-ins for hidden framework classes, never shipped
  tools/         how app/ and shim/ were derived from upstream (not needed to build)
tower/
  Sources/LoopbackTower/   the Tower app (SwiftUI, macOS) and its CLI
  tower.py                 the command-line tower (any OS with Python 3)
pdu/             the reference page from the article's receipts, and a decoder
docs/            REBUILD.md, HOW-IT-WORKS.md, diagrams
```

## How It Works

[docs/HOW-IT-WORKS.md](docs/HOW-IT-WORKS.md) covers the port: the three edits that
turn a test helper into a bindable modem, why the radio binders must be "vintf
stable", and why no platform key is needed. The diagrams in
[docs/diagrams](docs/diagrams) are the ones from the article.

## Credits and License

The modem is derived from the Android Open Source Project: the CTS MockModem
(`platform/cts`, `tests/tests/telephony/current/mockmodem`) and the radio HAL AIDL
interfaces (`platform/hardware/interfaces`, `radio/aidl/aidl_api`). Copyright The
Android Open Source Project. Licensed under the Apache License 2.0, like the rest
of this repo. See [LICENSE](LICENSE) and [NOTICE](NOTICE).

Maroc Teleflop is a parody. Any resemblance to a real operator's name is the joke,
not a claim.
