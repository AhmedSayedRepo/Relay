package com.relay.operator

import android.app.Activity
import android.content.ActivityNotFoundException
import android.content.Intent
import android.content.res.ColorStateList
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.os.SystemClock
import android.provider.Settings
import android.view.Gravity
import android.view.View
import android.widget.LinearLayout
import android.widget.ProgressBar
import android.widget.TextView
import androidx.core.content.FileProvider
import androidx.core.net.toUri
import java.io.File
import java.lang.ref.WeakReference
import java.net.ConnectException
import java.net.HttpURLConnection
import java.net.NoRouteToHostException
import java.net.SocketTimeoutException
import java.net.URL
import java.net.UnknownHostException
import java.util.Locale
import org.json.JSONArray

// Recent releases, not just the latest: a release may leave Relay Operator out.
private const val RECENT =
    "https://api.github.com/repos/AhmedSayedRepo/relay-releases/releases?per_page=15"
private const val DOWNLOADS =
    "https://github.com/AhmedSayedRepo/relay-releases/releases/download/"
private const val ASSET = "relay-operator.apk"

/** "0.6.10" > "0.6.9"; anything unreadable is never newer. */
internal fun isNewer(latest: String, current: String): Boolean {
    fun parts(value: String) = value.substringBefore('-').split('.').map { it.toIntOrNull() }
    val a = parts(latest)
    val b = parts(current)
    if (a.size != 3 || b.size != 3 || a.any { it == null } || b.any { it == null }) return false
    for (index in 0..2) {
        if (a[index] != b[index]) return a[index]!! > b[index]!!
    }
    return false
}

private data class Release(val version: String, val url: String)

/**
 * Once per start, the same way as the other Relay apps: when a newer release
 * has a Relay Operator file, offer it, download it inside the app with its
 * progress, then hand it to Android's installer. Says so when the update
 * server can't be reached, instead of staying silent.
 */
object UpdateCheck {
    // Every time the app comes to the front (opened again from the home
    // screen while it was still in the background, too), not only when it
    // starts: a new version shows at once, without swiping the app away.
    // This only stops the start-up check and the first resume both asking.
    private const val AGAIN_MS = 30 * 1000L
    private var checkedAt = 0L
    private var laterVersion: String? = null

    // One window from these checks at a time. A window left behind by a
    // closed screen no longer counts (it kept every later check silent until
    // the app was swiped away).
    // Weak: the window belongs to a screen, which must not be kept alive.
    private var window: WeakReference<RelayDialog>? = null
    private val showing: Boolean
        get() = window?.get()?.dialog?.isShowing == true

    fun run(activity: Activity, quiet: Boolean = false) {
        if (showing) return
        checkedAt = SystemClock.elapsedRealtime()
        Thread {
            val result = runCatching { newest() }
            activity.runOnUiThread {
                if (activity.isFinishing || activity.isDestroyed || showing) return@runOnUiThread
                result
                    .onSuccess { release ->
                        when {
                            // "Later" holds while the app stays open in the
                            // background; a new version, or a fresh start, asks.
                            release != null && quiet && release.version == laterVersion -> Unit
                            release != null -> offer(activity, release)
                            !quiet -> askInstalls(activity)
                        }
                    }
                    // No internet: the app's own "no internet" screen says so
                    // (not "couldn't check for updates"), and the check runs
                    // again once the page loads. A quiet check says nothing.
                    .onFailure { error ->
                        if (offline(error)) {
                            checkedAt = 0L
                        } else if (!quiet) {
                            checkFailed(activity)
                        }
                    }
            }
        }.start()
    }

    /** The phone had no working internet (no network, no DNS, no answer). */
    private fun offline(error: Throwable): Boolean = generateSequence(error) { it.cause }
        .any {
            it is UnknownHostException ||
                it is ConnectException ||
                it is NoRouteToHostException ||
                it is SocketTimeoutException
        }

    /** On returning to the app: check again if the last check is old. */
    fun runAgain(activity: Activity) {
        if (SystemClock.elapsedRealtime() - checkedAt >= AGAIN_MS) run(activity, quiet = true)
    }

    private fun shown(shownWindow: RelayDialog) {
        window = WeakReference(shownWindow)
        shownWindow.dialog.setOnDismissListener {
            if (window?.get() === shownWindow) window = null
        }
    }

