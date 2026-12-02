package com.relay.agent.data

import android.app.Notification
import android.content.ComponentName
import android.content.Context
import android.service.notification.NotificationListenerService
import android.service.notification.StatusBarNotification
import androidx.core.app.NotificationManagerCompat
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
        // Notifications still shown from before the app was running.
        runCatching { activeNotifications }.getOrNull()?.forEach(::read)
    }

    override fun onListenerDisconnected() {
        // Some phones drop the listener (after an update, under memory
        // pressure) while access stays on: ask Android to connect it again.
        rebind(applicationContext)
    }

    override fun onNotificationPosted(notification: StatusBarNotification) = read(notification)

    private fun read(notification: StatusBarNotification) {
        val text = moneyReceived(notification) ?: return
        val app = RelayApplication.from(applicationContext)
        app.applicationScope.launch {
            val outcome = app.smsCollector.collectInstaPay(text, notification.postTime)
            if (outcome == CollectionOutcome.CAPTURED) app.uploadScheduler.enqueue()
        }
    }

    companion object {
        // One-time codes and passwords are never sent.
        private val SECRET = Regex(
            "OTP|one[- ]time|verification code|password|\\bPIN\\b|" +
                "رمز التحقق|كود التحقق|رمز التفعيل|كلمة السر|كلمة المرور",
            RegexOption.IGNORE_CASE
        )
        private val SPACES = Regex("\\s+")

        /** The text of an InstaPay notification that may be a transfer, or null. */
        fun moneyReceived(notification: StatusBarNotification): String? {
            if (!notification.packageName.contains("instapay", ignoreCase = true)) return null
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
