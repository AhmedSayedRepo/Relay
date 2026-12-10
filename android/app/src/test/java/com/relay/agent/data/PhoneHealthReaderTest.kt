package com.relay.agent.data

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class PhoneHealthReaderTest {
    @Test
    fun namesEachWayAndroidClosedTheApp() {
        assertEquals("crash", PhoneHealthReader.exitReason(4))
        assertEquals("crash_native", PhoneHealthReader.exitReason(5))
        assertEquals("anr", PhoneHealthReader.exitReason(6))
        assertEquals("updated", PhoneHealthReader.exitReason(16))
    }

    @Test
    fun readsWhereTheMainThreadHungInAnAnrReport() {
        val report = listOf(
            "----- pid 4242 at 2026-12-10 13:07:55 -----",
            "\"HeapTaskDaemon\" daemon prio=5 tid=7 Blocked",
            "  at java.lang.Object.wait(Native method)",
            "",
            "\"main\" prio=5 tid=1 Waiting",
            "  | group=\"main\" sCount=1",
            "  at sun.misc.Unsafe.park(Native method)",
            "  - waiting on <0x0abc> (a java.lang.Object)",
            "  at kotlinx.coroutines.BlockingCoroutine.joinBlocking(Builders.kt:88)",
            "  at com.relay.agent.data.SmsReceiver.onReceive(SmsReceiver.kt:30)",
            "  at android.app.ActivityThread.handleReceiver(ActivityThread.java:4512)",
            "",
            "\"DefaultDispatcher-worker-1\" prio=5 tid=20 Runnable"
        )
        val trace = PhoneHealthReader.mainThread(report)!!
        val own = "com.relay.agent.data.SmsReceiver.onReceive(SmsReceiver.kt:30)"
        assertTrue(trace.startsWith(own))
        assertTrue(trace.contains("sun.misc.Unsafe.park"))
        assertTrue(!trace.contains("HeapTaskDaemon") && !trace.contains("Object.wait"))
        assertNull(PhoneHealthReader.mainThread(listOf("no threads here")))
    }
}
