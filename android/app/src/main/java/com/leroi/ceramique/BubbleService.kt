package com.leroi.ceramique

import android.annotation.SuppressLint
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Intent
import android.content.pm.PackageManager
import android.content.pm.ServiceInfo
import android.graphics.Color
import android.graphics.PixelFormat
import android.graphics.drawable.GradientDrawable
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.VibrationEffect
import android.os.Vibrator
import android.provider.Settings
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import android.speech.tts.TextToSpeech
import android.view.Gravity
import android.view.MotionEvent
import android.view.View
import android.view.WindowManager
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Toast
import androidx.core.content.ContextCompat
import java.util.Locale
import kotlin.concurrent.thread

/**
 * الفقاعة العائمة — كل شيء بالصوت، صفر أزرار:
 *  نقرة قصيرة -> ميكروفون (ar-DZ) -> إرسال للوكيل -> عرض الرد + نطقه صوتياً + تحديث الواجهة
 *  ضغط مطول  -> إرسال «اعرض لي الحركات المكررة المحتملة»
 */
class BubbleService : Service() {

    companion object {
        @Volatile
        var running = false
        const val ACTION_REFRESH = "com.leroi.ceramique.REFRESH"
        private const val CHANNEL_ID = "leroi_bubble"
        private const val NOTIF_ID = 41
        private const val LONG_PRESS_MS = 600L
        private val GOLD = 0xE6C9A227.toInt()
        private val GREEN = 0xE62E7D32.toInt()
        private val NAVY = 0xE6172540.toInt()
        private const val DUP_QUERY = "اعرض لي الحركات المكررة المحتملة"
    }

    private val handler = Handler(Looper.getMainLooper())
    private var wm: WindowManager? = null
    private var root: LinearLayout? = null
    private var bubble: ImageView? = null
    private var params: WindowManager.LayoutParams? = null
    private var resultBox: TextView? = null
    private var recognizer: SpeechRecognizer? = null
    private var tts: TextToSpeech? = null
    private var ttsReady = false
    private var listening = false
    private var stopped = false

