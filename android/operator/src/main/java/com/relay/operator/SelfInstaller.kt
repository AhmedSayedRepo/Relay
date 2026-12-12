package com.relay.operator

import android.annotation.SuppressLint
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.pm.PackageInstaller
import android.os.Build
import androidx.core.content.IntentCompat
import java.io.File

/**
 * Installs a downloaded Relay Operator update with Android's PackageInstaller
 * instead of opening the installer screen. Android 12 and later install it
 * with nobody tapping anything (the app updates itself and holds
 * UPDATE_PACKAGES_WITHOUT_USER_ACTION); Android 8 to 11 still show their one
 * "Update" question, while the app is open.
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
                    session.openWrite("relay-operator.apk", 0, apk.length()).use { output ->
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
}

/** Android's answer to an install: only "ask the person" needs anything. */
class InstallResultReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val status = intent.getIntExtra(
            PackageInstaller.EXTRA_STATUS,
            PackageInstaller.STATUS_FAILURE
        )
        if (status != PackageInstaller.STATUS_PENDING_USER_ACTION) return
        // In the background it waits: the next opening updates with its question.
        if (!SelfInstaller.foreground) return
        val confirm = IntentCompat.getParcelableExtra(
            intent,
            Intent.EXTRA_INTENT,
            Intent::class.java
        ) ?: return
        try {
            context.startActivity(confirm.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
        } catch (_: RuntimeException) {
            Unit
        }
    }
}
