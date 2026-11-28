# Rebuild the Lab, Step by Step

This guide rebuilds the lab twin from the article
[What Is MA-INDAR, and Can Its Alerts Be Faked?](https://saladin.su/articles/can-ma-indar-alerts-be-faked/).
There are no one-click scripts on purpose. Every command is here, with the reason
it exists, so you understand what you are running against your emulator.

You end with one Android emulator that believes it is registered on a Moroccan
parody network, Maroc Teleflop, and a tower on your computer that can raise a
genuine cell-broadcast alert in it. Nothing transmits. The "air" is one loopback
socket. Read [SAFETY.md](../SAFETY.md) first.

## 0. What You Need

| Tool | Version used | Why |
|---|---|---|
| Android SDK command-line tools | current | `sdkmanager`, `avdmanager`, `adb`, `emulator` |
| `build-tools;36.1.0` | 36.1.0 | `aidl`, `d8`, `aapt2`, `zipalign`, `apksigner` |
| `platforms;android-36` | API 36 | `android.jar` to compile against |
| `system-images;android-36;google_apis;x86_64` (Intel) or `...;arm64-v8a` (Apple Silicon) | API 36 | The emulator image. **Google APIs, not Google Play** (see step 1) |
| JDK | 17 or newer | `javac`, `jar`, `keytool` |
| Python | 3.8 or newer | The command-line tower (`tower/tower.py`) |
| Swift toolchain (macOS only) | Xcode 15+ | The Tower app, optional |

Point `ANDROID_HOME` at your SDK. Every command below reads it:

```sh
export ANDROID_HOME="$HOME/Library/Android/sdk"   # macOS default; Linux is often ~/Android/Sdk
export PATH="$ANDROID_HOME/platform-tools:$ANDROID_HOME/emulator:$PATH"
sdkmanager "platform-tools" "emulator" "platforms;android-36" "build-tools;36.1.0" \
           "system-images;android-36;google_apis;x86_64"
```

## 1. Create the Emulator

```sh
avdmanager create avd -n loopback_tower \
    -k "system-images;android-36;google_apis;x86_64" -d pixel_7
```

Or use Android Studio's Device Manager and pick an API 36 **Google APIs** image.
If `avdmanager` answers "Package path is not valid", your command-line tools are
older than the image; update them (`sdkmanager "cmdline-tools;latest"`) or use
the Device Manager.

Why Google APIs and not Google Play: Google APIs images are debuggable builds.
Android only honours the mock-modem test hook on debuggable builds, and the Tower
refuses to arm anything else. Google Play images are production builds. On those
the hook is closed, by design.

## 2. Start It

```sh
emulator -avd loopback_tower -no-snapshot
```

`-no-snapshot` gives a clean boot every time. Wait for the home screen.

If you want to hear the alert, set your computer's audio output before you start
the emulator. The emulator binds the output device at launch.

## 3. Build the Modem APK

The modem is Google's own CTS MockModem: the software radio Android's
compatibility tests use. It is ported out of the test suite into a standalone app
(see [HOW-IT-WORKS.md](HOW-IT-WORKS.md)). These steps compile it with nothing but
the SDK.

### 3.1 Variables and Folders

```sh
cd modem
export BT="$ANDROID_HOME/build-tools/36.1.0"
export AJAR="$ANDROID_HOME/platforms/android-36/android.jar"
mkdir -p build/gen-frozen build/gen-current build/classes-frozen \
         build/classes-current build/hidden build/classes build/dex
```

### 3.2 Radio Interfaces, Frozen Versions (These Ship in the APK)

The phone's telephony stack talks to a modem through eight radio HAL interfaces
(config, modem, sim, network, data, messaging, voice, ims). `aidl/frozen` holds the
released versions: V3, and V2 for ims. `aidl` turns them into Java binder stubs.

```sh
for f in $(find aidl/frozen -name '*.aidl'); do
  "$BT/aidl" --lang=java --structured --stability=vintf --min_sdk_version=30 \
      -I aidl/frozen -o build/gen-frozen "$f"
done
javac -source 17 -target 17 -nowarn -cp "$AJAR" -d build/classes-frozen \
    $(find shim/vintf build/gen-frozen -name '*.java')
```

`--stability=vintf` is mandatory: the framework refuses unstable radio binders.
`shim/vintf` supplies the two hidden methods (`Parcelable.getStability`,
`Binder.markVintfStability`) that the public `android.jar` lacks. It is
compile-only; the device has the real ones.

### 3.3 Radio Interfaces, Current Versions (Compile-Time Only)

The ported modem was written against the newest interface definitions. These are
generated with version stamps (`-v`, `--hash`). `javac` copies those constants
into the modem's classes, and the framework reads them back when it binds.

```sh
for f in $(find aidl/current -name '*.aidl'); do
  case "$f" in */ims/*) v=2 ;; *) v=3 ;; esac
  "$BT/aidl" --lang=java --structured --stability=vintf --min_sdk_version=30 \
      -v "$v" --hash out-of-tree-loopback-tower \
      -I aidl/current -o build/gen-current "$f"
done
javac -source 17 -target 17 -nowarn -cp "$AJAR" -d build/classes-current \
    $(find shim/vintf build/gen-current -name '*.java')
```

### 3.4 The Modem Itself

The ported code imports a few framework classes that exist on the device but not
in the public SDK (`AsyncResult`, `RegistrantList`, ...). `shim/hidden` holds
signature-only stand-ins for them, used to compile and then thrown away.

```sh
javac -source 17 -target 17 -nowarn -cp "$AJAR" -d build/hidden \
    $(find shim/hidden -name '*.java')
javac -source 17 -target 17 -nowarn -cp "build/hidden:build/classes-current:$AJAR" \
    -d build/classes $(find app/src -name '*.java')
find build/classes -name '*.class' ! -path 'build/classes/android/telephony/mockmodem/*' \
    ! -path 'build/classes/su/*' -delete
```

The last line keeps only our own packages, so no shim can end up in the APK.

### 3.5 Dex, Package, Sign

```sh
jar cf build/app-classes.jar -C build/classes .
jar cf build/stubs.jar -C build/classes-frozen .
"$BT/d8" --release --min-api 26 --lib "$AJAR" --output build/dex \
    build/app-classes.jar build/stubs.jar

"$BT/aapt2" link --manifest app/AndroidManifest.xml -I "$AJAR" -A app/assets \
    --min-sdk-version 33 --target-sdk-version 36 --version-code 1 --version-name 1.0 \
    -o build/unsigned.apk
zip -q -j build/unsigned.apk build/dex/classes.dex
```

`app/assets` holds the SIM and network profiles, including the Maroc Teleflop
pair (`mock_sim_ma_tf.xml`, `mock_network_ma_tf.xml`, MCC 604 / MNC 990).

Now sign it. Android's mock-modem bind path does no signature check, so any key
works. Make a throwaway one. Never use a real key, and none ships with this repo:

```sh
keytool -genkeypair -keystore build/dev-key.jks -storepass android -keypass android \
    -alias loopback -keyalg RSA -keysize 2048 -validity 3650 \
    -dname "CN=Loopback Tower local dev key"
"$BT/zipalign" -f -p 4 build/unsigned.apk build/aligned.apk
"$BT/apksigner" sign --ks build/dev-key.jks --ks-pass pass:android \
    --ks-key-alias loopback --out build/loopback-tower-modem.apk build/aligned.apk
cd ..
```

You should now have `modem/build/loopback-tower-modem.apk`, about 240 KB.

## 4. Install It

```sh
adb install -r -t -g modem/build/loopback-tower-modem.apk
adb shell pm list packages | grep loopbacktower     # package:su.saladin.loopbacktower
```

This is an ordinary app in `/data`: no remount, no system partition, no reboot.
If you rebuilt with a new key and the install fails with `UPDATE_INCOMPATIBLE`,
run `adb uninstall su.saladin.loopbacktower` first.

## 5. Arm the Lab and Send an Alert

### 5a. With the Tower App (macOS)

```sh
cd tower
swiftc -o LoopbackTower Sources/LoopbackTower/PduBuilder.swift \
    Sources/LoopbackTower/TowerClient.swift Sources/LoopbackTower/TowerApp.swift
./LoopbackTower
```

Launch it from the terminal so it inherits `ANDROID_HOME`. Then, in the app:

1. **Prepare radio.** It first refuses anything that is not a debuggable emulator.
   Then it opens Android's mock-modem gate, binds the modem, opens the loopback
   "air" and registers the Maroc Teleflop SIM. After a fresh boot, telephony needs
   30 to 60 seconds before it accepts the bind; the app retries on its own.
2. **Check.** Every dot should be green.
3. Pick a **MAROC ALERT level**, keep the text starting with `TEST`, and click
   **BROADCAST**.

The app's Guide button explains every control.

### 5b. By Hand (Linux, or to See What Prepare Radio Does)

These are the same steps the Prepare radio button runs:

```sh
adb root
adb shell getprop ro.boot.qemu       # 1 = emulator (older images: ro.kernel.qemu)
adb shell getprop ro.debuggable      # 1 = debuggable build. If either is not 1, stop here.
adb shell setprop persist.radio.allow_mock_modem 1
adb shell settings put global hidden_api_policy 0
adb shell cmd phone radio set-modem-service -s \
    su.saladin.loopbacktower/android.telephony.mockmodem.MockModemService
```

Repeat the last command until it prints `true`. A freshly booted phone needs up to
a minute. Then:

```sh
adb shell cmd phone restart-modem
adb shell cmd phone radio get-modem-service      # must print ...MockModemService, not default
adb forward tcp:6042 tcp:6041                    # host 6042 -> the mock's 127.0.0.1:6041
python3 tower/tower.py status
python3 tower/tower.py bringup 0 4               # profile 4 = Maroc Teleflop
python3 tower/tower.py alert yellow
```

What each line does:

- `set-modem-service` is Android's own test hook: it tells the telephony stack to
  use our modem instead of the emulator's.
- `adb forward` is the only "air" there is.
- `bringup` inserts the parody SIM and registers it on the parody network.
- `alert yellow` builds one 88-octet page on channel 4375 and hands it to the modem,
  which raises `newBroadcastSms`: the same call a real baseband makes.

## 6. Read the Receipts

```sh
adb logcat -d | grep -E 'newBroadcastSms|GsmCellBroadcastHandler|CBChannelManager|CellBroadcastAlertDialog'
```

You should see the chain the article describes, across three processes:

1. The modem logs `newBroadcastSms`.
2. `com.android.phone` logs `GsmCellBroadcastHandler: Not a duplicate message` and
   an `SmsCbMessage` carrying `location=[604990,...]`.
3. The alert app logs `isEmergencyMessage: true` and displays
   `CellBroadcastAlertDialog`.

## 7. Watch the Phone Defend Itself

- **De-duplication.** Send the same page twice with the same update number:
  `python3 tower/tower.py alert yellow --update 3`, twice. The second logs
  `Duplicate message detected` and shows nothing. The Tower app bumps the update
  number on every click, so its repeats get through.
- **Channel filter.** Send the `test` level (4380). On Android's default plan, test
  alerts are off. The page is delivered and parsed, then dropped by the alert app.
- **The TEST guard.** Try a body without `TEST`. Both towers refuse to send it.

## 8. Put It Back

```sh
adb shell cmd phone radio set-modem-service      # no -s: back to the emulator's own modem
adb shell cmd phone restart-modem
adb forward --remove tcp:6042
```

A cold boot also clears the bind and the forward. Uninstall with
`adb uninstall su.saladin.loopbacktower`.

## Which Levels Display

The five levels are the channels of Android's Morocco profile (`values-mcc604`,
added in March 2026 on the Android 17 branch). An emulator whose alert module
predates that profile runs Android's default plan instead. You can tell which
one you have from the dialog title: the default plan says "Emergency alert:
Severe", the Morocco profile says "MAROC ALERT" with the colour level. The default
column below was observed on the API 36 emulator:

