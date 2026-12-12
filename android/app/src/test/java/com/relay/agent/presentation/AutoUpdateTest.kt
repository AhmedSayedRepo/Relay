package com.relay.agent.presentation

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class AutoUpdateTest {
    private val now = 1_800_000_000_000L

    @Test
    fun readsTheVersionTheServerAnnounces() {
        assertEquals(
            "1.0.7",
            announcedVersion("""{"version": "1.0.7", "retry_after_seconds": 0}""")
        )
        // Within five minutes of a deploy the server says nothing yet.
        assertNull(announcedVersion("""{"version": null, "retry_after_seconds": 180}"""))
        assertNull(announcedVersion("""{"version": "../evil"}"""))
        assertNull(announcedVersion("not json"))
    }

    @Test
    fun updatesWhenTheServerAnnouncesANewerVersion() {
        assertTrue(dueForUpdate("1.0.6-receipts", "1.0.7", null, 0, now))
        assertTrue(dueForUpdate("1.0.6", "1.0.7", "1.0.5", now, now))
    }

    @Test
    fun nothingWhenUpToDateOrNothingAnnounced() {
        assertFalse(dueForUpdate("1.0.7", "1.0.7", null, 0, now))
        assertFalse(dueForUpdate("1.0.8", "1.0.7", null, 0, now))
        assertFalse(dueForUpdate("1.0.6", null, null, 0, now))
    }

    @Test
    fun aTryThatDidNotFinishWaitsAnHourBeforeTheNext() {
        val tried = now - 10 * 60 * 1000L
        assertFalse(dueForUpdate("1.0.6", "1.0.7", "1.0.7", tried, now))
        assertTrue(dueForUpdate("1.0.6", "1.0.7", "1.0.7", now - AUTO_RETRY_MS, now))
        // The phone's clock went back: try again rather than wait for ever.
        assertTrue(dueForUpdate("1.0.6", "1.0.7", "1.0.7", now + 1000, now))
    }
}
