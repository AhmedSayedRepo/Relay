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
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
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

/** A phone setting that stops Relay syncing in the background, worst first. */
enum class PhoneProblem(@StringRes val title: Int, @StringRes val body: Int) {
    NOTIFICATIONS_OFF(R.string.check_notifications_title, R.string.check_notifications_body),
    SMS_OFF(R.string.check_sms_title, R.string.check_sms_body),
    INSTAPAY_OFF(R.string.check_instapay_title, R.string.check_instapay_body),
    FOLDER_LOST(R.string.check_folder_title, R.string.check_folder_body),
    POWER_SAVE(R.string.check_power_save_title, R.string.check_power_save_body),
    BATTERY_RESTRICTED(R.string.check_battery_title, R.string.check_battery_body),
    BACKGROUND_RESTRICTED(R.string.check_background_title, R.string.check_background_body),
    BACKGROUND_DATA(R.string.check_data_title, R.string.check_data_body),
    INSTALLS_OFF(R.string.check_installs_title, R.string.check_installs_body)
}

/** "Later" on these holds until the next update, not just until the next open. */
private val UNTIL_UPDATE = setOf(PhoneProblem.INSTAPAY_OFF, PhoneProblem.INSTALLS_OFF)

/** What the app's own state says is missing: SMS permission, a lost folder. */
fun statusProblems(status: AgentStatus): List<PhoneProblem> {
    val problems = mutableListOf<PhoneProblem>()
    if (BuildConfig.SMS_CAPTURE && status.localSmsConsent && !status.smsPermissionGranted) {
        problems += PhoneProblem.SMS_OFF
    }
    if (imageBlocker(status) == Blocker.FOLDER_LOST) problems += PhoneProblem.FOLDER_LOST
    return problems
}

/** What is wrong right now; empty when the phone lets Relay run. */
fun phoneProblems(context: Context): List<PhoneProblem> {
    val problems = mutableListOf<PhoneProblem>()
    if (!notificationsAllowed(context)) problems += PhoneProblem.NOTIFICATIONS_OFF
    if (!InstaPayNotificationListener.allowed(context) && BuildConfig.SMS_CAPTURE &&
        !putOffThisVersion(context, PhoneProblem.INSTAPAY_OFF)
    ) {
        problems += PhoneProblem.INSTAPAY_OFF
    }
    val power = context.getSystemService(PowerManager::class.java)
    if (power.isPowerSaveMode) problems += PhoneProblem.POWER_SAVE
    if (!power.isIgnoringBatteryOptimizations(context.packageName)) {
        problems += PhoneProblem.BATTERY_RESTRICTED
    }
    val activity = context.getSystemService(ActivityManager::class.java)
    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P && activity.isBackgroundRestricted) {
        problems += PhoneProblem.BACKGROUND_RESTRICTED
    }
    val network = context.getSystemService(ConnectivityManager::class.java)
    val dataBlocked = ConnectivityManager.RESTRICT_BACKGROUND_STATUS_ENABLED
    if (network.restrictBackgroundStatus == dataBlocked) problems += PhoneProblem.BACKGROUND_DATA
    // Updates install from inside the app: ask before one is waiting.
    if (!context.packageManager.canRequestPackageInstalls() &&
        !putOffThisVersion(context, PhoneProblem.INSTALLS_OFF)
    ) {
        problems += PhoneProblem.INSTALLS_OFF
    }
    return problems
}

private const val PREFS = "relay_phone_check"

// InstaPay access kept its key from 0.9.2, so a "Later" there still holds.
private fun laterKey(problem: PhoneProblem) =
    if (problem == PhoneProblem.INSTAPAY_OFF) "instapay_later_version" else "later_${problem.name}"

/** "Later" was chosen in this version: asked again after the next update. */
private fun putOffThisVersion(context: Context, problem: PhoneProblem): Boolean =
    context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        .getString(laterKey(problem), null) == BuildConfig.VERSION_NAME

private fun putOffUntilUpdate(context: Context, problem: PhoneProblem) {
    context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        .edit { putString(laterKey(problem), BuildConfig.VERSION_NAME) }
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
 * opened again, or until the next update for [UNTIL_UPDATE].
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
    val putOff = {
        if (shown in UNTIL_UPDATE) putOffUntilUpdate(context, shown)
        later = later + shown
    }
    AlertDialog(
        onDismissRequest = putOff,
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
            }) { Text(stringResource(R.string.check_fix)) }
        },
        dismissButton = {
            if (shown == PhoneProblem.INSTAPAY_OFF) {
                // A greyed-out switch needs "Allow restricted settings" here first.
                TextButton(onClick = { fix(context, shown, appInfo = true) }) {
                    Text(stringResource(R.string.check_instapay_app_info))
                }
            }
            TextButton(onClick = putOff) {
                Text(stringResource(R.string.update_later))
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
