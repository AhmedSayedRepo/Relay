@file:Suppress("ktlint:standard:function-naming")

package com.relay.agent.presentation

import android.Manifest
import android.app.ActivityManager
import android.app.NotificationManager
import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.ConnectivityManager
import android.os.Build
import android.os.PowerManager
import android.provider.Settings
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.annotation.StringRes
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.window.DialogProperties
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import androidx.core.content.edit
import androidx.core.net.toUri
import androidx.lifecycle.compose.LifecycleResumeEffect
import com.relay.agent.BuildConfig
import com.relay.agent.R
import com.relay.agent.data.InstaPayNotificationListener
import com.relay.agent.data.KeepConnectedService
import com.relay.agent.domain.AgentStatus
import kotlinx.coroutines.delay

/** A phone setting that stops Relay syncing in the background, worst first. */
enum class PhoneProblem(@StringRes val title: Int, @StringRes val body: Int) {
    NOTIFICATIONS_OFF(R.string.check_notifications_title, R.string.check_notifications_body),
    SMS_OFF(R.string.check_sms_title, R.string.check_sms_body),
    INSTAPAY_OFF(R.string.check_instapay_title, R.string.check_instapay_body),
    INSTAPAY_RECHECK(R.string.check_instapay_recheck_title, R.string.check_instapay_recheck_body),
    INSTAPAY_BATTERY(R.string.check_instapay_battery_title, R.string.check_instapay_battery_body),
    FOLDER_LOST(R.string.check_folder_title, R.string.check_folder_body),
    POWER_SAVE(R.string.check_power_save_title, R.string.check_power_save_body),
    BATTERY_RESTRICTED(R.string.check_battery_title, R.string.check_battery_body),
    BACKGROUND_RESTRICTED(R.string.check_background_title, R.string.check_background_body),
    BACKGROUND_DATA(R.string.check_data_title, R.string.check_data_body),
    INSTALLS_OFF(R.string.check_installs_title, R.string.check_installs_body)
}

/** What the app's own state says is missing: SMS permission, a lost folder. */
fun statusProblems(
    status: AgentStatus,
    smsCapture: Boolean = BuildConfig.SMS_CAPTURE
): List<PhoneProblem> {
    val problems = mutableListOf<PhoneProblem>()
    // Only when the person turned bank SMS on and Android no longer allows
    // it (taken back in Settings): an update keeps granted permissions.
    if (smsCapture && status.localSmsConsent && !status.smsPermissionGranted) {
        problems += PhoneProblem.SMS_OFF
    }
    if (imageBlocker(status) == Blocker.FOLDER_LOST) problems += PhoneProblem.FOLDER_LOST
    return problems
}

/**
 * The phone as Relay sees it now. Every value is read live from Android on
 * each opening, so after an update (silent or not) only what is really
 * missing asks the person: permissions granted before stay granted.
 */
data class PhoneState(
    val notificationsAllowed: Boolean,
    val instaPayAllowed: Boolean,
    /** InstaPay's reader has not connected since this version installed. */
    val instaPayRecheck: Boolean,
    val instaPayAsleep: Boolean,
    val powerSave: Boolean,
    val batteryRestricted: Boolean,
    val backgroundRestricted: Boolean,
    val backgroundDataBlocked: Boolean,
    val installsAllowed: Boolean
)

/** What is wrong in [state]; empty when the phone lets Relay run. */
fun problemsFrom(
    state: PhoneState,
    smsCapture: Boolean = BuildConfig.SMS_CAPTURE
): List<PhoneProblem> {
    val problems = mutableListOf<PhoneProblem>()
    if (!state.notificationsAllowed) problems += PhoneProblem.NOTIFICATIONS_OFF
    // Asked on every opening until allowed: a phone left on an old version
    // must not stay silent about it (Relay also shows it on the portal).
    if (smsCapture) {
        if (!state.instaPayAllowed) {
            problems += PhoneProblem.INSTAPAY_OFF
        } else if (state.instaPayRecheck) {
            problems += PhoneProblem.INSTAPAY_RECHECK
        }
        // A sleeping InstaPay posts no notification for Relay to read.
        if (state.instaPayAsleep) problems += PhoneProblem.INSTAPAY_BATTERY
    }
    if (state.powerSave) problems += PhoneProblem.POWER_SAVE
    if (state.batteryRestricted) problems += PhoneProblem.BATTERY_RESTRICTED
    if (state.backgroundRestricted) problems += PhoneProblem.BACKGROUND_RESTRICTED
    if (state.backgroundDataBlocked) problems += PhoneProblem.BACKGROUND_DATA
    // Updates install themselves from inside the app: needs this once.
    if (!state.installsAllowed) problems += PhoneProblem.INSTALLS_OFF
    return problems
}

