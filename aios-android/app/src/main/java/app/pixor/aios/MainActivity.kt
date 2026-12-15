package app.pixor.aios

import android.Manifest
import android.app.Activity
import android.app.PictureInPictureParams
import android.util.Rational
import android.content.Intent
import android.content.pm.PackageManager
import android.media.projection.MediaProjectionManager
import android.net.Uri
import android.os.Bundle
import android.webkit.JavascriptInterface
import android.webkit.PermissionRequest
import android.webkit.WebChromeClient
import android.webkit.WebResourceRequest
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.activity.ComponentActivity
import androidx.activity.result.contract.ActivityResultContracts
import androidx.core.app.ActivityCompat
import androidx.core.content.ContextCompat

/**
 * Full-AIOS Android shell: the dashboard web app in a WebView, plus native
 * bridges the browser lacks on Android:
 *  - camera/mic permission grants (WebChromeClient below)
 *  - screen capture via MediaProjection (window.AIOSNativeCapture shim,
 *    consumed by the Meet page's installNativeCapturePolyfill)
 */
class MainActivity : ComponentActivity() {

    companion object {
        const val BASE = "https://178-105-181-38.sslip.io"
        private const val PERM_REQUEST = 4242
        private const val CAPTURE_REQUEST = 4243
    }

    private lateinit var webView: WebView
    private var capturing = false

    /** JS interface injected into the page (name: AIOSNativeBridge). */
    inner class CaptureBridge {
        @JavascriptInterface
        fun startCapture() {
            runOnUiThread { launchConsent() }
        }

        @JavascriptInterface
        fun stopCapture() {
            runOnUiThread {
                stopService(Intent(this@MainActivity, ScreenCaptureService::class.java))
                capturing = false
            }
        }
    }

    private val consentLauncher = registerForActivityResult(ActivityResultContracts.StartActivityForResult()) { res ->
        if (res.resultCode == Activity.RESULT_OK && res.data != null) {
            val svc = Intent(this, ScreenCaptureService::class.java).apply {
                putExtra(ScreenCaptureService.EXTRA_RESULT_CODE, res.resultCode)
                putExtra(ScreenCaptureService.EXTRA_DATA, res.data)
            }
            if (android.os.Build.VERSION.SDK_INT >= android.os.Build.VERSION_CODES.O) {
                startForegroundService(svc)
            } else {
                startService(svc)
            }
            capturing = true
        } else {
            webView.evaluateJavascript("window.__aiosNativeStartCb && window.__aiosNativeStartCb()", null)
        }
    }

    private fun launchConsent() {
        if (capturing) return
        val mpm = getSystemService(MEDIA_PROJECTION_SERVICE) as MediaProjectionManager
        consentLauncher.launch(mpm.createScreenCaptureIntent())
    }

    /** Grants WebView capture once Android runtime permissions allow it. */
    inner class MeetChromeClient : WebChromeClient() {
        private var pending: PermissionRequest? = null

        override fun onPermissionRequest(request: PermissionRequest) {
            val need = mutableListOf<String>()
            for (r in request.resources) {
                if (PermissionRequest.RESOURCE_VIDEO_CAPTURE == r &&
                    ContextCompat.checkSelfPermission(this@MainActivity, Manifest.permission.CAMERA) != PackageManager.PERMISSION_GRANTED
                ) need.add(Manifest.permission.CAMERA)
                if (PermissionRequest.RESOURCE_AUDIO_CAPTURE == r &&
                    ContextCompat.checkSelfPermission(this@MainActivity, Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED
                ) need.add(Manifest.permission.RECORD_AUDIO)
            }
            if (need.isEmpty()) {
                request.grant(request.resources)
                return
            }
            pending = request
            ActivityCompat.requestPermissions(this@MainActivity, need.toTypedArray(), CAPTURE_REQUEST)
        }

        fun onPermResult(grantResults: IntArray) {
            val p = pending ?: return
            val all = grantResults.isNotEmpty() && grantResults.all { it == PackageManager.PERMISSION_GRANTED }
            if (all) p.grant(p.resources) else p.deny()
            pending = null
        }
    }

    private var chromeClient: MeetChromeClient? = null

    override fun onRequestPermissionsResult(requestCode: Int, permissions: Array<String>, grantResults: IntArray) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        if (requestCode == CAPTURE_REQUEST) chromeClient?.onPermResult(grantResults)
    }

