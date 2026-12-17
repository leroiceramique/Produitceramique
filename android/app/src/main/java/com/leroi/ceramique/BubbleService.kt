package com.leroi.ceramique

import android.annotation.SuppressLint
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.content.pm.ServiceInfo
import android.graphics.PixelFormat
import android.graphics.drawable.GradientDrawable
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.provider.Settings
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import android.speech.tts.TextToSpeech
import android.view.Gravity
import android.view.MotionEvent
import android.view.WindowManager
import android.widget.ImageView
import android.widget.Toast
import androidx.core.content.ContextCompat
import java.util.Locale

/**
 * فقاعة Le Roi العائمة — تجربة صوتية كاملة بلا لمس لوحة المفاتيح:
 * • لمسة قصيرة: تحدث بالعربية (ar-DZ عبر محرك التعرف المجاني المدمج) →
 *   يُرسل الأمر إلى /api/agent/message → يُقرأ الرد صوتياً (TTS مجاني) → تُحدَّث واجهة المخزن تلقائياً.
 *   تشمل: تسجيل الأنواع والقطع والعلب والپالات، الإدخال والإخراج، تسجيل قطع جديدة حسب النوع، الحذف.
 * • ضغطة طويلة: «اعرض لي الحركات المكررة المحتملة» فوراً.
 * • سحب: تغيير مكان الفقاعة.
 */
class BubbleService : Service() {

    private val handler = Handler(Looper.getMainLooper())
    private lateinit var wm: WindowManager
    private var bubble: ImageView? = null
    private var params: WindowManager.LayoutParams? = null
    private var tts: TextToSpeech? = null
    private var ttsReady = false
    private var recognizer: SpeechRecognizer? = null
    private var busy = false

    private var downX = 0f
    private var downY = 0f
    private var startX = 0
    private var startY = 0
    private var moved = false
    private var longFired = false

    private val longPressRunnable = Runnable {
        if (moved) return@Runnable
        longFired = true
        toast("فحص الحركات المكررة المحتملة…")
        sendToAgent("اعرض لي الحركات المكررة المحتملة")
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        wm = getSystemService(Context.WINDOW_SERVICE) as WindowManager
        goForeground()
        initTts()
        addBubble()
    }

    private fun goForeground() {
        val nm = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        nm.createNotificationChannel(
            NotificationChannel(CHANNEL_ID, "فقاعة Le Roi الصوتية", NotificationManager.IMPORTANCE_LOW)
        )
        val n = Notification.Builder(this, CHANNEL_ID)
            .setContentTitle(getString(R.string.app_name))
            .setContentText("المس الفقاعة وتحدث")
            .setSmallIcon(R.drawable.ic_bubble)
            .setOngoing(true)
            .build()
        if (Build.VERSION.SDK_INT >= 29) {
            startForeground(NOTIF_ID, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE)
        } else {
            startForeground(NOTIF_ID, n)
        }
    }

    private fun initTts() {
        tts = TextToSpeech(applicationContext) { status ->
            ttsReady = status == TextToSpeech.SUCCESS
            if (ttsReady) {
                try {
                    val r = tts?.setLanguage(Locale("ar"))
                    if (r == TextToSpeech.LANG_MISSING_DATA || r == TextToSpeech.LANG_NOT_SUPPORTED) ttsReady = false
                } catch (e: Exception) {
                    ttsReady = false
                }
            }
        }
    }

    @SuppressLint("ClickableViewAccessibility")
    private fun addBubble() {
        val dp = resources.displayMetrics.density
        val b = ImageView(this)
        b.setImageResource(R.drawable.ic_bubble)
        b.setPadding((14 * dp).toInt(), (14 * dp).toInt(), (14 * dp).toInt(), (14 * dp).toInt())
        b.background = GradientDrawable().apply {
            shape = GradientDrawable.OVAL
            setColor(0xE6172540.toInt())
            setStroke((2 * dp).toInt(), 0xFFC9A227.toInt())
        }
        b.alpha = 0.95f

        val p = WindowManager.LayoutParams(
            WindowManager.LayoutParams.WRAP_CONTENT,
            WindowManager.LayoutParams.WRAP_CONTENT,
            WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE,
            PixelFormat.TRANSLUCENT
        )
        p.gravity = Gravity.TOP or Gravity.START
        p.x = (14 * dp).toInt()
        p.y = (260 * dp).toInt()

        b.setOnTouchListener { _, ev ->
            when (ev.actionMasked) {
                MotionEvent.ACTION_DOWN -> {
                    downX = ev.rawX
                    downY = ev.rawY
                    startX = p.x
                    startY = p.y
                    moved = false
                    longFired = false
                    handler.postDelayed(longPressRunnable, 650)
                    true
                }
                MotionEvent.ACTION_MOVE -> {
                    val dx = (ev.rawX - downX).toInt()
                    val dy = (ev.rawY - downY).toInt()
                    if (!moved && (Math.abs(dx) > 10 || Math.abs(dy) > 10)) {
                        moved = true
                        handler.removeCallbacks(longPressRunnable)
                    }
                    if (moved) {
                        p.x = startX + dx
                        p.y = startY + dy
                        try {
                            wm.updateViewLayout(b, p)
                        } catch (e: Exception) {
                        }
                    }
                    true
                }
                MotionEvent.ACTION_UP -> {
                    handler.removeCallbacks(longPressRunnable)
                    if (!moved && !longFired) askVoice()
                    true
                }
                MotionEvent.ACTION_CANCEL -> {
                    handler.removeCallbacks(longPressRunnable)
                    true
                }
                else -> false
            }
        }

        wm.addView(b, p)
        bubble = b
        params = p
    }