    private fun newest(): Release? {
        val connection = URL(RECENT).openConnection() as HttpURLConnection
        connection.connectTimeout = 8000
        connection.readTimeout = 8000
        connection.setRequestProperty("Accept", "application/vnd.github+json")
        val body = try {
            check(connection.responseCode in 200..299) { "HTTP ${connection.responseCode}" }
            connection.inputStream.bufferedReader().use { it.readText() }
        } finally {
            connection.disconnect()
        }
        val releases = JSONArray(body)
        var best: Release? = null
        for (index in 0 until releases.length()) {
            val release = releases.getJSONObject(index)
            val tag = release.optString("tag_name")
            if (!tag.startsWith("agent-v")) continue
            val version = tag.removePrefix("agent-v").substringBefore('-')
            val assets = release.optJSONArray("assets") ?: continue
            val url = (0 until assets.length())
                .map { assets.getJSONObject(it) }
                .firstOrNull { it.optString("name") == ASSET }
                ?.optString("browser_download_url")
                ?.takeIf { it.startsWith(DOWNLOADS) } ?: continue
            if (best == null || isNewer(version, best.version)) best = Release(version, url)
        }
        return best?.takeIf { isNewer(it.version, BuildConfig.VERSION_NAME) }
    }

    private fun checkFailed(activity: Activity) {
        RelayDialog.show(
            activity,
            icon = appIcon(activity),
            title = activity.getString(R.string.update_check_failed_title),
            body = activity.getString(R.string.update_check_failed_body),
            primary = activity.getString(R.string.retry),
            secondary = activity.getString(R.string.update_later),
            onPrimary = {
                it.dismiss()
                window = null // the dismiss listener runs later
                run(activity)
            }
        ).also { shown(it) }
    }

    private fun appIcon(activity: Activity) =
        activity.applicationInfo.loadIcon(activity.packageManager)

    /** "Later" on the install question, for this launch only. */
    private var installsLater = false

    /**
     * No update waiting and Android won't let Relay Operator install one: ask
     * now, so the next update installs in one tap. "Later" holds until the
     * app is next launched.
     */
    private fun askInstalls(activity: Activity) {
        if (activity.packageManager.canRequestPackageInstalls()) return
        if (installsLater) return
        RelayDialog.show(
            activity,
            icon = appIcon(activity),
            title = activity.getString(R.string.installs_title),
            body = activity.getString(R.string.installs_body),
            primary = activity.getString(R.string.installs_allow),
            secondary = activity.getString(R.string.update_later),
            onPrimary = {
                it.dismiss()
                openInstallSettings(activity)
            },
            onSecondary = {
                installsLater = true
                it.dismiss()
            }
        ).also { shown(it) }
    }

    private fun openInstallSettings(activity: Activity) = open(
        activity,
        Intent(
            Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
            "package:${activity.packageName}".toUri()
        )
    )

