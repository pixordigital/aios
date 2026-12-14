package app.pixor.meet

import android.Manifest
import android.app.Activity
import android.content.Context
import android.content.pm.PackageManager
import android.media.projection.MediaProjectionManager
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.camera.core.CameraSelector
import androidx.camera.core.Preview
import androidx.camera.lifecycle.ProcessCameraProvider
import androidx.camera.view.PreviewView
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.core.content.ContextCompat
import io.livekit.android.LiveKit
import io.livekit.android.room.Room
import io.livekit.android.room.participant.Participant
import io.livekit.android.room.track.Track
import io.livekit.android.room.track.VideoTrack
import io.livekit.android.room.track.screencapture.ScreenCaptureParams
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import livekit.org.webrtc.EglBase
import livekit.org.webrtc.SurfaceViewRenderer

private val Bg = Color(0xFF08090B)
private val Surface = Color(0xFF111419)
private val Accent = Color(0xFF00E5A0)
private val Danger = Color(0xFFF05252)
private val Muted = Color(0xFFA3ABB6)

private sealed interface Screen {
    data object Login : Screen
    data object Home : Screen
    data class Prejoin(val room: String, val guestT: String?) : Screen
    data class Call(val wsUrl: String, val lkToken: String, val displayName: String, val camOn: Boolean, val micOn: Boolean) : Screen
}

@Composable
fun MeetApp() {
    val ctx = LocalContext.current
    val prefs = remember { ctx.getSharedPreferences("aios_meet", Context.MODE_PRIVATE) }
    var screen by remember {
        val saved = prefs.getString("token", null)
        Api.token = saved
        mutableStateOf(if (saved.isNullOrEmpty()) Screen.Login else Screen.Home)
    }
    Box(Modifier.fillMaxSize().background(Bg)) {
        when (val s = screen) {
            Screen.Login -> LoginScreen(onLogged = {
                prefs.edit().putString("token", Api.token).apply()
                screen = Screen.Home
            })
            Screen.Home -> HomeScreen(
                onEnter = { room, guestT -> screen = Screen.Prejoin(room, guestT) },
                onLogout = {
                    prefs.edit().remove("token").apply()
                    Api.token = null
                    screen = Screen.Login
                },
            )
            is Screen.Prejoin -> PrejoinScreen(s, onJoin = { call -> screen = call }, onBack = { screen = Screen.Home })
            is Screen.Call -> CallScreen(s, onLeave = { screen = Screen.Home })
        }
    }
}

@Composable
private fun LoginScreen(onLogged: () -> Unit) {
    var email by remember { mutableStateOf("") }
    var pass by remember { mutableStateOf("") }
    var err by remember { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }
    val scope = rememberCoroutineScope()
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(24.dp), verticalArrangement = Arrangement.Center) {
        Text("AIOS Meet", fontSize = 28.sp, fontWeight = FontWeight.Bold)
        Text("Entre com sua conta AIOS", color = Muted, modifier = Modifier.padding(vertical = 8.dp))
        OutlinedTextField(email, { email = it }, label = { Text("E-mail") }, singleLine = true, modifier = Modifier.fillMaxWidth())
        OutlinedTextField(pass, { pass = it }, label = { Text("Senha") }, singleLine = true, modifier = Modifier.fillMaxWidth().padding(top = 10.dp))
        if (err.isNotEmpty()) Text(err, color = Danger, modifier = Modifier.padding(top = 10.dp))
        Button(
            onClick = {
                busy = true; err = ""
                scope.launch {
                    try {
                        withContext(Dispatchers.IO) { Api.login(email.trim(), pass) }
                        onLogged()
                    } catch (e: Exception) {
                        err = "Falha no login: ${e.message?.take(140)}"
                    } finally { busy = false }
                }
            },
            enabled = !busy,
            modifier = Modifier.fillMaxWidth().padding(top = 18.dp),
            colors = ButtonDefaults.buttonColors(containerColor = Accent, contentColor = Color(0xFF04130E)),
        ) { Text(if (busy) "Entrando…" else "Entrar") }
    }
}

/** Parse "room", full guest link, or dashboard link into (room, guestT?). */
private fun parseRoomLink(input: String): Pair<String, String?>? {
    val raw = input.trim()
    if (raw.isEmpty()) return null
    if (!raw.contains("/")) return raw to null
    return try {
        val uri = android.net.Uri.parse(raw)
        val room = uri.pathSegments.lastOrNull() ?: return null
        room to uri.getQueryParameter("t")
    } catch (_: Exception) {
        null
    }
}

