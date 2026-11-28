/*
 * Copyright (C) 2021 The Android Open Source Project
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *      http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */

package android.telephony.mockmodem;

import static android.telephony.mockmodem.MockSimService.MOCK_SIM_PROFILE_ID_DEFAULT;

import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.hardware.radio.RadioError;
import android.hardware.radio.RadioResponseInfo;
import android.hardware.radio.RadioResponseType;
import android.os.Binder;
import android.os.IBinder;
import android.telephony.TelephonyManager;
import android.util.Log;
import android.util.Pair;

import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.net.InetAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

public class MockModemService extends Service {
    private static final String TAG = "MockModemService";
    private static final String RESOURCE_PACKAGE_NAME = "android";

    public static final int TEST_TIMEOUT_MS = 30000;
    public static final String IRADIOCONFIG_INTERFACE = "android.telephony.mockmodem.iradioconfig";
    public static final String IRADIOMODEM_INTERFACE = "android.telephony.mockmodem.iradiomodem";
    public static final String IRADIOSIM_INTERFACE = "android.telephony.mockmodem.iradiosim";
    public static final String IRADIONETWORK_INTERFACE =
            "android.telephony.mockmodem.iradionetwork";
    public static final String IRADIODATA_INTERFACE = "android.telephony.mockmodem.iradiodata";
    public static final String IRADIOMESSAGING_INTERFACE =
            "android.telephony.mockmodem.iradiomessaging";
    public static final String IRADIOVOICE_INTERFACE = "android.telephony.mockmodem.iradiovoice";
    public static final String IRADIOIMS_INTERFACE = "android.telephony.mockmodem.iradioims";
    public static final String PHONE_ID = "phone_id";

    private static MockModemConfigInterface sMockModemConfigInterface;
    private static MockCentralizedNetworkAgent sMockCentralizedNetworkAgent;
    private static IRadioConfigImpl sIRadioConfigImpl;
    private static IRadioModemImpl[] sIRadioModemImpl;
    private static IRadioSimImpl[] sIRadioSimImpl;
    private static IRadioNetworkImpl[] sIRadioNetworkImpl;
    private static IRadioDataImpl[] sIRadioDataImpl;
    private static IRadioMessagingImpl[] sIRadioMessagingImpl;
    private static IRadioVoiceImpl[] sIRadioVoiceImpl;
    private static IRadioImsImpl[] sIRadioImsImpl;

    public static final byte PHONE_ID_0 = 0x00;
    public static final byte PHONE_ID_1 = 0x01;
    public static final byte PHONE_ID_2 = 0x02;
    public static final byte MAX_PHONE_NUM = 3;

    public static final int LATCH_MOCK_MODEM_SERVICE_READY = 0;
    public static final int LATCH_RADIO_INTERFACES_READY = 1;
    public static final int LATCH_MAX = 2;

    private static final int IRADIO_CONFIG_INTERFACE_NUMBER = 1;
    private static final int IRADIO_INTERFACE_NUMBER = 6;

    private Context mContext;
    private TelephonyManager mTelephonyManager;
    private int mNumOfSim;
    private int mNumOfPhone;
    private static final int DEFAULT_SUB_ID = 0;

    private Object mLock;
    protected static CountDownLatch[] sLatches;
    private LocalBinder mBinder;

    // For local access of this Service.
    public class LocalBinder extends Binder {
        public MockModemService getService() {
            return MockModemService.this;
        }
    }

