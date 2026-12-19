package com.leroi.ceramique

import android.Manifest
import android.annotation.SuppressLint
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.provider.Settings
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import android.speech.tts.TextToSpeech
import android.view.View
import android.webkit.CookieManager
import android.webkit.JavascriptInterface
import android.webkit.PermissionRequest
import android.webkit.URLUtil
import android.webkit.WebChromeClient
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Button
import android.widget.EditText
import android.widget.ProgressBar
import android.widget.TextView
import android.widget.Toast
import androidx.appcompat.app.AppCompatActivity
import androidx.core.app.ActivityCompat
import androidx.core.content.ContextCompat
import java.lang.ref.WeakReference
import kotlin.concurrent.thread

// v251 (parity صوتي كامل): زر الميكروفون يعمل الآن داخل التطبيق فعلياً —
// 1) جسر LeroiMic الأصلي: التعرف النظامي (ar-DZ ثم ar) يُشغَّل من صفحة Le Roi AI
//    ويعيد النتيجة إلى الصفحة نفسها (window.leroiMicOnResult / leroiMicOnError) —
//    هذا المسار الأول في محرك الميكروفون بالخادم، فلا يبقى المسار ميتاً كما كان.
// 2) WebChromeClient.onPermissionRequest: يمنح الويب فيو الميكروفون فعلياً —
//    فيعمل المسار الثاني (التسجيل ← الخادم ← /api/agent/voice) داخل التطبيق أيضاً.
//    السبب الجذري سابقاً: WebChromeClient() الفارغ كان يرفض كل طلب إذن صامتاً
//    رغم أن RECORD_AUDIO ممنوح للتطبيق — «له الصلاحية ولا يعمل» حرفياً.
// 3) جسر LeroiTts: نطق ردود الوكيل صوتياً داخل التطبيق (speechSynthesis لا يعمل
//    في WebView) بنفس نمط الفقاعة العائمة.
// ولم يتغير شيء آخر: كل الخدمات تظهر في التطبيق كما في الويب (v248 parity).
private const val JS_ALIGN_TOPBAR = "(function(){try{" +
        "var b=document.getElementById('btnSet');if(b){b.style.display='';}" +
        "var p=document.getElementById('setPanelWrap');if(p){p.style.display='';}" +
        "}catch(e){}})();"

class MainActivity : AppCompatActivity() {

    companion object {
        @Volatile
        var instance: WeakReference<MainActivity>? = null
    }

    private lateinit var web: WebView
    private lateinit var progress: ProgressBar
    private lateinit var loginScreen: View
    private lateinit var urlInput: EditText
    private lateinit var userInput: EditText
    private lateinit var passInput: EditText
    private lateinit var btnConnect: Button
    private lateinit var loginStatus: TextView

    private val ui = Handler(Looper.getMainLooper())
    private var recognizer: SpeechRecognizer? = null
    private var nativeListening = false
    private var nativeLangIndex = 0
    private var nativeTimeout: Runnable? = null
    private val NATIVE_LANGS = arrayOf("ar-DZ", "ar", "ar-SA")

    private var tts: TextToSpeech? = null
    private var ttsReady = false

    private var pendingWebPermission: PermissionRequest? = null

    private val refreshReceiver = object : android.content.BroadcastReceiver() {
        override fun onReceive(context: Context?, intent: Intent?) {
            if (web.visibility == View.VISIBLE) web.reload()
        }
    }

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        instance = WeakReference(this)
        setContentView(R.layout.activity_main)

        web = findViewById(R.id.web)
        progress = findViewById(R.id.progress)
        loginScreen = findViewById(R.id.loginScreen)
        urlInput = findViewById(R.id.urlInput)
        userInput = findViewById(R.id.userInput)
        passInput = findViewById(R.id.passInput)
        btnConnect = findViewById(R.id.btnConnect)
        loginStatus = findViewById(R.id.loginStatus)

        setupWebView()

        urlInput.setText(Prefs.serverUrl(this))
        userInput.setText(Prefs.get(this, Prefs.USERNAME))

        btnConnect.setOnClickListener { connect(false) }

        requestRuntimePermissions()

        if (Prefs.hasSavedLogin(this)) connect(true)

