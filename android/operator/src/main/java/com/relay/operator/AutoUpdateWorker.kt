package com.relay.operator

import android.content.Context
import android.os.Build
import androidx.core.content.edit
import androidx.work.Constraints
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.NetworkType
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.Worker
import androidx.work.WorkerParameters
import java.net.HttpURLConnection
import java.net.URL
import java.util.concurrent.TimeUnit

// Read without org.json, so plain JUnit checks it too.
private val ANNOUNCED = Regex(""""version"\s*:\s*"(\d{1,4}\.\d{1,4}\.\d{1,4})"""")

/** The app version the Relay server announces; null while it waits. */
internal fun announcedVersion(body: String): String? = ANNOUNCED.find(body)?.groupValues?.get(1)

/**
 * Whether to update in the background now: the server announced a newer
 * version than [current], and the last try at that same version (one that did
 * not finish) is at least [AUTO_RETRY_MS] old.
 */
internal fun dueForUpdate(
    current: String,
    announced: String?,
    triedVersion: String?,
    triedAt: Long,
    now: Long
): Boolean {
    if (announced == null || !isNewer(announced, current)) return false
    if (triedVersion != announced) return true
    return now < triedAt || now - triedAt >= AUTO_RETRY_MS
}

internal const val AUTO_RETRY_MS = 60 * 60 * 1000L

/**
 * Updates Relay Operator with nobody opening it: about every 15 minutes it
 * asks the Relay server which version to run. A few minutes after a deploy
 * the server names the new one; the app then downloads its own file from
 * Relay's release page and installs it, silently (Android 12 and later).
 */
class AutoUpdateWorker(context: Context, parameters: WorkerParameters) :
    Worker(context, parameters) {
    override fun doWork(): Result {
        runCatching { update(applicationContext) }
        return Result.success()
    }

    private fun update(context: Context) {
        // Older Android always asks the person: that waits for the next opening.
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.S) return
        if (!context.packageManager.canRequestPackageInstalls()) return
        val announced = announced() ?: return
        val prefs = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        val due = dueForUpdate(
            BuildConfig.VERSION_NAME,
            announced,
            prefs.getString(TRIED_VERSION, null),
            prefs.getLong(TRIED_AT, 0),
            System.currentTimeMillis()
        )
        if (!due) return
        // Not on the release page yet (the build runs after the deploy):
        // nothing tried, ask again in 15 minutes.
        val release = UpdateCheck.newest() ?: return
        prefs.edit {
            putString(TRIED_VERSION, announced)
            putLong(TRIED_AT, System.currentTimeMillis())
        }
        val apk = UpdateCheck.download(context, release) { _, _ -> !isStopped } ?: return
        SelfInstaller.install(context, apk)
    }

    private fun announced(): String? {
        val url = URL(BuildConfig.RELAY_BASE_URL + "api/v1/app-update")
        val connection = url.openConnection() as HttpURLConnection
        connection.connectTimeout = 15000
        connection.readTimeout = 20000
        connection.instanceFollowRedirects = false
        return try {
            if (connection.responseCode !in 200..299) return null
            announcedVersion(connection.inputStream.bufferedReader().use { it.readText() })
        } finally {
            connection.disconnect()
        }
    }

    companion object {
        private const val WORK_NAME = "relay.operator.autoupdate"
        private const val PREFS = "relay_auto_update"
        private const val TRIED_VERSION = "tried_version"
        private const val TRIED_AT = "tried_at"

        /** Every 15 minutes (Android's shortest), kept through restarts and updates. */
        fun schedule(context: Context) {
            val request = PeriodicWorkRequestBuilder<AutoUpdateWorker>(15, TimeUnit.MINUTES)
                .setConstraints(
                    Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build()
                )
                .build()
            WorkManager.getInstance(context).enqueueUniquePeriodicWork(
                WORK_NAME,
                ExistingPeriodicWorkPolicy.KEEP,
                request
            )
        }
    }
}
