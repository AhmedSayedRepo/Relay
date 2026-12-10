package com.relay.agent

import android.Manifest
import android.app.Application
import android.content.Context
import android.content.pm.PackageManager
import androidx.core.content.ContextCompat
import androidx.core.content.edit
import androidx.datastore.preferences.core.PreferenceDataStoreFactory
import com.relay.agent.application.AgentController
import com.relay.agent.application.ImageCollector
import com.relay.agent.application.ImageUploader
import com.relay.agent.application.SmsCollector
import com.relay.agent.data.BrandingStore
import com.relay.agent.data.ConfigurationCodec
import com.relay.agent.data.CrashLog
import com.relay.agent.data.CredentialCodec
import com.relay.agent.data.DataStoreAgentStore
import com.relay.agent.data.EncryptedBinaryOutbox
import com.relay.agent.data.EncryptedSqliteOutbox
import com.relay.agent.data.EventUploadScheduler
import com.relay.agent.data.HttpRelayApi
import com.relay.agent.data.InstaPayNotificationListener
import com.relay.agent.data.KeystoreCredentialCipher
import com.relay.agent.data.PhoneHealthReader
import com.relay.agent.data.SafTreeImageSource
import com.relay.agent.data.SmsInbox
import com.relay.agent.data.SyncScheduler
import com.relay.agent.domain.CollectionOutcome
import java.io.File
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex

class RelayApplication : Application() {
    val applicationScope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    val store by lazy {
        val dataStore = PreferenceDataStoreFactory.create(scope = applicationScope) {
            File(noBackupFilesDir, "relay.preferences_pb")
        }
        DataStoreAgentStore(dataStore, CredentialCodec(KeystoreCredentialCipher()))
    }
    val outbox by lazy {
        EncryptedSqliteOutbox(this, KeystoreCredentialCipher("relay.agent.outbox.v1"))
    }
    val binaryOutbox by lazy {
        EncryptedBinaryOutbox(
            this,
            KeystoreCredentialCipher("relay.agent.binary-outbox.v1")
        )
    }
    val imageSource by lazy { SafTreeImageSource(this) }
    val api by lazy {
        HttpRelayApi(
            BuildConfig.RELAY_BASE_URL,
            BuildConfig.VERSION_NAME,
            BuildConfig.DEBUG,
            PhoneHealthReader(
                this,
                // Relay Bank SMS also reports whether it may still receive SMS
                // and read InstaPay's notifications.
                smsAllowed = if (BuildConfig.SMS_CAPTURE) ::smsPermissionGranted else null,
                instaPayAllowed = if (BuildConfig.SMS_CAPTURE) {
                    { InstaPayNotificationListener.allowed(this) }
                } else {
                    null
                },
                instaPayConnected = if (BuildConfig.SMS_CAPTURE) {
                    { InstaPayNotificationListener.connected(this) }
                } else {
                    null
                },
                instaPayLastSeen = if (BuildConfig.SMS_CAPTURE) {
                    { InstaPayNotificationListener.lastSeen(this) }
                } else {
                    null
                },
                // Bank SMS still on the phone: Relay warns when they wait too long.
                queued = if (BuildConfig.SMS_CAPTURE) {
                    { outbox.stats().queued to outbox.oldestQueuedAt() }
                } else {
                    null
                }
            ) { store.read().imageSources.map { it.treeUri } }::read
        )
    }
    private fun smsPermissionGranted(): Boolean = ContextCompat.checkSelfPermission(
        this,
        Manifest.permission.RECEIVE_SMS
    ) == PackageManager.PERMISSION_GRANTED
    val controller by lazy {
        AgentController(
            store,
            api,
            ConfigurationCodec(),
            outbox,
            binaryOutbox,
            ::smsPermissionGranted,
            imageSource::accessGranted,
            brandingChanged = branding::update
        )
    }

    /** The company's look (logo, colour, name), kept between syncs. */
    val branding by lazy { BrandingStore(this, api) }
    val scheduler by lazy { SyncScheduler(this, store) }
    val uploadScheduler by lazy { EventUploadScheduler(this) }

    /** One sync at a time: the 15-minute job and the keep-connected loop. */
    val cycleLock = Mutex()
    val smsCollector by lazy { SmsCollector(store, outbox, ::smsPermissionGranted) }

    fun readSmsGranted(): Boolean = ContextCompat.checkSelfPermission(
        this,
        Manifest.permission.READ_SMS
    ) == PackageManager.PERMISSION_GRANTED

    /**
     * Sends the bank SMS of the last [days] days from the phone's inbox:
     * what arrived while the app was missing or stopped. Returns how many
     * bank SMS were queued (others are filtered out as usual).
     */
    suspend fun catchUpSms(days: Long = CATCH_UP_DAYS): Int {
        if (!readSmsGranted()) return 0
        val since = System.currentTimeMillis() - days * 24 * 60 * 60 * 1000
        val captured = SmsInbox(this).since(since).count {
            smsCollector.collectMissed(it) == CollectionOutcome.CAPTURED
        }
        if (captured > 0) uploadScheduler.enqueue()
        return captured
    }

    /**
     * Runs on its own at every sync and app start: bank SMS that reached the
     * inbox since the last check, while the app was stopped by Android and
     * missed them. The same SMS sent twice is recognised and kept once.
     */
    suspend fun catchUpSmsSinceLastCheck(): Int {
        if (!readSmsGranted()) return 0
        val prefs = getSharedPreferences(CATCH_UP_PREFS, MODE_PRIVATE)
        val now = System.currentTimeMillis()
        val floor = now - CATCH_UP_DAYS * DAY_MILLIS
        val last = prefs.getLong(LAST_CHECK, floor)
        val since = maxOf(floor, last - OVERLAP_MILLIS)
        val captured = SmsInbox(this).since(since).count {
            smsCollector.collectMissed(it) == CollectionOutcome.CAPTURED
        }
        prefs.edit { putLong(LAST_CHECK, now) }
        if (captured > 0) uploadScheduler.enqueue()
        return captured
    }
    val imageCollector by lazy { ImageCollector(store, imageSource, binaryOutbox) }
    val imageUploader by lazy { ImageUploader(store, api, binaryOutbox) }

    override fun onCreate() {
        super.onCreate()
        CrashLog.install(this)
        InstaPayNotificationListener.rebind(this)
        applicationScope.launch {
            controller.initialize()
            scheduler.schedule()
            runCatching { catchUpSmsSinceLastCheck() }
        }
    }

    companion object {
        const val CATCH_UP_DAYS = 3L
        private const val DAY_MILLIS = 24L * 60 * 60 * 1000
        private const val OVERLAP_MILLIS = 10L * 60 * 1000
        private const val CATCH_UP_PREFS = "relay.sms_catch_up"
        private const val LAST_CHECK = "last_check_millis"

        fun from(context: Context): RelayApplication =
            context.applicationContext as RelayApplication
    }
}
