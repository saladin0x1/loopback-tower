#!/usr/bin/env python3
"""Generate mockmodem/app/ : the out-of-tree port of the CTS MockModem APK.

Applies the three edit classes from PORT-NOTES.md:
  Edit 1 - de-instrument the Service context
  Edit 2 - drop test-only deps (androidx.test, TelephonyUtils, GuardedBy, Flags)
  Edit 3 - add bringUpForCb + CbTriggerReceiver + emulated-RF socket listener

Every edit is an exact-match replacement; a miss aborts the script so source
drift can never silently pass.
"""
import shutil, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent          # mockmodem/
CTS = ROOT / "src" / "cts-mockmodem" / "src" / "android" / "telephony" / "mockmodem"
APP = ROOT / "app"

DROP_FILES = {"MockModemManager.java", "MockModemServiceConnector.java"}

PORTED = [
    "MockModemService.java", "MockModemConfigBase.java", "MockModemConfigInterface.java",
    "MockCentralizedNetworkAgent.java", "MockSimService.java", "MockNetworkService.java",
    "MockDataService.java", "MockVoiceService.java", "MockImsService.java",
    "MockMessagingService.java", "MockNetworkConfig.java", "MockCallControlInfo.java",
    "MockEmergencyRegResult.java", "MockSrvccCall.java",
    "IRadioConfigImpl.java", "IRadioModemImpl.java", "IRadioSimImpl.java",
    "IRadioNetworkImpl.java", "IRadioDataImpl.java", "IRadioMessagingImpl.java",
    "IRadioVoiceImpl.java", "IRadioImsImpl.java",
]


def edit(text, old, new, name):
    if old not in text:
        sys.exit(f"EDIT FAILED ({name}): pattern not found:\n---\n{old[:400]}\n---")
    if text.count(old) != 1:
        sys.exit(f"EDIT FAILED ({name}): pattern not unique ({text.count(old)} matches)")
    return text.replace(old, new)


def strip_lines(text, needles):
    out = []
    for line in text.splitlines(keepends=True):
        if any(n in line for n in needles):
            continue
        out.append(line)
    return "".join(out)


