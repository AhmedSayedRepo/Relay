package com.relay.agent.data

import com.relay.agent.domain.AppExit
import com.relay.agent.domain.CaptureTrace
import com.relay.agent.domain.Delivery
import com.relay.agent.domain.PhoneState
import com.relay.agent.domain.UploadAttempt
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.int
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class DeliveryCodecTest {
    private val codec = DeliveryCodec()
    private val t0 = 1_766_054_640_000L // 2025-12-18T10:44:00Z
    private val state = PhoneState(
        screenOn = false,
        idle = true,
        unrestricted = false,
        bucket = "rare",
        network = "wifi",
        validated = true,
        battery = 40,
        appStartedAt = t0 + 60_000
    )
    private val trace = CaptureTrace(
        source = "inbox",
        trigger = "sync",
        smsCenterAt = t0,
        phoneReceivedAt = t0 + 5_000,
        lastInboxCheckAt = t0 - 900_000,
        state = state,
        exits = listOf(AppExit(t0 + 1_000, "low_memory"))
    )

    @Test
    fun captureTraceRoundTrips() {
        assertEquals(trace, codec.decodeTrace(codec.encodeTrace(trace)))
    }

    @Test
    fun deliveryUsesTheServerNames() {
        val delivery = Delivery(
            trace = trace,
            queuedAt = t0 + 70_000,
            attempts = listOf(
                UploadAttempt(t0 + 80_000, "no_network", null, PhoneState(network = "none"))
            ),
            attemptCount = 2,
            sentAt = t0 + 90_000,
            sendState = PhoneState(screenOn = true, network = "cellular")
        )
        val json: JsonObject = codec.encodeDelivery(delivery)
        assertEquals("inbox", json.getValue("source").jsonPrimitive.content)
        assertEquals("sync", json.getValue("trigger").jsonPrimitive.content)
        assertEquals("2025-12-18T10:44:00Z", json.getValue("sms_center_at").jsonPrimitive.content)
        assertEquals(
            "2025-12-18T10:44:05Z",
            json.getValue("phone_received_at").jsonPrimitive.content
        )
        assertEquals("2025-12-18T10:45:30Z", json.getValue("sent_at").jsonPrimitive.content)
        assertEquals(2, json.getValue("attempt_count").jsonPrimitive.int)
        val capture = json.getValue("capture").jsonObject
        assertEquals("false", capture.getValue("unrestricted").jsonPrimitive.content)
        assertEquals("rare", capture.getValue("bucket").jsonPrimitive.content)
        assertFalse(capture.containsKey("light_idle")) // unknown stays out
        val attempt = json.getValue("attempts").jsonArray.single().jsonObject
        assertEquals("no_network", attempt.getValue("result").jsonPrimitive.content)
        assertEquals(
            "low_memory",
            json.getValue(
                "exits"
            ).jsonArray.single().jsonObject.getValue("reason").jsonPrimitive.content
        )
        assertTrue(json.getValue("send").jsonObject.containsKey("screen_on"))
    }

    @Test
    fun sendsOnlyTheLastFiveAttemptsAndStaysSmall() {
        val attempts = (1..12).map { UploadAttempt(t0 + it * 60_000L, "timeout", null, state) }
        val json = codec.encodeDelivery(Delivery(trace, t0, attempts, 13, t0 + 999_000, state))
        assertEquals(5, json.getValue("attempts").jsonArray.size)
        assertEquals(13, json.getValue("attempt_count").jsonPrimitive.int)
        assertTrue(json.toString().toByteArray().size <= DeliveryCodec.MAX_BYTES)
    }
}
