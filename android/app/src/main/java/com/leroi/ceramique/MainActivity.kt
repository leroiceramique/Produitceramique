package com.leroi.ceramique

import android.Manifest
import android.annotation.SuppressLint
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import android.view.View
import android.webkit.CookieManager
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

// v248 (parity): لم يعد التطبيق يخفي أي خدمة من صفحة الويب — كل المزايا والخدمات
// تظهر على الويب وتطبيق الأندرويد معاً بلا استثناء (بطلب المالك الصريح):
// ⚙️ الإعدادات (الملف الشخصي، الثيمات، التحديثات، محادثة Le Roi AI وسجلها القابل
// للتنزيل، الأمان، التثبيت) كلها داخل التطبيق من نفس الصفحة التي يخدمها الخادم.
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
        web.webChromeClient = WebChromeClient()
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
    }
}
