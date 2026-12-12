/** What changed in each version, newest first. The portal and the phone apps
 * share one version ("version" in package.json): raise it and add its entry
 * here and in WhatsNew.kt before each release. */
export type ReleaseNote = { version: string; date: string; en: string[]; ar: string[] };

export const releaseNotes: ReleaseNote[] = [
  {
    version: "1.0.6",
    date: "2026-12-12",
    en: [
      "Relay Bank SMS reads notifications from the real InstaPay app only.",
      "One-time codes and passwords in an SMS never leave the phone.",
      "Turning off SMS or photo sharing in Relay deletes anything still waiting to be sent.",
      "Crash reports sent to the dashboard no longer include any message text.",
      "The portal and the phone apps share one version number, shown at the bottom of the menu.",
      "The side menu scrolls on short screens, so its last items are always within reach.",
      "Phone lists show only to users who can open Devices, Bank SMS or Email settings.",
      "Safer reading of uploaded images on the server (security updates).",
      "Accepting an invite with an existing account now asks for that account's password.",
      "Password-reset emails are sent only from the platform's own email address.",
      "You change your own password from the Account page, where your current password is asked for.",
      "Signing out also ends any copy of that sign-in, on every device.",
    ],
    ar: [
      "Relay Bank SMS بقى يقرا الإشعارات من تطبيق إنستاباي الحقيقي بس.",
      "أكواد التحقق وكلمات السر اللي في الرسايل عمرها ما بتطلع من الموبايل.",
      "لو قفلت مشاركة الرسايل أو الصور في Relay، أي حاجة لسه مستنية تتبعت بتتمسح.",
      "تقارير الأعطال اللي بتروح للوحة مبقاش فيها أي كلام من الرسايل.",
      "البوابة وتطبيقات الموبايل بقى ليهم رقم نسخة واحد، ظاهر في آخر القايمة.",
      "القايمة الجانبية بقت بتسكرول في الشاشات القصيرة، فآخرها دايماً بيبان.",
      "قوايم الموبايلات بتظهر بس للي يقدر يفتح الأجهزة أو رسايل البنك أو إعدادات الإيميل.",
      "قراية الصور المرفوعة على السيرفر بقت أأمن (تحديثات أمان).",
      "قبول دعوة بحساب موجود بقى بيطلب كلمة سر الحساب ده.",
      "إيميلات استعادة كلمة السر بتتبعت من إيميل المنصة بس.",
      "كلمة السر بتاعتك بتتغيّر من صفحة الحساب، وهناك بتتسأل عن كلمة السر الحالية.",
      "تسجيل الخروج بيقفل كمان أي نسخة من الدخول ده، على أي جهاز.",
    ],
  },
  {
    version: "0.9.0",
    date: "2026-11-22",
    en: [
      "Shifts: close a shift, filter the dashboard by shift, and get its report by email in your portal language.",
      "Admins can allow or block each page and action for each user.",
      "Copies of a receipt wait in Review beside the first one, with a side-by-side compare.",
      "Blurry photos of a phone screen are zoomed and read again; unreadable photos go to Review.",
      "Each bank SMS shows whether the bank SMS, the InstaPay notification, or both proved the transfer.",
    ],
    ar: [
      "الورديات: اقفل الوردية، فلتر لوحة التحكم بالوردية، ووصلك تقريرها على الإيميل بلغة البوابة.",
      "الأدمن يقدر يسمح أو يمنع كل صفحة وكل إجراء لكل مستخدم.",
      "النسخ المكررة بتستنى في المراجعة جنب الإيصال الأول، مع مقارنة جنب بعض.",
      "صور شاشة الموبايل المهزوزة بتتكبّر وتتقري تاني، واللي مش مقروء بيروح للمراجعة.",
      "كل رسالة بنك بتوضح اللي أثبت التحويل: رسالة البنك، إشعار انستاباي، أو الاتنين.",
    ],
  },
  {
    version: "0.8.0",
    date: "2026-11-16",
    en: [
      "Receipts are confirmed when an incoming bank SMS with the same amount arrives the same day.",
      "Low-quality WhatsApp receipts are now read; payment requests are rejected and labelled.",
      "Photos that are not receipts are hidden from Transactions, Review and the dashboard.",
      "Transactions and Review use the same dates as the dashboard (when the image reached the phone), with time filters and newest first.",
      "Suggested reference, amount, sender and recipient are shown until confirmed.",
      "New setting: who receipts must be sent to (Email settings page).",
      "This 'What's new' window after each update.",
    ],
    ar: [
      "الإيصال بيتأكد لما توصل رسالة بنك واردة بنفس المبلغ في نفس اليوم.",
      "إيصالات الواتساب الضعيفة بقت بتتقري، وطلبات الدفع بتترفض وعليها علامة.",
      "الصور اللي مش إيصالات بتستخبى من المعاملات والمراجعة والداشبورد.",
      "المعاملات والمراجعة بقت بنفس تواريخ الداشبورد (وقت وصول الصورة للموبايل)، وفيها فلتر الوقت والأحدث الأول.",
      "المرجع والمبلغ والمرسل والمستلم المقترحين بيظهروا لحد ما يتأكدوا.",
      "إعداد جديد: الإيصالات لازم تتبعت لمين (صفحة إعدادات الإيميل).",
      "شاشة «الجديد» دي بعد كل تحديث.",
    ],
  },
];

const SEEN_KEY = "relay.whatsNewSeen";

export function seenVersion(): string | null {
  try { return window.localStorage.getItem(SEEN_KEY); } catch { return null; }
}

export function markSeen(version: string): void {
  try { window.localStorage.setItem(SEEN_KEY, version); } catch { /* storage off: show again next time */ }
}
