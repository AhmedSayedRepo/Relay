package com.relay.agent.application

import com.relay.agent.domain.AgentOperations
import com.relay.agent.domain.AgentStatus
import com.relay.agent.domain.AgentStore
import com.relay.agent.domain.ApiFailure
import com.relay.agent.domain.ApprovedImageSource
import com.relay.agent.domain.BinaryOutbox
import com.relay.agent.domain.ConfigurationParser
import com.relay.agent.domain.ConnectionState
import com.relay.agent.domain.Delivery
import com.relay.agent.domain.EnrollmentState
import com.relay.agent.domain.EventOutbox
import com.relay.agent.domain.ImageFolder
import com.relay.agent.domain.PhoneState
import com.relay.agent.domain.RelayApi
import com.relay.agent.domain.StoredState
import com.relay.agent.domain.SyncOutcome
import com.relay.agent.domain.UploadAttempt
import java.io.IOException
import java.net.SocketTimeoutException
import java.time.Instant
import java.util.UUID
import java.util.logging.Logger
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock

/** One application instance is shared by UI and WorkManager; every credential mutation is serialized. */
class AgentController(
    private val store: AgentStore,
    private val api: RelayApi,
    private val parser: ConfigurationParser,
    private val outbox: EventOutbox? = null,
    private val binaryOutbox: BinaryOutbox? = null,
    private val smsPermissionGranted: () -> Boolean = { false },
    private val imageAccessGranted: (ApprovedImageSource) -> Boolean = { false },
    private val now: () -> String = { Instant.now().toString() },
    private val newRequestId: () -> String = { UUID.randomUUID().toString() },
    /** Gets the company's look (JSON, null: none) after each sync. */
    private val brandingChanged: suspend (String?) -> Unit = {},
    /** The phone's state now (screen, network, Doze...), for the delivery record. */
    private val phoneState: () -> PhoneState? = { null },
    private val nowMillis: () -> Long = System::currentTimeMillis,
    /** How many bytes a delivery record adds to the request. */
    private val deliveryBytes: (Delivery) -> Int = { 0 }
) : AgentOperations {
    private val mutex = Mutex()

    /** Until when the server is known to refuse delivery records (an older Relay). */
    @Volatile private var plainUntil = 0L
    private val mutableStatus = MutableStateFlow(AgentStatus())
    override val status = mutableStatus.asStateFlow()

    override suspend fun initialize() = mutex.withLock {
        try {
            publish(store.read())
        } catch (error: Exception) {
            cancelled(error)
            mutableStatus.value =
                AgentStatus(
                    enrollment = EnrollmentState.REQUIRED,
                    connection = ConnectionState.ERROR,
                    message = "Local storage could not be read. Restart the app and try again."
                )
        }
    }

    override suspend fun enroll(challenge: String): SyncOutcome = mutex.withLock {
        if (challenge.isBlank() || challenge.length > 1024) {
            mutableStatus.value =
                mutableStatus.value.copy(message = "Enter a valid enrollment token.")
            return@withLock SyncOutcome.REJECTED
        }
        mutableStatus.value =
            mutableStatus.value.copy(enrollment = EnrollmentState.ENROLLING, message = null)
        try {
            val current = store.read()
            val credentials = api.enroll(challenge.trim(), current.installationId)
            require(credentials.installationId == current.installationId)
            store.credentials(credentials)
            publish(
                store.read(),
                message = "Enrolled successfully. Sync to retrieve configuration."
            )
            SyncOutcome.SUCCESS
        } catch (error: Exception) {
            cancelled(error)
            val connection =
                if (RetryPolicy.retryable(error)) {
                    ConnectionState.OFFLINE
                } else {
                    ConnectionState.ERROR
                }
            mutableStatus.value =
                mutableStatus.value.copy(
                    enrollment = EnrollmentState.REQUIRED,
                    connection = connection,
                    message =
                    "Enrollment did not complete. Ask your administrator for a new token " +
                        "before trying again."
                )
            // A consumed challenge is never silently resubmitted after an ambiguous failure.
            SyncOutcome.REJECTED
        }
    }

    override suspend fun sync(): SyncOutcome = mutex.withLock {
        mutableStatus.value =
            mutableStatus.value.copy(connection = ConnectionState.SYNCING, message = null)
        try {
            val stored = store.read()
            var credentials = stored.credentials ?: return@withLock requireEnrollment()
            var refreshed = false

            suspend fun renew() {
                val requestId = credentials.pendingRenewalId ?: newRequestId()
                val pending = credentials.pending(requestId)
                // Durable before submission, including process-death recovery.
                store.credentials(pending)
                val replacement = api.renew(pending, requestId)
                require(
                    replacement.installationId == stored.installationId &&
                        replacement.deviceId == credentials.deviceId
                )
                store.credentials(replacement)
                credentials = replacement
                refreshed = true
            }
            if (credentials.pendingRenewalId != null) renew()

            suspend fun <T> authenticated(request: suspend (String) -> T): T {
                try {
                    return request(credentials.accessToken)
                } catch (error: ApiFailure) {
                    if (error.statusCode != 401 || refreshed) throw error
                    renew()
                    return request(credentials.accessToken)
                }
            }
            var configuration = stored.configuration
            val document = authenticated { api.configuration(it, configuration?.version ?: 0) }
            if (document != null) {
                configuration = parser.parse(document, configuration)
                store.configuration(configuration)
            }
            val applied = configuration
            if (applied != null) authenticated { api.acknowledge(it, applied.version) }
            authenticated { api.heartbeat(it, applied?.version ?: 0) }
            // The company's look: best effort, the sync stands without it.
            try {
                brandingChanged(authenticated { api.branding(it) })
            } catch (error: ApiFailure) {
                logger.fine("No company look: ${error.statusCode}")
            } catch (error: IOException) {
                logger.fine("No company look: ${error.javaClass.simpleName}")
            }
            store.lastSuccessfulSync(now())
            publish(store.read(), ConnectionState.CONNECTED, "Configuration is up to date.")
            SyncOutcome.SUCCESS
        } catch (error: Exception) {
            cancelled(error)
            if (error is ApiFailure &&
                error.statusCode == 401
            ) {
                return@withLock requireEnrollment()
            }
            val retryable = RetryPolicy.retryable(error)
            mutableStatus.value =
                mutableStatus.value.copy(
                    connection = if (retryable) ConnectionState.OFFLINE else ConnectionState.ERROR,
                    message =
                    if (retryable) {
                        "Connection unavailable. Last valid configuration remains available."
                    } else {
                        "Sync was rejected. Last valid configuration remains available."
                    }
                )
            if (retryable) SyncOutcome.RETRYABLE else SyncOutcome.REJECTED
        }
    }

    /**
     * Sends the whole queue, batch after batch, until it is empty, a batch has
     * to wait (offline, enrollment) or the run's time is up. One batch per run
     * left a backlog (bank SMS caught up after the phone was off) draining
     * one small batch every 15 minutes, with new SMS waiting behind it.
     */
    suspend fun upload(): SyncOutcome {
        val started = System.currentTimeMillis()
        var result = SyncOutcome.SUCCESS
        repeat(MAX_UPLOAD_ROUNDS) {
            when (val outcome = uploadBatch()) {
                SyncOutcome.SUCCESS -> Unit
                SyncOutcome.REJECTED -> result = SyncOutcome.REJECTED
                else -> return outcome
            }
            val left = outbox?.stats()?.queued ?: 0
            if (left == 0 || System.currentTimeMillis() - started > UPLOAD_BUDGET_MILLIS) {
                return result
            }
        }
        return result
    }

    private suspend fun uploadBatch(): SyncOutcome = mutex.withLock {
        val queue = outbox ?: return@withLock SyncOutcome.SUCCESS
        val stored = store.read()
        var credentials = stored.credentials ?: return@withLock requireEnrollment()
        if (!stored.localSmsConsent) {
            queue.discardAll() // consent withdrawn: never upload what is left
            publish(stored)
            return@withLock SyncOutcome.SUCCESS
        }
        val available = queue.batch(20)
        if (available.isEmpty()) {
            publish(stored)
            return@withLock SyncOutcome.SUCCESS
        }
        val sentAt = nowMillis()
        val sendState = runCatching { phoneState() }.getOrNull()
        val traced = sentAt >= plainUntil
        val ready = available.map { entry ->
            if (!traced) return@map entry
            val delivery = Delivery(
                entry.event.trace,
                entry.queuedAt,
                entry.attempts,
                entry.retryCount + 1,
                sentAt,
                sendState
            )
            entry.copy(event = entry.event.copy(delivery = delivery))
        }
        var estimatedBytes = 32
        val selected =
            ready
                .takeWhile {
                    estimatedBytes += it.event.delivery?.let(deliveryBytes)?.plus(32) ?: 0
                    // JSON escaping can expand one UTF-8 input byte to six ASCII bytes (for example, \\u0000).
                    estimatedBytes += (
                        it.event.body
                            .toByteArray()
                            .size * 6
                        ) +
                        (
                            it.event.sender
                                .toByteArray()
                                .size * 6
                            ) + 512
                    estimatedBytes <= 14 * 1024
                }.ifEmpty {
                    // One SMS too big with its record: send it without the record.
                    val first = ready.first()
                    listOf(first.copy(event = first.event.copy(delivery = null)))
                }
        val ids = selected.map { it.event.eventId }.toSet()
        try {
            suspend fun renew() {
                val requestId = credentials.pendingRenewalId ?: newRequestId()
                val pending = credentials.pending(requestId)
                store.credentials(pending)
                val replacement = api.renew(pending, requestId)
                require(
                    replacement.installationId == stored.installationId &&
                        replacement.deviceId == credentials.deviceId
                )
                store.credentials(replacement)
                credentials = replacement
            }
            if (credentials.pendingRenewalId != null) renew()
            val results =
                try {
                    api.uploadEvents(credentials.accessToken, selected.map { it.event })
                } catch (error: ApiFailure) {
                    if (error.statusCode != 401) throw error
                    renew()
                    api.uploadEvents(credentials.accessToken, selected.map { it.event })
                }
            require(results.size == ids.size)
            require(results.map { it.eventId }.toSet() == ids)
            require(results.map { it.eventId }.distinct().size == results.size)
            // An older Relay refuses the delivery record with the whole
            // envelope: keep those SMS and send them again without it.
            val refused = results.filter {
                traced && it.status == "rejected" && it.reason == "invalid_envelope"
            }.map { it.eventId }.toSet()
            if (refused.isNotEmpty()) {
                plainUntil = sentAt + PLAIN_FOR_MILLIS
                queue.recordAttempt(refused, UploadAttempt(sentAt, "refused_trace"))
            }
            queue.remove(ids - refused)
            val rejected = results.count { it.status == "rejected" && it.eventId !in refused }
            store.uploadStatus(now(), if (rejected > 0) "permanent_rejection" else null)
            logger.info(
                "events.upload_completed count=${selected.size} rejected_count=$rejected"
            )
            publish(store.read(), ConnectionState.CONNECTED, "Event upload completed.")
            SyncOutcome.SUCCESS
        } catch (error: Exception) {
            cancelled(error)
            if (error is ApiFailure &&
                error.statusCode == 401
            ) {
                return@withLock requireEnrollment()
            }
            if (RetryPolicy.retryable(error)) {
                queue.incrementRetries(ids)
                runCatching { queue.recordAttempt(ids, attempt(error, sentAt, sendState)) }
                val category =
                    if (error is ApiFailure && error.statusCode == 429) {
                        "rate_limited"
                    } else {
                        "retryable_transport"
                    }
                store.uploadStatus(null, category)
                logger.info("events.upload_retryable count=${selected.size} category=$category")
                publish(store.read(), ConnectionState.OFFLINE, "Event upload will retry.")
                return@withLock SyncOutcome.RETRYABLE
            }
            queue.remove(ids)
            store.uploadStatus(null, "terminal_delivery")
            logger.info("events.upload_discarded count=${selected.size}")
            publish(
                store.read(),
                ConnectionState.ERROR,
                "Invalid queued events were discarded."
            )
            SyncOutcome.REJECTED
        }
    }

    suspend fun setLocalSmsConsent(value: Boolean) = mutex.withLock {
        store.localSmsConsent(value)
        // Withdrawn consent covers what is still waiting: nothing captured
        // before it leaves the phone afterwards.
        if (!value) outbox?.discardAll()
        publish(
            store.read(),
            message =
            if (value) {
                "Local SMS consent enabled."
            } else {
                "Local SMS consent disabled and queued messages removed."
            }
        )
    }

    suspend fun setLocalImageConsent(value: Boolean) = mutex.withLock {
        store.localImageConsent(value)
        if (!value) {
            binaryOutbox?.discardAll()
            binaryOutbox?.clearObservations()
        }
        publish(
            store.read(),
            message =
            if (value) {
                "Local image consent enabled. Select a folder to approve access."
            } else {
                "Local image consent disabled and queued images removed."
            }
        )
    }

    suspend fun approveImageSource(sourceId: String, treeUri: String) = mutex.withLock {
        val state = store.read()
        require(state.localImageConsent)
        require(
            state.configuration?.images?.sources?.any {
                it.id == sourceId && it.type == "saf_tree"
            } == true
        )
        binaryOutbox?.discardAll()
        binaryOutbox?.clearObservations()
        store.approvedImageSource(
            ApprovedImageSource(sourceId, treeUri, System.currentTimeMillis())
        )
        publish(store.read(), message = "Image source approved for new images only.")
    }

    /** Watch one more folder (e.g. Bluetooth) next to the first; queued images stay. */
    suspend fun addImageFolder(treeUri: String) = mutex.withLock {
        val state = store.read()
        val first = state.approvedImageSource
        require(state.localImageConsent && first != null)
        if (state.imageSources.none { it.treeUri == treeUri }) {
            store.extraImageSources(
                state.extraImageSources +
                    ApprovedImageSource(first.sourceId, treeUri, System.currentTimeMillis())
            )
        }
        publish(store.read(), message = "Image source approved for new images only.")
    }

    suspend fun removeImageFolder(treeUri: String) = mutex.withLock {
        val state = store.read()
        store.extraImageSources(state.extraImageSources.filterNot { it.treeUri == treeUri })
        // Queued photos do not record their folder: drop the queue so nothing
        // from the removed folder is sent; the next scan queues again what
        // the folders still approved hold.
        binaryOutbox?.discardAll()
        binaryOutbox?.clearObservations()
        publish(store.read(), message = "Image source access removed locally.")
    }

    suspend fun clearImageSource() = mutex.withLock {
        binaryOutbox?.discardAll()
        binaryOutbox?.clearObservations()
        store.approvedImageSource(null)
        store.extraImageSources(emptyList())
        publish(store.read(), message = "Image source access removed locally.")
    }

    suspend fun discardQueuedEvents() = mutex.withLock {
        outbox?.discardAll()
        publish(store.read(), message = "Queued events discarded locally.")
    }

    suspend fun refreshPrivacyState() = mutex.withLock {
        publish(store.read())
    }

    private suspend fun requireEnrollment(): SyncOutcome {
        store.credentials(null)
        publish(
            store.read(),
            ConnectionState.ERROR,
            "Enrollment is required. Contact your administrator."
        )
        return SyncOutcome.ENROLLMENT_REQUIRED
    }

    private suspend fun publish(
        stored: StoredState,
        connection: ConnectionState = ConnectionState.IDLE,
        message: String? = null
    ) {
        val permission = smsPermissionGranted()
        val queue = outbox?.stats()
        val imageQueue = binaryOutbox?.stats()
        val approvedSource = stored.approvedImageSource
        val sourceAccess = approvedSource?.let(imageAccessGranted) ?: false
        mutableStatus.value =
            AgentStatus(
                installationId = stored.installationId,
                deviceId = stored.credentials?.deviceId,
                deviceName = stored.credentials?.deviceName,
                enrollment =
                if (stored.credentials ==
                    null
                ) {
                    EnrollmentState.REQUIRED
                } else {
                    EnrollmentState.ENROLLED
                },
                connection = connection,
                configurationVersion = stored.configuration?.version ?: 0,
                lastSuccessfulSync = stored.lastSuccessfulSync,
                localSmsConsent = stored.localSmsConsent,
                smsPermissionGranted = permission,
                serverSmsEnabled = stored.configuration?.sms?.enabled ?: false,
                effectiveSmsCollection =
                stored.localSmsConsent &&
                    permission &&
                    stored.configuration?.sms?.enabled == true &&
                    stored.credentials != null,
                queuedEventCount = queue?.queued ?: 0,
                droppedEventCount = queue?.dropped ?: 0,
                lastSuccessfulUpload = stored.lastSuccessfulUpload,
                lastUploadError = stored.lastUploadError,
                localImageConsent = stored.localImageConsent,
                imageAccessGranted = sourceAccess,
                serverImagesEnabled = stored.configuration?.images?.enabled ?: false,
                effectiveImageCollection =
                stored.localImageConsent &&
                    sourceAccess &&
                    stored.configuration?.images?.enabled == true &&
                    stored.credentials != null,
                approvedImageSourceId = approvedSource?.sourceId,
                imageFolders = stored.imageSources.map {
                    ImageFolder(folderName(it.treeUri), it.treeUri)
                },
                queuedImageCount = imageQueue?.queued ?: 0,
                queuedImageBytes = imageQueue?.encryptedBytes ?: 0,
                droppedImageCount = imageQueue?.dropped ?: 0,
                lastSuccessfulImageUpload = stored.lastSuccessfulImageUpload,
                lastImageUploadError = stored.lastImageUploadError,
                message = message
            )
    }

    /** "primary:Download/Bluetooth" in a tree URI → "Download/Bluetooth". */
    private fun folderName(treeUri: String): String {
        val decoded = try {
            java.net.URLDecoder.decode(treeUri.substringAfterLast('/'), "UTF-8")
        } catch (_: IllegalArgumentException) {
            treeUri
        }
        return decoded.substringAfter(':').ifBlank { decoded }
    }

    /** Why an upload did not get through, in the delivery record's words. */
    private fun attempt(error: Exception, at: Long, state: PhoneState?): UploadAttempt {
        val status = (error as? ApiFailure)?.statusCode
        val result = when {
            state?.network == "none" -> "no_network"
            status == 429 -> "rate_limited"
            status != null && status >= 500 -> "server_error"
            error is SocketTimeoutException -> "timeout"
            error is IOException -> "network_error"
            else -> "other"
        }
        return UploadAttempt(at, result, status, state)
    }

    private fun cancelled(error: Exception) {
        if (error is CancellationException) throw error
    }

    companion object {
        private val logger: Logger = Logger.getLogger(AgentController::class.java.name)

        /** At most 50 batches (1,000 events) or four minutes in one run. */
        const val MAX_UPLOAD_ROUNDS = 50
        const val UPLOAD_BUDGET_MILLIS = 4L * 60 * 1000

        /** After an older Relay refuses delivery records, send without them this long. */
        const val PLAIN_FOR_MILLIS = 6L * 60 * 60 * 1000
    }
}