    private var downX = 0f
    private var downY = 0f
    private var startPX = 0
    private var startPY = 0
    private var dragged = false
    private var longFired = false

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        try {
            startInForeground()
        } catch (_: Exception) {
            stopped = true
            stopSelf()
            return
        }
        initTts()
        showBubble()
    }

    /** v251: تهيئة النطق — كانت تُستدعى في onCreate بلا تعريف ففشل الترجمة */
    private fun initTts() {
        try {
            tts = TextToSpeech(this) { status ->
                ttsReady = status == TextToSpeech.SUCCESS
                if (ttsReady) {
                    try { tts?.language = Locale("ar", "DZ") } catch (_: Exception) {}
                }
            }
        } catch (_: Exception) {}
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (stopped) return START_NOT_STICKY
        startInForeground()
        if (root == null) showBubble()
        return START_NOT_STICKY
    }

    override fun onDestroy() {
        running = false
        handler.removeCallbacksAndMessages(null)
        try { recognizer?.destroy() } catch (_: Exception) {}
        try { tts?.stop(); tts?.shutdown() } catch (_: Exception) {}
        try { root?.let { wm?.removeView(it) } } catch (_: Exception) {}
        root = null; bubble = null; resultBox = null
        super.onDestroy()
    }

    // -------------------------------------------------------- الإشعار الأمامي

    private fun startInForeground() {
        val nm = getSystemService(NotificationManager::class.java)
        nm.createNotificationChannel(
            NotificationChannel(CHANNEL_ID, "فقاعة Le Roi", NotificationManager.IMPORTANCE_LOW)
        )
        val pi = PendingIntent.getActivity(
            this, 0, Intent(this, MainActivity::class.java),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
        val n: Notification = Notification.Builder(this, CHANNEL_ID)
            .setSmallIcon(R.drawable.ic_bubble)
            .setContentTitle("Le Roi AI نشط")
            .setContentText("اضغط الفقاعة وتحدّث — اضغط مطولاً لفحص التكرارات")
            .setContentIntent(pi)
            .setOngoing(true)
            .build()
        try {
            if (Build.VERSION.SDK_INT >= 29) {
                startForeground(NOTIF_ID, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE)
            } else {
                startForeground(NOTIF_ID, n)
            }
        } catch (_: Exception) {
            startForeground(NOTIF_ID, n)
        }
    }

    // -------------------------------------------------------- الفقاعة

    @SuppressLint("ClickableViewAccessibility")
    private fun showBubble() {
        if (!Settings.canDrawOverlays(this)) {
            Toast.makeText(this, "امنح إذن «الظهور فوق التطبيقات» ثم أعد فتح التطبيق", Toast.LENGTH_LONG).show()
            stopSelf()
            return
        }
        wm = getSystemService(WINDOW_SERVICE) as WindowManager

        val box = TextView(this).apply {
            visibility = View.GONE
            setTextColor(Color.WHITE)
            textSize = 13f
            maxLines = 9
            setPadding(dp(14), dp(10), dp(14), dp(10))
            background = card()
        }
        val bubbleView = ImageView(this).apply {
            setImageResource(R.drawable.ic_bubble)
            setPadding(dp(12), dp(12), dp(12), dp(12))
            background = circle()
            alpha = 0.92f
        }
        val layout = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER_HORIZONTAL
            addView(box)
            addView(bubbleView)
        }

        val p = WindowManager.LayoutParams(
            WindowManager.LayoutParams.WRAP_CONTENT,
            WindowManager.LayoutParams.WRAP_CONTENT,
            WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or
                    WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL,
            PixelFormat.TRANSLUCENT
        ).apply {
            gravity = Gravity.TOP or Gravity.START
            x = dp(16)
            y = dp(200)
        }

        val longPressRunnable = Runnable {
            if (dragged) return@Runnable
            longFired = true
            vibrate()
            setBubbleColor(NAVY)
            sendToAgent(DUP_QUERY)
        }

        bubbleView.setOnTouchListener { _, ev ->
            when (ev.actionMasked) {
                MotionEvent.ACTION_DOWN -> {
                    downX = ev.rawX; downY = ev.rawY
                    startPX = p.x; startPY = p.y
                    dragged = false; longFired = false
                    handler.postDelayed(longPressRunnable, LONG_PRESS_MS)
                    true
                }
                MotionEvent.ACTION_MOVE -> {
                    val dx = ev.rawX - downX
                    val dy = ev.rawY - downY
                    if (!dragged && (Math.abs(dx) > 12 || Math.abs(dy) > 12)) {
                        dragged = true
                        handler.removeCallbacks(longPressRunnable)
                    }
                    if (dragged) {
                        p.x = startPX + dx.toInt()
                        p.y = startPY + dy.toInt()
                        try { wm?.updateViewLayout(layout, p) } catch (_: Exception) {}
                    }
                    true
                }
                MotionEvent.ACTION_UP -> {
                    handler.removeCallbacks(longPressRunnable)
                    if (!dragged && !longFired) listen()
                    true
                }
                MotionEvent.ACTION_CANCEL -> {
                    handler.removeCallbacks(longPressRunnable)
                    true
                }
                else -> false
            }
        }

        try {
            wm?.addView(layout, p)
            root = layout
            bubble = bubbleView
            params = p
            resultBox = box
        } catch (e: Exception) {
            Toast.makeText(this, "تعذر عرض الفقاعة: ${e.message}", Toast.LENGTH_LONG).show()
            stopSelf()
        }
    }

    private fun setBubbleColor(color: Int) {
        (bubble?.background as? GradientDrawable)?.setColor(color)
    }

    // -------------------------------------------------------- التعرف الصوتي

    private fun listen() {
        if (listening) return
        if (ContextCompat.checkSelfPermission(this, android.Manifest.permission.RECORD_AUDIO)
            != PackageManager.PERMISSION_GRANTED
        ) {
            show("امنح إذن الميكروفون من إعدادات النظام ثم حاول من جديد")
            return
        }
        if (!SpeechRecognizer.isRecognitionAvailable(this)) {
            show("لا يوجد محرك تعرّف صوتي على هذا الجهاز")
            return
        }
        if (recognizer == null) {
            recognizer = SpeechRecognizer.createSpeechRecognizer(this)
            recognizer?.setRecognitionListener(recognitionListener)
        }
        listening = true
        setBubbleColor(GREEN)
        show("🎤 تحدّث الآن…")
        val intent = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
            putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
            putExtra(RecognizerIntent.EXTRA_LANGUAGE, "ar-DZ")
            putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true)
        }
        recognizer?.startListening(intent)
    }

    private val recognitionListener = object : RecognitionListener {
        override fun onReadyForSpeech(params: Bundle?) { show("🎤 أنا أسمعك…") }
        override fun onBeginningOfSpeech() {}
        override fun onRmsChanged(rmsdB: Float) {}
        override fun onBufferReceived(buffer: ByteArray?) {}
        override fun onEndOfSpeech() { show("… جارٍ التحليل") }
        override fun onError(error: Int) {
            listening = false
            setBubbleColor(GOLD)
            show(
                when (error) {
                    SpeechRecognizer.ERROR_NO_MATCH, SpeechRecognizer.ERROR_SPEECH_TIMEOUT ->
                        "لم أسمع شيئاً — انقر وحاول من جديد"
                    SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS ->
                        "إذن الميكروفون مفقود"
                    else -> "تعذر التعرف على الصوت — حاول مرة أخرى"
                }
            )
        }
        override fun onResults(results: Bundle?) {
            listening = false
            setBubbleColor(GOLD)
            val text = results?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull()?.trim()
            if (text.isNullOrEmpty()) show("لم أسمع شيئاً — انقر وحاول من جديد") else sendToAgent(text)
        }
        override fun onPartialResults(partialResults: Bundle?) {
            val t = partialResults?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull()
            if (!t.isNullOrBlank()) show("🎤 $t")
        }
        override fun onEvent(eventType: Int, params: Bundle?) {}
    }

    // -------------------------------------------------------- الوكيل + النطق

    private fun sendToAgent(text: String) {
        show("→ $text")
        thread {
            var reply: String? = null
            var err: String? = null
            try {
                reply = LeroiApi.ask(this, text)
            } catch (e: Exception) {
                err = e.message
            }
            handler.post {
                if (reply != null) {
                    show(reply)
                    speak(reply)
                    sendBroadcast(Intent(ACTION_REFRESH).setPackage(packageName))
                } else {
                    show("⚠ ${err ?: "خطأ غير معروف"}")
                }
            }
        }
    }

    private fun speak(text: String) {
        if (!ttsReady) return
        val t = if (text.length > 240) text.substring(0, 240) + "…" else text
        tts?.speak(t, TextToSpeech.QUEUE_FLUSH, null, "leroi_reply")
    }

    // -------------------------------------------------------- أدوات

    private val hideRun = Runnable { resultBox?.visibility = View.GONE }

    private fun show(text: String) {
        val b = resultBox ?: return
        b.text = text
        b.visibility = View.VISIBLE
        handler.removeCallbacks(hideRun)
        handler.postDelayed(hideRun, 15000)
    }

    private fun vibrate() {
        try {
            val v = getSystemService(Vibrator::class.java) ?: return
            v.vibrate(VibrationEffect.createOneShot(120, VibrationEffect.DEFAULT_AMPLITUDE))
        } catch (_: Exception) {}
    }

    private fun dp(v: Int) = (v * resources.displayMetrics.density).toInt()

    private fun card(): GradientDrawable = GradientDrawable().apply {
        shape = GradientDrawable.RECTANGLE
        setColor(Color.parseColor("#F0172540"))
        cornerRadius = dp(14).toFloat()
        setStroke(dp(1), Color.parseColor("#C9A227"))
    }

    private fun circle(): GradientDrawable = GradientDrawable().apply {
        shape = GradientDrawable.OVAL
        setColor(Color.parseColor("#E6172540"))
        setStroke(dp(2), Color.parseColor("#C9A227"))
    }
}