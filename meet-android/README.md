# AIOS Meet — Android nativo (Tier 2)

App Android nativo (Kotlin + Jetpack Compose + LiveKit Android SDK) para
entrar nas reuniões AIOS Meet com acesso total ao Android: câmera/mic via
CameraX + permissões nativas, e compartilhar tela via MediaProjection
(`io.livekit.android` ScreenCaptureService) — inclusive onde o navegador
não tem `getDisplayMedia` (Brave/Firefox/Samsung Android).

## Status (fase A)

- [x] Login (API `/api/auth/login`, token persistido, Bearer JWT)
- [x] Home: nova reunião (pixor) / entrar com código ou link (membro ou guest `?t=`)
- [x] Prejoin: preview CameraX, toggles mic/câmera, nome
- [x] Call: connect LiveKit, tiles (câmera + spotlight de tela), controles
      mic/câmera/tela (consentimento MediaProjection)/sair
- [ ] Fase B (planejado): chat, transcrição ao vivo, painel do agente,
      backgrounds (blur via processor), tela cheia/picture-in-picture,
      convite/share de link, reconexão

Não verificado em device ainda (sem emulador/KVM no ambiente de build) —
instalar o debug APK e testar: login → Nova reunião → preview → entrar →
Compartilhar.

## Build

Requer JDK 17+ e Android SDK 35 (`sdkmanager "platforms;android-35"
"build-tools;35.0.0"`):

```bash
cd meet-android
echo "sdk.dir=$ANDROID_HOME" > local.properties
./gradlew assembleDebug
# APK: app/build/outputs/apk/debug/app-debug.apk
```

Stack: AGP 8.13.0 · Kotlin 2.0.21 · Compose BOM 2024.12.01 ·
LiveKit Android 2.32.0 · CameraX 1.4.0 · compileSdk/targetSdk 35/35.

Notas de API (LiveKit 2.32): construir via `LiveKit.create(context)`
(não `Room(ctx)`); WebRTC vem empacotado como `livekit.org.webrtc.*`;
share via `localParticipant.setScreenShareEnabled(true, ScreenCaptureParams(intent))`
após consentimento do sistema.
