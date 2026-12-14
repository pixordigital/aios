package app.pixor.meet

import android.Manifest
import android.app.Activity
import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.PixelFormat
import android.hardware.display.DisplayManager
import android.hardware.display.VirtualDisplay
import android.media.ImageReader
import android.media.projection.MediaProjection
import android.media.projection.MediaProjectionManager
import android.os.Handler
import android.os.HandlerThread
import android.util.Base64
import android.content.pm.PackageManager
import androidx.activity.result.contract.ActivityResultContracts
import androidx.core.app.ActivityCompat
import androidx.core.content.ContextCompat
import com.getcapacitor.JSObject
import com.getcapacitor.Plugin
import com.getcapacitor.PluginCall
import com.getcapacitor.PluginMethod
import com.getcapacitor.annotation.CapacitorPlugin
import com.getcapacitor.annotation.Permission
import com.getcapacitor.annotation.PermissionCallback
import java.io.ByteArrayOutputStream

/**
 * Screen capture for the AIOS Meet web app via Android MediaProjection.
 *
 * JS contract (see _meet_app.html installNativeCapturePolyfill):
 *  - start(): shows the system consent dialog, begins capturing frames
 *  - frames are pushed to the page as JPEG data URLs via
 *    window.__aiosNativeFrame(dataUrl) at ~10-15fps (1280x720)
 *  - stop(): releases capture; system-initiated stop (cast tile) also
 *    fires window.__aiosNativeStop()
 */
@CapacitorPlugin(
    name = "AiosNativeCapture",
    permissions = [
        Permission(strings = [Manifest.permission.CAMERA], alias = "camera"),
        Permission(strings = [Manifest.permission.RECORD_AUDIO], alias = "microphone"),
    ],
)
class ScreenCapturePlugin : Plugin() {

    private var projection: MediaProjection? = null
    private var virtualDisplay: VirtualDisplay? = null
    private var reader: ImageReader? = null
    private var thread: HandlerThread? = null
    private var handler: Handler? = null
    private var pendingCall: PluginCall? = null

    @Volatile private var capturing = false
    @Volatile private var busy = false

    private var launcher: androidx.activity.result.ActivityResultLauncher<Intent>? = null

    override fun load() {
        super.load()
        val act = context as androidx.activity.ComponentActivity
        launcher = act.registerForActivityResult(ActivityResultContracts.StartActivityForResult()) { result ->
            val call = pendingCall ?: return@registerForActivityResult
            pendingCall = null
            if (result.resultCode != Activity.RESULT_OK || result.data == null) {
                call.reject("captura cancelada")
                return@registerForActivityResult
            }
            try {
                startCapture(result.resultCode, result.data!!)
                call.resolve()
            } catch (e: Exception) {
                call.reject("falha ao iniciar captura: ${e.message}")
            }
        }
    }

    @PluginMethod
    fun start(call: PluginCall) {
        if (capturing) {
            call.resolve()
            return
        }
        val mpm = context.getSystemService(Context.MEDIA_PROJECTION_SERVICE) as MediaProjectionManager
        pendingCall = call
        launcher?.launch(mpm.createScreenCaptureIntent()) ?: call.reject("plugin não inicializado")
    }

    @PluginMethod
    fun stop(call: PluginCall) {
        stopCapture()
        call.resolve()
    }

    @PluginMethod
    fun mediaPerms(call: PluginCall) {
        call.resolve(JSObject().apply {
            put("camera", getPermissionState("camera") == com.getcapacitor.PermissionState.GRANTED)
            put("microphone", getPermissionState("microphone") == com.getcapacitor.PermissionState.GRANTED)
        })
    }

    @PluginMethod
    fun requestMedia(call: PluginCall) {
        requestPermissionForAliases(arrayOf("camera", "microphone"), call, "mediaPermsCallback")
    }

    @PermissionCallback
    fun mediaPermsCallback(call: PluginCall) {
        val ok = getPermissionState("camera") == com.getcapacitor.PermissionState.GRANTED &&
            getPermissionState("microphone") == com.getcapacitor.PermissionState.GRANTED
        if (ok) call.resolve() else call.reject("permissão negada")
    }

    private fun startCapture(resultCode: Int, data: Intent) {
        val mpm = context.getSystemService(Context.MEDIA_PROJECTION_SERVICE) as MediaProjectionManager
        val proj: MediaProjection = mpm.getMediaProjection(resultCode, data)!!
        projection = proj
        proj.registerCallback(object : MediaProjection.Callback() {
            override fun onStop() {
                stopCapture()
                evaluateJs("window.__aiosNativeStop && window.__aiosNativeStop()")
            }
        }, null)

        val w = 1280
        val h = 720
        thread = HandlerThread("AiosCapture").also { it.start() }
        handler = Handler(thread!!.looper)
        val r = ImageReader.newInstance(w, h, PixelFormat.RGBA_8888, 2)
        reader = r
        r.setOnImageAvailableListener({ rd ->
            if (busy || !capturing) {
                try { rd.acquireLatestImage()?.close() } catch (_: Exception) {}
                return@setOnImageAvailableListener
            }
            val image = rd.acquireLatestImage() ?: return@setOnImageAvailableListener
            busy = true
            try {
                val plane = image.planes[0]
                val pixelStride = plane.pixelStride
                val rowStride = plane.rowStride
                val bmpW = w + (rowStride - pixelStride * w) / pixelStride
                val bmp = Bitmap.createBitmap(bmpW, h, Bitmap.Config.ARGB_8888)
                bmp.copyPixelsFromBuffer(plane.buffer)
                val cropped = if (bmpW == w) bmp else Bitmap.createBitmap(bmp, 0, 0, w, h)
                if (cropped !== bmp) bmp.recycle()
                val out = ByteArrayOutputStream()
                cropped.compress(Bitmap.CompressFormat.JPEG, 70, out)
                cropped.recycle()
                val b64 = Base64.encodeToString(out.toByteArray(), Base64.NO_WRAP)
                evaluateJs("window.__aiosNativeFrame && window.__aiosNativeFrame('data:image/jpeg;base64,$b64')")
            } catch (_: Exception) {
                // skip frame
            } finally {
                try { image.close() } catch (_: Exception) {}
                busy = false
            }
        }, handler)

        capturing = true
        val dpi = context.resources.displayMetrics.densityDpi
        virtualDisplay = proj.createVirtualDisplay(
            "aios-screen", w, h, dpi,
            DisplayManager.VIRTUAL_DISPLAY_FLAG_AUTO_MIRROR,
            r.surface, null, null,
        )
    }

    private fun stopCapture() {
        capturing = false
        try { virtualDisplay?.release() } catch (_: Exception) {}
        virtualDisplay = null
        try { reader?.close() } catch (_: Exception) {}
        reader = null
        try { projection?.stop() } catch (_: Exception) {}
        projection = null
        try { thread?.quitSafely() } catch (_: Exception) {}
        thread = null
        handler = null
    }

    private fun evaluateJs(js: String) {
        try {
            bridge?.webView?.post { bridge.webView.evaluateJavascript(js, null) }
        } catch (_: Exception) {}
    }
}