    @Override
    public void onCreate() {
        Log.d(TAG, "Mock Modem Service Created");

        mContext = this;
        mTelephonyManager = mContext.getSystemService(TelephonyManager.class);
        mNumOfSim = getNumPhysicalSlots();
        mNumOfPhone = mTelephonyManager.getActiveModemCount();
        Log.d(TAG, "Support number of phone = " + mNumOfPhone + ", number of SIM = " + mNumOfSim);

        if (mNumOfPhone > MAX_PHONE_NUM) {
            mNumOfPhone = MAX_PHONE_NUM;
        }

        // Number of physical Sim slot should be equals to or greater than number of phone.
        if (mNumOfSim < mNumOfPhone) {
            mNumOfSim = mNumOfPhone;
        }

        mLock = new Object();
        sLatches = new CountDownLatch[LATCH_MAX];

        for (int i = 0; i < LATCH_MAX; i++) {
            sLatches[i] = new CountDownLatch(1);
            if (i == LATCH_RADIO_INTERFACES_READY) {
                int radioServiceSupportedNumber = 0;
                int radioInterfaceNumber = 0;

                // out-of-tree port: TelephonyManager.getHalVersion() is not public API;
                // assume every per-slot radio module is supported (the CTS default path).
                radioServiceSupportedNumber = IRADIO_INTERFACE_NUMBER;

                radioInterfaceNumber =
                        IRADIO_CONFIG_INTERFACE_NUMBER + mNumOfPhone * radioServiceSupportedNumber;
                sLatches[i] = new CountDownLatch(radioInterfaceNumber);
            } else {
                sLatches[i] = new CountDownLatch(1);
            }
        }

        sMockModemConfigInterface = new MockModemConfigBase(mContext, mNumOfSim, mNumOfPhone);
        sMockCentralizedNetworkAgent = new MockCentralizedNetworkAgent();
        sIRadioConfigImpl = new IRadioConfigImpl(this,
            sMockModemConfigInterface,
            sMockCentralizedNetworkAgent,
            PHONE_ID_0);
        sIRadioModemImpl = new IRadioModemImpl[mNumOfPhone];
        sIRadioSimImpl = new IRadioSimImpl[mNumOfPhone];
        sIRadioNetworkImpl = new IRadioNetworkImpl[mNumOfPhone];
        sIRadioDataImpl = new IRadioDataImpl[mNumOfPhone];
        sIRadioMessagingImpl = new IRadioMessagingImpl[mNumOfPhone];
        sIRadioVoiceImpl = new IRadioVoiceImpl[mNumOfPhone];
        sIRadioImsImpl = new IRadioImsImpl[mNumOfPhone];
        for (int i = 0; i < mNumOfPhone; i++) {
            sIRadioModemImpl[i] = new IRadioModemImpl(this, sMockModemConfigInterface, i);
            sIRadioSimImpl[i] = new IRadioSimImpl(this, sMockModemConfigInterface, i);
            sIRadioNetworkImpl[i] =
                    new IRadioNetworkImpl(this, mContext, sMockModemConfigInterface, i);
            sIRadioDataImpl[i] = new IRadioDataImpl(this, mContext, sMockModemConfigInterface, i);
            sIRadioMessagingImpl[i] = new IRadioMessagingImpl(this, sMockModemConfigInterface, i);
            sIRadioVoiceImpl[i] = new IRadioVoiceImpl(this, sMockModemConfigInterface, i);
            sIRadioImsImpl[i] = new IRadioImsImpl(this, sMockModemConfigInterface, i);
        }
        try {
            sMockCentralizedNetworkAgent.setNetworkAgentInfo(sIRadioDataImpl, mNumOfPhone);
        } catch (Exception e) {
            Log.e(TAG, "Failed to setNetworkAgentInfo", e);
        }
        mBinder = new LocalBinder();
        startEmulatedRfListener();
    }