        Updater.check(this)
    }

    override fun onResume() {
        super.onResume()
        androidx.core.content.ContextCompat.registerReceiver(
            this, refreshReceiver, android.content.IntentFilter(BubbleService.ACTION_REFRESH),
            androidx.core.content.ContextCompat.RECEIVER_NOT_EXPORTED
        )
        maybeStartBubble()
    }

    override fun onPause() {
        super.onPause()
        try { unregisterReceiver(refreshReceiver) } catch (_: Exception) {}
    }

    override fun onDestroy() {
        instance = null
        try { cancelNative() } catch (_: Exception) {}
        try { recognizer?.destroy() } catch (_: Exception) {}
        try { tts?.stop(); tts?.shutdown() } catch (_: Exception) {}
        web.destroy()
        super.onDestroy()
    }

    @Deprecated("Deprecated in Java")
    override fun onBackPressed() {
        if (web.visibility == View.VISIBLE && web.canGoBack()) web.goBack() else super.onBackPressed()
    }

    /** تحديث بيانات الواجهة بعد أي حركة صوتية من الفقاعة */
    fun refreshData() {
        if (web.visibility == View.VISIBLE) {
            syncSessionToWeb()
            web.evaluateJavascript("location.reload();", null)
        }
    }

    override fun onRequestPermissionsResult(
        requestCode: Int, permissions: Array<out String>, grantResults: IntArray
    ) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        if (requestCode == 200 && grantResults.isNotEmpty() &&
            grantResults[0] == PackageManager.PERMISSION_GRANTED
        ) {
            // ربّع الموافقة المتأخرة: طلب إذن WebView معلّق بانتظار المستخدم
            val req = pendingWebPermission
            pendingWebPermission = null
            if (req != null) {
                try {
                    val res = req.resources.filter { it == PermissionRequest.RESOURCE_AUDIO_CAPTURE }
                    if (res.isNotEmpty()) req.grant(res.toTypedArray()) else req.deny()
                } catch (_: Exception) {}
            }
        }
    }

    // -------------------------------------------------------------- الدخول

    private fun connect(auto: Boolean) {
        var url = (if (auto) Prefs.serverUrl(this) else urlInput.text.toString()).trim().trimEnd('/')
        val user = (if (auto) Prefs.get(this, Prefs.USERNAME) else userInput.text.toString()).trim()
        val pass = if (auto) Prefs.get(this, Prefs.PASSWORD) else passInput.text.toString()

        if (!auto) {
            if (url.isEmpty() || user.isEmpty() || pass.isEmpty()) {
                loginStatus.text = "املأ جميع الحقول أولاً"
                return
            }
            if (!url.startsWith("http://") && !url.startsWith("https://")) url = "https://$url"
            urlInput.setText(url)
            loginScreen.visibility = View.GONE
            progress.visibility = View.VISIBLE
        }
        loginStatus.text = ""

        thread {
            var err: String? = null
            try {
                LeroiApi.login(this, url, user, pass)
            } catch (e: Exception) {
                err = e.message
            }
            runOnUiThread {
                progress.visibility = View.GONE
                if (err == null) openApp() else {
                    loginStatus.text = err
                    showLogin()
                }
            }
        }
    }

    private fun openApp() {
        loginScreen.visibility = View.GONE
        progress.visibility = View.GONE
        web.visibility = View.VISIBLE
        // مزامنة كوكي الجلسة مع الويب فيو لفتح اللوحة مسجّلاً مباشرة
        syncSessionToWeb()
        web.loadUrl(Prefs.serverUrl(this) + "/pwa.html")
        maybeStartBubble()
        Updater.check(this)
    }

    private fun showLogin() {
        web.visibility = View.GONE
        loginScreen.visibility = View.VISIBLE
        passInput.setText(Prefs.get(this, Prefs.PASSWORD))
    }

    // -------------------------------------------------------------- أدوات

    /** نسخ كوكي الجلسة pwa_sess إلى WebView حتى تفتح اللوحة مسجّلاً مباشرة */
    private fun syncSessionToWeb() {
        val sess = Prefs.getSession(this)
        if (sess.isEmpty()) return
        try {
            val cm = CookieManager.getInstance()
            cm.setAcceptCookie(true)
            cm.setCookie(Prefs.serverUrl(this), "pwa_sess=$sess; Path=/")
            cm.flush()
        } catch (_: Exception) {}
    }

    private fun setupWebView() {
        web.settings.apply {
            javaScriptEnabled = true
            domStorageEnabled = true
            mediaPlaybackRequiresUserGesture = false
            mixedContentMode = WebSettings.MIXED_CONTENT_ALWAYS_ALLOW
            userAgentString = "$userAgentString LeRoiAndroid/2.0"
        }
        CookieManager.getInstance().setAcceptCookie(true)
        // v251: جسور الصوت — مسار المحرك الأول (نظامي) والنطق داخل التطبيق
        web.addJavascriptInterface(MicBridge(), "LeroiMic")
        web.addJavascriptInterface(TtsBridge(), "LeroiTts")
        web.webChromeClient = object : WebChromeClient() {
            override fun onPermissionRequest(request: PermissionRequest?) {
                val req = request ?: return
                runOnUiThread {
                    val audio = req.resources.filter { it == PermissionRequest.RESOURCE_AUDIO_CAPTURE }
                    if (audio.isEmpty()) {
                        try { req.deny() } catch (_: Exception) {}
                        return@runOnUiThread
                    }
                    if (micGranted()) {
                        try { req.grant(audio.toTypedArray()) } catch (_: Exception) {}
                    } else {
                        // إذن التطبيق غير ممنوح بعد: اطلبها ثم ربّع الموافقة عند العودة
                        pendingWebPermission = req
                        ActivityCompat.requestPermissions(
                            this@MainActivity, arrayOf(Manifest.permission.RECORD_AUDIO), 200
                        )
                    }
                }
            }
        }
        // v248 (parity): دعم التنزيل داخل التطبيق — سجل محادثات Le Roi AI وAPK التحديث
        // يُحفظان في مجلد التنزيلات مع كوكيز الجلسة نفسها، كما تماماً في متصفح الويب.
        web.setDownloadListener { url, _, contentDisposition, mimeType, _ ->
            try {
                val req = android.app.DownloadManager.Request(Uri.parse(url))
                req.addRequestHeader("Cookie", CookieManager.getInstance().getCookie(url))
                req.setNotificationVisibility(android.app.DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED)
                val name = URLUtil.guessFileName(url, contentDisposition, mimeType)
                req.setDestinationInExternalPublicDir(android.os.Environment.DIRECTORY_DOWNLOADS, name)
                if (!mimeType.isNullOrEmpty()) req.setMimeType(mimeType)
                val dm = getSystemService(android.content.Context.DOWNLOAD_SERVICE) as android.app.DownloadManager
                dm.enqueue(req)
                Toast.makeText(this, "⬇️ بدأ التنزيل: $name — في مجلد التنزيلات", Toast.LENGTH_LONG).show()
            } catch (_: Exception) {
                try { startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url))) } catch (_: Exception) {}
            }
        }
        web.webViewClient = object : WebViewClient() {
            override fun onPageFinished(view: WebView?, url: String?) {
                // v248: ضمان ظهور زر الإعدادات ولوحتها (parity كامل مع الويب)
                view?.evaluateJavascript(JS_ALIGN_TOPBAR, null)
            }

            override fun shouldOverrideUrlLoading(view: WebView?, url: String?): Boolean {
                val u = url ?: return true
                return if (u.startsWith("http://") || u.startsWith("https://")) false else {
                    try { startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(u))) } catch (_: Exception) {}
                    true
                }
            }
        }
    }

    private fun requestRuntimePermissions() {
        val perms = mutableListOf<String>()
        if (ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO)
            != PackageManager.PERMISSION_GRANTED
        ) perms.add(Manifest.permission.RECORD_AUDIO)
        if (Build.VERSION.SDK_INT >= 33 &&
            ContextCompat.checkSelfPermission(this, Manifest.permission.POST_NOTIFICATIONS)
            != PackageManager.PERMISSION_GRANTED
        ) perms.add(Manifest.permission.POST_NOTIFICATIONS)
        if (perms.isNotEmpty()) ActivityCompat.requestPermissions(this, perms.toTypedArray(), 100)
    }

    private fun micGranted() =
        ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED

    private fun maybeStartBubble() {
        if (!Prefs.hasSavedLogin(this)) return
        if (!Settings.canDrawOverlays(this)) {
            Toast.makeText(this, "امنح إذن «الظهور فوق التطبيقات» لتظهر الفقاعة", Toast.LENGTH_LONG).show()
            try {
                startActivity(
                    Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION, Uri.parse("package:$packageName"))
                )
            } catch (_: Exception) {}
            return
        }
        if (!micGranted()) {
            requestRuntimePermissions()
            return
        }
        if (!BubbleService.running) {
            try { startForegroundService(Intent(this, BubbleService::class.java)) } catch (_: Exception) {}
        }
        initTtsOnce()
    }

    // -------------------------------------------------------------- جسر الصوت الأصلي
    // نفس محرك الفقاعة — الصفحة تستدعي LeroiMic.start() والنتيجة تعود للصفحة نفسها:
    // window.leroiMicOnResult(النص) أو window.leroiMicOnError(الرمز) كما يتوقع محرك
    // الميكروفون في الخادم (المسار 0 nativeStart قبل مسار الويب ومسار التسجيل).

    private inner class MicBridge {
        @JavascriptInterface
        fun start() {
            ui.post { startNativeRecognition() }
        }

        @JavascriptInterface
        fun stop() {
            ui.post { cancelNative() }
        }

        @JavascriptInterface
        fun isReady(): Boolean = micGranted() && SpeechRecognizer.isRecognitionAvailable(this@MainActivity)
    }

    private inner class TtsBridge {
        @JavascriptInterface
        fun speak(text: String?) {
            val t = (text ?: "").trim()
            if (t.isEmpty()) return
            ui.post {
                if (!ttsReady) initTtsOnce()
                val cut = if (t.length > 240) t.substring(0, 240) + "…" else t
                try { tts?.speak(cut, TextToSpeech.QUEUE_FLUSH, null, "leroi_reply") } catch (_: Exception) {}
            }
        }

        @JavascriptInterface
        fun stop() {
            ui.post { try { tts?.stop() } catch (_: Exception) {} }
        }
    }

    private fun initTtsOnce() {
        if (tts != null || ttsReady) return
        try {
            tts = TextToSpeech(this) { status ->
                ttsReady = status == TextToSpeech.SUCCESS
                if (ttsReady) {
                    try { tts?.language = java.util.Locale("ar", "DZ") } catch (_: Exception) {}
                }
            }
        } catch (_: Exception) {}
    }

    private fun startNativeRecognition() {
        if (nativeListening) return
        if (!micGranted()) {
            ActivityCompat.requestPermissions(this, arrayOf(Manifest.permission.RECORD_AUDIO), 100)
            return
        }
        if (!SpeechRecognizer.isRecognitionAvailable(this)) {
            jsMicError("no-engine")
            return
        }
        if (recognizer == null) {
            recognizer = SpeechRecognizer.createSpeechRecognizer(this)
            recognizer?.setRecognitionListener(nativeListener)
        }
        nativeListening = true
        if (nativeLangIndex >= NATIVE_LANGS.size) nativeLangIndex = 0
        val intent = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
            putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
            putExtra(RecognizerIntent.EXTRA_LANGUAGE, NATIVE_LANGS[nativeLangIndex])
            putExtra(RecognizerIntent.EXTRA_LANGUAGE_PREFERRED, NATIVE_LANGS[nativeLangIndex])
            putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true)
        }
        try {
            recognizer?.startListening(intent)
            nativeTimeout = Runnable {
                try { recognizer?.stopListening() } catch (_: Exception) {}
            }
            ui.postDelayed(nativeTimeout!!, 10000L)
        } catch (_: Exception) {
            nativeListening = false
            jsMicError("no-engine")
        }
    }

    private fun cancelNative() {
        nativeListening = false
        nativeTimeout?.let { ui.removeCallbacks(it) }
        nativeTimeout = null
        try { recognizer?.stopListening() } catch (_: Exception) {}
    }

    private fun jsMicResult(text: String) {
        val safe = text.replace("\\", "\\\\").replace("'", "\\'").replace("\n", " ").trim()
        web.evaluateJavascript("try{window.leroiMicOnResult('$safe')}catch(e){}", null)
    }

    private fun jsMicError(code: String) {
        web.evaluateJavascript("try{window.leroiMicOnError('$code')}catch(e){}", null)
    }

    private val nativeListener = object : RecognitionListener {
        override fun onReadyForSpeech(params: Bundle?) {}
        override fun onBeginningOfSpeech() {}
        override fun onRmsChanged(rmsdB: Float) {}
        override fun onBufferReceived(buffer: ByteArray?) {}
        override fun onEndOfSpeech() {}
        override fun onEvent(eventType: Int, params: Bundle?) {}
        override fun onPartialResults(partialResults: Bundle?) {}

        override fun onError(error: Int) {
            nativeListening = false
            nativeTimeout?.let { ui.removeCallbacks(it) }
            nativeTimeout = null
            when (error) {
                SpeechRecognizer.ERROR_NO_MATCH, SpeechRecognizer.ERROR_SPEECH_TIMEOUT ->
                    jsMicError("no-match")
                SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS -> jsMicError("permission")
                // لغة غير مدعومة → جرّب اللغة التالية ثم المسار الأدنى في الصفحة يتكفل
                12 -> { // SpeechRecognizer.ERROR_LANGUAGE_NOT_SUPPORTED (API 29+)
                    nativeLangIndex++
                    if (nativeLangIndex < NATIVE_LANGS.size) startNativeRecognition() else jsMicError("no-match")
                }
                else -> jsMicError("engine")
            }
        }

        override fun onResults(results: Bundle?) {
            nativeListening = false
            nativeTimeout?.let { ui.removeCallbacks(it) }
            nativeTimeout = null
            val text = results?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull()?.trim()
            if (!text.isNullOrEmpty()) jsMicResult(text) else jsMicError("no-match")
        }
    }
}
