package com.example.ui.screens

import android.app.Activity
import android.app.ActivityManager
import android.content.Context
import android.content.pm.ActivityInfo
import android.media.AudioManager
import android.net.Uri
import android.view.ViewGroup
import android.view.WindowManager
import androidx.activity.compose.BackHandler
import androidx.annotation.OptIn
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.gestures.detectVerticalDragGestures
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.automirrored.rounded.Send
import androidx.compose.material.icons.rounded.ChatBubbleOutline
import androidx.compose.material.icons.rounded.ClosedCaption
import androidx.compose.material.icons.rounded.ErrorOutline
import androidx.compose.material.icons.rounded.Forward10
import androidx.compose.material.icons.rounded.Groups
import androidx.compose.material.icons.rounded.Pause
import androidx.compose.material.icons.rounded.PlayArrow
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material.icons.rounded.Replay10
import androidx.compose.material.icons.rounded.SkipNext
import androidx.compose.material.icons.rounded.Speed
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Slider
import androidx.compose.material3.SliderDefaults
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat
import androidx.media3.common.C
import androidx.media3.common.MediaItem
import androidx.media3.common.MimeTypes
import androidx.media3.common.PlaybackException
import androidx.media3.common.Player
import androidx.media3.common.TrackSelectionOverride
import androidx.media3.common.util.UnstableApi
import androidx.media3.datasource.DefaultDataSource
import androidx.media3.datasource.HttpDataSource
import androidx.media3.datasource.okhttp.OkHttpDataSource
import androidx.media3.exoplayer.DefaultLoadControl
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.exoplayer.source.DefaultMediaSourceFactory
import androidx.media3.ui.PlayerView
import com.example.PiFlixApplication
import com.example.data.remote.MediaItemDto
import com.example.data.remote.WatchPartyStateDto
import com.example.data.repository.SubtitleTrackInfo
import com.example.ui.components.StatusPillBadge
import com.example.ui.components.formatTimeMs
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlin.math.abs

