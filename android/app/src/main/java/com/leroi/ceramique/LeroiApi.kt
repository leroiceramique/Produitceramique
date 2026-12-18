package com.leroi.ceramique

import android.content.Context
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL
import java.util.UUID

/**
 * الاتصال بالخادم الحالي بدون أي تعديل عليه:
 *  - POST /api/login        {username, password}  -> كوكي pwa_sess
 *  - POST /api/agent/message {text, conversation_id} + Cookie: pwa_sess=... -> {"reply": "..."}
 */
object LeroiApi {

    class ApiException(message: String) : Exception(message)

    @Volatile
    var conversationId: String = UUID.randomUUID().toString()
        private set

    fun login(ctx: Context, url: String, user: String, pass: String) {
        val base = url.trim().trimEnd('/')
        val body = JSONObject().put("username", user).put("password", pass)
        val res = post("$base/api/login", body.toString(), null)
        if (res.first != 200) throw ApiException("فشل تسجيل الدخول (${res.first})")
        val sess = res.third.firstOrNull { it.startsWith("pwa_sess=") }
            ?: throw ApiException("لم يصل كوكيز الجلسة من الخادم")
        Prefs.save(ctx, base, user, pass, sess.substringBefore(';').removePrefix("pwa_sess="))
    }

    fun ask(ctx: Context, text: String): String {
        val base = Prefs.serverUrl(ctx)
        if (base.isEmpty()) throw ApiException("لا يوجد خادم محفوظ — افتح التطبيق وسجّل الدخول أولاً")
        val body = JSONObject().put("text", text).put("conversation_id", conversationId)
        var res = post("$base/api/agent/message", body.toString(), "pwa_sess=" + Prefs.get(ctx, Prefs.SESSION))
        if (res.first == 401 || res.first == 403) {
            login(ctx, base, Prefs.get(ctx, Prefs.USERNAME), Prefs.get(ctx, Prefs.PASSWORD))
            conversationId = UUID.randomUUID().toString()
            body.put("conversation_id", conversationId)
            res = post("$base/api/agent/message", body.toString(), "pwa_sess=" + Prefs.get(ctx, Prefs.SESSION))
        }
        if (res.first !in 200..299) throw ApiException("الخادم رد بالخطأ ${res.first}")
        val reply = JSONObject(res.second).optString("reply", "")
        if (reply.isEmpty()) throw ApiException("رد غير مفهوم من الخادم")
        return reply
    }

    fun getText(urlStr: String): String {
        val conn = URL(urlStr).openConnection() as HttpURLConnection
        conn.connectTimeout = 10000
        conn.readTimeout = 15000
        conn.requestMethod = "GET"
        try {
            if (conn.responseCode !in 200..299) throw ApiException("HTTP ${conn.responseCode}")
            return conn.inputStream.bufferedReader().use { it.readText() }
        } finally {
            conn.disconnect()
        }
    }

    private fun post(urlStr: String, body: String, cookie: String?): Triple<Int, String, List<String>> {
        val conn = URL(urlStr).openConnection() as HttpURLConnection
        conn.connectTimeout = 10000
        conn.readTimeout = 30000
        conn.requestMethod = "POST"
        conn.doOutput = true
        conn.setRequestProperty("Content-Type", "application/json")
        if (cookie != null) conn.setRequestProperty("Cookie", cookie)
        try {
            conn.outputStream.use { it.write(body.toByteArray(Charsets.UTF_8)) }
            val code = conn.responseCode
            val stream = if (code in 200..299) conn.inputStream else conn.errorStream
            val text = stream?.bufferedReader()?.use { it.readText() } ?: ""
            val cookies = conn.headerFields?.get("Set-Cookie") ?: emptyList()
            return Triple(code, text, cookies)
        } finally {
            conn.disconnect()
        }
    }
}
