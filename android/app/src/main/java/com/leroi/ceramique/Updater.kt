package com.leroi.ceramique

import android.app.DownloadManager
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.net.Uri
import android.os.Build
import android.os.Environment
import androidx.core.content.FileProvider
import org.json.JSONObject
import java.io.File
import java.net.HttpURLConnection
import java.net.URL

/**
 * التحديث داخل التطبيق — مجاني بالكامل:
 * يقرأ /app/version.json من الخادم؛ إن كان versionCode أحدث من المثبّت،
 * ينزّل APK عبر DownloadManager ثم يشغّل مثبّت النظام عبر FileProvider.
 */
object Updater {

    fun checkAndDownload(ctx: Context) {
        val base = Prefs.getUrl(ctx)
        if (base.isEmpty()) return
        Thread {
            try {
                val conn = URL(base + "/app/version.json").openConnection() as HttpURLConnection
                val body: String
                try {
                    conn.connectTimeout = 10000
                    conn.readTimeout = 10000
                    if (conn.responseCode != 200) return@Thread
                    body = conn.inputStream.bufferedReader(Charsets.UTF_8).use { it.readText() }
                } finally {
                    conn.disconnect()
                }

                val o = JSONObject(body)
                val remote = o.optInt("versionCode", 0)
                if (remote <= currentCode(ctx)) return@Thread
                val apkPath = o.optString("apk", "/app/latest.apk")
                download(ctx, base + apkPath, remote)
            } catch (e: Exception) {
                // فحص صامت — لا يزعج المستخدم أبداً
            }
        }.start()
    }

    private fun currentCode(ctx: Context): Int = try {
        val pi = ctx.packageManager.getPackageInfo(ctx.packageName, 0)
        if (Build.VERSION.SDK_INT >= 28) pi.longVersionCode.toInt() else pi.versionCode
    } catch (e: Exception) {
        0
    }

    private fun download(ctx: Context, apkUrl: String, code: Int) {
        val name = "leroi_update_$code.apk"
        val req = DownloadManager.Request(Uri.parse(apkUrl)).apply {
            setTitle("تحديث Le Roi AI v$code")
            setDescription("جارٍ تنزيل التحديث…")
            setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED)
            setDestinationInExternalFilesDir(ctx, Environment.DIRECTORY_DOWNLOADS, name)
        }
        val dm = ctx.getSystemService(Context.DOWNLOAD_SERVICE) as DownloadManager
        val myId = dm.enqueue(req)

        ctx.registerReceiver(object : BroadcastReceiver() {
            override fun onReceive(c: Context, i: Intent) {
                val id = i.getLongExtra(DownloadManager.EXTRA_DOWNLOAD_ID, -1)
                if (id != myId) return
                install(c, File(c.getExternalFilesDir(Environment.DIRECTORY_DOWNLOADS), name))
            }
        }, IntentFilter(DownloadManager.ACTION_DOWNLOAD_COMPLETE))
    }

    private fun install(ctx: Context, f: File) {
        if (!f.exists() || f.length() == 0L) return
        val uri = FileProvider.getUriForFile(ctx, ctx.packageName + ".fileprovider", f)
        ctx.startActivity(
            Intent(Intent.ACTION_VIEW).apply {
                setDataAndType(uri, "application/vnd.android.package-archive")
                addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK)
            }
        )
    }
}
