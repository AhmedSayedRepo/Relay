package com.relay.agent.data

import android.app.Notification
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.os.Process
import android.os.SystemClock
import android.service.notification.NotificationListenerService
import android.service.notification.StatusBarNotification
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.edit
import com.relay.agent.BuildConfig
import com.relay.agent.RelayApplication
import com.relay.agent.domain.CollectionOutcome
import kotlinx.coroutines.launch

/**
 * Reads InstaPay's notifications on the bank SMS phone and sends those with an
 * amount to Relay, a second source next to the bank SMS. Only InstaPay's own
 * notifications are read; the server decides from the text whether money came
 * in, so a change in InstaPay's wording does not stop them. Codes and every
 * other app's notifications are left alone.
 */
class InstaPayNotificationListener : NotificationListenerService() {
    override fun onListenerConnected() {
        // Proof that the reader really works (reported to Relay, and what the
        // check after an update waits for), not only that access is on.
        live = true
        prefs(applicationContext).edit { putLong(CONNECTED_AT, System.currentTimeMillis()) }
        // Notifications still shown from before the app was running.
        runCatching { activeNotifications }.getOrNull()?.forEach(::read)
    }

    override fun onListenerDisconnected() {
        live = false
        // Some phones drop the listener (after an update, under memory
        // pressure) while access stays on: ask Android to connect it again.
        rebind(applicationContext)
    }

    override fun onNotificationPosted(notification: StatusBarNotification) {
        if (isInstaPay(notification.packageName)) {
            // Any InstaPay notification, sent or not: shows the reader works.
            prefs(applicationContext).edit {
                putLong(LAST_SEEN, System.currentTimeMillis())
                putString(PACKAGE, notification.packageName)
            }
        }
        read(notification)
    }

    private fun read(notification: StatusBarNotification) {
        val text = moneyReceived(notification) ?: return
        val app = RelayApplication.from(applicationContext)
        app.applicationScope.launch {
            val outcome = app.smsCollector.collectInstaPay(text, notification.postTime)
            if (outcome == CollectionOutcome.CAPTURED) app.uploadScheduler.enqueue()
        }
    }

    companion object {
        private const val PREFS = "relay_instapay"
        private const val CONNECTED_AT = "connected_at"
        private const val LAST_SEEN = "last_seen"
        private const val PACKAGE = "package"

        private fun prefs(context: Context) =
            context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)

        // Connected in this process: a reader left unbound after an update or
        // a crash is not connected, whatever was true before.
        @Volatile private var live = false

        /**
         * Whether the reader is connected now; null in the first minutes after
         * the app starts, while Android may still be connecting it.
         */
        fun connected(context: Context): Boolean? = when {
            !allowed(context) -> false
            live -> true
            SystemClock.elapsedRealtime() - Process.getStartElapsedRealtime() < SETTLE_MS -> null
            else -> false
        }
        private const val SETTLE_MS = 3 * 60 * 1000L

        /** When the reader last connected, in epoch milliseconds; 0 if never. */
        fun connectedAt(context: Context): Long = prefs(context).getLong(CONNECTED_AT, 0)

        /** When any InstaPay notification last came, in epoch milliseconds. */
        fun lastSeen(context: Context): Long? =
            prefs(context).getLong(LAST_SEEN, 0).takeIf { it > 0 }

        /**
         * InstaPay Egypt's package on Google Play (Egyptian Banks Company).
         * Only it: Android gives one package name to one app, so another app
         * cannot post as InstaPay, while a look-alike name (com.x.instapay)
         * would pass a "contains instapay" check.
         */
        private val INSTAPAY_PACKAGES = setOf("com.egyptianbanks.instapay")

        fun isInstaPay(packageName: String?): Boolean = packageName in INSTAPAY_PACKAGES

        /** InstaPay's package, as seen on its notifications, else as installed. */
        fun instaPayPackage(context: Context): String? =
            prefs(context).getString(PACKAGE, null)?.takeIf(::isInstaPay) ?: runCatching {
                context.packageManager.queryIntentActivities(
                    Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER),
                    0
                ).map { it.activityInfo.packageName }
                    .firstOrNull(::isInstaPay)
            }.getOrNull()

        // One-time codes and passwords are never sent.
        private val SECRET = Regex(
            "OTP|one[- ]time|verification code|password|\\bPIN\\b|" +
                "رمز التحقق|كود التحقق|رمز التفعيل|كلمة السر|كلمة المرور",
            RegexOption.IGNORE_CASE
        )
        private val SPACES = Regex("\\s+")

        /** The text of an InstaPay notification that may be a transfer, or null. */
        fun moneyReceived(notification: StatusBarNotification): String? {
            if (!isInstaPay(notification.packageName)) return null
            val shown = notification.notification
            if (shown.flags and Notification.FLAG_GROUP_SUMMARY != 0) return null
            val extras = shown.extras
            val body = extras.getCharSequence(Notification.EXTRA_BIG_TEXT)
                ?: extras.getCharSequence(Notification.EXTRA_TEXT)
                ?: extras.getCharSequenceArray(Notification.EXTRA_TEXT_LINES)?.joinToString(" ")
            val title = extras.getCharSequence(Notification.EXTRA_TITLE)
            val raw = listOfNotNull(title, body).joinToString(" · ")
            val text = raw.replace(SPACES, " ").trim()
            return text.takeIf { worthSending(it) }
        }

        /** Any InstaPay text with a number in it, except codes. */
        fun worthSending(text: String): Boolean = text.isNotEmpty() &&
            text.length <= 1000 &&
            text.any { it.isDigit() } &&
            !SECRET.containsMatchIn(text)

        fun component(context: Context) =
            ComponentName(context, InstaPayNotificationListener::class.java)

        /**
         * After an update some phones (Xiaomi, Oppo) leave the listener
         * unconnected although access still shows on: ask for it again. Only
         * the bank SMS app declares the listener.
         */
        fun rebind(context: Context) {
            if (!BuildConfig.SMS_CAPTURE || !allowed(context)) return
            runCatching { NotificationListenerService.requestRebind(component(context)) }
        }

        /** Whether the person allowed Relay to read notifications. */
        fun allowed(context: Context): Boolean =
            NotificationManagerCompat.getEnabledListenerPackages(context)
                .contains(context.packageName)
    }
}