/** What is wrong right now; empty when the phone lets Relay run. */
fun phoneProblems(context: Context): List<PhoneProblem> = problemsFrom(phoneState(context))

private fun phoneState(context: Context): PhoneState {
    val power = context.getSystemService(PowerManager::class.java)
    val instaPayAllowed = BuildConfig.SMS_CAPTURE && InstaPayNotificationListener.allowed(context)
    // Android lets Relay see InstaPay's battery setting but not change it.
    val instaPay = if (BuildConfig.SMS_CAPTURE) {
        InstaPayNotificationListener.instaPayPackage(context)
    } else {
        null
    }
    val activity = context.getSystemService(ActivityManager::class.java)
    val network = context.getSystemService(ConnectivityManager::class.java)
    return PhoneState(
        notificationsAllowed = notificationsAllowed(context),
        instaPayAllowed = instaPayAllowed,
        instaPayRecheck = instaPayAllowed && InstaPayRecheck.pending(context),
        instaPayAsleep = instaPay != null && !power.isIgnoringBatteryOptimizations(instaPay),
        powerSave = power.isPowerSaveMode,
        batteryRestricted = !power.isIgnoringBatteryOptimizations(context.packageName),
        backgroundRestricted = Build.VERSION.SDK_INT >= Build.VERSION_CODES.P &&
            activity.isBackgroundRestricted,
        backgroundDataBlocked = network.restrictBackgroundStatus ==
            ConnectivityManager.RESTRICT_BACKGROUND_STATUS_ENABLED,
        installsAllowed = context.packageManager.canRequestPackageInstalls()
    )
}

/**
 * After an update the InstaPay question shows only when the reader has not
 * connected since the update was installed: an update can leave access on
 * but the reader unbound, and nothing then reaches Relay. A reader that
 * connected by itself (UpdateReceiver asks Android to connect it at once)
 * means no question at all.
 */
fun instaPayRecheckNeeded(connectedNow: Boolean?, connectedAt: Long, updatedAt: Long): Boolean =
    !(connectedNow == true && connectedAt >= updatedAt)

/** Done once per version, as soon as the reader connected after the update. */
object InstaPayRecheck {
    private const val PREFS = "relay_instapay_recheck"
    private const val DONE = "done_version"

    fun pending(context: Context): Boolean {
        if (!BuildConfig.SMS_CAPTURE) return false
        val prefs = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        val version = BuildConfig.VERSION_CODE
        if (prefs.getInt(DONE, -1) == version) return false
        val needed = instaPayRecheckNeeded(
            InstaPayNotificationListener.connected(context),
            InstaPayNotificationListener.connectedAt(context),
            updatedAt(context)
        )
        if (!needed) prefs.edit { putInt(DONE, version) }
        return needed
    }

    /** When this version was installed, in epoch milliseconds. */
    private fun updatedAt(context: Context): Long = runCatching {
        val manager = context.packageManager
        val info = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            manager.getPackageInfo(context.packageName, PackageManager.PackageInfoFlags.of(0))
        } else {
            @Suppress("DEPRECATION")
            manager.getPackageInfo(context.packageName, 0)
        }
        info.lastUpdateTime
    }.getOrDefault(0L)
}

