package com.relay.agent.data

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class InstaPayPackageTest {
    @Test
    fun onlyTheRealInstaPayAppIsRead() {
        assertTrue(InstaPayApp.isInstaPay("com.egyptianbanks.instapay"))
        // Look-alikes that a "contains instapay" check let through.
        assertFalse(InstaPayApp.isInstaPay("com.fake.instapay"))
        assertFalse(InstaPayApp.isInstaPay("com.egyptianbanks.instapay.clone"))
        assertFalse(InstaPayApp.isInstaPay("InstaPay"))
        assertFalse(InstaPayApp.isInstaPay(null))
    }
}
