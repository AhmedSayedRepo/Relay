package com.relay.agent.data

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.provider.Telephony
import com.relay.agent.RelayApplication
import com.relay.agent.domain.CaptureTrace
import com.relay.agent.domain.CollectionOutcome
import com.relay.agent.domain.IncomingSms
import kotlinx.coroutines.async
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeoutOrNull

/**
 * Receives only new SMS broadcasts. It never queries or backfills the SMS provider.
 *
 * Android gives a receiver in the background a minute at most, then counts the
 * app as not responding and closes it. On 10 Dec the receiver waited for the
 * lock a slow sync was holding, and Android closed the app for five hours. So
 * it waits for nothing: the SMS is saved within a few seconds or left to the
 * inbox catch-up that runs before every upload, and the broadcast is finished
 * either way.
 */
class SmsReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action != Telephony.Sms.Intents.SMS_RECEIVED_ACTION) return
        val messages = Telephony.Sms.Intents.getMessagesFromIntent(intent)
        if (messages.isEmpty()) return
        val sender = messages.first().displayOriginatingAddress ?: return
        val body = messages.joinToString(separator = "") { it.displayMessageBody.orEmpty() }
        if (body.isEmpty()) return
        val receivedAt = messages.minOf { it.timestampMillis }
        val arrivedAt = System.currentTimeMillis()
        val pending = goAsync()
        val app = RelayApplication.from(context)
        app.applicationScope.launch {
            val saving = app.applicationScope.async {
                // When the SMS centre stamped it, when it reached this phone,
                // and the phone's state: why a late SMS was late.
                val trace = CaptureTrace(
                    source = "live",
                    trigger = "receiver",
                    smsCenterAt = receivedAt,
                    phoneReceivedAt = arrivedAt,
                    state = runCatching { app.phoneState.read() }.getOrNull()
                )
                app.smsCollector.collect(IncomingSms(sender, body, receivedAt), trace = trace)
            }
            val outcome = try {
                withTimeoutOrNull(SAVE_LIMIT_MILLIS) { saving.await() }
            } finally {
                pending.finish()
            }
            // Saved or not yet: the upload runs now and catches up from the inbox first.
            app.uploadScheduler.enqueue()
            if (outcome == CollectionOutcome.CAPTURED) {
                runCatching { app.controller.refreshPrivacyState() }
            }
        }
    }

    companion object {
        /** Well inside Android's limit for a background receiver. */
        const val SAVE_LIMIT_MILLIS = 8_000L
    }
}
