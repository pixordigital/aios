package app.pixor.aios

/** Process-wide bridge between ScreenCaptureService and MainActivity's WebView. */
object CaptureBus {
    @Volatile var capturing: Boolean = false
    @Volatile var onFrame: ((String) -> Unit)? = null
    @Volatile var onStop: (() -> Unit)? = null
    @Volatile var onStarted: (() -> Unit)? = null
}
