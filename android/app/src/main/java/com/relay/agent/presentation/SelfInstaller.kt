package com.relay.agent.presentation

import android.Manifest
import android.annotation.SuppressLint
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.pm.PackageInstaller
import android.content.pm.PackageManager
import android.os.Build
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import androidx.core.content.IntentCompat
import com.relay.agent.R
import java.io.File

/**
 * Installs a downloaded Relay update with Android's PackageInstaller instead
 * of opening the installer screen.
 *
 * Android 12 and later install it with nobody tapping anything: the app
 * updates itself, targets a recent Android and holds
 * UPDATE_PACKAGES_WITHOUT_USER_ACTION. Android 8 to 11 (and phones whose
 * maker turned this off) still need one tap on "Update": shown at once when
 * the app is open, otherwise as a notification.
 */
object SelfInstaller {
    /** The app is on screen: a confirmation, if Android wants one, opens now. */
    @Volatile var foreground = false

    fun install(context: Context, apk: File) {
        val installer = context.packageManager.packageInstaller
        val params = PackageInstaller.SessionParams(
            PackageInstaller.SessionParams.MODE_FULL_INSTALL
        ).apply {
            setAppPackageName(context.packageName)
            setSize(apk.length())
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                setRequireUserAction(PackageInstaller.SessionParams.USER_ACTION_NOT_REQUIRED)
            }
        }
        val id = installer.createSession(params)
        try {
            installer.openSession(id).use { session ->
                apk.inputStream().use { input ->
                    session.openWrite("relay.apk", 0, apk.length()).use { output ->
                        input.copyTo(output, 64 * 1024)
                        session.fsync(output)
                    }
                }
                val result = PendingIntent.getBroadcast(
                    context,
                    id,
                    Intent(context, InstallResultReceiver::class.java)
                        .setPackage(context.packageName),
                    resultFlags()
                )
                session.commit(result.intentSender)
            }
        } catch (error: Exception) {
            runCatching { installer.abandonSession(id) }
            throw error
        }
    }

    // Mutable: Android adds the result (and any confirmation) to it. The flag
    // is a plain number that Android 8-11 ignore (they are mutable anyway).
    @SuppressLint("InlinedApi")
    private fun resultFlags() = PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_MUTABLE

    internal const val CHANNEL = "relay_updates"
    internal const val CONFIRM_ID = 4109
}

/** Android's answer to an install: done, failed, or "ask the person". */
class InstallResultReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val status = intent.getIntExtra(
            PackageInstaller.EXTRA_STATUS,
            PackageInstaller.STATUS_FAILURE
        )
        if (status != PackageInstaller.STATUS_PENDING_USER_ACTION) {
            // Success restarts the app (UpdateReceiver); a failure is retried
            // by the next background check, an hour later at the earliest.
            return
        }
        val confirm = IntentCompat.getParcelableExtra(
            intent,
            Intent.EXTRA_INTENT,
            Intent::class.java
        ) ?: return
        confirm.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        if (SelfInstaller.foreground) {
            try {
                context.startActivity(confirm)
                return
            } catch (_: RuntimeException) {
                Unit // fall back to the notification
            }
        }
        notifyConfirm(context, confirm)
    }

    private fun notifyConfirm(context: Context, confirm: Intent) {
        val manager = NotificationManagerCompat.from(context)
        val allowed = Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU ||
            ContextCompat.checkSelfPermission(context, Manifest.permission.POST_NOTIFICATIONS) ==
            PackageManager.PERMISSION_GRANTED
        if (!allowed || !manager.areNotificationsEnabled()) return
        context.getSystemService(NotificationManager::class.java)?.createNotificationChannel(
            NotificationChannel(
                SelfInstaller.CHANNEL,
                context.getString(R.string.update_channel),
                NotificationManager.IMPORTANCE_HIGH
            )
        )
        val pending = PendingIntent.getActivity(
            context,
            0,
            confirm,
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT
        )
        val notification = NotificationCompat.Builder(context, SelfInstaller.CHANNEL)
            .setSmallIcon(R.mipmap.ic_launcher)
            .setContentTitle(context.getString(R.string.update_ready_title))
            .setContentText(context.getString(R.string.update_ready_tap))
            .setContentIntent(pending)
            .setAutoCancel(true)
            .build()
        try {
            manager.notify(SelfInstaller.CONFIRM_ID, notification)
        } catch (_: SecurityException) {
            Unit
        }
    }
}
