package su.saladin.loopbacktower;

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
