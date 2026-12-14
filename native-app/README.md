# AIOS Meet — Android shell (screen-share spike)

Capacitor wrapper around the AIOS Meet dashboard (`server.url` →
`https://178-105-181-38.sslip.io/dashboard/meet`) plus a native
`AiosNativeCapture` plugin that implements screen capture via Android
MediaProjection for browsers that lack `getDisplayMedia` (e.g. Brave Android).

## JS contract (already in the web app)

`aios/dashboard/templates/_meet_app.html` → `installNativeCapturePolyfill()`:

- Native side exposes `window.AiosNativeCapture` plugin (Capacitor) with
  `start()` / `stop()` returning promises — polyfill finds it via
  `window.Capacitor.Plugins.AiosNativeCapture` as fallback.
- Frames are pushed to the page: `window.__aiosNativeFrame(dataUrlJpeg)`.
- System stop (cast tile): plugin calls `window.__aiosNativeStop()`.
- When present and the browser lacks `navigator.mediaDevices.getDisplayMedia`,
  the polyfill returns a canvas `captureStream(12)` fed by those frames.

## Plugin

`android/app/src/main/java/app/pixor/meet/ScreenCapturePlugin.kt`
- `start`: consent intent (`createScreenCaptureIntent`) → `MediaProjection`
  → `VirtualDisplay` 1280×720 → `ImageReader` → JPEG frames ~10–15fps
  (busy-flag backpressure) → `evaluateJavascript` into the WebView.
- `stop`: releases display/reader/projection.
- Registered in `MainActivity.java` via `registerPlugin(...)`.

## Build (needs Android SDK)

```bash
# SDK 35 + build-tools 35 (one-time, ~1.5GB):
#   sdkmanager "platform-tools" "platforms;android-35" "build-tools;35.0.0"
export ANDROID_HOME="$HOME/Android/Sdk"   # or /tmp/opencode/android-sdk
npm install
npx cap sync android
cd android && ./gradlew assembleDebug
# APK: android/app/build/outputs/apk/debug/app-debug.apk  (sideload to test)
```

## Verify on device

1. Install debug APK, open app, log in (same dashboard cookie flow).
2. Join a meeting, tap share — system consent dialog appears, then your
   screen publishes as `screen_share` (spotlight tile for everyone).
3. Stop from the meeting button or the system cast notification.

Status: APK compiles; JS bridge verified headless with a simulated native
side. On-device MediaProjection behavior untested — pending owner install.
