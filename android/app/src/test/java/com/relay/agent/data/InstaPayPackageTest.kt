package com.relay.agent.data

import android.app.Application
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(application = Application::class)
class InstaPayPackageTest {
    @Test
    fun onlyTheRealInstaPayAppIsRead() {
        assertTrue(InstaPayNotificationListener.isInstaPay("com.egyptianbanks.instapay"))
        // Look-alikes that a "contains instapay" check let through.
        assertFalse(InstaPayNotificationListener.isInstaPay("com.fake.instapay"))
        assertFalse(InstaPayNotificationListener.isInstaPay("com.egyptianbanks.instapay.clone"))
        assertFalse(InstaPayNotificationListener.isInstaPay("InstaPay"))
        assertFalse(InstaPayNotificationListener.isInstaPay(null))
    }
}