@Composable
private fun HomeScreen(onEnter: (String, String?) -> Unit, onLogout: () -> Unit) {
    var code by remember { mutableStateOf("") }
    var err by remember { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }
    val scope = rememberCoroutineScope()
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(24.dp)) {
        Row(Modifier.fillMaxWidth().padding(top = 16.dp), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically) {
            Text("AIOS Meet", fontSize = 24.sp, fontWeight = FontWeight.Bold)
            OutlinedButton(onClick = onLogout) { Text("Sair") }
        }
        Text("Reuniões por vídeo com transcrição e resumo do Agente AIOS.", color = Muted, modifier = Modifier.padding(vertical = 10.dp))
        Button(
            onClick = {
                busy = true; err = ""
                scope.launch {
                    try {
                        val room = withContext(Dispatchers.IO) { Api.createRoom() }
                        onEnter(room, null)
                    } catch (e: Exception) {
                        err = "Não foi possível criar: ${e.message?.take(160)}"
                    } finally { busy = false }
                }
            },
            enabled = !busy,
            modifier = Modifier.fillMaxWidth(),
            colors = ButtonDefaults.buttonColors(containerColor = Accent, contentColor = Color(0xFF04130E)),
        ) { Text("Nova reunião") }
        Text("Entrar com código ou link", modifier = Modifier.padding(top = 22.dp, bottom = 6.dp))
        OutlinedTextField(code, { code = it }, placeholder = { Text("aios-… ou link completo") }, singleLine = true, modifier = Modifier.fillMaxWidth())
        OutlinedButton(
            onClick = {
                val p = parseRoomLink(code)
                if (p == null) err = "Código ou link inválido" else onEnter(p.first, p.second)
            },
            modifier = Modifier.fillMaxWidth().padding(top = 10.dp),
        ) { Text("Entrar") }
        if (err.isNotEmpty()) Text(err, color = Danger, modifier = Modifier.padding(top = 12.dp))
        Text(
            "Sua organização entra nas reuniões pelo link enviado pelo assistente da Pixor.",
            color = Muted, modifier = Modifier.padding(top = 18.dp),
        )
    }
}

@Composable
private fun PrejoinScreen(req: Screen.Prejoin, onJoin: (Screen.Call) -> Unit, onBack: () -> Unit) {
    val ctx = LocalContext.current
    var name by remember { mutableStateOf("") }
    var camOn by remember { mutableStateOf(true) }
    var micOn by remember { mutableStateOf(true) }
    var err by remember { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }
    var granted by remember {
        mutableStateOf(
            ContextCompat.checkSelfPermission(ctx, Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED &&
                ContextCompat.checkSelfPermission(ctx, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED,
        )
    }
    val permLauncher = rememberLauncherForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) { res ->
        granted = res.values.all { it }
    }
    LaunchedEffect(Unit) {
        if (!granted) permLauncher.launch(arrayOf(Manifest.permission.CAMERA, Manifest.permission.RECORD_AUDIO))
    }
    val scope = rememberCoroutineScope()
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(20.dp)) {
        Text("AIOS Meet", fontSize = 24.sp, fontWeight = FontWeight.Bold)
        Text("Sala ${req.room}", color = Muted, modifier = Modifier.padding(vertical = 6.dp))
        if (camOn && granted) {
            Box(Modifier.fillMaxWidth().aspectRatio(16f / 9f).padding(vertical = 10.dp).background(Color.Black)) {
                CameraPreview(Modifier.fillMaxSize())
            }
        } else {
            Box(Modifier.fillMaxWidth().aspectRatio(16f / 9f).padding(vertical = 10.dp).background(Surface), contentAlignment = Alignment.Center) {
                Text(if (granted) "Câmera desligada" else "Sem acesso à câmera", color = Muted)
            }
        }
        Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            OutlinedButton(onClick = { micOn = !micOn }) { Text(if (micOn) "Mic ligado" else "Mic desligado") }
            OutlinedButton(onClick = { camOn = !camOn }) { Text(if (camOn) "Câmera ligada" else "Câmera desligada") }
        }
        OutlinedTextField(name, { name = it }, label = { Text("Seu nome") }, singleLine = true, modifier = Modifier.fillMaxWidth().padding(top = 14.dp))
        if (err.isNotEmpty()) Text(err, color = Danger, modifier = Modifier.padding(top = 10.dp))
        Button(
            onClick = {
                val display = name.trim().ifEmpty { "Convidado" }
                busy = true; err = ""
                scope.launch {
                    try {
                        val (tok, ws) = withContext(Dispatchers.IO) {
                            if (!req.guestT.isNullOrEmpty()) Api.guestToken(req.room, req.guestT, display)
                            else Api.memberToken(req.room, display)
                        }
                        onJoin(Screen.Call(ws, tok, display, camOn, micOn))
                    } catch (e: Exception) {
                        err = "Não foi possível entrar: ${e.message?.take(160)}"
                    } finally { busy = false }
                }
            },
            enabled = !busy,
            modifier = Modifier.fillMaxWidth().padding(top = 16.dp),
            colors = ButtonDefaults.buttonColors(containerColor = Accent, contentColor = Color(0xFF04130E)),
        ) { Text(if (busy) "Entrando…" else "Entrar agora →") }
        OutlinedButton(onClick = onBack, modifier = Modifier.fillMaxWidth().padding(top = 10.dp)) { Text("Voltar") }
    }
}

