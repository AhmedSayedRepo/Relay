package com.relay.agent.domain

/**
 * One-time codes and passwords: never sent to Relay, from an SMS or a notification.
 *
 * A text is a code only when a code word stands next to the code itself
 * ("Your OTP is 4821", "رمز التحقق 5521", "4821 is your OTP"). A bank SMS
 * with a safety footer ("Never share your OTP or PIN", "لا تشارك كلمة السر")
 * is still a transfer and is sent: matching the word alone dropped those.
 */
object OneTimeCodes {
    private const val WORDS =
        "OTP|one[- ]time (?:code|password|pin)|verification code|activation code|" +
            "passcode|password|\\bPIN\\b|" +
            "رمز التحقق|كود التحقق|رمز التفعيل|كود التفعيل|كلمة السر|كلمة المرور|الرقم السري"
    private const val DIGIT = "[0-9٠-٩]"

    // Between the word and its code: no digit and no sentence end.
    private const val GAP = "[^0-9٠-٩\\n.!?؟،]"

    // Not part of a longer number, a decimal amount or a sum of money.
    private const val NOT_MONEY =
        "(?![0-9٠-٩]|[.,][0-9٠-٩]|\\s*(?:EGP|LE\\b|L\\.E|جنيه|ج\\.م))"

    private val CODE = Regex(
        "(?:$WORDS)$GAP{0,30}(?<![0-9٠-٩])$DIGIT{4,8}$NOT_MONEY" +
            "|(?<![0-9٠-٩.,])$DIGIT{4,8}(?![0-9٠-٩.,])$GAP{0,15}(?:$WORDS)",
        RegexOption.IGNORE_CASE
    )

    fun inText(text: String): Boolean = CODE.containsMatchIn(text)
}
