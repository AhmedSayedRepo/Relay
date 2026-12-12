package com.relay.operator

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class SavedExportTest {
    @Test
    fun onlyExcelUpToTheLimitIsSaved() {
        assertTrue(SavedExport.allowed(SavedExport.XLSX, 1000))
        assertFalse(SavedExport.allowed("application/vnd.android.package-archive", 1000))
        assertFalse(SavedExport.allowed("text/html", 1000))
        assertFalse(SavedExport.allowed(SavedExport.XLSX, 40 * 1024 * 1024))
    }

    @Test
    fun theSavedNameIsAlwaysAnExcelFile() {
        assertEquals("relay-report.xlsx", SavedExport.name("relay-report.xlsx"))
        assertEquals("update.apk.xlsx", SavedExport.name("update.apk"))
        assertEquals(".._.._etc_passwd.xlsx", SavedExport.name("../../etc/passwd"))
        assertEquals("relay-export.xlsx", SavedExport.name(""))
    }
}