    private fun injectCaptureShim() {
        webView.evaluateJavascript(
            """
            window.AIOSNativeCapture = window.AIOSNativeCapture || {
              start: () => new Promise((res) => { window.__aiosNativeStartCb = res; AIOSNativeBridge.startCapture(); }),
              stop: () => { AIOSNativeBridge.stopCapture(); return Promise.resolve(); }
            };
            """.trimIndent(),
            null,
        )
    }

    override fun onResume() {
        super.onResume()
        UpdateChecker.check(this, BASE, "aios")
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_main)
        webView = findViewById(R.id.webview)

        webView.settings.apply {
            javaScriptEnabled = true
            domStorageEnabled = true
            mediaPlaybackRequiresUserGesture = false
        }

        chromeClient = MeetChromeClient()
        webView.webChromeClient = chromeClient
        webView.addJavascriptInterface(CaptureBridge(), "AIOSNativeBridge")

        CaptureBus.onFrame = { dataUrl ->
            webView.post { webView.evaluateJavascript("window.__aiosNativeFrame && window.__aiosNativeFrame('$dataUrl')", null) }
        }
        CaptureBus.onStarted = {
            webView.post { webView.evaluateJavascript("window.__aiosNativeStartCb && window.__aiosNativeStartCb()", null) }
        }
        CaptureBus.onStop = {
            capturing = false
            webView.post { webView.evaluateJavascript("window.__aiosNativeStop && window.__aiosNativeStop()", null) }
        }

        webView.webViewClient = object : WebViewClient() {
            override fun onPageStarted(view: WebView?, url: String?, favicon: android.graphics.Bitmap?) {
                super.onPageStarted(view, url, favicon)
                injectCaptureShim()
            }

            override fun onPageFinished(view: WebView?, url: String?) {
                super.onPageFinished(view, url)
                injectCaptureShim()
            }

            override fun shouldOverrideUrlLoading(view: WebView?, request: WebResourceRequest?): Boolean {
                val url = request?.url ?: return false
                if (url.host == Uri.parse(BASE).host) return false
                try {
                    startActivity(Intent(Intent.ACTION_VIEW, url))
                } catch (_: Exception) {}
                return true
            }
        }

        if (ContextCompat.checkSelfPermission(this, Manifest.permission.CAMERA) != PackageManager.PERMISSION_GRANTED ||
            ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED
        ) {
            ActivityCompat.requestPermissions(
                this,
                arrayOf(Manifest.permission.CAMERA, Manifest.permission.RECORD_AUDIO),
                PERM_REQUEST,
            )
        }

        val deepLink = intent?.data?.toString()
        webView.loadUrl(deepLink ?: "$BASE/dashboard")
    }

    override fun onUserLeaveHint() {
        super.onUserLeaveHint()
        // While sharing, switching apps drops the activity to PiP (like Meet)
        // instead of backgrounding — capture/render keep running in the mini window.
        if (CaptureBus.capturing) {
            try {
                val params = PictureInPictureParams.Builder().setAspectRatio(Rational(16, 9))
                if (android.os.Build.VERSION.SDK_INT >= 31) params.setAutoEnterEnabled(true)
                enterPictureInPictureMode(params.build())
            } catch (_: Exception) {}
        }
    }

    override fun onBackPressed() {
        if (::webView.isInitialized && webView.canGoBack()) {
            webView.goBack()
        } else {
            super.onBackPressed()
        }
    }

    override fun onDestroy() {
        CaptureBus.onFrame = null
        CaptureBus.onStop = null
        CaptureBus.onStarted = null
        super.onDestroy()
    }
}
