@file:Suppress("ktlint:standard:function-naming")

package com.relay.agent.presentation

import android.content.Context
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.core.content.edit
import com.relay.agent.R

/** One app version's changes, in English and Arabic. */
data class ReleaseNote(val en: List<String>, val ar: List<String>)

/** What changed in each app version. Add an entry before each Android release. */
object ReleaseNotes {
    val byVersion: Map<String, ReleaseNote> = mapOf(
        "1.0.8" to ReleaseNote(
            en = listOf(
                "The connect-code field and Connect button stay above the keyboard " +
                    "while you type."
            ),
            ar = listOf(
                "خانة كود الربط وزرار Connect بيفضلوا فوق الكيبورد وانت بتكتب."
            )
        ),
        "1.0.7" to ReleaseNote(
            en = listOf(
                "Relay now updates itself a few minutes after a new version is out: " +
                    "nothing to tap on Android 12 and later.",
                "After an update, Relay asks only for a permission that is really " +
                    "missing; InstaPay's reader reconnects by itself.",
                "Bank SMS that end with a warning such as \"never share your OTP or " +
                    "PIN\" reach Relay again.",
                "Removing an extra photo folder also drops its photos still waiting " +
                    "to be sent."
            ),
            ar = listOf(
                "Relay بقى بيحدّث نفسه لوحده بعد نزول الإصدار الجديد بدقايق: " +
                    "من غير أي ضغطة على أندرويد 12 وأحدث.",
                "بعد التحديث، Relay بيطلب بس الإذن الناقص فعلاً، " +
                    "وقارئ إنستاباي بيرجع يتوصل لوحده.",
                "رسايل البنك اللي في آخرها تحذير زي \"متشاركش كلمة السر أو الـ OTP\" " +
                    "بقت بتوصل Relay تاني.",
                "شيل فولدر صور إضافي بيشيل كمان صوره اللي لسه مستنية تتبعت."
            )
        ),
        "1.0.6" to ReleaseNote(
            en = listOf(
                "Relay Bank SMS reads notifications from the real InstaPay app only.",
                "One-time codes and passwords in an SMS never leave the phone.",
                "Turning off SMS or photo sharing in Relay deletes anything still " +
                    "waiting to be sent.",
                "Crash reports sent to the dashboard no longer include any message text.",
                "The apps and the dashboard share one version number.",
                "Safer reading of receipt photos on the server (security updates)."
            ),
            ar = listOf(
                "Relay Bank SMS بقى يقرا الإشعارات من تطبيق إنستاباي الحقيقي بس.",
                "أكواد التحقق وكلمات السر اللي في الرسايل عمرها ما بتطلع من الموبايل.",
                "لو قفلت مشاركة الرسايل أو الصور في Relay، أي حاجة لسه مستنية " +
                    "تتبعت بتتمسح.",
                "تقارير الأعطال اللي بتروح للوحة مبقاش فيها أي كلام من الرسايل.",
                "التطبيقات واللوحة بقى ليهم رقم نسخة واحد.",
                "قراية صور الإيصالات على السيرفر بقت أأمن (تحديثات أمان)."
            )
        ),
        "1.0.5" to ReleaseNote(
            en = listOf(
                "Relay Bank SMS reads notifications from the real InstaPay app only.",
                "One-time codes and passwords in an SMS never leave the phone.",
                "Turning off SMS or photo sharing in Relay deletes anything still " +
                    "waiting to be sent.",
                "Crash reports sent to the dashboard no longer include any message text."
            ),
            ar = listOf(
                "Relay Bank SMS بقى يقرا الإشعارات من تطبيق إنستاباي الحقيقي بس.",
                "أكواد التحقق وكلمات السر اللي في الرسايل عمرها ما بتطلع من الموبايل.",
                "لو قفلت مشاركة الرسايل أو الصور في Relay، أي حاجة لسه مستنية " +
                    "تتبعت بتتمسح.",
                "تقارير الأعطال اللي بتروح للوحة مبقاش فيها أي كلام من الرسايل."
            )
        ),
        "0.9.9" to ReleaseNote(
            en = listOf(
                "Relay Bank SMS reads every InstaPay notification with an amount, " +
                    "so a change in InstaPay's wording no longer stops them.",
                "After every update, Relay Bank SMS asks you to turn its notification " +
                    "access off and on, and tells the dashboard if InstaPay's reader " +
                    "is not connected."
            ),
            ar = listOf(
                "Relay Bank SMS بقى يقرا أي إشعار إنستاباي فيه مبلغ، " +
                    "فلو إنستاباي غيّر كلام الإشعار مش هيقف.",
                "بعد كل تحديث، Relay Bank SMS هيطلب منك تقفل إذن الإشعارات وتفتحه تاني، " +
                    "وهيبلّغ اللوحة لو قارئ إنستاباي مش متوصل."
            )
        ),
        "0.9.4" to ReleaseNote(
            en = listOf(
                "Relay Bank SMS tells the dashboard when InstaPay notification access " +
                    "is off, so the team sees it right away.",
                "\"Later\" on the InstaPay notice now asks again the next time you open " +
                    "Relay, not only after the next update."
            ),
            ar = listOf(
                "Relay Bank SMS بيبلّغ اللوحة لو صلاحية إشعارات InstaPay اتقفلت، " +
                    "علشان الفريق يشوفها على طول.",
                "زرار \"بعدين\" في تنبيه InstaPay بقى يسأل تاني أول ما تفتح Relay، " +
                    "مش بعد التحديث الجاي بس."
            )
        ),
        "0.9.3" to ReleaseNote(
            en = listOf(
                "Relay asks for each permission it needs when one is off: SMS, " +
                    "the receipts folder, and installing its own updates.",
                "Coming back to Relay checks for a new version again; no need to " +
                    "close it first.",
                "A clearer update window, with the old and new version side by side."
            ),
            ar = listOf(
                "Relay بيطلب أي صلاحية محتاجها لو مقفولة: الرسايل، فولدر الإيصالات، " +
                    "وتثبيت تحديثاته.",
                "لما ترجع لـ Relay بيدوّر على نسخة جديدة تاني، من غير ما تقفله الأول.",
                "شكل أوضح لنافذة التحديث، والنسخة القديمة والجديدة جنب بعض."
            )
        ),
        "0.9.2" to ReleaseNote(
            en = listOf(
                "Relay Bank SMS asks for InstaPay notification access whenever it " +
                    "is off, and again after each update.",
                "It reconnects to InstaPay notifications by itself after an update."
            ),
            ar = listOf(
                "Relay Bank SMS بيطلب صلاحية إشعارات انستاباي لو مقفولة، " +
                    "وبيطلبها تاني بعد كل تحديث.",
                "بيرجع يقرا إشعارات انستاباي لوحده بعد التحديث."
            )
        ),
        "0.8.9" to ReleaseNote(
            en = listOf(
                "Photos in subfolders of the chosen folders are sent too, such as " +
                    "WhatsApp's Sent folder for pictures taken with its camera."
            ),
            ar = listOf(
                "الصور اللي جوه الفولدرات الفرعية بتتبعت كمان، زي فولدر Sent بتاع " +
                    "واتساب للصور اللي اتصورت بكاميرته."
            )
        ),
        "0.8.8" to ReleaseNote(
            en = listOf(
                "If the app can’t check for updates, it now says so, with Try again.",
                "The app spots settings that stop it syncing (notifications off, battery " +
                    "saver, battery limits, background data) and opens the screen to fix them."
            ),
            ar = listOf(
                "لو التطبيق مقدرش يشوف التحديثات بيقولك، وفيه زرار جرّب تاني.",
                "التطبيق بيكتشف الإعدادات اللي بتوقف المزامنة (الإشعارات، توفير البطارية، " +
                    "قيود البطارية، البيانات في الخلفية) ويفتحلك الشاشة اللي تصلّحها."
            )
        ),
        "0.8.7" to ReleaseNote(
            en = listOf(
                "Relay Bank SMS can also read InstaPay notifications as a second check.",
                "Relay Bank SMS now shows when a new version is ready."
            ),
            ar = listOf(
                "تطبيق رسايل البنك بقى يقدر يقرا إشعارات انستاباي كتأكيد تاني.",
                "تطبيق رسايل البنك بقى بيعرّفك لما يكون فيه نسخة جديدة."
            )
        ),
        "0.8.6" to ReleaseNote(
            en = listOf(
                "Bank SMS missed while the app was stopped are picked up automatically.",
                "Stays connected with a small notification, even when the app is closed."
            ),
            ar = listOf(
                "رسايل البنك اللي فاتت والتطبيق مقفول بقت بتتجاب لوحدها.",
                "بيفضل متصل بإشعار صغير، حتى لو التطبيق مقفول."
            )
        ),
        "0.8.5" to ReleaseNote(
            en = listOf("Sync no longer closes the app when a photo is large."),
            ar = listOf("المزامنة مبقتش تقفل التطبيق لما تكون الصورة كبيرة.")
        ),
        "0.8.3" to ReleaseNote(
            en = listOf(
                "If the app closes by itself, it tells Relay where, so it can be fixed.",
                "One button to stop battery saving from holding the app back."
            ),
            ar = listOf(
                "لو التطبيق قفل لوحده، بيبلّغ Relay بالسبب علشان يتصلّح.",
                "زرار واحد يمنع توفير البطارية من إنه يقيّد التطبيق."
            )
        ),
        "0.8.2" to ReleaseNote(
            en = listOf(
                "Relay Bank SMS also tells Relay why it was quiet, " +
                    "and if SMS access was removed."
            ),
            ar = listOf(
                "Relay Bank SMS كمان بيبلّغ Relay ليه كان ساكت، " +
                    "ولو إذن الرسايل اتشال."
            )
        ),
        "0.8.1" to ReleaseNote(
            en = listOf(
                "The app tells Relay why it was quiet (phone off, app closed by " +
                    "Android, battery saving), so the office sees the reason."
            ),
            ar = listOf(
                "التطبيق بيبلّغ Relay ليه كان ساكت (الموبايل مقفول، أندرويد قفل " +
                    "التطبيق، توفير البطارية)، فالمكتب يعرف السبب."
            )
        ),
        "0.7.1" to ReleaseNote(
            en = listOf(
                "Photos are sent one after another, so the server no longer says \"busy\".",
                "Sending problems are now explained in words."
            ),
            ar = listOf(
                "الصور بتتبعت ورا بعض، فالسيرفر مش هيقول «مشغول» تاني.",
                "مشاكل الإرسال بقت مكتوبة بكلام مفهوم."
            )
        ),
        "0.7.0" to ReleaseNote(
            en = listOf(
                "All waiting photos are sent in one go, not one every 15 minutes.",
                "Each sync rechecks the last 3 days: photos missed while offline are still sent.",
                "The waiting list keeps up to 300 photos instead of dropping the oldest after 20."
            ),
            ar = listOf(
                "كل الصور المنتظرة بتتبعت مرة واحدة، مش صورة كل ربع ساعة.",
                "كل مزامنة بتراجع آخر 3 أيام، فالصور اللي فاتت وقت انقطاع النت بتتبعت.",
                "قائمة الانتظار بتشيل لحد 300 صورة بدل ما ترمي الأقدم بعد 20."
            )
        ),
        "0.6.7" to ReleaseNote(
            en = listOf(
                "New \"Which folder should I choose?\" button: " +
                    "the WhatsApp and Bluetooth folder paths."
            ),
            ar = listOf(
                "جديد: زرار «أختار أنهي مجلد؟» تحت المجلدات " +
                    "يوضح مسار مجلد الواتساب والبلوتوث."
            )
        ),
        "0.6.5" to ReleaseNote(
            en = listOf(
                "Watch more than one folder: add Bluetooth or any other folder next to WhatsApp.",
                "New receipt images are sent within seconds instead of every 15 minutes.",
                "This 'What's new' window after each update."
            ),
            ar = listOf(
                "مراقبة أكثر من مجلد: أضف البلوتوث أو أي مجلد آخر بجانب الواتساب.",
                "صور الإيصالات الجديدة تُرسل خلال ثوانٍ بدلاً من كل 15 دقيقة.",
                "نافذة «الجديد» هذه بعد كل تحديث."
            )
        )
    )

    /** "0.6.5-receipts" and "0.6.5" share one entry. */
    fun forVersion(versionName: String): ReleaseNote? = byVersion[versionName.substringBefore('-')]
}

private const val PREFS = "relay_whats_new"
private const val SEEN = "seen_version"

/** Shown once after the app is updated to a version that has notes. */
@Composable
fun WhatsNewPrompt(versionName: String) {
    val context = LocalContext.current
    val note = ReleaseNotes.forVersion(versionName) ?: return
    val prefs = remember { context.getSharedPreferences(PREFS, Context.MODE_PRIVATE) }
    var open by remember { mutableStateOf(prefs.getString(SEEN, null) != versionName) }
    if (!open) return
    val close = {
        prefs.edit { putString(SEEN, versionName) }
        open = false
    }
    val items = if (AppLanguage.current(context) == "ar") note.ar else note.en
    AlertDialog(
        onDismissRequest = close,
        title = {
            Text(stringResource(R.string.whats_new_title, versionName.substringBefore('-')))
        },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                items.forEach { Text("• $it") }
            }
        },
        confirmButton = {
            TextButton(onClick = close) { Text(stringResource(R.string.whats_new_ok)) }
        }
    )
}
