package com.relay.agent.presentation

import com.relay.agent.domain.AgentStatus
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * After an update, silent or not, the app asks only for what is really
 * missing: what was granted before stays granted and shows no question.
 */
class PhoneCheckTest {
    // A phone set up before the update: everything allowed, still allowed.
    private val allowed = PhoneState(
        notificationsAllowed = true,
        instaPayAllowed = true,
        instaPayRecheck = false,
        instaPayAsleep = false,
        powerSave = false,
        batteryRestricted = false,
        backgroundRestricted = false,
        backgroundDataBlocked = false,
        installsAllowed = true
    )
    private val smsKept = AgentStatus(localSmsConsent = true, smsPermissionGranted = true)

    @Test
    fun nothingIsAskedAfterAnUpdateWhenNothingIsMissing() {
        for (smsCapture in listOf(true, false)) {
            assertEquals(emptyList<PhoneProblem>(), problemsFrom(allowed, smsCapture))
            assertEquals(emptyList<PhoneProblem>(), statusProblems(smsKept, smsCapture))
        }
    }

    @Test
    fun theReceiptsFolderKeptThroughTheUpdateAsksNothing() {
        val folder = AgentStatus(
            localImageConsent = true,
            serverImagesEnabled = true,
            approvedImageSourceId = "folder",
            imageAccessGranted = true,
            effectiveImageCollection = true
        )
        assertEquals(emptyList<PhoneProblem>(), statusProblems(folder, smsCapture = false))
        // The folder's access taken back: only that one is asked.
        assertEquals(
            listOf(PhoneProblem.FOLDER_LOST),
            statusProblems(
                folder.copy(imageAccessGranted = false, effectiveImageCollection = false),
                smsCapture = false
            )
        )
    }

    @Test
    fun onlyTheSmsPermissionTakenBackIsAsked() {
        val revoked = smsKept.copy(smsPermissionGranted = false)
        assertEquals(listOf(PhoneProblem.SMS_OFF), statusProblems(revoked, smsCapture = true))
        // The receipts app has no SMS at all, so never asks for it.
        assertEquals(emptyList<PhoneProblem>(), statusProblems(revoked, smsCapture = false))
        // SMS never turned on in the app: nothing to ask either.
        assertEquals(
            emptyList<PhoneProblem>(),
            statusProblems(AgentStatus(localSmsConsent = false), smsCapture = true)
        )
    }

    @Test
    fun onlyNotificationsTurnedOffAreAsked() {
        assertEquals(
            listOf(PhoneProblem.NOTIFICATIONS_OFF),
            problemsFrom(allowed.copy(notificationsAllowed = false), smsCapture = true)
        )
    }

    @Test
    fun instaPayAccessTurnedOffIsAskedOnlyOnTheBankApp() {
        val off = allowed.copy(instaPayAllowed = false)
        assertEquals(listOf(PhoneProblem.INSTAPAY_OFF), problemsFrom(off, smsCapture = true))
        assertEquals(emptyList<PhoneProblem>(), problemsFrom(off, smsCapture = false))
    }

    @Test
    fun installsNotAllowedIsAskedSoUpdatesCanInstallThemselves() {
        assertEquals(
            listOf(PhoneProblem.INSTALLS_OFF),
            problemsFrom(allowed.copy(installsAllowed = false), smsCapture = false)
        )
    }

    @Test
    fun noInstaPayQuestionWhenTheReaderReconnectedAfterTheUpdate() {
        val updatedAt = 1_000L
        // Connected again after the update (UpdateReceiver asks for it): no question.
        assertFalse(instaPayRecheckNeeded(true, connectedAt = 2_000L, updatedAt = updatedAt))
        // Left unconnected by the update: asked, since nothing would reach Relay.
        assertTrue(instaPayRecheckNeeded(false, connectedAt = 500L, updatedAt = updatedAt))
        // Connected only before the update: not proof it works now.
        assertTrue(instaPayRecheckNeeded(true, connectedAt = 500L, updatedAt = updatedAt))
        assertTrue(instaPayRecheckNeeded(null, connectedAt = 2_000L, updatedAt = updatedAt))
        assertEquals(
            listOf(PhoneProblem.INSTAPAY_RECHECK),
            problemsFrom(allowed.copy(instaPayRecheck = true), smsCapture = true)
        )
    }
}
