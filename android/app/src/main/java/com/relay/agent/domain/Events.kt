package com.relay.agent.domain

data class IncomingSms(
    val sender: String,
    val body: String,
    /** The bank's SMS centre time; the event's occurred_at. */
    val receivedAtMillis: Long,
    /** When the phone stored it (inbox catch-up only). */
    val phoneReceivedAtMillis: Long? = null
)

data class GenericEvent(
    val eventId: String,
    val installationId: String,
    val collector: String,
    val schemaVersion: Int,
    val configVersion: Int,
    val occurredAt: String,
    val capturedAt: String,
    val sender: String,
    val body: String,
    val ruleId: String,
    /** How and when the app caught it; kept with the event in the outbox. */
    val trace: CaptureTrace? = null,
    /** Built at upload time, never stored. */
    val delivery: Delivery? = null
) {
    override fun toString(): String = "GenericEvent(eventId=$eventId,collector=$collector)"
}

data class OutboxEntry(
    val event: GenericEvent,
    val retryCount: Int,
    /** When it was queued (epoch millis). */
    val queuedAt: Long? = null,
    /** The last failed uploads, oldest first. */
    val attempts: List<UploadAttempt> = emptyList()
)
data class OutboxStats(val queued: Int, val encryptedBytes: Long, val dropped: Long)
data class EnqueueResult(val accepted: Boolean, val droppedOldest: Int)
data class IngestionResult(val eventId: String, val status: String, val reason: String? = null)

interface EventOutbox {
    suspend fun enqueue(event: GenericEvent): EnqueueResult
    suspend fun batch(limit: Int): List<OutboxEntry>
    suspend fun remove(eventIds: Set<String>)
    suspend fun incrementRetries(eventIds: Set<String>)
    suspend fun discardAll()
    suspend fun stats(): OutboxStats

    /** When the oldest event still waiting was queued (epoch millis), or null. */
    suspend fun oldestQueuedAt(): Long? = null

    /** Notes an upload of these events that did not get through, and why. */
    suspend fun recordAttempt(eventIds: Set<String>, attempt: UploadAttempt) = Unit
}

enum class CollectionOutcome { CAPTURED, FILTERED, BLOCKED, CAPACITY, INVALID }