    @Override
    public void onDestroy() {
        Log.d(TAG, "Mock Modem Service on distory");
        if (sMockModemConfigInterface != null) {
            sMockModemConfigInterface.destroy();
        }
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) {

        String action = intent.getAction();
        if (action == null) {
            countDownLatch(LATCH_MOCK_MODEM_SERVICE_READY);
            Log.i(TAG, "onBind-Local");
            return mBinder;
        }

        byte phoneId = intent.getByteExtra(PHONE_ID, PHONE_ID_0);

        if (phoneId >= MAX_PHONE_NUM) {
            Log.e(TAG, "Not suuport for phone " + phoneId);
            return null;
        }

        if (action.startsWith(IRADIOCONFIG_INTERFACE)) {
            Log.i(TAG, "onBind-IRadioConfig " + phoneId);
            return sIRadioConfigImpl;
        } else if (action.startsWith(IRADIOMODEM_INTERFACE)) {
            Log.i(TAG, "onBind-IRadioModem " + phoneId);
            return sIRadioModemImpl[phoneId];
        } else if (action.startsWith(IRADIOSIM_INTERFACE)) {
            Log.i(TAG, "onBind-IRadioSim " + phoneId);
            return sIRadioSimImpl[phoneId];
        } else if (action.startsWith(IRADIONETWORK_INTERFACE)) {
            Log.i(TAG, "onBind-IRadioNetwork " + phoneId);
            return sIRadioNetworkImpl[phoneId];
        } else if (action.startsWith(IRADIODATA_INTERFACE)) {
            Log.i(TAG, "onBind-IRadioData " + phoneId);
            return sIRadioDataImpl[phoneId];
        } else if (action.startsWith(IRADIOMESSAGING_INTERFACE)) {
            Log.i(TAG, "onBind-IRadioMessaging " + phoneId);
            return sIRadioMessagingImpl[phoneId];
        } else if (action.startsWith(IRADIOVOICE_INTERFACE)) {
            Log.i(TAG, "onBind-IRadioVoice " + phoneId);
            return sIRadioVoiceImpl[phoneId];
        } else if (action.startsWith(IRADIOIMS_INTERFACE)) {
            Log.i(TAG, "onBind-IRadioIms " + phoneId);
            return sIRadioImsImpl[phoneId];
        }

        return null;
    }

    public boolean waitForLatchCountdown(int latchIndex) {
        boolean complete = false;
        try {
            CountDownLatch latch;
            synchronized (mLock) {
                latch = sLatches[latchIndex];
            }
            complete = latch.await(TEST_TIMEOUT_MS, TimeUnit.MILLISECONDS);
        } catch (InterruptedException e) {
        }
        synchronized (mLock) {
            sLatches[latchIndex] = new CountDownLatch(1);
        }
        return complete;
    }

    public boolean waitForLatchCountdown(int latchIndex, long waitMs) {
        boolean complete = false;
        try {
            CountDownLatch latch;
            synchronized (mLock) {
                latch = sLatches[latchIndex];
            }
            complete = latch.await(waitMs, TimeUnit.MILLISECONDS);
        } catch (InterruptedException e) {
        }
        synchronized (mLock) {
            sLatches[latchIndex] = new CountDownLatch(1);
        }
        return complete;
    }

    public void countDownLatch(int latchIndex) {
        synchronized (mLock) {
            sLatches[latchIndex].countDown();
        }
    }

    public int getNumPhysicalSlots() {
        int numPhysicalSlots = MockSimService.MOCK_SIM_SLOT_MIN;
        int resourceId =
                mContext.getResources()
                        .getIdentifier(
                                "config_num_physical_slots", "integer", RESOURCE_PACKAGE_NAME);

        if (resourceId > 0) {
            numPhysicalSlots = mContext.getResources().getInteger(resourceId);
        } else {
            Log.d(TAG, "Fail to get the resource Id, using default: " + numPhysicalSlots);
        }

        if (numPhysicalSlots > MockSimService.MOCK_SIM_SLOT_MAX) {
            Log.d(
                    TAG,
                    "Number of physical Slot ("
                            + numPhysicalSlots
                            + ") > mock sim slot support. Reset to max number supported ("
                            + MockSimService.MOCK_SIM_SLOT_MAX
                            + ").");
            numPhysicalSlots = MockSimService.MOCK_SIM_SLOT_MAX;
        } else if (numPhysicalSlots < MockSimService.MOCK_SIM_SLOT_MIN) {
            Log.d(
                    TAG,
                    "Number of physical Slot ("
                            + numPhysicalSlots
                            + ") < mock sim slot support. Reset to min number supported ("
                            + MockSimService.MOCK_SIM_SLOT_MIN
                            + ").");
            numPhysicalSlots = MockSimService.MOCK_SIM_SLOT_MIN;
        }

        return numPhysicalSlots;
    }