@OptIn(UnstableApi::class)
@Composable
fun VideoPlayerScreen(
  itemId: Int,
  title: String,
  startAtSec: Double,
  subtitles: List<SubtitleTrackInfo>,
  nextEpisode: MediaItemDto?,
  activeParty: WatchPartyStateDto?,
  resolveStreamUri: suspend (Int) -> String?,
  onSaveProgress: (Int, Double, Double, Boolean) -> Unit,
  onPlayNextEpisode: (MediaItemDto) -> Unit,
  onCreateParty: (Int, String, Double) -> Unit,
  onSyncPartyHost: (Boolean?, Double?, Double?) -> Unit,
  onSendPartyChat: (String) -> Unit,
  onLeaveParty: () -> Unit,
  onBack: () -> Unit
) {
  BackHandler(onBack = onBack)

  val context = LocalContext.current
  val app = remember(context) { context.applicationContext as PiFlixApplication }
  val activity = context as? Activity

  // Enter immersive landscape for cinema playback
  DisposableEffect(Unit) {
    val prevOrientation = activity?.requestedOrientation ?: ActivityInfo.SCREEN_ORIENTATION_UNSPECIFIED
    activity?.requestedOrientation = ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE
    val window = activity?.window
    if (window != null) {
      val controller = WindowCompat.getInsetsController(window, window.decorView)
      controller.systemBarsBehavior = WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
      controller.hide(WindowInsetsCompat.Type.systemBars())
    }
    onDispose {
      activity?.requestedOrientation = prevOrientation
      if (window != null) {
        WindowCompat.getInsetsController(window, window.decorView)
          .show(WindowInsetsCompat.Type.systemBars())
      }
    }
  }

  val exoPlayer = remember {
    val am = context.getSystemService(Context.ACTIVITY_SERVICE) as? ActivityManager
    val isLowRam = am?.isLowRamDevice == true || (am?.memoryClass ?: 256) <= 192
    val okFactory = OkHttpDataSource.Factory(app.networkModule.okHttpClient)
    val dsFactory = DefaultDataSource.Factory(context, okFactory)
    val loadControl = DefaultLoadControl.Builder()
      .setBufferDurationsMs(
        if (isLowRam) 8_000 else 12_000,
        if (isLowRam) 20_000 else 35_000,
        1_500,
        if (isLowRam) 3_000 else 3_500
      )
      .apply {
        if (isLowRam) {
          setTargetBufferBytes(20 * 1024 * 1024)
          setPrioritizeTimeOverSizeThresholds(false)
        }
      }
      .build()
    ExoPlayer.Builder(context)
      .setLoadControl(loadControl)
      .setMediaSourceFactory(DefaultMediaSourceFactory(dsFactory))
      .build()
  }

  var isPlaying by remember { mutableStateOf(true) }
  var positionMs by remember { mutableLongStateOf((startAtSec * 1000.0).toLong()) }
  var durationMs by remember { mutableLongStateOf(0L) }
  var isBuffering by remember { mutableStateOf(true) }
  var controlsVisible by remember { mutableStateOf(true) }
  var selectedSubIndex by remember { mutableIntStateOf(if (subtitles.isNotEmpty()) 0 else -1) }
  var showSubtitleDialog by remember { mutableStateOf(false) }
  var playbackSpeed by remember { mutableFloatStateOf(1.0f) }
  var showSpeedDialog by remember { mutableStateOf(false) }
  var showChatPanel by remember { mutableStateOf(false) }
  var gestureHudText by remember { mutableStateOf<String?>(null) }
  var playerError by remember(itemId) { mutableStateOf<String?>(null) }
  var retryNonce by remember(itemId) { mutableIntStateOf(0) }
  var skipSubtitlesOnRetry by remember(itemId) { mutableStateOf(false) }
  var hasPreparedItem by remember(itemId) { mutableStateOf(false) }
  var loadedSubCount by remember(itemId) { mutableIntStateOf(-1) }

  // Load media + subtitles without restarting from startAtSec if subtitles arrive asynchronously
  LaunchedEffect(itemId, subtitles, retryNonce) {
    if (hasPreparedItem && subtitles.size <= loadedSubCount) return@LaunchedEffect
    if (hasPreparedItem && subtitles.isEmpty()) return@LaunchedEffect
    playerError = null
    isBuffering = true
    val uri = resolveStreamUri(itemId)
    if (uri.isNullOrBlank()) {
      isBuffering = false
      playerError = "Stream unavailable. Check your Pi Flix server connection."
      return@LaunchedEffect
    }
    val resumePosMs = if (hasPreparedItem) {
      exoPlayer.currentPosition.coerceAtLeast(0L)
    } else {
      (startAtSec * 1000.0).toLong().coerceAtLeast(0L)
    }
    val activeSubs = if (skipSubtitlesOnRetry) emptyList() else subtitles
    val subConfigs = activeSubs.map { sub ->
      MediaItem.SubtitleConfiguration.Builder(Uri.parse(sub.url))
        .setMimeType(MimeTypes.TEXT_VTT)
        .setLanguage("en")
        .setLabel(sub.label)
        .setSelectionFlags(C.SELECTION_FLAG_DEFAULT)
        .build()
    }
    val mediaItem = MediaItem.Builder()
      .setUri(uri)
      .setSubtitleConfigurations(subConfigs)
      .build()

    exoPlayer.setMediaItem(mediaItem, resumePosMs)
    exoPlayer.prepare()
    exoPlayer.playWhenReady = activeParty?.let { if (it.isHost) true else it.playing } ?: true
    hasPreparedItem = true
    loadedSubCount = activeSubs.size
  }

  // Apply subtitle enable/disable
  LaunchedEffect(selectedSubIndex) {
    val paramsBuilder = exoPlayer.trackSelectionParameters.buildUpon()
    if (selectedSubIndex < 0) {
      paramsBuilder.setTrackTypeDisabled(C.TRACK_TYPE_TEXT, true)
    } else {
      paramsBuilder.setTrackTypeDisabled(C.TRACK_TYPE_TEXT, false)
      val textGroups = exoPlayer.currentTracks.groups.filter { it.type == C.TRACK_TYPE_TEXT }
      val targetGroup = textGroups.getOrNull(selectedSubIndex)
      if (targetGroup != null) {
        paramsBuilder.setOverrideForType(TrackSelectionOverride(targetGroup.mediaTrackGroup, 0))
      }
    }
    exoPlayer.trackSelectionParameters = paramsBuilder.build()
  }

  // Player listener & cleanup
  DisposableEffect(exoPlayer) {
    val listener = object : Player.Listener {
      override fun onIsPlayingChanged(playing: Boolean) {
        isPlaying = playing
        if (activeParty?.isHost == true) {
          onSyncPartyHost(playing, exoPlayer.currentPosition / 1000.0, playbackSpeed.toDouble())
        }
      }

      override fun onPlaybackStateChanged(playbackState: Int) {
        isBuffering = playbackState == Player.STATE_BUFFERING
        if (playbackState == Player.STATE_READY) {
          playerError = null
        }
        if (playbackState == Player.STATE_ENDED) {
          val durSec = (exoPlayer.duration.coerceAtLeast(0L)) / 1000.0
          onSaveProgress(itemId, durSec, durSec, true)
        }
      }

      override fun onPlayerError(error: PlaybackException) {
        if (loadedSubCount > 0 && !skipSubtitlesOnRetry) {
          skipSubtitlesOnRetry = true
          hasPreparedItem = false
          retryNonce++
          return
        }
        isBuffering = false
        playerError = formatVideoPlaybackError(error)
      }
    }
    exoPlayer.addListener(listener)
    onDispose {
      val posSec = exoPlayer.currentPosition.coerceAtLeast(0L) / 1000.0
      val durSec = exoPlayer.duration.coerceAtLeast(0L) / 1000.0
      if (playerError == null && durSec > 0.0) {
        val finished = durSec > 10.0 && (posSec >= durSec * 0.95 || durSec - posSec < 30.0)
        onSaveProgress(itemId, posSec, durSec, finished)
      }
      exoPlayer.removeListener(listener)
      exoPlayer.release()
    }
  }

  // Progress ticker + periodic server save
  LaunchedEffect(itemId) {
    var tick = 0
    while (isActive) {
      positionMs = exoPlayer.currentPosition.coerceAtLeast(0L)
      durationMs = exoPlayer.duration.coerceAtLeast(0L)
      tick++
      if (tick % 10 == 0 && exoPlayer.isPlaying && durationMs > 0L) {
        onSaveProgress(itemId, positionMs / 1000.0, durationMs / 1000.0, false)
      }
      delay(500L)
    }
  }

  // Watch Party guest sync
  LaunchedEffect(activeParty?.seq, activeParty?.playing, activeParty?.position, activeParty?.rate) {
    val party = activeParty ?: return@LaunchedEffect
    if (!party.isHost) {
      if (party.playing != exoPlayer.isPlaying) {
        if (party.playing) exoPlayer.play() else exoPlayer.pause()
      }
      val targetMs = (party.position * 1000.0).toLong()
      if (abs(targetMs - exoPlayer.currentPosition) > 2500L) {
        exoPlayer.seekTo(targetMs)
      }
      exoPlayer.setPlaybackSpeed(party.rate.toFloat())
    }
  }

  // Auto-hide controls
  LaunchedEffect(controlsVisible, isPlaying) {
    if (controlsVisible && isPlaying && !showChatPanel) {
      delay(4000L)
      controlsVisible = false
    }
  }

  if (showSubtitleDialog) {
    AlertDialog(
      onDismissRequest = { showSubtitleDialog = false },
      title = { Text("Subtitles") },
      text = {
        Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
          TextButton(onClick = {
            selectedSubIndex = -1
            showSubtitleDialog = false
          }) {
            Text(if (selectedSubIndex == -1) "Off (Active)" else "Off")
          }
          subtitles.forEachIndexed { idx, sub ->
            TextButton(onClick = {
              selectedSubIndex = idx
              showSubtitleDialog = false
            }) {
              Text(if (selectedSubIndex == idx) "${sub.label} (Active)" else sub.label)
            }
          }
          if (subtitles.isEmpty()) {
            Text("No .vtt/.srt subtitle files found for this video.", style = MaterialTheme.typography.bodyMedium)
          }
        }
      },
      confirmButton = {},
      dismissButton = { TextButton(onClick = { showSubtitleDialog = false }) { Text("Close") } }
    )
  }

  if (showSpeedDialog) {
    AlertDialog(
      onDismissRequest = { showSpeedDialog = false },
      title = { Text("Playback Speed") },
      text = {
        Column {
          listOf(0.75f, 1.0f, 1.25f, 1.5f, 2.0f).forEach { spd ->
            TextButton(onClick = {
              playbackSpeed = spd
              exoPlayer.setPlaybackSpeed(spd)
              if (activeParty?.isHost == true) {
                onSyncPartyHost(exoPlayer.isPlaying, exoPlayer.currentPosition / 1000.0, spd.toDouble())
              }
              showSpeedDialog = false
            }) {
              Text(if (playbackSpeed == spd) "${spd}x (Active)" else "${spd}x")
            }
          }
        }
      },
      confirmButton = {},
      dismissButton = { TextButton(onClick = { showSpeedDialog = false }) { Text("Close") } }
    )
  }

  val audioManager = remember(context) { context.getSystemService(Context.AUDIO_SERVICE) as AudioManager }
  var screenBrightness by remember {
    mutableFloatStateOf(activity?.window?.attributes?.screenBrightness?.takeIf { it > 0f } ?: 0.6f)
  }

  Box(
    modifier = Modifier
      .fillMaxSize()
      .background(Color.Black)
      .testTag("video_player_screen")
  ) {
    AndroidView(
      factory = { ctx ->
        PlayerView(ctx).apply {
          useController = false
          player = exoPlayer
          layoutParams = ViewGroup.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT,
            ViewGroup.LayoutParams.MATCH_PARENT
          )
        }
      },
      modifier = Modifier.fillMaxSize()
    )

    // Gesture surface: tap to toggle controls, double-tap left/right +/-10s, vertical drag left=brightness / right=volume
    Box(
      modifier = Modifier
        .fillMaxSize()
        .pointerInput(Unit) {
          detectTapGestures(
            onTap = { controlsVisible = !controlsVisible },
            onDoubleTap = { offset ->
              val isRight = offset.x > size.width / 2f
              val delta = if (isRight) 10_000L else -10_000L
              val target = (exoPlayer.currentPosition + delta).coerceIn(0L, durationMs.coerceAtLeast(1L))
              exoPlayer.seekTo(target)
              if (activeParty?.isHost == true) {
                onSyncPartyHost(exoPlayer.isPlaying, target / 1000.0, playbackSpeed.toDouble())
              }
              gestureHudText = if (isRight) "+10s" else "-10s"
            }
          )
        }
        .pointerInput(Unit) {
          var dragLeftSide = true
          detectVerticalDragGestures(
            onDragStart = { startOffset ->
              dragLeftSide = startOffset.x < size.width / 2f
            },
            onDragEnd = { gestureHudText = null },
            onDragCancel = { gestureHudText = null },
            onVerticalDrag = { _, dragAmount ->
              if (dragLeftSide && activity != null) {
                screenBrightness = (screenBrightness - dragAmount / 500f).coerceIn(0.05f, 1.0f)
                val lp = activity.window.attributes
                lp.screenBrightness = screenBrightness
                activity.window.attributes = lp
                gestureHudText = "Brightness ${(screenBrightness * 100).toInt()}%"
              } else if (!dragLeftSide) {
                val maxVol = audioManager.getStreamMaxVolume(AudioManager.STREAM_MUSIC).coerceAtLeast(1)
                val curVol = audioManager.getStreamVolume(AudioManager.STREAM_MUSIC)
                val step = if (dragAmount < -18f) 1 else if (dragAmount > 18f) -1 else 0
                if (step != 0) {
                  val next = (curVol + step).coerceIn(0, maxVol)
                  audioManager.setStreamVolume(AudioManager.STREAM_MUSIC, next, 0)
                  gestureHudText = "Volume ${(next * 100) / maxVol}%"
                }
              }
            }
          )
        }
    )

    if (isBuffering && playerError == null) {
      CircularProgressIndicator(
        color = MaterialTheme.colorScheme.primary,
        modifier = Modifier.align(Alignment.Center)
      )
    }

    playerError?.let { errMsg ->
      Surface(
        shape = RoundedCornerShape(20.dp),
        color = MaterialTheme.colorScheme.surface.copy(alpha = 0.95f),
        border = BorderStroke(1.dp, MaterialTheme.colorScheme.outlineVariant),
        modifier = Modifier
          .align(Alignment.Center)
          .padding(24.dp)
          .testTag("video_error_overlay")
      ) {
        Column(
          modifier = Modifier.padding(20.dp),
          horizontalAlignment = Alignment.CenterHorizontally,
          verticalArrangement = Arrangement.spacedBy(12.dp)
        ) {
          Icon(
            imageVector = Icons.Rounded.ErrorOutline,
            contentDescription = null,
            tint = MaterialTheme.colorScheme.error,
            modifier = Modifier.size(36.dp)
          )
          Text(
            text = "Unable to play video",
            style = MaterialTheme.typography.titleMedium,
            fontWeight = FontWeight.Bold
          )
          Text(
            text = errMsg,
            style = MaterialTheme.typography.bodyMedium,
            color = MaterialTheme.colorScheme.onSurfaceVariant
          )
          Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            OutlinedButton(
              onClick = onBack,
              modifier = Modifier
                .height(48.dp)
                .testTag("video_error_back_button")
            ) {
              Text("Go Back")
            }
            Button(
              onClick = {
                playerError = null
                hasPreparedItem = false
                retryNonce++
              },
              modifier = Modifier
                .height(48.dp)
                .testTag("video_retry_button")
            ) {
              Icon(Icons.Rounded.Refresh, contentDescription = null, modifier = Modifier.size(18.dp))
              Spacer(modifier = Modifier.width(6.dp))
              Text("Retry")
            }
          }
        }
      }
    }

    gestureHudText?.let { hud ->
      Surface(
        shape = RoundedCornerShape(16.dp),
        color = Color.Black.copy(alpha = 0.72f),
        modifier = Modifier.align(Alignment.Center)
      ) {
        Text(
          text = hud,
          color = Color.White,
          style = MaterialTheme.typography.titleLarge,
          modifier = Modifier.padding(horizontal = 18.dp, vertical = 10.dp)
        )
      }
    }

    // Cinema Controls Overlay
    AnimatedVisibility(
      visible = controlsVisible,
      enter = fadeIn(),
      exit = fadeOut()
    ) {
      Box(
        modifier = Modifier
          .fillMaxSize()
          .background(Color.Black.copy(alpha = 0.45f))
          .statusBarsPadding()
          .navigationBarsPadding()
          .padding(horizontal = 16.dp, vertical = 10.dp)
      ) {
        // Top Row
        Row(
          modifier = Modifier
            .fillMaxWidth()
            .align(Alignment.TopCenter),
          verticalAlignment = Alignment.CenterVertically,
          horizontalArrangement = Arrangement.SpaceBetween
        ) {
          Row(
            verticalAlignment = Alignment.CenterVertically,
            modifier = Modifier.weight(1f)
          ) {
            IconButton(onClick = onBack, modifier = Modifier.size(48.dp)) {
              Icon(Icons.AutoMirrored.Rounded.ArrowBack, contentDescription = "Back", tint = Color.White)
            }
            Column {
              Text(
                text = title,
                style = MaterialTheme.typography.titleLarge,
                color = Color.White,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis
              )
              if (activeParty != null) {
                StatusPillBadge(
                  text = "PARTY ${activeParty.code} • ${activeParty.members.size} watching",
                  containerColor = MaterialTheme.colorScheme.primary,
                  contentColor = Color.White
                )
              }
            }
          }

          Row(verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = { showSubtitleDialog = true }, modifier = Modifier.size(48.dp)) {
              Icon(Icons.Rounded.ClosedCaption, contentDescription = "Subtitles", tint = Color.White)
            }
            IconButton(onClick = { showSpeedDialog = true }, modifier = Modifier.size(48.dp)) {
              Icon(Icons.Rounded.Speed, contentDescription = "Speed", tint = Color.White)
            }
            if (activeParty == null) {
              IconButton(
                onClick = { onCreateParty(itemId, title, positionMs / 1000.0) },
                modifier = Modifier.size(48.dp)
              ) {
                Icon(Icons.Rounded.Groups, contentDescription = "Start Watch Party", tint = Color.White)
              }
            } else {
              IconButton(
                onClick = { showChatPanel = !showChatPanel },
                modifier = Modifier.size(48.dp)
              ) {
                Icon(Icons.Rounded.ChatBubbleOutline, contentDescription = "Party Chat", tint = Color.White)
              }
            }
          }
        }

        // Center Transport Row
        Row(
          modifier = Modifier.align(Alignment.Center),
          horizontalArrangement = Arrangement.spacedBy(28.dp),
          verticalAlignment = Alignment.CenterVertically
        ) {
          IconButton(
            onClick = {
              val t = (exoPlayer.currentPosition - 10_000L).coerceAtLeast(0L)
              exoPlayer.seekTo(t)
              if (activeParty?.isHost == true) onSyncPartyHost(exoPlayer.isPlaying, t / 1000.0, null)
            },
            modifier = Modifier.size(52.dp)
          ) {
            Icon(Icons.Rounded.Replay10, contentDescription = "Rewind 10s", tint = Color.White, modifier = Modifier.size(34.dp))
          }

          Surface(
            shape = CircleShape,
            color = MaterialTheme.colorScheme.primary,
            modifier = Modifier
              .size(64.dp)
              .clip(CircleShape)
              .clickable {
                if (activeParty != null && !activeParty.isHost) return@clickable
                if (exoPlayer.isPlaying) exoPlayer.pause() else exoPlayer.play()
              }
              .testTag("video_play_pause")
          ) {
            Box(contentAlignment = Alignment.Center) {
              Icon(
                imageVector = if (isPlaying) Icons.Rounded.Pause else Icons.Rounded.PlayArrow,
                contentDescription = "Play or pause",
                tint = Color.White,
                modifier = Modifier.size(36.dp)
              )
            }
          }

          IconButton(
            onClick = {
              val t = (exoPlayer.currentPosition + 10_000L).coerceAtMost(durationMs.coerceAtLeast(1L))
              exoPlayer.seekTo(t)
              if (activeParty?.isHost == true) onSyncPartyHost(exoPlayer.isPlaying, t / 1000.0, null)
            },
            modifier = Modifier.size(52.dp)
          ) {
            Icon(Icons.Rounded.Forward10, contentDescription = "Forward 10s", tint = Color.White, modifier = Modifier.size(34.dp))
          }
        }

        // Bottom Scrubber + Next Episode
        Column(
          modifier = Modifier
            .fillMaxWidth()
            .align(Alignment.BottomCenter)
        ) {
          if (nextEpisode != null && durationMs > 0L && durationMs - positionMs < 45_000L) {
            Row(
              modifier = Modifier
                .fillMaxWidth()
                .padding(bottom = 8.dp),
              horizontalArrangement = Arrangement.End
            ) {
              Button(
                onClick = { onPlayNextEpisode(nextEpisode) },
                shape = RoundedCornerShape(50)
              ) {
                Text("Next: ${nextEpisode.title}", maxLines = 1, overflow = TextOverflow.Ellipsis)
                Spacer(modifier = Modifier.width(6.dp))
                Icon(Icons.Rounded.SkipNext, contentDescription = null)
              }
            }
          }

          val maxDur = durationMs.coerceAtLeast(1L)
          Slider(
            value = positionMs.coerceIn(0L, maxDur).toFloat(),
            onValueChange = { newMs ->
              if (activeParty != null && !activeParty.isHost) return@Slider
              exoPlayer.seekTo(newMs.toLong())
              positionMs = newMs.toLong()
            },
            onValueChangeFinished = {
              if (activeParty?.isHost == true) {
                onSyncPartyHost(exoPlayer.isPlaying, positionMs / 1000.0, playbackSpeed.toDouble())
              }
            },
            valueRange = 0f..maxDur.toFloat(),
            colors = SliderDefaults.colors(
              thumbColor = MaterialTheme.colorScheme.primary,
              activeTrackColor = MaterialTheme.colorScheme.primary,
              inactiveTrackColor = Color.White.copy(alpha = 0.35f)
            )
          )

          Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween
          ) {
            Text(formatTimeMs(positionMs), style = MaterialTheme.typography.labelMedium, color = Color.White)
            Text(formatTimeMs(durationMs), style = MaterialTheme.typography.labelMedium, color = Color.White)
          }
        }
      }
    }

    // Slide-over Watch Party Chat Drawer
    if (showChatPanel && activeParty != null) {
      WatchPartyChatSidePanel(
        party = activeParty,
        onSendMessage = onSendPartyChat,
        onLeaveParty = {
          showChatPanel = false
          onLeaveParty()
        },
        onClose = { showChatPanel = false },
        modifier = Modifier.align(Alignment.CenterEnd)
      )
    }
  }
}

