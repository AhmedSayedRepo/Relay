package com.relay.agent.data

import android.app.ActivityManager
import android.app.ApplicationExitInfo
import android.app.usage.UsageStatsManager
import android.content.Context
import android.os.BatteryManager
import android.os.Build
import android.os.PowerManager
import android.os.Process
import android.os.SystemClock
import androidx.annotation.RequiresApi
import androidx.core.net.toUri
import java.time.Instant
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put

/**
 * What the server needs to explain a silent phone, sent with each heartbeat:
 * when the phone and the app last started, why Android closed the app,
 * whether battery saving holds it back, and whether the photo folders can
 * still be read. No personal data: times, flags and Android's own reason names.
 */
class PhoneHealthReader(
    private val context: Context,
    /** Relay Bank SMS only: whether SMS may still be received. */
    private val smsAllowed: (() -> Boolean)? = null,
    /** Relay Bank SMS only: whether InstaPay's notifications may be read. */
    private val instaPayAllowed: (() -> Boolean)? = null,
    /** Relay Bank SMS only: whether the InstaPay reader is really connected. */
    private val instaPayConnected: (() -> Boolean?)? = null,
    /** Relay Bank SMS only: when any InstaPay notification last came. */
    private val instaPayLastSeen: (() -> Long?)? = null,
    /** Events (bank SMS) waiting to be sent, and since when the oldest waits. */
    private val queued: (suspend () -> Pair<Int, Long?>)? = null,
    private val folders: suspend () -> List<String>
) {
    suspend fun read(): JsonObject {
        val now = System.currentTimeMillis()
        val sinceBoot = SystemClock.elapsedRealtime()
        val power = context.getSystemService(PowerManager::class.java)
        val battery = context.getSystemService(BatteryManager::class.java)
        val activity = context.getSystemService(ActivityManager::class.java)
        val granted = context.contentResolver.persistedUriPermissions
            .filter { it.isReadPermission }
            .map { it.uri }
            .toSet()
        val chosen = folders()
        return buildJsonObject {
            put("reported_at", iso(now))
            put("boot_at", iso(now - sinceBoot))
            put("app_started_at", iso(now - (sinceBoot - Process.getStartElapsedRealtime())))
            put("battery_unrestricted", power.isIgnoringBatteryOptimizations(context.packageName))
            put("power_save", power.isPowerSaveMode)
            put("battery_percent", battery.getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY))
            put("charging", battery.isCharging)
            put("folders_ok", chosen.all { it.toUri() in granted })
            smsAllowed?.let { put("sms_allowed", it()) }
            instaPayAllowed?.let { put("instapay_allowed", it()) }
            instaPayConnected?.invoke()?.let { put("instapay_connected", it) }
            instaPayLastSeen?.invoke()?.let { put("instapay_last_seen", iso(it)) }
            CrashLog.last(context)?.let { put("last_crash", it) }
            queued?.let { read ->
                runCatching { read() }.getOrNull()?.let { (count, oldest) ->
                    put("queued_events", count)
                    oldest?.let { put("oldest_queued_at", iso(it)) }
                }
            }
            put("android", Build.VERSION.SDK_INT)
            put("maker", Build.MANUFACTURER.take(40))
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
                put("background_restricted", activity.isBackgroundRestricted)
                val usage = context.getSystemService(UsageStatsManager::class.java)
                put("standby_bucket", bucket(usage.appStandbyBucket))
            }
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
                put(
                    "exits",
                    buildJsonArray {
                        activity.getHistoricalProcessExitReasons(null, 0, MAX_EXITS)
                            .forEach { exit ->
                                add(
                                    buildJsonObject {
                                        put("at", iso(exit.timestamp))
                                        put("reason", exitReason(exit.reason))
                                        exit.description?.takeIf { it.isNotBlank() }?.let {
                                            put("description", it.take(MAX_DESCRIPTION))
                                        }
                                        if (exit.reason == REASON_ANR) {
                                            anrTrace(exit)?.let { put("trace", it) }
                                        }
                                    }
                                )
                            }
                    }
                )
            }
        }
    }

    private fun iso(millis: Long): String = Instant.ofEpochMilli(millis).toString()

    /**
     * Where the app hung when Android closed it as not responding: the first
     * lines of the main thread in Android's ANR report, the app's own code
     * first. Code locations only, no data.
     */
    @RequiresApi(Build.VERSION_CODES.R)
    private fun anrTrace(exit: ApplicationExitInfo): String? = runCatching {
        exit.traceInputStream?.bufferedReader()?.use { reader ->
            mainThread(reader.lineSequence().take(MAX_TRACE_LINES).toList())
        }
    }.getOrNull()

    companion object {
        const val MAX_EXITS = 5
        private const val MAX_DESCRIPTION = 200
        private const val MAX_TRACE_LINES = 4000
        private const val MAX_TRACE = 800
        private const val REASON_ANR = 6

        /** The main thread's stack from an ANR report, the app's frames first. */
        fun mainThread(lines: List<String>): String? {
            val start = lines.indexOfFirst { it.startsWith("\"main\"") }
            if (start < 0) return null
            val frames = lines.drop(start + 1)
                .takeWhile { it.isNotBlank() }
                .map { it.trim() }
                .filter { it.startsWith("at ") || it.startsWith("- ") }
            if (frames.isEmpty()) return null
            val own = frames.filter { "com.relay" in it }
            return (own.take(8) + frames.take(6)).distinct()
                .joinToString(" < ") { it.removePrefix("at ") }
                .take(MAX_TRACE)
        }

        // Android's numbers, written out: the named constants are newer than
        // this app's oldest Android and would trip the API check.
        fun bucket(value: Int): String = when (value) {
            10 -> "active"
            20 -> "working_set"
            30 -> "frequent"
            40 -> "rare"
            45 -> "restricted"
            else -> "other"
        }

        /** ApplicationExitInfo.REASON_* as words. */
        fun exitReason(value: Int): String = when (value) {
            1 -> "exit_self"
            2, 13 -> "system"
            3 -> "low_memory"
            4 -> "crash"
            5 -> "crash_native"
            6 -> "anr"
            9 -> "battery_saving"
            10 -> "force_stopped"
            11 -> "user_stopped"
            14 -> "frozen"
            16 -> "updated"
            else -> "other"
        }
    }
}