/** Notifications on for the app, and the "Relay is connected" channel not muted. */
fun notificationsAllowed(context: Context): Boolean {
    val manager = NotificationManagerCompat.from(context)
    if (!manager.areNotificationsEnabled()) return false
    val channel = context.getSystemService(NotificationManager::class.java)
        .getNotificationChannel(KeepConnectedService.CHANNEL)
    return channel == null || channel.importance != NotificationManager.IMPORTANCE_NONE
}

/**
 * On every return to the app (and so after every update), the first phone
 * setting or permission that would stop Relay, with a button to the exact
 * screen or question that fixes it. "Later" hides that one until the app is
 * opened again; InstaPay's question after an update has no "Later".
 */
@Composable
fun PhoneCheckPrompt(
    status: AgentStatus? = null,
    chooseFolder: () -> Unit = {},
    permissionChanged: () -> Unit = {}
) {
    val context = LocalContext.current
    var phone by remember { mutableStateOf(emptyList<PhoneProblem>()) }
    val problems = (phone + (status?.let(::statusProblems) ?: emptyList()))
        .sortedBy { it.ordinal }
    var later by remember { mutableStateOf(emptySet<PhoneProblem>()) }
    LifecycleResumeEffect(Unit) {
        phone = phoneProblems(context)
        InstaPayNotificationListener.rebind(context)
        onPauseOrDispose {}
    }
    val askNotifications = rememberLauncherForActivityResult(
        ActivityResultContracts.RequestPermission()
    ) { granted ->
        if (granted) KeepConnectedService.start(context) else openNotificationSettings(context)
        phone = phoneProblems(context)
    }
    val askSms = rememberLauncherForActivityResult(
        ActivityResultContracts.RequestMultiplePermissions()
    ) { granted ->
        // Refused for good ("don't ask again"): only App info can turn it on.
        if (granted.values.any { !it }) fix(context, PhoneProblem.SMS_OFF, appInfo = true)
        permissionChanged()
    }
    val shown = problems.firstOrNull { it !in later } ?: return
    val instaPay = shown == PhoneProblem.INSTAPAY_OFF || shown == PhoneProblem.INSTAPAY_RECHECK
    val forced = instaPay && InstaPayRecheck.pending(context)
    if (instaPay) {
        // Closes by itself once the reader connects, back from Settings or not.
        LaunchedEffect(shown) {
            while (true) {
                delay(1_000)
                phone = phoneProblems(context)
            }
        }
    }
    val putOff = { if (!forced) later = later + shown }
    AlertDialog(
        onDismissRequest = putOff,
        properties = DialogProperties(
            dismissOnBackPress = !forced,
            dismissOnClickOutside = !forced
        ),
        title = { Text(stringResource(shown.title)) },
        text = { Text(stringResource(shown.body)) },
        confirmButton = {
            TextButton(onClick = {
                when {
                    shown == PhoneProblem.NOTIFICATIONS_OFF && canAsk(context) ->
                        askNotifications.launch(NOTIFY)
                    shown == PhoneProblem.SMS_OFF -> askSms.launch(SMS)
                    shown == PhoneProblem.FOLDER_LOST -> chooseFolder()
                    else -> fix(context, shown)
                }
            }) {
                Text(
                    stringResource(
                        when (shown) {
                            PhoneProblem.INSTAPAY_OFF -> R.string.check_instapay_turn_on
                            PhoneProblem.INSTAPAY_RECHECK -> R.string.check_instapay_open_access
                            PhoneProblem.INSTAPAY_BATTERY -> R.string.check_instapay_open_battery
                            else -> R.string.check_fix
                        }
                    )
                )
            }
        },
        dismissButton = {
            if (instaPay) {
                // To check InstaPay's own notifications are on.
                TextButton(onClick = { openInstaPayNotifications(context) }) {
                    Text(stringResource(R.string.check_instapay_notifications))
                }
            }
            if (shown == PhoneProblem.INSTAPAY_OFF) {
                // A greyed-out switch needs "Allow restricted settings" here first.
                TextButton(onClick = { fix(context, shown, appInfo = true) }) {
                    Text(stringResource(R.string.check_instapay_app_info))
                }
            }
            if (!forced) {
                TextButton(onClick = putOff) {
                    Text(stringResource(R.string.update_later))
                }
            }
        }
    )
}

