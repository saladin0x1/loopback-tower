package android.telephony;

import java.lang.annotation.Retention;
import java.lang.annotation.RetentionPolicy;

/**
 * Compile-only stub of the hidden android.telephony.Annotation.
 *
 * The real class is a framework-wide @IntDef hub that drags in half of telephony
 * when compiled out-of-tree; our sources use exactly one member
 * ({@code @Annotation.DisconnectCauses}). The device's real framework supplies
 * the full class at runtime; this stub is pruned from the APK (see build-app.sh).
 */
public class Annotation {
    /** @IntDef of android.telephony.DisconnectCause constants. */
    @Retention(RetentionPolicy.SOURCE)
    public @interface DisconnectCauses {
    }
}