    public RadioResponseInfo makeSolRsp(int serial) {
        RadioResponseInfo rspInfo = new RadioResponseInfo();
        rspInfo.type = RadioResponseType.SOLICITED;
        rspInfo.serial = serial;
        rspInfo.error = RadioError.NONE;

        return rspInfo;
    }

    public RadioResponseInfo makeSolRsp(int serial, int error) {
        RadioResponseInfo rspInfo = new RadioResponseInfo();
        rspInfo.type = RadioResponseType.SOLICITED;
        rspInfo.serial = serial;
        rspInfo.error = error;

        return rspInfo;
    }

    public boolean initialize(int[] simprofiles) {
        Log.d(TAG, "initialize for num of Sim = " + simprofiles.length);
        boolean result = true;

        // Sync mock modem status between modules
        for (int i = 0; i < mNumOfPhone; i++) {
            // Set initial SIM profiles
            if (simprofiles != null && i < simprofiles.length) {
                result = sMockModemConfigInterface.changeSimProfile(i, simprofiles[i], TAG);
            } else {
                result =
                        sMockModemConfigInterface.changeSimProfile(
                                i, MOCK_SIM_PROFILE_ID_DEFAULT, TAG);
            }

            // Sync modem configurations to radio modules
            sMockModemConfigInterface.notifyAllRegistrantNotifications();

            // Connect to telephony framework
            sIRadioModemImpl[i].rilConnected();
        }

        return result;
    }

    public MockModemConfigInterface getMockModemConfigInterface() {
        return sMockModemConfigInterface;
    }

    public IRadioConfigImpl getIRadioConfig() {
        return sIRadioConfigImpl;
    }

    public IRadioModemImpl getIRadioModem() {
        return getIRadioModem(PHONE_ID_0);
    }

    public IRadioModemImpl getIRadioModem(byte phoneId) {
        return sIRadioModemImpl[phoneId];
    }

    public IRadioSimImpl getIRadioSim() {
        return getIRadioSim(PHONE_ID_0);
    }

    public IRadioSimImpl getIRadioSim(byte phoneId) {
        return sIRadioSimImpl[phoneId];
    }

    public IRadioNetworkImpl getIRadioNetwork() {
        return getIRadioNetwork(PHONE_ID_0);
    }

    public IRadioNetworkImpl getIRadioNetwork(byte phoneId) {
        return sIRadioNetworkImpl[phoneId];
    }

    public IRadioVoiceImpl getIRadioVoice() {
        return getIRadioVoice(PHONE_ID_0);
    }

    public IRadioVoiceImpl getIRadioVoice(byte phoneId) {
        return sIRadioVoiceImpl[phoneId];
    }

    public IRadioMessagingImpl getIRadioMessaging() {
        return getIRadioMessaging(PHONE_ID_0);
    }

    public IRadioMessagingImpl getIRadioMessaging(byte phoneId) {
        return sIRadioMessagingImpl[phoneId];
    }

    public IRadioDataImpl getIRadioData() {
        return getIRadioData(PHONE_ID_0);
    }

    public IRadioDataImpl getIRadioData(byte phoneId) {
        return sIRadioDataImpl[phoneId];
    }

    public IRadioImsImpl getIRadioIms() {
        return getIRadioIms(PHONE_ID_0);
    }

    public IRadioImsImpl getIRadioIms(byte phoneId) {
        return sIRadioImsImpl[phoneId];
    }

    public int getActiveMockModemCount() {
        return mNumOfPhone;
    }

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
                    c.getOutputStream().write((reply + "\n").getBytes("UTF-8"));
                    c.getOutputStream().flush();
                } catch (Exception ignored) {
                }
            }
        } catch (Exception e) {
            Log.e(TAG, "emulated RF client error", e);
        }
    }

    private String handleTowerCommand(String line) {
        String[] parts = line.split("\\s+");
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
