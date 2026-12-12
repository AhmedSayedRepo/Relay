package com.relay.operator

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
    fun updatesOnlyToANewerAnnouncedVersion() {
        assertTrue(dueForUpdate("1.0.6", "1.0.7", null, 0, now))
        assertFalse(dueForUpdate("1.0.7", "1.0.7", null, 0, now))
        assertFalse(dueForUpdate("1.0.8", "1.0.7", null, 0, now))
        assertFalse(dueForUpdate("1.0.6", null, null, 0, now))
    }

    @Test
    fun aTryThatDidNotFinishWaitsAnHourBeforeTheNext() {
        assertFalse(dueForUpdate("1.0.6", "1.0.7", "1.0.7", now - 60_000, now))
        assertTrue(dueForUpdate("1.0.6", "1.0.7", "1.0.7", now - AUTO_RETRY_MS, now))
        assertTrue(dueForUpdate("1.0.6", "1.0.7", "1.0.6", now, now))
    }
}
