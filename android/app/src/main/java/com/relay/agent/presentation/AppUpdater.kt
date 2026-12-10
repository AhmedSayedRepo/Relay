@file:Suppress("ktlint:standard:function-naming")

package com.relay.agent.presentation

import android.content.Context
import android.content.Intent
import android.os.SystemClock
import android.provider.Settings
import androidx.compose.foundation.Image
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalLayoutDirection
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.LayoutDirection
import androidx.compose.ui.unit.dp
import androidx.core.content.FileProvider
import androidx.core.graphics.drawable.toBitmap
import androidx.core.net.toUri
import androidx.lifecycle.compose.LifecycleResumeEffect
import com.relay.agent.BuildConfig
import com.relay.agent.R
import java.io.File
import java.util.Locale
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import okhttp3.OkHttpClient
import okhttp3.Request

// Recent releases, not only the latest: a release made without the bank app
// has no Relay Bank SMS file, and that app must still find its newest one.
private const val RECENT_RELEASES =
    "https://api.github.com/repos/AhmedSayedRepo/relay-releases/releases?per_page=15"

private const val RELEASE_DOWNLOADS =
    "https://github.com/AhmedSayedRepo/relay-releases/releases/download/"

data class AppRelease(val version: String, val downloadUrl: String)

/** True when [latest] (e.g. "0.6.3") is a newer x.y.z than [current]. */
fun isNewer(current: String, latest: String): Boolean {
    fun parts(value: String): List<Int> {
        val pieces = value.trim().removePrefix("v").split(".", "-").take(3)
        val numbers = pieces.map { it.toIntOrNull() ?: 0 }
        return numbers + List(3 - numbers.size) { 0 }
    }
    val a = parts(current)
    val b = parts(latest)
    for (index in 0 until 3) {
        if (b[index] != a[index]) return b[index] > a[index]
    }
    return false
}

/** This build's file in a release: each app updates only to its own kind. */
fun updateAssetName(smsCapture: Boolean): String =
    if (smsCapture) "relay-bank-sms.apk" else "relay-receipts.apk"

fun parseRelease(body: String, assetName: String): AppRelease? {
    val root = Json.parseToJsonElement(body).jsonObject
    val tag = root["tag_name"]?.jsonPrimitive?.contentOrNull ?: return null
    val version = tag.substring(tag.indexOfFirst { it.isDigit() }.coerceAtLeast(0))
    val asset = root["assets"]?.jsonArray
        ?.map { it.jsonObject }
        ?.firstOrNull { it["name"]?.jsonPrimitive?.contentOrNull == assetName }
        ?: return null
    val url = asset["browser_download_url"]?.jsonPrimitive?.contentOrNull
    // Only ever download from Relay's own release page.
    val trusted = url != null && url.startsWith(RELEASE_DOWNLOADS)
    return if (url != null && trusted) AppRelease(version, url) else null
}

/** The newest release in [body] (a list of releases) that has [assetName]. */
fun newestRelease(body: String, assetName: String): AppRelease? =
    Json.parseToJsonElement(body).jsonArray
        .mapNotNull { runCatching { parseRelease(it.toString(), assetName) }.getOrNull() }
        .fold(null as AppRelease?) { best, next ->
            if (best == null || isNewer(best.version, next.version)) next else best
        }

// Every call has a limit, never left hanging: the check gives up after 30
// seconds in all; the download may take minutes on a slow line but fails if
// no data comes for 30 seconds, and stops after 10 minutes in all. Both run
// only while the app is open, and neither holds anything the app's bank SMS
// or receipt sending waits for.
private val http = OkHttpClient.Builder()
    .connectTimeout(15, TimeUnit.SECONDS)
    .readTimeout(20, TimeUnit.SECONDS)
    .callTimeout(30, TimeUnit.SECONDS)
    .build()
private val downloads = http.newBuilder()
    .readTimeout(30, TimeUnit.SECONDS)
    .callTimeout(10, TimeUnit.MINUTES)
    .build()

/** The newest release for this app, null when none has it; a failure when
 *  the update server could not be reached. */