// Manifest.permission.POST_NOTIFICATIONS, spelled out: the field is API 33+
// and only used after the version check below.
private const val NOTIFY = "android.permission.POST_NOTIFICATIONS"
private val SMS = arrayOf(Manifest.permission.RECEIVE_SMS, Manifest.permission.READ_SMS)

/** Android 13+ asks for the notification permission in the app itself. */
private fun canAsk(context: Context): Boolean {
    if (Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU) return false
    val state = ContextCompat.checkSelfPermission(context, NOTIFY)
    return state != PackageManager.PERMISSION_GRANTED
}

private fun fix(context: Context, problem: PhoneProblem, appInfo: Boolean = false) {
    val app = "package:${context.packageName}".toUri()
    when (problem) {
        PhoneProblem.NOTIFICATIONS_OFF -> openNotificationSettings(context)
        PhoneProblem.SMS_OFF, PhoneProblem.FOLDER_LOST ->
            open(context, Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, app))
        PhoneProblem.INSTALLS_OFF ->
            open(context, Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, app))
        PhoneProblem.INSTAPAY_RECHECK -> openInstaPayAccess(context)
        PhoneProblem.INSTAPAY_BATTERY -> openInstaPayAppInfo(context)
        PhoneProblem.INSTAPAY_OFF ->
            if (appInfo) {
                open(context, Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, app))
            } else {
                openInstaPayAccess(context)
            }
        PhoneProblem.POWER_SAVE -> open(context, Intent(Settings.ACTION_BATTERY_SAVER_SETTINGS))
        PhoneProblem.BATTERY_RESTRICTED -> askToRunInBackground(context)
        PhoneProblem.BACKGROUND_RESTRICTED ->
            open(context, Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, app))
        PhoneProblem.BACKGROUND_DATA -> open(
            context,
            Intent(Settings.ACTION_IGNORE_BACKGROUND_DATA_RESTRICTIONS_SETTINGS, app)
        )
    }
}

private fun openNotificationSettings(context: Context) {
    open(
        context,
        Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS)
            .putExtra(Settings.EXTRA_APP_PACKAGE, context.packageName)
    )
}

/** The exact settings screen, else the app's own page in Settings. */
private fun open(context: Context, intent: Intent) {
    try {
        context.startActivity(intent)
    } catch (_: ActivityNotFoundException) {
        try {
            context.startActivity(
                Intent(
                    Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                    "package:${context.packageName}".toUri()
                )
            )
        } catch (_: ActivityNotFoundException) {
            Unit
        }
    }
}

/** InstaPay's App info (its Battery setting is there), else the app list. */
fun openInstaPayAppInfo(context: Context) {
    val app = InstaPayNotificationListener.instaPayPackage(context)
    open(
        context,
        if (app == null) {
            Intent(Settings.ACTION_APPLICATION_SETTINGS)
        } else {
            Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, "package:$app".toUri())
        }
    )
}

/** InstaPay's own notification settings, else its App info, else the app list. */
fun openInstaPayNotifications(context: Context) {
    val app = InstaPayNotificationListener.instaPayPackage(context)
    if (app == null) {
        open(context, Intent(Settings.ACTION_APPLICATION_SETTINGS))
        return
    }
    try {
        context.startActivity(
            Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS)
                .putExtra(Settings.EXTRA_APP_PACKAGE, app)
        )
    } catch (_: ActivityNotFoundException) {
        open(context, Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, "package:$app".toUri()))
    }
}

/** Android 11+ opens Relay's own notification-access switch; older, the list. */
fun openInstaPayAccess(context: Context) {
    val list = Intent(Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS)
    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
        val detail = Intent(Settings.ACTION_NOTIFICATION_LISTENER_DETAIL_SETTINGS).putExtra(
            Settings.EXTRA_NOTIFICATION_LISTENER_COMPONENT_NAME,
            InstaPayNotificationListener.component(context).flattenToString()
        )
        try {
            context.startActivity(detail)
            return
        } catch (_: ActivityNotFoundException) {
            Unit // some phones lack the detail screen: fall back to the list
        }
    }
    open(context, list)
}
