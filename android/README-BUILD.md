# بناء Le Roi AI v2.1 (أندرويد أصلي — مسار تحديث التطبيق)

مشروع Kotlin بنقي **إطار النظام فقط** — لا androidx ولا Material ولا أي مكتبة
خارجية: بناء أسرع، APK أصغر، ونفس النتيجة محلياً وفي CI حرفياً.

## الهوية

| البند | القيمة |
|---|---|
| applicationId | `com.leroi.ceramique` |
| الإصدار الحالي | versionName 2.1 — versionCode 8 (يتزايد تلقائياً في CI) |
| minSdk / targetSdk | 26 (أندرويد 8) / 34 (أندرويد 14) |
| التوقيع | `leroi.keystore` — alias `leroi` — **لا يُرفع للمستودع أبداً** |

## البناء عبر CI (المسار الرسمي)

`.github/workflows/build-apk.yml` يبنى عند أي تغيير في `android/**`:
يستخرج المفتاح من السر `KS_KEYSTORE_B64` (ناتج `base64 leroi.keystore`) وكلمة
المرور من `KS_PASS`، يزيد `versionCode` تلقائياً +1 عن `app_version.json`،
يبني APK موقّعاً، ويرتكب `app_latest.apk` + `app_version.json` + `SHA256SUMS-app.txt`
على الجذر — فيصل إشعار التحديث لكل الهواتف فور نشر Render.

ضبط السر مرة واحدة: GitHub → Settings → Secrets → Actions →
`KS_KEYSTORE_B64` و `KS_PASS`. بلا سر يعمل البناء بمفتاح مؤقت مع تحذير —
**لا توزّع APK مبنياً بمفتاح مؤقت** (التثبيت فوق النسخ الحالية سيرفض).

## البناء المحلي (بديل بلا Gradle)

`bash build-apk-local.sh` — نفس سلسلة الأدوات الرسمية (aapt2 → kotlinc → d8 →
zipalign → apksigner) بمتغيرات على رأس الملف تحدد مسارات SDK والمفتاح.
المخرجات: `LeRoi-AI-v<الإصدار>.apk` موقّع ومُتحقق منه.

## لماذا بلا androidx؟

نسخة 2.0 الأولى اعتمدت appcompat/Material3 وكانت مصادرها لا تُترجم أصلاً
(استيرادات ناقصة، دوال بلا تعريف، ثوابت غير موجودة في SDK). النسخة 2.1
إصلاح جذري: `Activity` بدل `AppCompatActivity`، إذنيات إطار النظام مباشرة،
`LeroiApkProvider` بدل `FileProvider`، وثيم `android:Theme.Material` —
الوظائف كما هي والبناء متطابق في كل بيئة (بعيداً عن النسخ العشوائية).

## الفصل عن وكيل Le Roi AI

هذا المشروع = **مسار تحديث التطبيق** (`app_version.json` + `app_latest.apk`).
تحديثات الوكيل (سجل `agent_versions` داخل الخادم، اقتراحات داخل المحادثة)
لا ترفع `versionCode` هنا ولا تلمس ملفات هذا المشروع — والعكس صحيح.
