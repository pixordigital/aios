package app.pixor.meet

import org.json.JSONObject
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL

/** Minimal REST client for the AIOS Meet API (Bearer JWT from /api/auth/login). */
object Api {
    const val BASE = "https://178-105-181-38.sslip.io"

    @Volatile
    var token: String? = null

    private fun call(method: String, path: String, body: JSONObject?, auth: Boolean): JSONObject {
        val conn = (URL(BASE + path).openConnection() as HttpURLConnection).apply {
            requestMethod = method
            connectTimeout = 15000
            readTimeout = 30000
            setRequestProperty("Accept", "application/json")
            val t = token
            if (auth && !t.isNullOrEmpty()) setRequestProperty("Authorization", "Bearer $t")
            if (body != null) {
                doOutput = true
                setRequestProperty("Content-Type", "application/json")
            }
        }
        if (body != null) {
            conn.outputStream.use { it.write(body.toString().toByteArray(Charsets.UTF_8)) }
        }
        val code = conn.responseCode
        val text = (if (code < 400) conn.inputStream else conn.errorStream)
            ?.bufferedReader(Charsets.UTF_8)?.readText() ?: ""
        if (code >= 400) throw IOException("HTTP $code: ${text.take(200)}")
        return if (text.isBlank()) JSONObject() else JSONObject(text)
    }

    fun login(email: String, password: String): String {
        val r = call("POST", "/api/auth/login", JSONObject().put("email", email).put("password", password), false)
        val t = r.optString("access_token").ifEmpty { r.optString("token") }
        if (t.isEmpty()) throw IOException("login sem token na resposta")
        token = t
        return t
    }

    fun createRoom(): String =
        call("POST", "/api/meet/rooms", JSONObject(), true).getString("room")

    fun memberToken(room: String, name: String): Pair<String, String> {
        val r = call("POST", "/api/meet/$room/token", JSONObject().put("name", name), true)
        return r.getString("token") to r.getString("ws_url")
    }

    fun guestToken(room: String, guestT: String, name: String): Pair<String, String> {
        val r = call(
            "POST", "/api/meet/$room/guest-token",
            JSONObject().put("name", name).put("t", guestT), false,
        )
        return r.getString("token") to r.getString("ws_url")
    }
}
