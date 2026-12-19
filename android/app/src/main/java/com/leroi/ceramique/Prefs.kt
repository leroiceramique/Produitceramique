package com.leroi.ceramique

import android.content.Context

object Prefs {
    private const val FILE = "leroi_prefs"

    const val SERVER = "server_url"
    const val USERNAME = "username"
    const val PASSWORD = "password"
    const val SESSION = "pwa_sess"
    const val CONV = "conv_id"

    private fun p(ctx: Context) = ctx.getSharedPreferences(FILE, Context.MODE_PRIVATE)

    fun get(ctx: Context, key: String, def: String = ""): String =
        p(ctx).getString(key, def) ?: def

    fun put(ctx: Context, key: String, value: String) {
        p(ctx).edit().putString(key, value).apply()
    }

    fun save(ctx: Context, url: String, user: String, pass: String, sess: String? = null) {
        val e = p(ctx).edit()
            .putString(SERVER, url.trim().trimEnd('/'))
            .putString(USERNAME, user.trim())
            .putString(PASSWORD, pass)
        if (sess != null) e.putString(SESSION, sess)
        e.apply()
    }

    fun serverUrl(ctx: Context): String {
        var s = get(ctx, SERVER).trim()
        if (s.isNotEmpty() && !s.startsWith("http")) s = "https://$s"
        return s.trimEnd('/')
    }

    fun hasSavedLogin(ctx: Context): Boolean =
        serverUrl(ctx).isNotEmpty() && get(ctx, USERNAME).isNotEmpty() && get(ctx, PASSWORD).isNotEmpty()

    /** v251: قراءة جلسة الويب المحفوظة — كانت تُستدعى في MainActivity بلا تعريف */
    fun getSession(ctx: Context): String = get(ctx, SESSION)

    fun lastUpdateCheck(ctx: Context): Long = p(ctx).getLong("lastUpdateCheck", 0L)

    fun setLastUpdateCheck(ctx: Context, t: Long) {
        p(ctx).edit().putLong("lastUpdateCheck", t).apply()
    }
}
