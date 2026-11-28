# Safety

Loopback Tower exists to show what a phone does with an emergency alert, using
the phone's real code, without going anywhere near a real network. These are the
rules it is built on, and the guards that enforce them.

## What This Is

- A **receive-side** lab. It shows how Android decodes, filters, de-duplicates and
  displays a cell-broadcast alert that has already arrived.
- **One emulator, one computer.** The modem is bound to a single Android emulator.
  The tower talks to it over one loopback socket.

## What This Is Not

- **Not a transmitter.** There is no radio code, no software-defined-radio
  support, no LTE or 5G stack and no base-station software in this repo. It cannot
  emit anything, on any band.
- **Not a way to reach real phones.** Real phones receive alerts from real cell
  towers over licensed spectrum. Nothing here can do that, and it must not be
  adapted to try.
- **Not an audit** of MA-INDAR or of any operator. It makes no claim about how any
  real deployment is configured.

## Built-In Guards

| Guard | Where | What it does |
|---|---|---|
| Loopback-only socket | `modem/app/src/.../MockModemService.java` | The modem's "emulated RF" listener binds to `127.0.0.1` only, inside the emulator |
| Emulator-only | Tower app, Prepare radio (`armCore`) | Refuses to arm unless `ro.boot.qemu` or `ro.kernel.qemu` is `1` |
| Debuggable-only | Tower app, Prepare radio, plus Android itself | The Tower refuses non-debuggable builds; Android only honours the mock-modem hook (`persist.radio.allow_mock_modem`) on debuggable builds |
| TEST marker | `PduBuilder.swift`, `tower.py` | Both towers refuse to send a body that does not start with `TEST`, including raw pages. A deliberate small obstacle, not security; see below |
| No keys | the build | No signing key ships. You make a throwaway one; the bind path does no signature check |

## Using It Responsibly

- Keep it on emulators you own. Do not point the Tower at a physical phone; it
  will refuse, and that refusal is deliberate.
- Keep `TEST` at the start of every message. Screenshots travel without context,
  and the marker keeps them honest.

  The marker is not security. Anyone who reads the code can take it out, with or
  without an AI to help. It is there so the lab is not a one-click generator of
  fake alert screenshots: every alert it raises says `TEST` on its face. It is one
  small obstacle, not a wall. Do not send changes that remove or weaken it.
- Do not present lab screenshots as real alerts or as evidence about a real
  deployment.
- Transmitting on cellular spectrum without a licence is illegal almost
  everywhere. Building a fake base station is a different and criminal activity.
  This repo contains nothing for it, and contributions that add any of it will not
  be accepted.

## Reporting

If you find a way this lab could affect anything beyond the emulator it is bound
to, please open a private security advisory on this repository, or email
0x1@saladin.su, rather than opening a public issue.
