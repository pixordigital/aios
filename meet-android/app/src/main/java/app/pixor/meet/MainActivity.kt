package app.pixor.meet

import android.app.PictureInPictureParams
import android.os.Build
import android.os.Bundle
import android.util.Rational
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.ui.graphics.Color

/** Set by the call screen while connected; gates PiP on app-switch. */
object MeetForeground {
    @Volatile var active: Boolean = false
}

class MainActivity : ComponentActivity() {
    override fun onResume() {
        super.onResume()
        UpdateChecker.check(this, Api.BASE, "meet")
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContent {
            MaterialTheme(
                colorScheme = darkColorScheme(
                    primary = Color(0xFF00E5A0),
                    onPrimary = Color(0xFF04130E),
                    background = Color(0xFF08090B),
                    surface = Color(0xFF111419),
                    onBackground = Color(0xFFEEF1F5),
                    onSurface = Color(0xFFEEF1F5),
                ),
            ) {
                MeetApp()
            }
        }
    }

    override fun onUserLeaveHint() {
        super.onUserLeaveHint()
        // Switching apps mid-call (e.g. going to pick what to share):
        // float the call in PiP instead of backgrounding it, like Meet.
        if (MeetForeground.active) {
            try {
                val params = PictureInPictureParams.Builder().setAspectRatio(Rational(16, 9))
                if (Build.VERSION.SDK_INT >= 31) params.setAutoEnterEnabled(true)
                enterPictureInPictureMode(params.build())
            } catch (_: Exception) {}
        }
    }
}