@Composable
fun WatchPartyChatSidePanel(
  party: WatchPartyStateDto,
  onSendMessage: (String) -> Unit,
  onLeaveParty: () -> Unit,
  onClose: () -> Unit,
  modifier: Modifier = Modifier
) {
  var draft by remember { mutableStateOf("") }

  Surface(
    color = MaterialTheme.colorScheme.surface.copy(alpha = 0.96f),
    border = BorderStroke(1.dp, MaterialTheme.colorScheme.outline),
    modifier = modifier
      .width(300.dp)
      .fillMaxHeight()
      .statusBarsPadding()
      .navigationBarsPadding()
      .imePadding()
      .clickable(
        interactionSource = remember { MutableInteractionSource() },
        indication = null,
        onClick = {}
      )
  ) {
    Column(modifier = Modifier.fillMaxSize().padding(12.dp)) {
      Row(
        modifier = Modifier.fillMaxWidth(),
        horizontalArrangement = Arrangement.SpaceBetween,
        verticalAlignment = Alignment.CenterVertically
      ) {
        Column {
          Text("Party ${party.code}", style = MaterialTheme.typography.titleLarge)
          Text("${party.members.size} members • Host: ${party.hostName.orEmpty()}", style = MaterialTheme.typography.bodyMedium)
        }
        Row {
          TextButton(onClick = onLeaveParty) { Text("Leave") }
          TextButton(onClick = onClose) { Text("Hide") }
        }
      }

      LazyColumn(
        modifier = Modifier
          .weight(1f)
          .fillMaxWidth(),
        contentPadding = PaddingValues(vertical = 8.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp)
      ) {
        items(party.chat, key = { it.id }) { msg ->
          val isSys = msg.user == "SYS"
          Surface(
            shape = RoundedCornerShape(12.dp),
            color = if (isSys) MaterialTheme.colorScheme.surfaceVariant else MaterialTheme.colorScheme.primaryContainer.copy(alpha = 0.45f)
          ) {
            Column(modifier = Modifier.padding(horizontal = 10.dp, vertical = 6.dp)) {
              if (!isSys) {
                Text(
                  text = msg.user,
                  style = MaterialTheme.typography.labelSmall,
                  fontWeight = FontWeight.Bold,
                  color = MaterialTheme.colorScheme.primary
                )
              }
              Text(msg.text, style = MaterialTheme.typography.bodyMedium)
            }
          }
        }
      }

      Row(
        modifier = Modifier.fillMaxWidth(),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(6.dp)
      ) {
        OutlinedTextField(
          value = draft,
          onValueChange = { draft = it },
          placeholder = { Text("Say something...") },
          singleLine = true,
          modifier = Modifier.weight(1f)
        )
        IconButton(
          onClick = {
            if (draft.isNotBlank()) {
              onSendMessage(draft)
              draft = ""
            }
          }
        ) {
          Icon(Icons.AutoMirrored.Rounded.Send, contentDescription = "Send")
        }
      }
    }
  }
}

@OptIn(UnstableApi::class)
private fun formatVideoPlaybackError(error: PlaybackException): String {
  var cause: Throwable? = error.cause
  while (cause != null) {
    if (cause is HttpDataSource.InvalidResponseCodeException) {
      return when (cause.responseCode) {
        404 -> "Video file was not found on the server (404). Try rescanning your library or check if the file is available."
        401, 403 -> "Session expired or access denied (HTTP ${cause.responseCode})."
        else -> "Server returned HTTP ${cause.responseCode} while loading this video."
      }
    }
    cause = cause.cause
  }
  return error.localizedMessage ?: "Playback failed due to a network or media format error."
}
