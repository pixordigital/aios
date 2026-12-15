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
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.GridItemSpan
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import android.app.PictureInPictureParams
import android.util.Rational
import androidx.compose.foundation.clickable
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.CallEnd
import androidx.compose.material.icons.filled.Mic
import androidx.compose.material.icons.filled.MicOff
import androidx.compose.material.icons.filled.PanTool
import androidx.compose.material.icons.filled.ScreenShare
import androidx.compose.material.icons.filled.StopScreenShare
import androidx.compose.material.icons.filled.Videocam
import androidx.compose.material.icons.filled.VideocamOff
import androidx.compose.material3.Button
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.ModalBottomSheet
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
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.core.content.ContextCompat
import io.livekit.android.LiveKit
import org.json.JSONObject
import io.livekit.android.events.RoomEvent
import io.livekit.android.room.track.DataPublishReliability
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
    val ctx = LocalContext.current
    var code by remember { mutableStateOf("") }
    var err by remember { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }
    val scope = rememberCoroutineScope()
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(24.dp)) {
        Row(Modifier.fillMaxWidth().padding(top = 16.dp), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically) {
            Text("AIOS Meet", fontSize = 24.sp, fontWeight = FontWeight.Bold)
            OutlinedButton(onClick = onLogout) { Text("Sair") }
        }
        OutlinedButton(
            onClick = {
                val act = ctx as? android.app.Activity
                if (act != null) UpdateChecker.check(act, Api.BASE, "meet", force = true)
            },
            modifier = Modifier.fillMaxWidth().padding(top = 10.dp),
        ) { Text("Verificar atualizações") }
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

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun CallScreen(call: Screen.Call, onLeave: () -> Unit) {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    val room = remember { LiveKit.create(ctx) }
    var tiles by remember { mutableStateOf<List<TileUi>>(emptyList()) }
    var sharing by remember { mutableStateOf(false) }
    var unpinnedShares by remember { mutableStateOf<Set<String>>(emptySet()) }
    var showShareSheet by remember { mutableStateOf(false) }
    var micOn by remember { mutableStateOf(call.micOn) }
    var camOn by remember { mutableStateOf(call.camOn) }
    var raised by remember { mutableStateOf(false) }
    var raisedIds by remember { mutableStateOf<Set<String>>(emptySet()) }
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
            val camTrack = pubs.firstOrNull { it.source == Track.Source.CAMERA && !it.muted }?.track as? VideoTrack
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

    LaunchedEffect(room) {
        launch {
            try {
                room.events.events.collect { ev ->
                    if (ev is RoomEvent.DataReceived) {
                        try {
                            val m = JSONObject(String(ev.data, Charsets.UTF_8))
                            if (m.optString("type") == "raise") {
                                val id = ev.participantIdentity
                                raisedIds = if (m.optBoolean("on")) raisedIds + id else raisedIds - id
                            }
                        } catch (_: Exception) {}
                    }
                }
            } catch (_: Exception) {}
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
        MeetForeground.active = true
        while (true) {
            val (t, s) = snapshot()
            tiles = t
            sharing = s
            delay(700)
        }
    }
    DisposableEffect(Unit) {
        onDispose {
            MeetForeground.active = false
            try { room.disconnect() } catch (_: Exception) {}
        }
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
            items(
                tiles,
                key = { it.id },
                span = { tile -> if (tile.isShare && tile.id !in unpinnedShares) GridItemSpan(2) else GridItemSpan(1) },
            ) { tile ->
                Box(
                    Modifier.then(
                        if (tile.isShare) Modifier.clickable {
                            unpinnedShares = if (tile.id in unpinnedShares) unpinnedShares - tile.id else unpinnedShares + tile.id
                        } else Modifier,
                    ),
                ) {
                    VideoTile(tile, room.lkObjects.eglBase, raisedIds.contains(tile.id.removeSuffix("-share")), Modifier.fillMaxWidth().aspectRatio(16f / 9f).background(Surface))
                }
            }
        }
        if (showShareSheet) {
            ModalBottomSheet(onDismissRequest = { showShareSheet = false }) {
                Column(Modifier.padding(horizontal = 20.dp, vertical = 8.dp)) {
                    Text("Compartilhar tela", fontSize = 18.sp, fontWeight = FontWeight.Bold)
                    Text(
                        "O Android pergunta o que compartilhar: tela inteira ou um único app.",
                        color = Muted,
                        modifier = Modifier.padding(vertical = 10.dp),
                    )
                    Button(
                        onClick = {
                            showShareSheet = false
                            val mpm = ctx.getSystemService(Context.MEDIA_PROJECTION_SERVICE) as MediaProjectionManager
                            shareLauncher.launch(mpm.createScreenCaptureIntent())
                        },
                        modifier = Modifier.fillMaxWidth(),
                        colors = ButtonDefaults.buttonColors(containerColor = Accent, contentColor = Color(0xFF04130E)),
                    ) { Text("Continuar") }
                    OutlinedButton(
                        onClick = { showShareSheet = false },
                        modifier = Modifier.fillMaxWidth().padding(top = 8.dp, bottom = 20.dp),
                    ) { Text("Cancelar") }
                }
            }
        }
        Box(Modifier.fillMaxWidth().padding(top = 10.dp), contentAlignment = Alignment.Center) {
            Row(
                Modifier.clip(RoundedCornerShape(999.dp)).background(Surface).padding(horizontal = 10.dp, vertical = 6.dp),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                CircleCtl(
                    icon = if (micOn) Icons.Filled.Mic else Icons.Filled.MicOff,
                    label = "Microfone",
                    off = !micOn,
                ) {
                    micOn = !micOn
                    scope.launch { try { room.localParticipant.setMicrophoneEnabled(micOn) } catch (_: Exception) {} }
                }
                CircleCtl(
                    icon = if (camOn) Icons.Filled.Videocam else Icons.Filled.VideocamOff,
                    label = "Câmera",
                    off = !camOn,
                ) {
                    camOn = !camOn
                    scope.launch { try { room.localParticipant.setCameraEnabled(camOn) } catch (_: Exception) {} }
                }
                CircleCtl(
                    icon = if (sharing) Icons.Filled.StopScreenShare else Icons.Filled.ScreenShare,
                    label = "Compartilhar tela",
                    active = sharing,
                ) {
                    if (sharing) {
                        scope.launch { try { room.localParticipant.setScreenShareEnabled(false) } catch (_: Exception) {} }
                    } else {
                        showShareSheet = true
                    }
                }
                CircleCtl(icon = Icons.Filled.PanTool, label = "Levantar a mão", active = raised) {
                    raised = !raised
                    scope.launch {
                        try {
                            val bytes = JSONObject().put("type", "raise").put("on", raised).toString().toByteArray(Charsets.UTF_8)
                            room.localParticipant.publishData(bytes, DataPublishReliability.RELIABLE)
                        } catch (_: Exception) {}
                    }
                }
                Box(
                    Modifier.height(48.dp).clip(RoundedCornerShape(999.dp)).background(Danger)
                        .clickable {
                            scope.launch { try { room.disconnect() } catch (_: Exception) {} }
                            onLeave()
                        }
                        .padding(horizontal = 18.dp),
                    contentAlignment = Alignment.Center,
                ) {
                    androidx.compose.material3.Icon(Icons.Filled.CallEnd, contentDescription = "Sair", tint = Color.White)
                }
            }
        }
    }
}

@Composable
private fun CircleCtl(icon: ImageVector, label: String, off: Boolean = false, active: Boolean = false, onClick: () -> Unit) {
    val bg = when {
        active -> Accent.copy(alpha = 0.18f)
        off -> Color(0xFF5F1F26)
        else -> Color(0xFF232830)
    }
    val tint = when {
        active -> Accent
        off -> Danger
        else -> Color(0xFFEEF1F5)
    }
    Box(
        Modifier.size(48.dp).clip(CircleShape).background(bg).clickable { onClick() },
        contentAlignment = Alignment.Center,
    ) {
        androidx.compose.material3.Icon(icon, contentDescription = label, tint = tint)
    }
}

@Composable
private fun VideoTile(tile: TileUi, egl: EglBase, raised: Boolean = false, modifier: Modifier = Modifier) {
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
        if (raised) {
            Text(
                "✋", fontSize = 16.sp,
                modifier = Modifier.align(Alignment.TopStart).padding(8.dp)
                    .clip(RoundedCornerShape(999.dp)).background(Color(0xAA000000)).padding(horizontal = 8.dp, vertical = 2.dp),
            )
        }
        Text(
            tile.name, fontSize = 12.sp, color = Color.White,
            modifier = Modifier.align(Alignment.BottomStart).padding(8.dp),
        )
    }
}
