# Le Roi Companion — تطبيق أندرويد (M3: الهيكل الأساسي)

> **حالة صادقة:** هذا الهيكل مكتوب كاملاً ومراجع منطقياً لكنه **لم يُجمَّع داخل بيئة
> التدقيق** (لا توجد حزمة Android SDK هنا). البناء والتشغيل الفعليان يحدثان في
> Android Studio عندك (المرحلة الرابعة من الخطة تضيف الاستدعاء الصوتي الكامل
> وشاشة الجلسة النهائية قبل أي استخدام حقيقي). لا توزّع هذه النسخة للمستخدمين —
> إنها أساس تطوير فقط.

## ما المنجز في هذا الهيكل

| وحدة المواصفة | الملف | الحالة |
|---|---|---|
| ApiClient | `api/ApiClient.kt` | كامل — OkHttp، X-Companion-Token، فشل شبكة صريح |
| SecureAuthenticationManager | `api/SecureAuthenticationManager.kt` | كامل — EncryptedSharedPreferences، دوران التجديد، تجديد تلقائي عند 401 |
| DeviceCompatibilityManager | `compatibility/DeviceCompatibilityManager.kt` | كامل — فحص 7 طرق مع السبب والبديل |
| VoiceAssistantService | `activation/VoiceAssistantService.kt` | إطار نظام حقيقي (VoiceInteractionSessionService) |
| ActivationManager | `activation/ActivationManager.kt` | كامل — بلا اعتراض أزرار محمية |
| SpeechRecognitionManager | `voice/SpeechRecognitionManager.kt` | كامل — التعرف النظامي، اكتشاف التوافر، رسائل عربية |
| TextToSpeechManager | `voice/TextToSpeechManager.kt` | كامل — نطق النظام، مقاطعة فورية |
| AssistantSessionManager + OpKeys | `session/AssistantSessionManager.kt` | كامل — سياق محلي، مقاطعة بالتسلسل، op_key مستقر |
| ActionExecutor | `session/AssistantSessionManager.kt` | كامل — execute مع op_key، stop، status |
| OfflineFallbackManager | `offline/OfflineFallbackManager.kt` | كامل — طابور JSON بحد 15 محاولة (نمط الخادم) |
| FloatingAssistantManager | `ui/FloatingAssistantManager.kt` | أساس عامل — يفعل بعد منح الإذن يدوياً |
| CompanionTileService | `ui/CompanionTileService.kt` | كامل — البلاطة أثبت طريقة عبر OEM |
| DeviceCompatibilityScreen | مدمجة في `MainActivity.kt` (تصميم أولي) | تُصمم نهائياً في M4 |

## البناء

```bash
# داخل مجلد المشروع (يتطلب Android Studio Koala أو أحدث + JDK 17)
./gradlew assembleDebug          # نسخة تطوير
./gradlew assembleRelease        # نسخة توزيع — توقيع من البيئة:
# COMPANION_STORE_FILE / COMPANION_STORE_PASS / COMPANION_KEY_ALIAS / COMPANION_KEY_PASS
```

## الصلاحيات (الحد الأدنى)

- `INTERNET` — الاتصال بخادم الشركة فقط.
- `RECORD_AUDIO` — داخل جلسة مرئية نشطة فقط. **لا ميكروفون خلفي** (أندرويد 14+ يمنع بدء خدمة ميكروفون من الخلفية، وهذا مقصود وشرط المواصفة).
- `POST_NOTIFICATIONS` — تنبيهات الرد عند الخلفية (تُطلب لطيفاً من 13+).
- `SYSTEM_ALERT_WINDOW` — الزر العائم، منح يدوي بلا إجبار.
- بلا `ACCESSIBILITY_SERVICE` كأداة تحايل، وبلا اعتراض زر Power إطلاقاً.

## الأمان

- لا مفتاح API داخل APK (المصادقة برموز صادرة من الخادم؛ التوكن الجهازي مشفر بـKeystore عبر EncryptedSharedPreferences).
- عنوان الخادم قابل للتغيير لكل شركة (حقل في التخزين المشفر) — أساس White-label في M8.
- التوكن الجهازي يُعرض مرة واحدة عند الاقتران فقط ولا يُسجل في أي log.

## إعداد الاقتران (مجرّب على الخادم M2)

1. في PWA الشركة: زر 📱 «أجهزة Companion» ← إنشاء رمز ربط (6 محارف، 15 دقيقة، استعمال واحد).
2. في التطبيق: «اقتران جهاز برمز اللوحة» ← إدخال الرمز ← الخادم يصدر `device_token`.
3. التطبيق يفتح جلسة (وصول 15 د + تجديد 30 يوم بدوران) ويعمل فوراً بالقواعد المحلية على الخادم — **صفر تكلفة AI**.

## ما بعده (M4+)

- شاشة الجلسة الكاملة (تصميم هوية RTL نهائي) + الاستدعاء الصوتي عبر المساعد الافتراضي من الضغط المطوّل.
- فتح فئة B (كتابة) بعد اختبارات M5: نفس `ActionExecutor.execute` يعمل بلا تغيير جهازي — التفعيل خادمي حصراً (`COMPANION_EXEC_ENABLED=1`).
- Hotword إضافي فقط حيث يعلن النظام دعمه (المشترط في المواصفة).
