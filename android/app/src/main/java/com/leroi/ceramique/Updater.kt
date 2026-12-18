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

/**
 * تحديث ذاتي مجاني 100%: يقرأ ملف الإصدار من الخادم (نفس ملف النظام القديم)،
 * وإذا وُجدت نسخة أحدث يُنزّل APK عبر DownloadManager ثم يعرضه على مثبّت النظام.
 */
object Updater {

    private const val APK_NAME = "leroi_update.apk"
    private val VERSION_PATHS = arrayOf("/app_version.json", "/app/version.json")

    fun check(ctx: Context, force: Boolean = false) {
        val base = Prefs.serverUrl(ctx)
        if (base.isEmpty()) return
        val now = System.currentTimeMillis()
        if (!force && now - Prefs.lastUpdateCheck(ctx) < 24 * 3600 * 1000L) return
        Thread {
            try {
                Prefs.setLastUpdateCheck(ctx, now)
                for (p in VERSION_PATHS) {
                    val body = try { LeroiApi.getText(base + p) } catch (_: Exception) { "" }
                    if (body.isBlank()) continue
                    val json = JSONObject(body)
                    val remoteCode = json.optInt("versionCode", 0)
                    if (remoteCode <= BuildConfig.VERSION_CODE) continue
                    var apk = json.optString("apk", "")
                    if (apk.isEmpty()) apk = json.optString("apk_url", "/app_latest.apk")
                    val full = if (apk.startsWith("http")) apk else base + (if (apk.startsWith("/")) apk else "/$apk")
                    download(ctx, full)
                    break
                }
            } catch (_: Exception) {
            }
        }.start()
    }

    private fun download(ctx: Context, apkUrl: String) {
        try {
            val dm = ctx.getSystemService(Context.DOWNLOAD_SERVICE) as DownloadManager
            val req = DownloadManager.Request(Uri.parse(apkUrl))
                .setTitle("تحديث Le Roi AI")
                .setDescription("جارٍ تنزيل الإصدار الجديد…")
                .setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED)
                .setDestinationInExternalFilesDir(ctx, Environment.DIRECTORY_DOWNLOADS, APK_NAME)
                .setMimeType("application/vnd.android.package-archive")
            val id = dm.enqueue(req)

            val receiver = object : BroadcastReceiver() {
                override fun onReceive(c: Context, intent: Intent) {
                    if (intent.getLongExtra(DownloadManager.EXTRA_DOWNLOAD_ID, -1) == id) install(c)
                }
            }
            if (Build.VERSION.SDK_INT >= 33) {
                ctx.registerReceiver(
                    receiver, IntentFilter(DownloadManager.ACTION_DOWNLOAD_COMPLETE),
                    Context.RECEIVER_EXPORTED
                )
            } else {
                ctx.registerReceiver(receiver, IntentFilter(DownloadManager.ACTION_DOWNLOAD_COMPLETE))
            }
        } catch (_: Exception) {
        }
    }

    private fun install(ctx: Context) {
        try {
            val dir = ctx.getExternalFilesDir(Environment.DIRECTORY_DOWNLOADS) ?: return
            val apk = File(dir, APK_NAME)
            if (!apk.exists() || apk.length() == 0L) return
            val uri = FileProvider.getUriForFile(ctx, "${ctx.packageName}.fileprovider", apk)
            ctx.startActivity(
                Intent(Intent.ACTION_VIEW).apply {
                    setDataAndType(uri, "application/vnd.android.package-archive")
                    flags = Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK
                }
            )
        } catch (_: Exception) {
        }
    }
}