@Composable
private fun CameraPreview(modifier: Modifier = Modifier) {
    val ctx = LocalContext.current
    val lifecycleOwner = ctx as androidx.lifecycle.LifecycleOwner
    val previewView = remember { PreviewView(ctx) }
    DisposableEffect(Unit) {
        val providerFuture = ProcessCameraProvider.getInstance(ctx)
        providerFuture.addListener({
            val provider = providerFuture.get()
            val preview = Preview.Builder().build().also { it.surfaceProvider = previewView.surfaceProvider }
            try {
                provider.unbindAll()
                provider.bindToLifecycle(lifecycleOwner, CameraSelector.DEFAULT_FRONT_CAMERA, preview)
            } catch (_: Exception) {
                try { provider.bindToLifecycle(lifecycleOwner, CameraSelector.DEFAULT_BACK_CAMERA, preview) } catch (_: Exception) {}
            }
        }, ContextCompat.getMainExecutor(ctx))
        onDispose {
            try { providerFuture.get().unbindAll() } catch (_: Exception) {}
        }
    }
    AndroidView(factory = { previewView }, modifier = modifier)
}

private data class TileUi(val id: String, val name: String, val isLocal: Boolean, val isShare: Boolean, val track: VideoTrack?)

@Composable
private fun CallScreen(call: Screen.Call, onLeave: () -> Unit) {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    val room = remember { LiveKit.create(ctx) }
    var tiles by remember { mutableStateOf<List<TileUi>>(emptyList()) }
    var sharing by remember { mutableStateOf(false) }
    var micOn by remember { mutableStateOf(call.micOn) }
    var camOn by remember { mutableStateOf(call.camOn) }
    var err by remember { mutableStateOf("") }

    fun snapshot(): Pair<List<TileUi>, Boolean> {
        val out = mutableListOf<TileUi>()
        var isSharing = false
        fun addPart(p: Participant, isLocal: Boolean) {
            val pubs = p.trackPublications.values
            val shareTrack = pubs.firstOrNull { it.source == Track.Source.SCREEN_SHARE }?.track as? VideoTrack
            if (shareTrack != null) {
                out.add(TileUi(p.identity.toString() + "-share", (p.name ?: "Tela") + " · tela", isLocal, true, shareTrack))
                if (isLocal) isSharing = true
            }
            val camTrack = pubs.firstOrNull { it.source == Track.Source.CAMERA }?.track as? VideoTrack
            out.add(TileUi(p.identity.toString(), p.name ?: p.identity.toString(), isLocal, false, camTrack))
        }
        addPart(room.localParticipant, true)
        room.remoteParticipants.values.forEach { addPart(it, false) }
        val sorted = out.sortedByDescending { it.isShare }
        return sorted to isSharing
    }

    val shareLauncher = rememberLauncherForActivityResult(ActivityResultContracts.StartActivityForResult()) { res ->
        if (res.resultCode == Activity.RESULT_OK && res.data != null) {
            scope.launch {
                try {
                    room.localParticipant.setScreenShareEnabled(true, ScreenCaptureParams(res.data!!))
                } catch (e: Exception) {
                    err = "Erro ao compartilhar: ${e.message?.take(140)}"
                }
            }
        }
    }

    LaunchedEffect(Unit) {
        try {
            room.connect(call.wsUrl, call.lkToken)
            room.localParticipant.setCameraEnabled(camOn)
            room.localParticipant.setMicrophoneEnabled(micOn)
        } catch (e: Exception) {
            err = "Falha ao conectar: ${e.message?.take(160)}"
        }
        while (true) {
            val (t, s) = snapshot()
            tiles = t
            sharing = s
            delay(700)
        }
    }
    DisposableEffect(Unit) {
        onDispose { try { room.disconnect() } catch (_: Exception) {} }
    }

    Column(Modifier.fillMaxSize().padding(12.dp)) {
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically) {
            Text("AIOS Meet", fontWeight = FontWeight.Bold, fontSize = 18.sp)
            Text("${tiles.map { it.id }.distinct().size} participante(s)", color = Muted, fontSize = 13.sp)
        }
        if (err.isNotEmpty()) Text(err, color = Danger, modifier = Modifier.padding(top = 8.dp))
        if (sharing) {
            Row(
                Modifier.fillMaxWidth().padding(top = 8.dp).background(Surface).padding(horizontal = 12.dp, vertical = 6.dp),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text("Você está compartilhando sua tela", color = Accent, fontSize = 13.sp)
                OutlinedButton(onClick = {
                    scope.launch { try { room.localParticipant.setScreenShareEnabled(false) } catch (_: Exception) {} }
                }) { Text("Parar") }
            }
        }
        LazyVerticalGrid(
            columns = GridCells.Fixed(2),
            modifier = Modifier.weight(1f).padding(top = 10.dp),
            contentPadding = PaddingValues(4.dp),
            horizontalArrangement = Arrangement.spacedBy(8.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            items(tiles, key = { it.id }) { tile ->
                VideoTile(tile, Modifier.fillMaxWidth().aspectRatio(16f / 9f).background(Surface))
            }
        }
        Row(Modifier.fillMaxWidth().padding(top = 10.dp), horizontalArrangement = Arrangement.SpaceEvenly) {
            OutlinedButton(onClick = {
                micOn = !micOn
                scope.launch { try { room.localParticipant.setMicrophoneEnabled(micOn) } catch (_: Exception) {} }
            }) { Text(if (micOn) "Mic" else "Mudo") }
            OutlinedButton(onClick = {
                camOn = !camOn
                scope.launch { try { room.localParticipant.setCameraEnabled(camOn) } catch (_: Exception) {} }
            }) { Text(if (camOn) "Câmera" else "Sem câmera") }
            OutlinedButton(onClick = {
                if (sharing) {
                    scope.launch { try { room.localParticipant.setScreenShareEnabled(false) } catch (_: Exception) {} }
                } else {
                    val mpm = ctx.getSystemService(Context.MEDIA_PROJECTION_SERVICE) as MediaProjectionManager
                    shareLauncher.launch(mpm.createScreenCaptureIntent())
                }
            }) { Text(if (sharing) "Parar tela" else "Tela") }
            Button(
                onClick = { scope.launch { try { room.disconnect() } catch (_: Exception) {} }; onLeave() },
                colors = ButtonDefaults.buttonColors(containerColor = Danger, contentColor = Color.White),
            ) { Text("Sair") }
        }
    }
}

@Composable
private fun VideoTile(tile: TileUi, modifier: Modifier = Modifier) {
    val egl = remember { EglBase.create() }
    DisposableEffect(Unit) { onDispose { try { egl.release() } catch (_: Exception) {} } }
    Box(modifier) {
        val track = tile.track
        if (track != null) {
            AndroidView(
                factory = { c ->
                    SurfaceViewRenderer(c).apply {
                        init(egl.eglBaseContext, null)
                    }
                },
                update = { view ->
                    val prev = view.tag as? VideoTrack
                    if (prev !== track) {
                        prev?.removeRenderer(view)
                        track.addRenderer(view)
                        view.tag = track
                    }
                },
                onRelease = { view ->
                    (view.tag as? VideoTrack)?.removeRenderer(view)
                    view.release()
                },
                modifier = Modifier.fillMaxSize(),
            )
        } else {
            Text(
                tile.name.take(1).uppercase(),
                fontSize = 32.sp, fontWeight = FontWeight.Bold, color = Accent,
                modifier = Modifier.align(Alignment.Center),
            )
        }
        Text(
            tile.name, fontSize = 12.sp, color = Color.White,
            modifier = Modifier.align(Alignment.BottomStart).padding(8.dp),
        )
    }
}