private suspend fun latestRelease(): Result<AppRelease?> = withContext(Dispatchers.IO) {
    runCatching {
        val request = Request.Builder()
            .url(RECENT_RELEASES)
            .header("Accept", "application/vnd.github+json")
            .build()
        http.newCall(request).execute().use { response ->
            check(response.isSuccessful) { "HTTP ${response.code}" }
            val body = response.body?.string().orEmpty()
            newestRelease(body, updateAssetName(BuildConfig.SMS_CAPTURE))
        }
    }
}

private suspend fun download(
    context: Context,
    release: AppRelease,
    progress: (Long, Long) -> Unit
): File? = withContext(Dispatchers.IO) {
    runCatching {
        val folder = File(context.cacheDir, "updates").apply { mkdirs() }
        val target = File(folder, "relay-update.apk")
        val request = Request.Builder().url(release.downloadUrl).build()
        downloads.newCall(request).execute().use { response ->
            val body = response.body
            if (!response.isSuccessful || body == null) return@use null
            val total = body.contentLength().takeIf { it > 0 } ?: -1L
            body.byteStream().use { input ->
                target.outputStream().use { output ->
                    val buffer = ByteArray(64 * 1024)
                    var done = 0L
                    while (true) {
                        ensureActive() // Cancel stops the download
                        val read = input.read(buffer)
                        if (read < 0) break
                        output.write(buffer, 0, read)
                        done += read
                        progress(done, total)
                    }
                }
            }
            target
        }
    }.getOrNull()
}

private fun canInstall(context: Context): Boolean =
    context.packageManager.canRequestPackageInstalls()

private fun install(context: Context, apk: File) {
    val uri = FileProvider.getUriForFile(context, "${context.packageName}.updates", apk)
    val intent = Intent(Intent.ACTION_VIEW)
        .setDataAndType(uri, "application/vnd.android.package-archive")
        .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK)
    context.startActivity(intent)
}

/**
 * On launch, checks for a newer Relay of this kind. If there is one, asks to
 * update, downloads it and opens Android's installer (Android always asks the
 * person to tap Install for apps from outside Play). The old version closes
 * during the install; a notification then opens the new one.
 */
@Composable
fun UpdatePrompt(currentVersion: String, onShowing: (Boolean) -> Unit = {}) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    var release by remember { mutableStateOf<AppRelease?>(null) }
    var state by remember { mutableStateOf<UpdateState>(UpdateState.Ready) }
    var job by remember { mutableStateOf<Job?>(null) }
    var dismissed by remember { mutableStateOf(false) }
    var checkFailed by remember { mutableStateOf(false) }
    var noInternet by remember { mutableStateOf(false) }
    var attempt by remember { mutableIntStateOf(0) }
    // Back from the background (the app was not closed), check again at most
    // this often, so a new version shows without swiping the app away; such a
    // check says nothing when offline.
    var checkedAt by remember { mutableLongStateOf(SystemClock.elapsedRealtime()) }
    var quiet by remember { mutableStateOf(false) }
    LaunchedEffect(currentVersion, attempt) {
        checkFailed = false
        checkedAt = SystemClock.elapsedRealtime()
        var result = latestRelease()
        if (result.isFailure) {
            delay(RETRY_DELAY_MS) // one quiet retry before telling anyone
            result = latestRelease()
        }
        result
            .onSuccess { latest ->
                latest?.takeIf { isNewer(currentVersion, it.version) }?.let {
                    release = it
                    dismissed = false
                }
            }
            .onFailure {
                noInternet = offline(it)
                if (!quiet) checkFailed = true
            }
    }
    LifecycleResumeEffect(Unit) {
        val idle = state == UpdateState.Ready && !(checkFailed && !dismissed)
        if (idle && SystemClock.elapsedRealtime() - checkedAt >= AGAIN_MS) {
            quiet = true
            attempt += 1
        }
        onPauseOrDispose {}
    }
    val found = release
    val showing = !dismissed && (found != null || checkFailed)
    LaunchedEffect(showing) { onShowing(showing) }
    if (found == null) {
        if (checkFailed && !dismissed) {
            CheckFailed(
                noInternet = noInternet,
                retry = {
                    quiet = false
                    attempt += 1
                },
                later = { dismissed = true }
            )
        }
        return
    }
    if (dismissed) return
    UpdateDialog(
        appName = stringResource(R.string.app_name),
        found = found,
        currentVersion = currentVersion,
        state = state,
        canInstall = canInstall(context),
        update = {
            if (!canInstall(context)) {
                context.startActivity(
                    Intent(
                        Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                        "package:${context.packageName}".toUri()
                    )
                )
            } else {
                state = UpdateState.Downloading(0L, -1L)
                job = scope.launch {
                    val apk = download(context, found) { done, total ->
                        state = UpdateState.Downloading(done, total)
                    }
                    if (apk == null) {
                        state = UpdateState.Failed
                    } else {
                        state = UpdateState.Installing
                        install(context, apk)
                    }
                }
            }
        },
        cancel = {
            job?.cancel()
            state = UpdateState.Ready
        },
        later = { dismissed = true }
    )
}

