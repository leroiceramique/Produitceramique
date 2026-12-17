package com.leroi.ceramique

import android.Manifest
import android.annotation.SuppressLint
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Bundle
import android.provider.Settings
import android.view.View
import android.webkit.CookieManager
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Button
import android.widget.EditText
import android.widget.ProgressBar
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import androidx.appcompat.app.AppCompatActivity
import androidx.core.app.ActivityCompat
import androidx.core.content.ContextCompat

/**
 * الشاشة الرئيسية:
 * • دخول واحد (عنوان الخادم + اسم المستخدم + كلمة السر) ثم جلسة محفوظة.
 * • WebView يعرض واجهة المخزن مع إخفاء زر الإعدادات الخارجي ⚙️ ولوحة الصورة الشخصية
 *   (#btnSet و #setPanelWrap) — الإعدادات الحقيقية داخل التطبيق فقط وواجهة نظيفة.
 * • يشغّل الفقاعة الصوتية عند اكتمال الأذونات.
 */
class MainActivity : AppCompatActivity() {

    private lateinit var login: ScrollView
    private lateinit var urlInput: EditText
    private lateinit var userInput: EditText
    private lateinit var passInput: EditText
    private lateinit var btnConnect: Button
    private lateinit var loginStatus: TextView
    private lateinit var web: WebView
    private lateinit var progress: ProgressBar

    private val refreshReceiver = object : BroadcastReceiver() {
        override fun onReceive(c: Context?, i: Intent?) {
            if (login.visibility != View.VISIBLE) web.reload()
        }
    }

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_main)

        login = findViewById(R.id.login)
        urlInput = findViewById(R.id.urlInput)
        userInput = findViewById(R.id.userInput)
        passInput = findViewById(R.id.passInput)
        btnConnect = findViewById(R.id.btnConnect)
        loginStatus = findViewById(R.id.loginStatus)
        web = findViewById(R.id.web)
        progress = findViewById(R.id.progress)

        web.settings.javaScriptEnabled = true
        web.settings.domStorageEnabled = true
        web.webViewClient = object : WebViewClient() {
            override fun onPageFinished(view: WebView, url: String) {
                hideServerChrome(view)
                progress.visibility = View.GONE
            }
        }

        urlInput.setText(Prefs.getUrl(this))
        userInput.setText(Prefs.getUser(this))
        btnConnect.setOnClickListener { connect() }

        ContextCompat.registerReceiver(
            this, refreshReceiver,
            IntentFilter(BubbleService.ACTION_REFRESH_WEB),
            ContextCompat.RECEIVER_NOT_EXPORTED
        )

        if (Prefs.getUrl(this).isNotEmpty() && Prefs.getUser(this).isNotEmpty()) {
            progress.visibility = View.VISIBLE
            silentLogin()
        } else {
            login.visibility = View.VISIBLE
            requestPerms()
        }

        Updater.checkAndDownload(this)
    }

    /** دخول صامت ببيانات محفوظة — إن فشل عاد لشاشة الدخول */
    private fun silentLogin() {
        Thread {
            try {
                LeroiApi.login(this)
                runOnUiThread { openWeb(); ensureVoiceStack() }
            } catch (e: Exception) {
                runOnUiThread {
                    progress.visibility = View.GONE
                    login.visibility = View.VISIBLE
                    loginStatus.text = getString(R.string.session_expired)
                    requestPerms()
                }
            }
        }.start()
    }

    private fun connect() {
        val url = urlInput.text.toString().trim().trimEnd('/')
        val user = userInput.text.toString().trim()
        val pass = passInput.text.toString()
        if (url.isEmpty() || user.isEmpty() || pass.isEmpty()) {
            loginStatus.text = getString(R.string.fill_all)
            return
        }
        loginStatus.text = getString(R.string.connecting)
        btnConnect.isEnabled = false
        Thread {
            try {
                Prefs.setUser(this, url, user, pass)
                LeroiApi.login(this)
                runOnUiThread {
                    Toast.makeText(this, getString(R.string.conn_ok), Toast.LENGTH_SHORT).show()
                    openWeb()
                    ensureVoiceStack()
                }
            } catch (e: Exception) {
                runOnUiThread {
                    btnConnect.isEnabled = true
                    loginStatus.text = getString(R.string.conn_fail)
                }
            }
        }.start()
    }

    private fun openWeb() {
        login.visibility = View.GONE
        progress.visibility = View.VISIBLE
        syncSessionCookie()
        web.loadUrl(Prefs.getUrl(this) + "/pwa.html")
    }

    /** مزامنة الجلسة (HttpURLConnection) مع كوكيز الـWebView حتى تفتح الواجهة مسجلاً */
    private fun syncSessionCookie() {
        val sess = Prefs.getSession(this)
        if (sess.isNotEmpty()) {
            val cm = CookieManager.getInstance()
            cm.setAcceptCookie(true)
            cm.setCookie(Prefs.getUrl(this), "pwa_sess=$sess")
            cm.flush()
        }
    }

    /** إخفاء ⚙️ الخارجي ولوحة الصورة الشخصية من صفحة الخادم — واجهة نظيفة */
    private fun hideServerChrome(view: WebView) {
        view.evaluateJavascript(
            "(function(){if(!document.getElementById('leroiHideStyle')){var s=document.createElement('style');" +
                "s.id='leroiHideStyle';s.textContent='#btnSet,#setPanelWrap{display:none!important}';" +
                "document.head.appendChild(s);}})();", null
        )
    }

    private fun requestPerms() {
        val need = ArrayList<String>()
        if (ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED)
            need.add(Manifest.permission.RECORD_AUDIO)
        if (need.isNotEmpty()) ActivityCompat.requestPermissions(this, need.toTypedArray(), 11)
    }

    override fun onRequestPermissionsResult(requestCode: Int, permissions: Array<out String>, grantResults: IntArray) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        if (requestCode == 11) ensureVoiceStack()
    }

    /** إذن العرض فوق التطبيقات ثم تشغيل الفقاعة */
    private fun ensureVoiceStack() {
        if (!Settings.canDrawOverlays(this)) {
            Toast.makeText(this, getString(R.string.allow_overlay), Toast.LENGTH_LONG).show()
            try {
                startActivity(Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION, Uri.parse("package:$packageName")))
            } catch (e: Exception) {
            }
            return
        }
        BubbleService.start(this)
    }

    override fun onResume() {
        super.onResume()
        if (Settings.canDrawOverlays(this) &&
            ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED &&
            Prefs.getSession(this).isNotEmpty()
        ) BubbleService.start(this)
    }

    override fun onDestroy() {
        super.onDestroy()
        try {
            unregisterReceiver(refreshReceiver)
        } catch (e: Exception) {
        }
    }

    @Deprecated("Deprecated in Java")
    override fun onBackPressed() {
        if (web.canGoBack() && login.visibility != View.VISIBLE) web.goBack() else super.onBackPressed()
    }
}
