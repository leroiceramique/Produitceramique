package com.leroi.ceramique

import android.content.Context
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL
import java.util.UUID

/**
 * عميل خادم Le Roi — مجاني بالكامل، بدون أي مكتبات خارجية:
 * • POST /api/login  → يخزّن كوكي pwa_sess
 * • POST /api/agent/message → يرسل الأمر الصوتي ويعيد نص الرد (reply)
 * عند انتهاء الجلسة (401) يعيد الدخول تلقائياً ثم يعيد الإرسال.
 */
object LeroiApi {

    class AuthException(msg: String) : Exception(msg)

    /** محادثة واحدة طوال عمر التشغيل — تحافظ على سياق الحوار مع الوكيل */
    private var conversationId: String = UUID.randomUUID().toString()

    fun resetConversation() {
        conversationId = UUID.randomUUID().toString()
    }

    /** POST /api/login — يخزّن ويُعيد كوكي pwa_sess */
    fun login(ctx: Context): String {
        val body = JSONObject()
            .put("username", Prefs.getUser(ctx))
            .put("password", Prefs.getPass(ctx))
        val (code, sess, resp) = post(Prefs.getUrl(ctx) + "/api/login", body, null)
        if (code != 200) throw AuthException("فشل الدخول ($code): $resp")
        val s = sess ?: throw AuthException("لم يصل كوكي الجلسة")
        Prefs.setSession(ctx, s)
        return s
    }

    /** POST /api/agent/message — يُعيد نص الرد (reply)، مع إعادة دخول تلقائية عند 401 */
    fun agentMessage(ctx: Context, text: String): String {
        val payload = JSONObject()
            .put("text", text)
            .put("conversation_id", conversationId)

        val (code, _, resp) = post(Prefs.getUrl(ctx) + "/api/agent/message", payload, Prefs.getSession(ctx))
        if (code == 401) {
            login(ctx)
            val (_, _, retry) = post(Prefs.getUrl(ctx) + "/api/agent/message", payload, Prefs.getSession(ctx))
            return replyOf(retry)
        }
        if (code !in 200..299) throw Exception("الخادم رد بالخطأ $code: $resp")
        return replyOf(resp)
    }

    private fun replyOf(json: String): String = try {
        val o = JSONObject(json)
        o.optString("reply", o.optString("response", "تم"))
    } catch (e: Exception) {
        "تم"
    }

    /** POST عام — يُعيد (كود HTTP، كوكي pwa_sess من Set-Cookie، جسم الرد) */
    private fun post(urlStr: String, body: JSONObject, cookie: String?): Triple<Int, String?, String> {
        val conn = URL(urlStr).openConnection() as HttpURLConnection
        try {
            conn.requestMethod = "POST"
            conn.connectTimeout = 15000
            conn.readTimeout = 90000 // الوكيل قد يتأخر قليلاً
            conn.doOutput = true
            conn.setRequestProperty("Content-Type", "application/json")
            if (!cookie.isNullOrBlank()) conn.setRequestProperty("Cookie", "pwa_sess=$cookie")
            conn.outputStream.use { it.write(body.toString().toByteArray(Charsets.UTF_8)) }
            val code = conn.responseCode
            val sess = conn.getHeaderField("Set-Cookie")
                ?.split(";")
                ?.firstOrNull { it.trim().startsWith("pwa_sess=") }
                ?.substringAfter("pwa_sess=")
                ?.substringBefore(";")
            val stream = if (code in 200..299) conn.inputStream else conn.errorStream
            val text = stream?.bufferedReader(Charsets.UTF_8)?.use { it.readText() } ?: ""
            return Triple(code, sess, text)
        } finally {
            conn.disconnect()
        }
    }
}