    private fun offer(activity: Activity, release: Release) {
        val density = activity.resources.displayMetrics.density
        fun dp(value: Int) = (value * density).toInt()
        // "0.9.1  →  0.9.2" in a soft band: what's on the phone, then the new one.
        val versions = TextView(activity).apply {
            text = activity.getString(
                R.string.update_versions,
                BuildConfig.VERSION_NAME.substringBefore('-'),
                release.version
            )
            textSize = 17f
            setTypeface(typeface, Typeface.BOLD)
            setTextColor(0xFF0F3B40.toInt())
            gravity = Gravity.CENTER
            setPadding(0, dp(12), 0, dp(12))
            background = GradientDrawable().apply {
                setColor(0xFFE3ECEA.toInt())
                cornerRadius = dp(12).toFloat()
            }
        }
        val bar = ProgressBar(activity, null, android.R.attr.progressBarStyleHorizontal).apply {
            max = 100
            visibility = View.GONE
            progressTintList = ColorStateList.valueOf(0xFF0F3B40.toInt())
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                dp(10)
            ).apply { topMargin = dp(16) }
        }
        val status = TextView(activity).apply {
            textSize = 14f
            setTextColor(0xFF56676A.toInt())
            gravity = Gravity.CENTER
            visibility = View.GONE
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply { topMargin = dp(8) }
        }
        val extra = LinearLayout(activity).apply {
            orientation = LinearLayout.VERTICAL
            addView(versions)
            addView(bar)
            addView(status)
        }
        var cancelled = false
        var downloading = false
        fun say(text: Int, error: Boolean = false) {
            status.visibility = View.VISIBLE
            status.setText(text)
            status.setTextColor(if (error) 0xFFA83E32.toInt() else 0xFF56676A.toInt())
        }
        RelayDialog.show(
            activity,
            icon = appIcon(activity),
            title = activity.getString(R.string.update_title),
            body = activity.getString(R.string.update_body_short),
            primary = activity.getString(R.string.update_now),
            secondary = activity.getString(R.string.update_later),
            extra = extra,
            cancelable = false,
            onSecondary = {
                if (!downloading) laterVersion = release.version
                cancelled = true
                it.dismiss()
            },
            onPrimary = { window ->
                if (downloading) return@show
                if (!activity.packageManager.canRequestPackageInstalls()) {
                    say(R.string.update_allow_installs)
                    openInstallSettings(activity)
                    return@show
                }
                downloading = true
                window.primary.isEnabled = false
                window.primary.alpha = 0.5f
                window.secondary?.setText(R.string.update_cancel)
                bar.visibility = View.VISIBLE
                bar.isIndeterminate = true
                status.visibility = View.VISIBLE
                Thread {
                    val apk = runCatching {
                        download(activity, release) { done, total ->
                            activity.runOnUiThread {
                                if (total > 0) {
                                    bar.isIndeterminate = false
                                    bar.progress = (done * 100 / total).toInt()
                                }
                                status.setTextColor(0xFF56676A.toInt())
                                status.text = activity.getString(
                                    R.string.update_downloading,
                                    if (total > 0) (done * 100 / total).toInt() else 0,
                                    megabytes(done),
                                    megabytes(total.coerceAtLeast(done))
                                )
                            }
                            !cancelled
                        }
                    }.getOrNull()
                    activity.runOnUiThread {
                        if (cancelled || activity.isFinishing) return@runOnUiThread
                        downloading = false
                        if (apk == null) {
                            say(R.string.update_failed, error = true)
                            bar.visibility = View.GONE
                            window.primary.isEnabled = true
                            window.primary.alpha = 1f
                            window.primary.setText(R.string.retry)
                            window.secondary?.setText(R.string.update_later)
                            return@runOnUiThread
                        }
                        say(R.string.update_installing)
                        bar.isIndeterminate = true
                        install(activity, apk)
                        window.dismiss()
                    }
                }.start()
            }
        ).also { shown(it) }
    }

    private fun megabytes(bytes: Long): String =
        String.format(Locale.getDefault(), "%.1f", bytes / 1_048_576.0)

    /** Saves the APK; [progress] returns false to stop. Null when it didn't finish. */
    private fun download(
        activity: Activity,
        release: Release,
        progress: (Long, Long) -> Boolean
    ): File? {
        val folder = File(activity.cacheDir, "updates").apply { mkdirs() }
        val target = File(folder, "relay-operator-update.apk")
        val connection = URL(release.url).openConnection() as HttpURLConnection
        connection.connectTimeout = 15000
        connection.readTimeout = 30000
        try {
            if (connection.responseCode !in 200..299) return null
            val total = connection.contentLengthLong
            var done = 0L
            connection.inputStream.use { input ->
                target.outputStream().use { output ->
                    val buffer = ByteArray(64 * 1024)
                    while (true) {
                        val read = input.read(buffer)
                        if (read < 0) break
                        output.write(buffer, 0, read)
                        done += read
                        if (!progress(done, total)) return null
                    }
                }
            }
            return target.takeIf { total <= 0 || done == total }
        } finally {
            connection.disconnect()
        }
    }

    private fun install(activity: Activity, apk: File) {
        val uri = FileProvider.getUriForFile(activity, "${activity.packageName}.updates", apk)
        open(
            activity,
            Intent(Intent.ACTION_VIEW)
                .setDataAndType(uri, "application/vnd.android.package-archive")
                .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK)
        )
    }

    private fun open(activity: Activity, intent: Intent) {
        try {
            activity.startActivity(intent)
        } catch (_: ActivityNotFoundException) {
            Unit
        }
    }
}
