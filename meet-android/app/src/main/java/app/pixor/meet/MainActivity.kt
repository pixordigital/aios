package app.pixor.meet

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.ui.graphics.Color

class MainActivity : ComponentActivity() {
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
}