    /** لمسة قصيرة: استماع صوتي بالعربية (ar-DZ) عبر محرك النظام المجاني */
    private fun askVoice() {
        if (busy) return
        if (!SpeechRecognizer.isRecognitionAvailable(this)) {
            speak("التعرف على الصوت غير متاح على هذا الجهاز")
            return
        }
        busy = true
        bubble?.alpha = 0.45f
        try {
            recognizer?.destroy()
        } catch (e: Exception) {
        }
        val sr = SpeechRecognizer.createSpeechRecognizer(this)
        sr.setRecognitionListener(VoiceListener())
        val i = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH)
        i.putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
        i.putExtra(RecognizerIntent.EXTRA_LANGUAGE, "ar-DZ")
        i.putExtra(RecognizerIntent.EXTRA_LANGUAGE_PREFERENCE, "ar-DZ")
        sr.startListening(i)
        recognizer = sr
    }

    private inner class VoiceListener : RecognitionListener {
        override fun onResults(results: Bundle?) {
            busy = false
            bubble?.alpha = 0.95f
            val text = results?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull()?.trim() ?: ""
            if (text.isEmpty()) {
                speak("لم أسمع شيئاً — أعد المحاولة")
                return
            }
            toast(text)
            sendToAgent(text)
        }

        override fun onError(code: Int) {
            busy = false
            bubble?.alpha = 0.95f
            speak(
                if (code == SpeechRecognizer.ERROR_NO_MATCH || code == SpeechRecognizer.ERROR_SPEECH_TIMEOUT)
                    "لم أسمع شيئاً — أعد المحاولة"
                else "تعذّر التعرف على الصوت"
            )
        }

        override fun onReadyForSpeech(params: Bundle?) {}
        override fun onBeginningOfSpeech() {}
        override fun onRmsChanged(rmsdB: Float) {}
        override fun onBufferReceived(buffer: ByteArray?) {}
        override fun onEndOfSpeech() {}
        override fun onPartialResults(partialResults: Bundle?) {}
        override fun onEvent(eventType: Int, params: Bundle?) {}
    }

    /** أرسل الأمر إلى الوكيل على الخادم ثم اقرأ الرد صوتياً وحدّث واجهة المخزن */
    private fun sendToAgent(text: String) {
        Thread {
            try {
                val reply = LeroiApi.agentMessage(this, text)
                handler.post {
                    speak(reply)
                    sendBroadcast(Intent(ACTION_REFRESH_WEB).setPackage(packageName))
                }
            } catch (e: Exception) {
                handler.post { speak("تعذّر الاتصال بالخادم — تحقق من الشبكة") }
            }
        }.start()
    }

    private fun speak(text: String) {
        if (!ttsReady) return
        try {
            tts?.speak(text, TextToSpeech.QUEUE_FLUSH, null, "leroi" + System.currentTimeMillis())
        } catch (e: Exception) {
        }
    }

    private fun toast(msg: String) {
        Toast.makeText(this, msg, Toast.LENGTH_SHORT).show()
    }

    override fun onDestroy() {
        super.onDestroy()
        bubble?.let {
            try {
                wm.removeView(it)
            } catch (e: Exception) {
            }
        }
        bubble = null
        try {
            recognizer?.destroy()
        } catch (e: Exception) {
        }
        recognizer = null
        try {
            tts?.shutdown()
        } catch (e: Exception) {
        }
        tts = null
    }

    companion object {
        const val ACTION_REFRESH_WEB = "com.leroi.ceramique.REFRESH_WEB"
        private const val CHANNEL_ID = "leroi_bubble"
        private const val NOTIF_ID = 71

        fun start(context: Context) {
            val micOk = ContextCompat.checkSelfPermission(
                context, android.Manifest.permission.RECORD_AUDIO
            ) == PackageManager.PERMISSION_GRANTED
            if (Settings.canDrawOverlays(context) && micOk) {
                context.startForegroundService(Intent(context, BubbleService::class.java))
            }
        }
    }
}