/** Where an update stands: offered, downloading (bytes so far, total or -1),
 *  handed to the installer, or failed. */
sealed interface UpdateState {
    data object Ready : UpdateState
    data class Downloading(val done: Long, val total: Long) : UpdateState
    data object Installing : UpdateState
    data object Failed : UpdateState
}

/** One update window for every Relay app: its icon and name, the old and new
 *  version side by side, then the download (percent and megabytes) and
 *  "Opening the installer". Problems sit in a tinted box, not as plain text. */
@Composable
private fun UpdateDialog(
    appName: String,
    found: AppRelease,
    currentVersion: String,
    state: UpdateState,
    canInstall: Boolean,
    update: () -> Unit,
    cancel: () -> Unit,
    later: () -> Unit
) {
    val context = LocalContext.current
    val busy = state is UpdateState.Downloading || state is UpdateState.Installing
    val icon = remember {
        context.applicationInfo.loadIcon(context.packageManager).toBitmap().asImageBitmap()
    }
    AlertDialog(
        onDismissRequest = { if (!busy) later() },
        icon = {
            Image(
                icon,
                contentDescription = null,
                modifier = Modifier.size(64.dp).clip(RoundedCornerShape(16.dp))
            )
        },
        title = {
            Column(horizontalAlignment = Alignment.CenterHorizontally) {
                Text(stringResource(R.string.update_title), textAlign = TextAlign.Center)
                Text(
                    appName,
                    style = MaterialTheme.typography.bodyMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant
                )
            }
        },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(16.dp)) {
                VersionRow(currentVersion.substringBefore("-"), found.version)
                when (state) {
                    is UpdateState.Downloading -> DownloadProgress(state)
                    UpdateState.Installing -> Column(
                        verticalArrangement = Arrangement.spacedBy(8.dp)
                    ) {
                        LinearProgressIndicator(
                            Modifier.fillMaxWidth().height(8.dp).clip(RoundedCornerShape(4.dp))
                        )
                        Text(
                            stringResource(R.string.update_installing),
                            style = MaterialTheme.typography.bodyMedium
                        )
                    }
                    UpdateState.Failed -> Notice(
                        stringResource(R.string.update_failed),
                        MaterialTheme.colorScheme.errorContainer,
                        MaterialTheme.colorScheme.onErrorContainer
                    )
                    UpdateState.Ready -> if (!canInstall) {
                        Notice(
                            stringResource(R.string.update_allow_installs),
                            MaterialTheme.colorScheme.secondaryContainer,
                            MaterialTheme.colorScheme.onSecondaryContainer
                        )
                    } else {
                        Text(
                            stringResource(R.string.update_body_short),
                            style = MaterialTheme.typography.bodyMedium,
                            color = MaterialTheme.colorScheme.onSurfaceVariant
                        )
                    }
                }
            }
        },
        confirmButton = {
            if (state !is UpdateState.Installing) {
                Button(enabled = !busy, onClick = update) {
                    Text(
                        stringResource(
                            when {
                                state == UpdateState.Failed -> R.string.update_retry
                                !canInstall -> R.string.update_allow_button
                                else -> R.string.update_now
                            }
                        )
                    )
                }
            }
        },
        dismissButton = {
            when (state) {
                is UpdateState.Downloading -> TextButton(onClick = cancel) {
                    Text(stringResource(R.string.update_cancel))
                }
                UpdateState.Installing -> Unit
                else -> TextButton(onClick = later) {
                    Text(stringResource(R.string.update_later))
                }
            }
        }
    )
}