| Level | Channel | Default plan (most current emulators) | Morocco profile |
|---|---|---|---|
| Red, "Very severe alert" | 4370 | Shown, cannot be disabled | Shown, sounds through Do Not Disturb |
| Orange, "Severe alert" | 4371 | Shown | Shown, sounds through Do Not Disturb |
| Yellow, "Very important alert" | 4375 | Shown | Shown, sounds through Do Not Disturb |
| Green, "Important alert" | 4396 | Dropped: `received undefined channels: 4396` | Shown, sounds through Do Not Disturb |
| Test alert | 4380 | Dropped (test alerts are off) unless enabled | Shown, sounds through Do Not Disturb |

## Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `set-modem-service` prints `false` | Telephony is still starting | Wait 30 to 60 s after boot and retry |
| `more than one device/emulator` | Two devices attached | `export ANDROID_SERIAL=emulator-5554` (or yours) |
| Tower says the socket is unreachable | Forward missing, or the mock is not bound | Re-run the bind and the `adb forward` line |
| Alert shows but makes no sound | The emulator bound a stale audio device | Set your output device, then restart the emulator |
| Port 6042 is busy | Something else uses it | `export TOWER_PORT=6043` and forward that port instead |
| Tower refuses to arm | Not an emulator, or not debuggable | Use an API 36 Google APIs image, not Google Play |
