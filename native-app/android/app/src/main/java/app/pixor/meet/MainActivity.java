package app.pixor.meet;

import android.Manifest;
import android.app.Activity;
import android.content.pm.PackageManager;
import android.os.Build;
import android.os.Bundle;
import android.webkit.PermissionRequest;
import androidx.activity.EdgeToEdge;
import androidx.annotation.NonNull;
import androidx.core.app.ActivityCompat;
import androidx.core.content.ContextCompat;
import com.getcapacitor.Bridge;
import com.getcapacitor.BridgeActivity;
import com.getcapacitor.BridgeWebChromeClient;
import java.util.ArrayList;
import java.util.List;

public class MainActivity extends BridgeActivity {

    private MeetChromeClient chromeClient;

    /** Grants WebView camera/mic capture once Android runtime permissions allow it. */
    static class MeetChromeClient extends BridgeWebChromeClient {
        private final Activity activity;
        private PermissionRequest pending;

        MeetChromeClient(Bridge bridge, Activity activity) {
            super(bridge);
            this.activity = activity;
        }

        @Override
        public void onPermissionRequest(PermissionRequest request) {
            List<String> need = new ArrayList<>();
            for (String r : request.getResources()) {
                if (PermissionRequest.RESOURCE_VIDEO_CAPTURE.equals(r)
                        && ContextCompat.checkSelfPermission(activity, Manifest.permission.CAMERA) != PackageManager.PERMISSION_GRANTED) {
                    need.add(Manifest.permission.CAMERA);
                }
                if (PermissionRequest.RESOURCE_AUDIO_CAPTURE.equals(r)
                        && ContextCompat.checkSelfPermission(activity, Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
                    need.add(Manifest.permission.RECORD_AUDIO);
                }
            }
            if (need.isEmpty()) {
                request.grant(request.getResources());
                return;
            }
            pending = request;
            ActivityCompat.requestPermissions(activity, need.toArray(new String[0]), 4243);
        }

        void onPermResult(int[] grantResults) {
            if (pending == null) return;
            boolean all = grantResults.length > 0;
            for (int g : grantResults) {
                if (g != PackageManager.PERMISSION_GRANTED) all = false;
            }
            if (all) {
                pending.grant(pending.getResources());
            } else {
                pending.deny();
            }
            pending = null;
        }
    }

    @Override
    public void onRequestPermissionsResult(int requestCode, @NonNull String[] permissions, @NonNull int[] grantResults) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults);
        if (requestCode == 4243 && chromeClient != null) {
            chromeClient.onPermResult(grantResults);
        }
    }

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        registerPlugin(ScreenCapturePlugin.class);
        super.onCreate(savedInstanceState);
        EdgeToEdge.enable(this);
        // Route WebView capture requests through MeetChromeClient (above):
        // without an explicit grant the Meet preview gets no camera.
        try {
            chromeClient = new MeetChromeClient(getBridge(), this);
            getBridge().getWebView().setWebChromeClient(chromeClient);
        } catch (Exception ignored) {
            chromeClient = null;
        }
        // WebView getUserMedia needs CAMERA/RECORD_AUDIO granted up front,
        // otherwise the Meet preview has no camera (error banner).
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M
                && (ContextCompat.checkSelfPermission(this, Manifest.permission.CAMERA) != PackageManager.PERMISSION_GRANTED
                || ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED)) {
            ActivityCompat.requestPermissions(this,
                    new String[]{Manifest.permission.CAMERA, Manifest.permission.RECORD_AUDIO}, 4242);
        }
    }
}