/** "0.9.1 → 0.9.2": the version on the phone, then the new one, in a band. */
@Composable
private fun VersionRow(current: String, next: String) {
    Surface(
        shape = RoundedCornerShape(12.dp),
        color = MaterialTheme.colorScheme.surfaceVariant,
        modifier = Modifier.fillMaxWidth()
    ) {
        Row(
            horizontalArrangement = Arrangement.SpaceEvenly,
            verticalAlignment = Alignment.CenterVertically,
            modifier = Modifier.padding(vertical = 12.dp, horizontal = 8.dp)
        ) {
            VersionLabel(stringResource(R.string.update_version_now), current, false)
            // Points from the old version to the new one in both directions.
            Text(
                if (LocalLayoutDirection.current == LayoutDirection.Rtl) "←" else "→",
                style = MaterialTheme.typography.titleLarge,
                color = MaterialTheme.colorScheme.onSurfaceVariant
            )
            VersionLabel(stringResource(R.string.update_version_new), next, true)
        }
    }
}

@Composable
private fun VersionLabel(label: String, version: String, new: Boolean) {
    val tint = if (new) {
        MaterialTheme.colorScheme.primary
    } else {
        MaterialTheme.colorScheme.onSurfaceVariant
    }
    Column(horizontalAlignment = Alignment.CenterHorizontally) {
        Text(
            label,
            style = MaterialTheme.typography.labelMedium,
            color = MaterialTheme.colorScheme.onSurfaceVariant
        )
        Text(
            version,
            style = MaterialTheme.typography.titleMedium,
            fontWeight = if (new) FontWeight.Bold else FontWeight.Normal,
            color = tint
        )
    }
}

/** The download: a thick bar, the percent large, the megabytes beside it. */
@Composable
private fun DownloadProgress(state: UpdateState.Downloading) {
    val fraction = if (state.total > 0) state.done.toFloat() / state.total else 0f
    val bar = Modifier.fillMaxWidth().height(8.dp).clip(RoundedCornerShape(4.dp))
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        if (state.total > 0) {
            LinearProgressIndicator(progress = { fraction }, modifier = bar)
        } else {
            LinearProgressIndicator(bar)
        }
        Row(
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically,
            modifier = Modifier.fillMaxWidth()
        ) {
            Text(
                if (state.total > 0) "${(fraction * 100).toInt()}%" else "…",
                style = MaterialTheme.typography.titleLarge,
                fontWeight = FontWeight.Bold
            )
            Text(
                stringResource(
                    R.string.update_megabytes,
                    megabytes(state.done),
                    megabytes(maxOf(state.total, state.done))
                ),
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant
            )
        }
    }
}

@Composable
private fun Notice(text: String, background: Color, content: Color) {
    Surface(shape = RoundedCornerShape(12.dp), color = background, contentColor = content) {
        Text(
            text,
            style = MaterialTheme.typography.bodyMedium,
            modifier = Modifier.fillMaxWidth().padding(12.dp)
        )
    }
}

private fun megabytes(bytes: Long): String =
    String.format(Locale.getDefault(), "%.1f", bytes / 1_048_576.0)

private const val RETRY_DELAY_MS = 5_000L

/** The phone had no working internet (no network, no DNS, no answer). */
private fun offline(error: Throwable): Boolean = generateSequence(error) { it.cause }.any {
    it is java.net.UnknownHostException ||
        it is java.net.ConnectException ||
        it is java.net.NoRouteToHostException ||
        it is java.net.SocketTimeoutException
}

private const val AGAIN_MS = 10 * 60 * 1000L

/** The update check could not reach the server: say so instead of staying
 *  silent, since a missed update can leave a phone unable to sync. */
@Composable
private fun CheckFailed(noInternet: Boolean, retry: () -> Unit, later: () -> Unit) {
    // No internet at all says so; "couldn't check" is for a server problem.
    val title = if (noInternet) R.string.no_internet_title else R.string.update_check_failed_title
    val body = if (noInternet) R.string.no_internet_body else R.string.update_check_failed_body
    AlertDialog(
        onDismissRequest = later,
        title = { Text(stringResource(title)) },
        text = { Text(stringResource(body)) },
        confirmButton = {
            TextButton(onClick = retry) { Text(stringResource(R.string.update_retry)) }
        },
        dismissButton = {
            TextButton(onClick = later) { Text(stringResource(R.string.update_later)) }
        }
    )
}
