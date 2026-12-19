package com.relay.agent.data

import com.relay.agent.domain.CaptureTrace
import com.relay.agent.domain.GenericEvent
import com.relay.agent.domain.PhoneState
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Test

class EventCodecTest {
    private val codec = EventCodec()

    @Test
    fun roundTripsGenericEventAndItsSafeStringNeverExposesPayload() {
        val event = event("sensitive body")
        val encoded = codec.encode(event)
        assertEquals(event, codec.decode(encoded))
        assertFalse(event.toString().contains(event.body))
    }

    @Test
    fun rejectsOversizedAndStructurallyUnexpectedPlaintext() {
        assertThrows(IllegalArgumentException::class.java) {
            codec.encode(event("x".repeat(EventCodec.MAX_PLAINTEXT_BYTES)))
        }
        assertThrows(IllegalArgumentException::class.java) {
            codec.decode("""{"event_id":"id","unexpected":"value"}""".toByteArray())
        }
    }

    @Test
    fun keepsTheCaptureTraceWithTheEvent() {
        val traced = event("body").copy(
            trace = CaptureTrace("live", "receiver", 1L, 2L, state = PhoneState(screenOn = true))
        )
        assertEquals(traced, codec.decode(codec.encode(traced)))
    }

    @Test
    fun readsEventsQueuedBeforeTheTraceExisted() {
        val old = """{"event_id":"e","installation_id":"i","collector":"sms",""" +
            """"schema_version":1,"config_version":3,"occurred_at":"2024-01-01T00:00:00Z",""" +
            """"captured_at":"2024-01-01T00:00:01Z","sender":"S","body":"B","rule_id":"r"}"""
        val decoded = codec.decode(old.toByteArray())
        assertEquals("e", decoded.eventId)
        assertNull(decoded.trace)
    }

    @Test
    fun aBrokenTraceCostsTheTraceNotTheSms() {
        val stored = """{"event_id":"e","installation_id":"i","collector":"sms",""" +
            """"schema_version":1,"config_version":3,"occurred_at":"2024-01-01T00:00:00Z",""" +
            """"captured_at":"2024-01-01T00:00:01Z","sender":"S","body":"B","rule_id":"r",""" +
            """"trace":{"trigger":"sync","exits":[{"at":1}]}}"""
        val decoded = codec.decode(stored.toByteArray())
        assertEquals("B", decoded.body)
        assertNull(decoded.trace)
    }

    private fun event(body: String) = GenericEvent(
        "00000000-0000-0000-0000-000000000001",
        "00000000-0000-0000-0000-000000000002",
        "sms",
        1,
        3,
        "2024-01-01T00:00:00Z",
        "2024-01-01T00:00:01Z",
        "Sender",
        body,
        "rule"
    )
}
