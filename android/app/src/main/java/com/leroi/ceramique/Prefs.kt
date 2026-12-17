package com.leroi.ceramique

import android.content.Context

/** تخزين محلي بسيط: عنوان الخادم وبيانات الدخول وجلسة pwa_sess */
object Prefs {

    private const val FILE = "leroi_prefs"

    private fun sp(ctx: Context) = ctx.getSharedPreferences(FILE, Context.MODE_PRIVATE)

    fun getUrl(ctx: Context): String = sp(ctx).getString("url", "") ?: ""

    fun getUser(ctx: Context): String = sp(ctx).getString("user", "") ?: ""

    fun getPass(ctx: Context): String = sp(ctx).getString("pass", "") ?: ""

    fun getSession(ctx: Context): String = sp(ctx).getString("sess", "") ?: ""

    fun setUser(ctx: Context, url: String, user: String, pass: String) {
        sp(ctx).edit()
            .putString("url", url)
            .putString("user", user)
            .putString("pass", pass)
            .apply()
    }

    fun setSession(ctx: Context, sess: String) {
        sp(ctx).edit().putString("sess", sess).apply()
    }
}
