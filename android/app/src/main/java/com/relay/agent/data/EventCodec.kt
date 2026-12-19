package com.relay.agent.data

import com.relay.agent.domain.GenericEvent
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put

class EventCodec(private val delivery: DeliveryCodec = DeliveryCodec()) {
    /** The trace is left out rather than the SMS when the two do not fit. */
    fun encode(event: GenericEvent): ByteArray {
        val full = bytes(event, withTrace = true)
        if (full.size <= MAX_PLAINTEXT_BYTES) return full
        return bytes(event, withTrace = false).also { require(it.size <= MAX_PLAINTEXT_BYTES) }
    }

    private fun bytes(event: GenericEvent, withTrace: Boolean): ByteArray = buildJsonObject {
        put("event_id", event.eventId)
        put("installation_id", event.installationId)
        put("collector", event.collector)
        put("schema_version", event.schemaVersion)
        put("config_version", event.configVersion)
        put("occurred_at", event.occurredAt)
        put("captured_at", event.capturedAt)
        put("sender", event.sender)
        put("body", event.body)
        put("rule_id", event.ruleId)
        if (withTrace) event.trace?.let { put("trace", delivery.encodeTrace(it)) }
    }.toString().toByteArray(Charsets.UTF_8)

    fun decode(bytes: ByteArray): GenericEvent {
        require(bytes.size <= MAX_PLAINTEXT_BYTES)
        val value = Json.parseToJsonElement(bytes.toString(Charsets.UTF_8)).jsonObject
        require(
            value.keys - "trace" == setOf(
                "event_id",
                "installation_id",
                "collector",
                "schema_version",
                "config_version",
                "occurred_at",
                "captured_at",
                "sender",
                "body",
                "rule_id"
            )
        )
        return GenericEvent(
            value.getValue("event_id").jsonPrimitive.content,
            value.getValue("installation_id").jsonPrimitive.content,
            value.getValue("collector").jsonPrimitive.content,
            value.getValue("schema_version").jsonPrimitive.content.toInt(),
            value.getValue("config_version").jsonPrimitive.content.toInt(),
            value.getValue("occurred_at").jsonPrimitive.content,
            value.getValue("captured_at").jsonPrimitive.content,
            value.getValue("sender").jsonPrimitive.content,
            value.getValue("body").jsonPrimitive.content,
            value.getValue("rule_id").jsonPrimitive.content,
            // Diagnostic only: a trace that cannot be read is dropped, never the SMS.
            (value["trace"] as? JsonObject)?.let {
                runCatching { delivery.decodeTrace(it) }.getOrNull()
            }
        )
    }

    companion object {
        const val MAX_PLAINTEXT_BYTES = 8192
    }
}
