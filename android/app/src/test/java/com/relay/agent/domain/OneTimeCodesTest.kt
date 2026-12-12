package com.relay.agent.domain

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class OneTimeCodesTest {
    @Test
    fun aCodeNextToItsWordIsKeptOnThePhone() {
        for (text in listOf(
            "Amount credited with reference 123. Your OTP is 4821",
            "Amount received with reference 9, رمز التحقق 5521",
            "Your OTP for transaction is 123456. Valid 5 min",
            "482193 is your verification code",
            "كود التحقق الخاص بك هو ٤٨٢١",
            "Use 7731 as your one-time password"
        )) {
            assertTrue(text, OneTimeCodes.inText(text))
        }
    }

    @Test
    fun aTransferWithASafetyFooterIsStillSent() {
        for (text in listOf(
            "Your account was credited with EGP 1500.00 from Ahmed. Never share your OTP or PIN",
            "Never share your OTP. Amount 1500 EGP credited to 1234",
            "تم إيداع 2500 جنيه في حسابك. لا تشارك كلمة السر مع أي شخص",
            "لا تشارك رمز التحقق مع أي شخص تم تحويل 1500 جنيه",
            "InstaPay: received 3000 EGP from x. Do not share your PIN",
            "Transfer of 1200 EGP received Ref 99887766"
        )) {
            assertFalse(text, OneTimeCodes.inText(text))
        }
    }
}
