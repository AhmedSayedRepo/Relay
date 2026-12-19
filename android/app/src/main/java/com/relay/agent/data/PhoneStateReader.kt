package com.relay.agent.data

import android.app.ActivityManager
import android.app.usage.UsageStatsManager
import android.content.Context
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.os.BatteryManager
import android.os.Build
import android.os.PowerManager
import android.os.Process
import android.os.SystemClock
import com.relay.agent.domain.AppExit
import com.relay.agent.domain.PhoneState

/**
 * The phone's state at one moment, for the delivery record of a bank SMS:
 * what Android was doing that can hold an app back (screen off, Doze,
 * battery saving, standby group, no internet) and since when the app and
 * the phone have been running. Each read stands alone: a value Android
 * will not give is left out, never guessed.
 */
class PhoneStateReader(private val context: Context) {
    fun read(): PhoneState {
        val now = System.currentTimeMillis()
        val sinceBoot = SystemClock.elapsedRealtime()
        val power = context.getSystemService(PowerManager::class.java)
        val battery = context.getSystemService(BatteryManager::class.java)
        val (network, validated, metered) = network()
        return PhoneState(
            screenOn = power?.let { runCatching { it.isInteractive }.getOrNull() },
            idle = power?.let { runCatching { it.isDeviceIdleMode }.getOrNull() },
            lightIdle = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                power?.let { runCatching { it.isDeviceLightIdleMode }.getOrNull() }
            } else {
                null
            },
            powerSave = power?.let { runCatching { it.isPowerSaveMode }.getOrNull() },
            unrestricted = power?.let {
                runCatching { it.isIgnoringBatteryOptimizations(context.packageName) }.getOrNull()
            },
            backgroundRestricted = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
                runCatching {
                    context.getSystemService(ActivityManager::class.java).isBackgroundRestricted
                }.getOrNull()
            } else {
                null
            },
            bucket = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
                runCatching {
                    PhoneHealthReader.bucket(
                        context.getSystemService(UsageStatsManager::class.java).appStandbyBucket
                    )
                }.getOrNull()
            } else {
                null
            },
            network = network,
            validated = validated,
            metered = metered,
            charging = battery?.let { runCatching { it.isCharging }.getOrNull() },
            battery = battery?.let {
                runCatching {
                    it.getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY)
                }.getOrNull()?.takeIf { value -> value in 0..100 }
            },
            appStartedAt = now - (sinceBoot - Process.getStartElapsedRealtime()),
            bootAt = now - sinceBoot
        )
    }

    /** Android closing the app since [millis], newest last (Android 11+). */
    fun exitsSince(millis: Long): List<AppExit> {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.R) return emptyList()
        return runCatching {
            context.getSystemService(ActivityManager::class.java)
                .getHistoricalProcessExitReasons(null, 0, PhoneHealthReader.MAX_EXITS)
                .filter { it.timestamp >= millis }
                .map { AppExit(it.timestamp, PhoneHealthReader.exitReason(it.reason)) }
                .sortedBy { it.atMillis }
        }.getOrDefault(emptyList())
    }

    private fun network(): Triple<String?, Boolean?, Boolean?> = runCatching {
        val manager = context.getSystemService(ConnectivityManager::class.java)
        val active = manager.activeNetwork ?: return@runCatching Triple("none", false, null)
        val caps = manager.getNetworkCapabilities(active)
            ?: return@runCatching Triple("none", false, null)
        val kind = when {
            caps.hasTransport(NetworkCapabilities.TRANSPORT_VPN) -> "vpn"
            caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) -> "wifi"
            caps.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR) -> "cellular"
            caps.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET) -> "ethernet"
            else -> "other"
        }
        Triple(
            kind,
            caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_VALIDATED),
            !caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_NOT_METERED)
        )
    }.getOrDefault(Triple(null, null, null))
}
