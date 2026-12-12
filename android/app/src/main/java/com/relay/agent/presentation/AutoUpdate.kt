package com.relay.agent.presentation

import android.content.Context
import androidx.core.content.edit
import com.relay.agent.BuildConfig
import java.io.File
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.Request

/** The app version the Relay server announces; null while it waits. */
fun announcedVersion(body: String): String? = runCatching {
    Json.parseToJsonElement(body).jsonObject["version"]?.jsonPrimitive?.contentOrNull
}.getOrNull()?.takeIf { it.matches(Regex("""\d{1,4}\.\d{1,4}\.\d{1,4}""")) }

/**
 * Whether to update in the background now: the server announced a newer
 * version, and the last try at that same version (download or install that
 * did not finish) is at least [AUTO_RETRY_MS] old.
 */
fun dueForUpdate(
    current: String,
    announced: String?,
    triedVersion: String?,
    triedAt: Long,
    now: Long
): Boolean {
    if (announced == null || !isNewer(current, announced)) return false
    if (triedVersion != announced) return true
    return now < triedAt || now - triedAt >= AUTO_RETRY_MS
}

const val AUTO_RETRY_MS = 60 * 60 * 1000L

/**
 * Updates the app with nobody opening it: every check-in (about every 15
 * minutes, from the keep-connected loop and the sync job) asks the Relay
 * server which version to run. A few minutes after a deploy the server names
 * the new one; the app then takes its own file from Relay's release page,
 * downloads it and installs it (silently on Android 12+, see SelfInstaller).
 */
object AutoUpdate {
    /** One download at a time, whether started here or by the open app. */
    private val busy = Mutex()

    suspend fun runIfDue(context: Context) {
        if (!context.packageManager.canRequestPackageInstalls()) return
        if (!busy.tryLock()) return
        try {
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
            // The phone's own file may not be on the release page yet (the
            // build runs after the deploy): nothing tried, ask again later.
            val release = latestRelease().getOrNull() ?: return
            if (!isNewer(BuildConfig.VERSION_NAME, release.version)) return
            prefs.edit {
                putString(TRIED_VERSION, announced)
                putLong(TRIED_AT, System.currentTimeMillis())
            }
            val apk = download(context, release) { _, _ -> } ?: return
            withContext(Dispatchers.IO) { SelfInstaller.install(context, apk) }
        } finally {
            busy.unlock()
        }
    }

    /** The open app's update: waits for a background one already running. */
    suspend fun downloadAndInstall(
        context: Context,
        release: AppRelease,
        progress: (Long, Long) -> Unit
    ): File? = busy.withLock {
        val apk = download(context, release, progress) ?: return@withLock null
        withContext(Dispatchers.IO) { SelfInstaller.install(context, apk) }
        apk
    }

    private suspend fun announced(): String? = withContext(Dispatchers.IO) {
        runCatching {
            val url = BuildConfig.RELAY_BASE_URL.toHttpUrl().newBuilder()
                .addPathSegments("api/v1/app-update").build()
            updateHttp.newCall(Request.Builder().url(url).get().build()).execute().use {
                if (it.isSuccessful) announcedVersion(it.body?.string().orEmpty()) else null
            }
        }.getOrNull()
    }

    private const val PREFS = "relay_auto_update"
    private const val TRIED_VERSION = "tried_version"
    private const val TRIED_AT = "tried_at"
}
