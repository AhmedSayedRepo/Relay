package com.relay.operator

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** The bridges open only for the portal's exact origin (fix in #275). */
class PortalOriginTest {
    private fun same(aScheme: String, aHost: String, aPort: Int) =
        PortalOrigin.same(aScheme, aHost, aPort, "https", "relay.example", -1)

    @Test
    fun theDefaultPortComesFromTheScheme() {
        assertEquals(443, PortalOrigin.port("https", -1))
        assertEquals(80, PortalOrigin.port("http", -1))
        assertEquals(8443, PortalOrigin.port("https", 8443))
    }

    @Test
    fun thePortalItselfIsTheSameOrigin() {
        assertTrue(same("https", "relay.example", -1))
        assertTrue(same("https", "relay.example", 443))
    }

    @Test
    fun anotherPortOnTheSameHostIsNotThePortal() {
        assertFalse(same("https", "relay.example", 8443))
        assertFalse(same("https", "relay.example", 80))
    }

    @Test
    fun anotherSchemeOrHostIsNotThePortal() {
        assertFalse(same("http", "relay.example", -1))
        assertFalse(same("http", "relay.example", 443))
        assertFalse(same("https", "relay.example.evil", -1))
        assertFalse(same("https", "evil.example", 443))
        assertFalse(PortalOrigin.same(null, null, -1, "https", "relay.example", -1))
    }
}
