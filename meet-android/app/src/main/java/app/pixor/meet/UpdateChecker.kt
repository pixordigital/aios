package app.pixor.meet

import android.app.Activity
import android.app.AlertDialog
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.provider.Settings
import android.util.Log
import android.widget.Toast
import androidx.core.content.FileProvider
import org.json.JSONObject
import java.io.File
import java.net.HttpURLConnection
import java.net.URL

/**
 * In-app update for the sideloaded APK: fetch /static/app-update.json, and
 * when its versionCode is newer, download the APK in the background and hand
 * it to the system installer on one tap. Android never allows a sideloaded
 * app to install silently, so this removes the manual browser download, not
 * the installer's confirmation. The installer itself rejects an APK signed
 * with a different key (signature continuity), so no checksum is kept here.
 * shortcut: checks on start/resume throttled to 60s instead of a periodic
 * background job; upgrade to WorkManager if users leave the app open for days.
 */
object UpdateChecker {
    private const val INTERVAL_MS = 60_000L

    fun check(activity: Activity, base: String, key: String, force: Boolean = false) {
        val prefs = activity.getSharedPreferences("app_update", Context.MODE_PRIVATE)
        val now = System.currentTimeMillis()
        if (!force && now - prefs.getLong("last_check_ms", 0L) < INTERVAL_MS) return
        Thread {
            try {
                val info = activity.packageManager.getPackageInfo(activity.packageName, 0)
                @Suppress("DEPRECATION")
                val installed = if (Build.VERSION.SDK_INT >= 28) info.longVersionCode.toInt() else info.versionCode
                val conn = (URL("$base/static/app-update.json").openConnection() as HttpURLConnection).apply {
                    connectTimeout = 10_000
                    readTimeout = 10_000
                }
                prefs.edit().putLong("last_check_ms", now).apply()
                val entry = JSONObject(conn.inputStream.bufferedReader().use { it.readText() })
                    .optJSONObject(key) ?: return@Thread
                val remote = entry.optInt("versionCode", 0)
                val apkUrl = entry.optString("apkUrl")
                if (remote <= installed || apkUrl.isEmpty()) {
                    if (force) activity.runOnUiThread {
                        Toast.makeText(activity, "Você já está na versão mais recente.", Toast.LENGTH_SHORT).show()
                    }
                    return@Thread
                }
                val versionName = entry.optString("versionName", remote.toString())
                val notes = entry.optString("notes")
                val mandatory = entry.optBoolean("mandatory", false)
                activity.runOnUiThread {
                    prompt(activity, base, apkUrl, remote, versionName, notes, mandatory)
                }
            } catch (t: Throwable) {
                Log.e("UpdateChecker", "update check failed", t)
                if (force) activity.runOnUiThread {
                    Toast.makeText(activity, "Falha ao verificar atualizações. Verifique a internet e tente de novo.", Toast.LENGTH_LONG).show()
                }
            }
        }.start()
    }

    private fun prompt(
        activity: Activity, base: String, apkUrl: String, remote: Int,
        versionName: String, notes: String, mandatory: Boolean,
    ) {
        if (activity.isFinishing || activity.isDestroyed) return
        val msg = if (notes.isNotBlank()) notes
            else "Uma nova versão do app está disponível. Toque em Atualizar para baixar e instalar."
        val builder = AlertDialog.Builder(activity)
            .setTitle("Atualização $versionName disponível")
            .setMessage(msg)
            .setCancelable(!mandatory)
            .setPositiveButton("Atualizar") { _, _ -> download(activity, base, apkUrl, remote) }
        if (!mandatory) builder.setNegativeButton("Depois", null)
        builder.show()
    }

    private fun download(activity: Activity, base: String, apkUrl: String, remote: Int) {
        val target = File(activity.cacheDir, "update-$remote.apk")
        if (target.exists()) {
            install(activity, target)
            return
        }
        Toast.makeText(activity, "Baixando atualização…", Toast.LENGTH_SHORT).show()
        Thread {
            val tmp = File(activity.cacheDir, "update-$remote.tmp")
            try {
                val conn = (URL(base + apkUrl).openConnection() as HttpURLConnection).apply {
                    connectTimeout = 15_000
                    readTimeout = 120_000
                }
                conn.inputStream.use { input -> tmp.outputStream().use { input.copyTo(it) } }
                if (tmp.length() == 0L) throw IllegalStateException("empty apk")
                tmp.renameTo(target)
                activity.runOnUiThread { install(activity, target) }
            } catch (_: Exception) {
                tmp.delete()
                activity.runOnUiThread {
                    Toast.makeText(activity, "Falha ao baixar a atualização. Tente de novo.", Toast.LENGTH_LONG).show()
                }
            }
        }.start()
    }

    private fun install(activity: Activity, apk: File) {
        if (Build.VERSION.SDK_INT >= 26 && !activity.packageManager.canRequestPackageInstalls()) {
            // Returning from this screen re-triggers the check on resume.
            activity.getSharedPreferences("app_update", Context.MODE_PRIVATE)
                .edit().putLong("last_check_ms", 0L).apply()
            Toast.makeText(
                activity,
                "Permita instalar atualizações pelo AIOS e toque em Atualizar de novo.",
                Toast.LENGTH_LONG,
            ).show()
            val intent = Intent(
                Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                Uri.parse("package:${activity.packageName}"),
            )
            activity.startActivity(intent)
            return
        }
        val uri = FileProvider.getUriForFile(activity, "${activity.packageName}.fileprovider", apk)
        val intent = Intent(Intent.ACTION_VIEW).apply {
            setDataAndType(uri, "application/vnd.android.package-archive")
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK)
        }
        activity.startActivity(intent)
    }
}
