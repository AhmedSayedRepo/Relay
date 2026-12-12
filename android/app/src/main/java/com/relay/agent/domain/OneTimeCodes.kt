package com.relay.agent.domain

/** One-time codes and passwords: never sent to Relay, from an SMS or a notification. */
object OneTimeCodes {
    private val SECRET = Regex(
        "OTP|one[- ]time|verification code|password|\\bPIN\\b|" +
            "رمز التحقق|كود التحقق|رمز التفعيل|كلمة السر|كلمة المرور",
        RegexOption.IGNORE_CASE
    )

    fun inText(text: String): Boolean = SECRET.containsMatchIn(text)
}