def main():
    if APP.exists():
        shutil.rmtree(APP)
    (APP / "src" / "android" / "telephony" / "mockmodem").mkdir(parents=True)
    (APP / "src" / "su" / "saladin" / "loopbacktower").mkdir(parents=True)
    (APP / "assets").mkdir(parents=True)

    # ---------------- MockModemService.java (Edits 1 + 3) ----------------
    p = CTS / "MockModemService.java"
    t = p.read_text()

    t = edit(t,
        "import android.util.Pair;\n\nimport androidx.test.platform.app.InstrumentationRegistry;\n\nimport java.util.concurrent.CountDownLatch;\n",
        "import android.util.Pair;\n\nimport java.io.BufferedReader;\nimport java.io.InputStreamReader;\nimport java.net.InetAddress;\nimport java.net.ServerSocket;\nimport java.net.Socket;\nimport java.util.concurrent.CountDownLatch;\n",
        "svc/imports")

    t = edit(t,
        "    class LocalBinder extends Binder {\n        MockModemService getService() {",
        "    public class LocalBinder extends Binder {\n        public MockModemService getService() {",
        "svc/localbinder-public")

    t = edit(t,
        "        mContext = InstrumentationRegistry.getInstrumentation().getContext();",
        "        mContext = this;",
        "svc/context")

    t = edit(t,
        """                try {
                    for (int j = TelephonyManager.HAL_SERVICE_DATA;
                            j <= TelephonyManager.HAL_SERVICE_IMS;
                            j++) {
                        Pair<Integer, Integer> halVersion = mTelephonyManager.getHalVersion(j);
                        if (halVersion.first == -2 && halVersion.second == -2) {
                            Log.d(TAG, "Service: " + j + " unsupported");
                        } else {
                            radioServiceSupportedNumber++;
                        }
                    }
                } catch (NoSuchMethodError | IllegalStateException e) {
                    Log.e(TAG, "Use the default number of interfaces - " + IRADIO_INTERFACE_NUMBER);
                    radioServiceSupportedNumber = IRADIO_INTERFACE_NUMBER;
                }""",
        """                // out-of-tree port: TelephonyManager.getHalVersion() is not public API;
                // assume every per-slot radio module is supported (the CTS default path).
                radioServiceSupportedNumber = IRADIO_INTERFACE_NUMBER;""",
        "svc/halversion")

    t = edit(t,
        """        sMockModemConfigInterface = new MockModemConfigBase(mContext, mNumOfSim, mNumOfPhone);
        sIRadioConfigImpl = new IRadioConfigImpl(this,""",
        """        sMockModemConfigInterface = new MockModemConfigBase(mContext, mNumOfSim, mNumOfPhone);
        sMockCentralizedNetworkAgent = new MockCentralizedNetworkAgent();
        sIRadioConfigImpl = new IRadioConfigImpl(this,""",
        "svc/agent-create")

    t = edit(t,
        "        mBinder = new LocalBinder();\n    }",
        "        mBinder = new LocalBinder();\n        startEmulatedRfListener();\n    }",
        "svc/socket-start")

    additions = '''
    // ================= out-of-tree port additions =================

    /**
     * SIM profile used by default bring-up. 4 = MA_TF (Maroc Teleflop, MCC 604):
     * the parody Moroccan carrier identity, recreated as a native mock profile.
     * (On images whose alert module predates Android's Morocco profile -
     * values-mcc604, android17-release - the platform default CMAS plan applies.)
     */
    public static final int DEFAULT_CB_SIM_PROFILE = 4;

    /** Local TCP port the Mac-side "tower" writes to (adb reverse tcp:6041 tcp:6041). */
    private static final int EMULATED_RF_PORT = 6041;
    private Thread mEmulatedRfThread;

    /**
     * Edit 3: bring the radio far enough up that the framework accepts and routes a
     * cell broadcast - the CTS MockModemManager bring-up sequence folded into the
     * service. SIM present + rilConnected + registration on the network (CS+PS).
     */
    public boolean bringUpForCb(int slot, int profileId) {
        Log.i(TAG, "bringUpForCb slot=" + slot + " profileId=" + profileId);
        if (slot < 0 || slot >= mNumOfPhone) {
            Log.e(TAG, "bringUpForCb: invalid slot " + slot);
            return false;
        }
        int[] profiles = new int[Math.max(mNumOfSim, mNumOfPhone)];
        java.util.Arrays.fill(profiles, MOCK_SIM_PROFILE_ID_DEFAULT);
        profiles[slot] = profileId;
        boolean result = initialize(profiles);
        try {
            // network XML carrier ids: 1=CHT, 2=FET, 3=US_FI (same numbering as SIM profiles)
            result &= getIRadioNetwork((byte) slot).changeNetworkService(profileId, true);
        } catch (Exception e) {
            Log.e(TAG, "bringUpForCb: changeNetworkService failed", e);
        }
        return result;
    }

    /** The "emulated RF": newline-delimited commands on 127.0.0.1:6041. */
    private void startEmulatedRfListener() {
        if (mEmulatedRfThread != null) return;
        mEmulatedRfThread = new Thread(() -> {
            ServerSocket server;
            try {
                server = new ServerSocket(EMULATED_RF_PORT, 16,
                        InetAddress.getByName("127.0.0.1"));
                Log.i(TAG, "emulated RF (tower socket) listening on 127.0.0.1:"
                        + EMULATED_RF_PORT);
            } catch (Exception e) {
                Log.e(TAG, "emulated RF listener failed to start", e);
                return;
            }
            while (!Thread.currentThread().isInterrupted()) {
                try {
                    handleTowerClient(server.accept());
                } catch (Exception e) {
                    Log.e(TAG, "emulated RF accept error", e);
                }
            }
        }, "EmulatedRf");
        mEmulatedRfThread.setDaemon(true);
        mEmulatedRfThread.start();
    }

    private void handleTowerClient(Socket client) {
        try (Socket c = client) {
            BufferedReader in = new BufferedReader(
                    new InputStreamReader(c.getInputStream(), "UTF-8"));
            String line;
            while ((line = in.readLine()) != null) {
                line = line.trim();
                if (line.isEmpty() || line.startsWith("#")) continue;
                String reply = handleTowerCommand(line);
                try {
                    c.getOutputStream().write((reply + "\\n").getBytes("UTF-8"));
                    c.getOutputStream().flush();
                } catch (Exception ignored) {
                }
            }
        } catch (Exception e) {
            Log.e(TAG, "emulated RF client error", e);
        }
    }

    private String handleTowerCommand(String line) {
        String[] parts = line.split("\\\\s+");
        String cmd = parts[0].toLowerCase();
        try {
            if (cmd.equals("bringup") || cmd.equals("br")) {
                int slot = parts.length > 1 ? Integer.parseInt(parts[1]) : 0;
                int profile = parts.length > 2 ? Integer.parseInt(parts[2])
                        : DEFAULT_CB_SIM_PROFILE;
                boolean ok = bringUpForCb(slot, profile);
                return ok ? "OK bringup slot=" + slot + " profile=" + profile
                        : "ERR bringup slot=" + slot;
            } else if (cmd.equals("pdu") || cmd.equals("cb")) {
                if (parts.length < 2) return "ERR usage: pdu <hex> [slot]";
                int slot = parts.length > 2 ? Integer.parseInt(parts[2]) : 0;
                byte[] pdu = hexToBytes(parts[1]);
                if (pdu == null || pdu.length == 0) return "ERR bad hex";
                getIRadioMessaging((byte) slot).newBroadcastSms(pdu);
                return "OK newBroadcastSms slot=" + slot + " octets=" + pdu.length;
            } else if (cmd.equals("status")) {
                return "OK phones=" + mNumOfPhone + " sims=" + mNumOfSim;
            } else {
                return "ERR unknown command: " + line;
            }
        } catch (Exception e) {
            Log.e(TAG, "tower command failed: " + line, e);
            return "ERR " + e;
        }
    }

    private static byte[] hexToBytes(String s) {
        s = s.trim();
        if (s.length() == 0 || s.length() % 2 != 0) return null;
        byte[] out = new byte[s.length() / 2];
        try {
            for (int i = 0; i < out.length; i++) {
                out[i] = (byte) Integer.parseInt(s.substring(i * 2, i * 2 + 2), 16);
            }
        } catch (NumberFormatException e) {
            return null;
        }
        return out;
    }
}
'''

    t = edit(t,
        """    public int getActiveMockModemCount() {
        return mNumOfPhone;
    }
}
""",
        """    public int getActiveMockModemCount() {
        return mNumOfPhone;
    }
""" + additions,
        "svc/append")
    (APP / "src" / "android" / "telephony" / "mockmodem" / "MockModemService.java").write_text(t)

    # ---------------- MockCentralizedNetworkAgent.java (Edit 2) ----------------
    p = CTS / "MockCentralizedNetworkAgent.java"
    t = p.read_text()
    t = edit(t,
        """import android.telephony.cts.util.TelephonyUtils;
import android.util.Log;

import androidx.test.platform.app.InstrumentationRegistry;
""",
        "import android.util.Log;\n",
        "mcna/imports")
    t = edit(t,
        """    // The shell command to get the NetworkAgent information.
    private static String sQueryTelephonyDebugServiceCommand =
            "dumpsys activity service com.android.phone.TelephonyDebugService";

""",
        "",
        "mcna/field")
    t = edit(t,
        """        Log.e(TAG, "setNetworkAgentInfo(): enter");
        sIRadioDataImpls = iRadioDataImpls;
        String result =
                TelephonyUtils.executeShellCommand(
                        InstrumentationRegistry.getInstrumentation(),
                        sQueryTelephonyDebugServiceCommand);
        if (result.contains("Use -h for help")) {
            throw new RuntimeException(result);
        }

        for (int numSim = 0; numSim < numOfPhone; numSim++) {
            String targetString = "DataNetworkController-" + Integer.toString(numSim);
            String tmpString = targetString
                    + result.split(targetString)[1].split("Pending tear down data networks:")[0];
            sDataCalls.put(numSim, tmpString);
            iRadioDataImpls[numSim]
                .getMockDataServiceInstance().setBridgeTheDataConnection(tmpString);
            MockCentralizedNetworkAgent.storeDataCall(numSim, tmpString);
            // Single SIM case
            if (numOfPhone == 1) {
                sPreferredDataPhone = numSim;
                resetCapability();
                setInternetToPreferredDataPhone();
            }
        }
    }""",
        """        // out-of-tree port: the CTS original parsed `dumpsys` output via
        // instrumentation shell access, which a plain APK does not have. Data-call
        // bridging is not needed for cell-broadcast bring-up; register modules only.
        sIRadioDataImpls = iRadioDataImpls;
        Log.d(TAG, "setNetworkAgentInfo(): stored " + numOfPhone + " data module(s)");
    }""",
        "mcna/setNetworkAgentInfo")
    t = edit(t,
        """        Log.e(TAG, "setPreferredDataPhone(): enter");
        Log.d(TAG, "setPreferredDataPhone: " + phoneId);
        sPreferredDataPhone =  phoneId;
        resetCapability();
        setInternetToPreferredDataPhone();
    }""",
        """        // out-of-tree port: capability/internet bookkeeping depended on the dumpsys
        // parsing removed above; keep this a safe no-op.
        Log.d(TAG, "setPreferredDataPhone: " + phoneId + " (no-op in port)");
        sPreferredDataPhone = phoneId;
    }""",
        "mcna/setPreferredDataPhone")
    (APP / "src" / "android" / "telephony" / "mockmodem" / "MockCentralizedNetworkAgent.java").write_text(t)

    # ---------------- annotation/flag stripping (Edit 2) ----------------
    for name, needles in [
        ("IRadioSimImpl.java", ["import com.android.internal.annotations.GuardedBy;",
                                "import com.android.internal.telephony.flags.Flags;"]),
        ("IRadioMessagingImpl.java", ["import android.support.annotation.GuardedBy;"]),
        ("MockVoiceService.java", ["import android.support.annotation.GuardedBy;"]),
    ]:
        t = (CTS / name).read_text()
        before = t
        t = strip_lines(t, needles + ["@GuardedBy("])
        if t == before:
            sys.exit(f"EDIT FAILED ({name}): nothing stripped")
        if name == "IRadioSimImpl.java":
            t = edit(t,
                "        if (Flags.carrierRestrictionRulesEnhancement() && mCarrierRestrictionRules != null) {",
                "        if (mCarrierRestrictionRules != null && false) { // port: AOSP flag not available",
                "sim/flags")
        (APP / "src" / "android" / "telephony" / "mockmodem" / name).write_text(t)

    # ---------------- MockSimService / MockNetworkService (MA profile) ----------------
    # Profile 4 = Maroc Teleflop (MCC 604, MNC 990): the parody identity the
    # earlier session installed on the ranchu modem simulator, recreated as a
    # native MockModem profile so it is live on the mock path.
    t = (CTS / "MockSimService.java").read_text()
    t = edit(t,
        "    public static final int MOCK_SIM_PROFILE_ID_US_FI = 3;\n    public static final int MOCK_SIM_PROFILE_ID_MAX = 4;",
        "    public static final int MOCK_SIM_PROFILE_ID_US_FI = 3;\n"
        "    public static final int MOCK_SIM_PROFILE_ID_MA_TF = 4; // Maroc Teleflop (port)\n"
        "    public static final int MOCK_SIM_PROFILE_ID_MAX = 5;",
        "sim/profile-max")
    t = edit(t,
        '                case MOCK_SIM_PROFILE_ID_US_FI:\n'
        '                    mSimProfileInfoList[idx].setXmlFile("mock_sim_us_fi.xml");\n'
        '                    break;',
        '                case MOCK_SIM_PROFILE_ID_US_FI:\n'
        '                    mSimProfileInfoList[idx].setXmlFile("mock_sim_us_fi.xml");\n'
        '                    break;\n'
        '                case MOCK_SIM_PROFILE_ID_MA_TF:\n'
        '                    mSimProfileInfoList[idx].setXmlFile("mock_sim_ma_tf.xml");\n'
        '                    break;',
        "sim/profile-case")
    (APP / "src" / "android" / "telephony" / "mockmodem" / "MockSimService.java").write_text(t)

    t = (CTS / "MockNetworkService.java").read_text()
    t = edit(t,
        '        loadMockModemCell("mock_network_us_fi.xml");',
        '        loadMockModemCell("mock_network_us_fi.xml");\n'
        '        loadMockModemCell("mock_network_ma_tf.xml");',
        "net/load-ma-cell")
    (APP / "src" / "android" / "telephony" / "mockmodem" / "MockNetworkService.java").write_text(t)

    # ---------------- verbatim copies ----------------
    for name in PORTED:
        if name in {"MockModemService.java", "MockCentralizedNetworkAgent.java",
                    "IRadioSimImpl.java", "IRadioMessagingImpl.java", "MockVoiceService.java",
                    "MockSimService.java", "MockNetworkService.java"}:
            continue
        shutil.copy(CTS / name, APP / "src" / "android" / "telephony" / "mockmodem" / name)

    # ---------------- CbTriggerReceiver (Edit 3) ----------------
    trigger = '''package su.saladin.loopbacktower;

import android.content.BroadcastReceiver;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.ServiceConnection;
import android.os.IBinder;
import android.telephony.mockmodem.MockModemService;
import android.util.Log;

/**
 * In-APK trigger for the MockModem cell-broadcast path.
 *
 * WHY THIS EXISTS: there is no adb/shell command that raises
 * IRadioMessagingIndication.newBroadcastSms(). That call is an in-process Java
 * call reached through the MockModemService LocalBinder (bind with a
 * null-action Intent -> MockModemService.onBind returns the LocalBinder). So the
 * only way to fire a cell broadcast from the operator side is a component that
 * lives INSIDE the mock APK and makes the in-process call.
 *
 * Actions:
 *   su.saladin.loopbacktower.BRINGUP  -> bringUpForCb(slot, profile): PRESENT SIM + registration
 *   su.saladin.loopbacktower.CB       -> raise one 88-octet GSM SMS-CB page
 *
 * The emulated-RF socket in MockModemService (127.0.0.1:6041) offers the same
 * two operations without needing am broadcast; this receiver remains a
 * convenience path.
 */
public class CbTriggerReceiver extends BroadcastReceiver {
    private static final String TAG = "CbTriggerReceiver";
    public static final String ACTION_BRINGUP = "su.saladin.loopbacktower.BRINGUP";
    public static final String ACTION_CB = "su.saladin.loopbacktower.CB";

    @Override
    public void onReceive(final Context context, final Intent intent) {
        final String action = intent == null ? null : intent.getAction();
        if (action == null) {
            Log.w(TAG, "null action, ignoring");
            return;
        }
        final int slot = intent.getIntExtra("slot", 0);
        // Bind our own service with a null-action Intent -> LocalBinder. Use the
        // application context: a receiver context dies when onReceive returns.
        final Context app = context.getApplicationContext();
        final Intent bind = new Intent(app, MockModemService.class);
        final ServiceConnection conn = new ServiceConnection() {
            @Override
            public void onServiceConnected(ComponentName name, IBinder service) {
                try {
                    MockModemService svc =
                            ((MockModemService.LocalBinder) service).getService();
                    if (ACTION_BRINGUP.equals(action)) {
                        int profile = intent.getIntExtra(
                                "profile", MockModemService.DEFAULT_CB_SIM_PROFILE);
                        Log.i(TAG, "BRINGUP slot=" + slot + " profile=" + profile);
                        svc.bringUpForCb(slot, profile);
                    } else if (ACTION_CB.equals(action)) {
                        String hex = intent.getStringExtra("pdu");
                        if (hex == null || hex.isEmpty()) {
                            Log.e(TAG, "CB: missing 'pdu' hex extra");
                        } else {
                            byte[] pdu = hexToBytes(hex);
                            Log.i(TAG, "CB: raising newBroadcastSms slot=" + slot
                                    + " octets=" + pdu.length);
                            svc.getIRadioMessaging((byte) slot).newBroadcastSms(pdu);
                        }
                    } else {
                        Log.w(TAG, "unknown action: " + action);
                    }
                } catch (Throwable t) {
                    Log.e(TAG, "trigger failed", t);
                } finally {
                    try { app.unbindService(this); } catch (Throwable ignore) {}
                }
            }
            @Override
            public void onServiceDisconnected(ComponentName name) {}
        };
        if (!app.bindService(bind, conn, Context.BIND_AUTO_CREATE)) {
            Log.e(TAG, "bindService to MockModemService returned false");
        }
    }

    private static byte[] hexToBytes(String s) {
        s = s.trim();
        int n = s.length();
        byte[] out = new byte[n / 2];
        for (int i = 0; i < n; i += 2) {
            out[i / 2] = (byte) Integer.parseInt(s.substring(i, i + 2), 16);
        }
        return out;
    }
}
'''
    (APP / "src" / "su" / "saladin" / "loopbacktower" / "CbTriggerReceiver.java").write_text(trigger)

    # ---------------- manifest ----------------
    manifest = '''<?xml version="1.0" encoding="utf-8"?>
<!-- Out-of-tree port of the CTS mockmodem service (android.telephony.mockmodem)
     into a standalone /data APK. APK package id: su.saladin.loopbacktower.
     Bind target for: cmd phone radio set-modem-service -s \\
       su.saladin.loopbacktower/android.telephony.mockmodem.MockModemService -->
<manifest xmlns:android="http://schemas.android.com/apk/res/android"
     package="su.saladin.loopbacktower">

    <!-- only for the emulated-RF loopback socket (127.0.0.1:6041) -->
    <uses-permission android:name="android.permission.INTERNET"/>

    <application android:debuggable="true" android:label="Loopback Tower modem">
        <service android:name="android.telephony.mockmodem.MockModemService"
             android:directBootAware="true"
             android:exported="true">
            <intent-filter>
                <action android:name="android.telephony.mockmodem.iradioconfig"/>
                <action android:name="android.telephony.mockmodem.iradiomodem"/>
                <action android:name="android.telephony.mockmodem.iradiosim"/>
                <action android:name="android.telephony.mockmodem.iradionetwork"/>
                <action android:name="android.telephony.mockmodem.iradiodata"/>
                <action android:name="android.telephony.mockmodem.iradiomessaging"/>
                <action android:name="android.telephony.mockmodem.iradiovoice"/>
                <action android:name="android.telephony.mockmodem.iradioims"/>
            </intent-filter>
        </service>
        <receiver android:name="su.saladin.loopbacktower.CbTriggerReceiver"
             android:exported="true">
            <intent-filter>
                <action android:name="su.saladin.loopbacktower.BRINGUP"/>
                <action android:name="su.saladin.loopbacktower.CB"/>
            </intent-filter>
        </receiver>
    </application>
</manifest>
'''
    (APP / "AndroidManifest.xml").write_text(manifest)

    # ---------------- assets ----------------
    for f in (ROOT / "src" / "cts-mockmodem" / "assets").glob("*.xml"):
        shutil.copy(f, APP / "assets" / f.name)

    # Maroc Teleflop SIM profile (profile id 4): Google Fi profile structure,
    # the parody identity's values (IMSI MCC 604 / MNC 990, ICCID 890604...).
    (APP / "assets" / "mock_sim_ma_tf.xml").write_text("""<?xml version="1.0" encoding="utf-8"?>
<MockSim numofapp="2" atr="3B9F97C00A3FC6828031E073FE211F65D002341512810F51">
<MockSimProfile id="0" type="APPTYPE_USIM">
    <PinProfile appstate="APPSTATE_READY">
        <Pin1State>PINSTATE_DISABLED</Pin1State>
        <Pin2State>PINSTATE_ENABLED_NOT_VERIFIED</Pin2State>
    </PinProfile>

    <FacilityLock>
        <FD>LOCK_DISABLED</FD>
        <SC>LOCK_DISABLED</SC>
    </FacilityLock>

    <MF name="MF" path="3F00">
        <EFDIR name="ADF1" curr_active="true">A0000000871002F310FFFF89190417FF</EFDIR>
    </MF>

    <ADF aid="A0000000871002F310FFFF89190417FF">
        <EF name="EF_IMSI" id="6F07" command="" mnc-digit="3">604990123456789</EF>
        <EF name="EF_ICCID" id="2FE2" command="0xb0">89060499000037773143</EF>
        <EF name="EF_ICCID" id="2FE2" command="0xc0">0000000A2FE2040000FFFF01020002</EF>
        <EF name="EF_GID1" id="6F3E" command="0xb0">0099</EF>
        <EF name="EF_GID1" id="6F3E" command="0xc0">000000026F3E040000FFFF01020002</EF>
    </ADF>

    <!-- ADF for SIM IO through Logical Channel -->
    <ADF-LC aid="A000000063504B43532D3135" name="PKCS15">
        <IO fileid="4300" command="0xa4" sw1="0x90" sw2="0x0"/>
        <IO fileid="4300" command="0xb0" sw1="0x90" sw2="0x0">30088200300404024310301AA0120410A000000476416E64726F696443545340300404024311301AA0120410A000000476416E64726F696443545341300404024312301AA0120410A000000476416E64726F696443545342300404024313301AA0120410A000000476416E64726F696443545343300404024314301AA0120410A000000476416E64726F696443545344300404024315301AA0120410A000000476416E64726F696443545345300404024316301AA0120410A000000476416E64726F6964435453463004040243173010A0080406FFFFFFFFFFFF300404024318301AA0120410A000000476416E64726F696443545347300404024313301A</IO>
        <IO fileid="4318" command="0xa4" sw1="0x90" sw2="0x0"/>
        <IO fileid="4318" command="0xb0" sw1="0x90" sw2="0x0">3016041461ED377E85D386A8DFEE6B864BD85B0BFAA5AF8130220420CE7B2B47AE2B7552C8F92CC29124279883041FB623A5F194A82C9BF15D492AA0</IO>
    </ADF-LC>
</MockSimProfile>

<MockSimProfile id="1" type="APPTYPE_ISIM">
    <PinProfile appstate="APPSTATE_DETECTED">
        <Pin1State>PINSTATE_DISABLED</Pin1State>
        <Pin2State>PINSTATE_ENABLED_NOT_VERIFIED</Pin2State>
    </PinProfile>
</MockSimProfile>
</MockSim>
""")

    # Maroc Teleflop network cells (carrierid 4): LTE primary + WCDMA,
    # identity MCC 604 / MNC 990, PCI/TAC echoing the ranchu-side parody cell.
    (APP / "assets" / "mock_network_ma_tf.xml").write_text("""<?xml version="1.0" encoding="utf-8"?>
<MockNetwork carrierid="4">
    <MockCellProperty>
        <EHPLMNLIST>604990</EHPLMNLIST>
        <AllowRoamingList>310260</AllowRoamingList>
    </MockCellProperty>

    <MockNetworkProfile id="0" rat="LTE" connection="primary">
        <MockCellIdentity>
            <MCC>604</MCC>
            <MNC>990</MNC>
            <CI>421</CI>
            <PCI>555</PCI>
            <TAC>8514</TAC>
            <EARFCN>1300</EARFCN>
            <BANDWIDTH>10000</BANDWIDTH>
            <OperatorInfo>
                <AlphaLong>Maroc Teleflop</AlphaLong>
                <AlphaShort>Teleflop</AlphaShort>
                <OperatorNumeric>604990</OperatorNumeric>
            </OperatorInfo>
        </MockCellIdentity>

        <MockCellSignalStrength>
            <SignalStrength>20</SignalStrength>
            <RSRP>71</RSRP>
            <RSRQ>6</RSRQ>
            <RSSNR>100</RSSNR>
            <CQI>13</CQI>
            <TimingAdvance>0</TimingAdvance>
            <CqiTableIndex>1</CqiTableIndex>
        </MockCellSignalStrength>
    </MockNetworkProfile>

    <MockNetworkProfile id="1" rat="WCDMA">
        <MockCellIdentity>
            <MCC>604</MCC>
            <MNC>990</MNC>
            <LAC>9222</LAC>
            <CID>14549</CID>
            <PSC>413</PSC>
            <UARFCN>10613</UARFCN>
            <OperatorInfo>
                <AlphaLong>Maroc Teleflop</AlphaLong>
                <AlphaShort>Teleflop</AlphaShort>
                <OperatorNumeric>604990</OperatorNumeric>
            </OperatorInfo>
        </MockCellIdentity>

        <MockCellSignalStrength>
            <SignalStrength>20</SignalStrength>
            <BitErrorRate>3</BitErrorRate>
            <RSCP>45</RSCP>
            <ECNO>25</ECNO>
        </MockCellSignalStrength>
    </MockNetworkProfile>
</MockNetwork>
""")

    n = len(list((APP / "src").rglob("*.java")))
    a = len(list((APP / "assets").glob("*.xml")))
    print(f"OK: app generated -> {APP}")
    print(f"    java sources: {n}   assets: {a}")


if __name__ == "__main__":
    main()
