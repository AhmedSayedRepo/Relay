package com.relay.agent.domain

/**
 * When each stage of a bank SMS happened on the phone, and the phone's state
 * then, sent to Relay beside the SMS so a late one explains itself. Times are
 * epoch milliseconds; flags are null when Android cannot say. No message
 * content.
 */
data class PhoneState(
    val screenOn: Boolean? = null,
    val idle: Boolean? = null,
    val lightIdle: Boolean? = null,
    val powerSave: Boolean? = null,
    val unrestricted: Boolean? = null,
    val backgroundRestricted: Boolean? = null,
    /** active, working_set, frequent, rare, restricted or other. */
    val bucket: String? = null,
    /** none, wifi, cellular, ethernet, vpn or other. */
    val network: String? = null,
    val validated: Boolean? = null,
    val metered: Boolean? = null,
    val charging: Boolean? = null,
    val battery: Int? = null,
    val appStartedAt: Long? = null,
    val bootAt: Long? = null
)

/** Android closed the app at [atMillis], for [reason] (PhoneHealthReader.exitReason). */
data class AppExit(val atMillis: Long, val reason: String)

/** How and when the app caught one SMS or notification. */
data class CaptureTrace(
    /** live (SMS receiver), inbox (caught up later) or notification. */
    val source: String,
    /** receiver, listener, sync, upload, app_start or manual. */
    val trigger: String,
    /** When the bank's SMS centre stamped it. */
    val smsCenterAt: Long? = null,
    /** When the phone itself received it. */
    val phoneReceivedAt: Long? = null,
    /** For an inbox catch-up: when the inbox was last checked before. */
    val lastInboxCheckAt: Long? = null,
    val state: PhoneState? = null,
    /** For an inbox catch-up: Android closing the app since the SMS came. */
    val exits: List<AppExit> = emptyList()
)

/** An upload that did not get through: no_network, network_error, timeout, rate_limited, server_error, refused_trace or other. */
data class UploadAttempt(
    val atMillis: Long,
    val result: String,
    val status: Int? = null,
    val state: PhoneState? = null
)

/** What goes to Relay beside the SMS when it is sent. */
data class Delivery(
    val trace: CaptureTrace?,
    val queuedAt: Long?,
    val attempts: List<UploadAttempt>,
    /** Every request this SMS went in, this one included. */
    val attemptCount: Int,
    val sentAt: Long,
    val sendState: PhoneState?
)
