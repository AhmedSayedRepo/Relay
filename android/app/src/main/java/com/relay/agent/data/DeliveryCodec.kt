package com.relay.agent.data

import com.relay.agent.domain.AppExit
import com.relay.agent.domain.CaptureTrace
import com.relay.agent.domain.Delivery
import com.relay.agent.domain.PhoneState
import java.time.Instant
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonObjectBuilder
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.longOrNull
import kotlinx.serialization.json.put

/**
 * The delivery record as JSON: in the outbox (times as epoch millis, exact)
 * and on the wire to Relay (ISO times, the server's names, the last
 * [MAX_ATTEMPTS] attempts), kept under [MAX_BYTES] so the server keeps it.
 */
class DeliveryCodec {
    fun encodeTrace(trace: CaptureTrace): JsonObject = buildJsonObject {
        put("source", trace.source)
        put("trigger", trace.trigger)
        trace.smsCenterAt?.let { put("sms_center_at", it) }
        trace.phoneReceivedAt?.let { put("phone_received_at", it) }
        trace.lastInboxCheckAt?.let { put("last_inbox_check_at", it) }
        trace.state?.let { put("capture", state(it, ::millis)) }
        if (trace.exits.isNotEmpty()) {
            put(
                "exits",
                buildJsonArray {
                    trace.exits.forEach {
                        add(
                            buildJsonObject {
                                put("at", it.atMillis)
                                put("reason", it.reason)
                            }
                        )
                    }
                }
            )
        }
    }

    fun decodeTrace(value: JsonObject): CaptureTrace = CaptureTrace(
        value.getValue("source").jsonPrimitive.content,
        value.getValue("trigger").jsonPrimitive.content,
        value.long("sms_center_at"),
        value.long("phone_received_at"),
        value.long("last_inbox_check_at"),
        (value["capture"] as? JsonObject)?.let(::decodeState),
        value["exits"]?.jsonArray?.map {
            val exit = it.jsonObject
            AppExit(
                exit.getValue("at").jsonPrimitive.longOrNull ?: 0,
                exit.getValue("reason").jsonPrimitive.content
            )
        }.orEmpty()
    )

    /** Phone state as stored with a failed attempt (exact, epoch millis). */
    fun encodeState(value: PhoneState): JsonObject = state(value, ::millis)

    fun decodeState(value: JsonObject): PhoneState = PhoneState(
        screenOn = value.flag("screen_on"),
        idle = value.flag("idle"),
        lightIdle = value.flag("light_idle"),
        powerSave = value.flag("power_save"),
        unrestricted = value.flag("unrestricted"),
        backgroundRestricted = value.flag("background_restricted"),
        bucket = value.text("bucket"),
        network = value.text("network"),
        validated = value.flag("validated"),
        metered = value.flag("metered"),
        charging = value.flag("charging"),
        battery = (value["battery"] as? JsonPrimitive)?.intOrNull,
        appStartedAt = value.long("app_started_at"),
        bootAt = value.long("boot_at")
    )

    /** What goes to Relay beside the event. */
    fun encodeDelivery(delivery: Delivery): JsonObject = buildJsonObject {
        delivery.trace?.let { trace ->
            put("source", trace.source)
            put("trigger", trace.trigger)
            trace.smsCenterAt?.let { put("sms_center_at", iso(it)) }
            trace.phoneReceivedAt?.let { put("phone_received_at", iso(it)) }
            trace.lastInboxCheckAt?.let { put("last_inbox_check_at", iso(it)) }
            trace.state?.let { put("capture", state(it, ::iso)) }
            if (trace.exits.isNotEmpty()) {
                put(
                    "exits",
                    buildJsonArray {
                        trace.exits.takeLast(MAX_EXITS).forEach {
                            add(
                                buildJsonObject {
                                    put("at", iso(it.atMillis))
                                    put("reason", it.reason)
                                }
                            )
                        }
                    }
                )
            }
        }
        delivery.queuedAt?.let { put("queued_at", iso(it)) }
        if (delivery.attempts.isNotEmpty()) {
            put(
                "attempts",
                buildJsonArray {
                    delivery.attempts.takeLast(MAX_ATTEMPTS).forEach { attempt ->
                        add(
                            buildJsonObject {
                                put("at", iso(attempt.atMillis))
                                put("result", attempt.result)
                                attempt.status?.let { put("status", it) }
                                attempt.state?.let { put("state", brief(it)) }
                            }
                        )
                    }
                }
            )
        }
        put("attempt_count", delivery.attemptCount)
        put("sent_at", iso(delivery.sentAt))
        delivery.sendState?.let { put("send", state(it, ::iso)) }
    }

    /** At an attempt only what explains a failed upload, to stay small. */
    private fun brief(value: PhoneState): JsonObject = state(
        PhoneState(
            screenOn = value.screenOn,
            idle = value.idle,
            network = value.network,
            validated = value.validated
        ),
        ::iso
    )

    private fun state(value: PhoneState, time: (Long) -> JsonElement): JsonObject =
        buildJsonObject {
            flag("screen_on", value.screenOn)
            flag("idle", value.idle)
            flag("light_idle", value.lightIdle)
            flag("power_save", value.powerSave)
            flag("unrestricted", value.unrestricted)
            flag("background_restricted", value.backgroundRestricted)
            value.bucket?.let { put("bucket", it) }
            value.network?.let { put("network", it) }
            flag("validated", value.validated)
            flag("metered", value.metered)
            flag("charging", value.charging)
            value.battery?.let { put("battery", it) }
            value.appStartedAt?.let { put("app_started_at", time(it)) }
            value.bootAt?.let { put("boot_at", time(it)) }
        }

    private fun JsonObjectBuilder.flag(key: String, value: Boolean?) {
        value?.let { put(key, it) }
    }

    private fun JsonObject.flag(key: String): Boolean? =
        (this[key] as? JsonPrimitive)?.booleanOrNull
    private fun JsonObject.text(key: String): String? =
        (this[key] as? JsonPrimitive)?.takeIf { it.isString }?.content
    private fun JsonObject.long(key: String): Long? = (this[key] as? JsonPrimitive)?.longOrNull

    private fun millis(value: Long): JsonElement = JsonPrimitive(value)
    private fun iso(value: Long): JsonElement =
        JsonPrimitive(Instant.ofEpochMilli(value).toString())

    companion object {
        const val MAX_ATTEMPTS = 5
        const val MAX_EXITS = 5

        /** The server keeps a record up to 3,072 bytes. */
        const val MAX_BYTES = 3072
    }
}
