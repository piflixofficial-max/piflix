package com.example.ui.screens

import androidx.compose.animation.AnimatedContent
import androidx.compose.animation.animateColorAsState
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.PlaylistAdd
import androidx.compose.material.icons.automirrored.rounded.QueueMusic
import androidx.compose.material.icons.rounded.AutoAwesome
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Download
import androidx.compose.material.icons.rounded.Equalizer
import androidx.compose.material.icons.rounded.Favorite
import androidx.compose.material.icons.rounded.FavoriteBorder
import androidx.compose.material.icons.rounded.Groups
import androidx.compose.material.icons.rounded.KeyboardArrowDown
import androidx.compose.material.icons.rounded.Lyrics
import androidx.compose.material.icons.rounded.MusicNote
import androidx.compose.material.icons.rounded.Pause
import androidx.compose.material.icons.rounded.PlayArrow
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material.icons.rounded.Repeat
import androidx.compose.material.icons.rounded.RepeatOne
import androidx.compose.material.icons.rounded.Shuffle
import androidx.compose.material.icons.rounded.SkipNext
import androidx.compose.material.icons.rounded.SkipPrevious
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Slider
import androidx.compose.material3.SliderDefaults
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.media3.common.Player
import com.example.data.local.OfflineMediaEntity
import com.example.data.remote.MediaItemDto
import com.example.data.remote.WatchPartyStateDto
import com.example.data.repository.PiFlixRepository
import com.example.media.MusicPlayerUiState
import com.example.media.PlaybackProgress
import com.example.ui.components.PiFlixArtwork
import com.example.ui.components.SwipeBackContainer
import com.example.ui.components.bidirectionalHorizontalSpec
import com.example.ui.components.bidirectionalIconSpec
import com.example.ui.components.formatTimeMs
import com.example.ui.components.rememberIsLowEndDevice
import com.example.ui.theme.LocalPiFlixColors
import kotlinx.coroutines.flow.StateFlow

@Composable
fun MiniPlayerPill(
  playerState: MusicPlayerUiState,
  progressFlow: StateFlow<PlaybackProgress>,
  offlineMap: Map<String, OfflineMediaEntity> = emptyMap(),
  onTogglePlayPause: () -> Unit,
  onSkipNext: () -> Unit,
  onExpand: () -> Unit,
  modifier: Modifier = Modifier
) {
  val track = playerState.currentTrack ?: return
  val extColors = LocalPiFlixColors.current
  val lowEnd = rememberIsLowEndDevice()

  Surface(
    shape = RoundedCornerShape(24.dp),
    color = extColors.glassPill,
    border = BorderStroke(1.dp, extColors.glassBorder),
    shadowElevation = if (lowEnd) 2.dp else 6.dp,
    modifier = modifier
      .fillMaxWidth()
      .padding(horizontal = 14.dp)
      .clip(RoundedCornerShape(24.dp))
      .clickable(onClick = onExpand)
      .testTag("mini_player_pill")
  ) {
    Column {
      Row(
        modifier = Modifier
          .fillMaxWidth()
          .padding(horizontal = 10.dp, vertical = 8.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(10.dp)
      ) {
        AnimatedContent(
          targetState = playerState.currentIndex to track,
          contentKey = { it.second.id },
          transitionSpec = {
            bidirectionalHorizontalSpec(forward = targetState.first >= initialState.first, lowEnd = lowEnd)
          },
          modifier = Modifier.weight(1f),
          label = "mini_player_track_switch"
        ) { (_, currentTrack) ->
          Row(
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(10.dp)
          ) {
            PiFlixArtwork(
              remotePathOrUrl = currentTrack.poster ?: "/api/poster/${currentTrack.id}?w=200",
              localFilePath = offlineMap["audio_${currentTrack.id}"]?.localCoverPath,
              contentDescription = currentTrack.title,
              fallbackIcon = Icons.Rounded.MusicNote,
              modifier = Modifier
                .size(44.dp)
                .clip(RoundedCornerShape(12.dp))
            )

            Column(modifier = Modifier.weight(1f)) {
              Text(
                text = currentTrack.title,
                style = MaterialTheme.typography.titleMedium,
                color = MaterialTheme.colorScheme.onSurface,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis
              )
              Text(
                text = currentTrack.artist ?: "Pi Flix",
                style = MaterialTheme.typography.bodyMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis
              )
            }
          }
        }

        IconButton(
          onClick = onTogglePlayPause,
          modifier = Modifier
            .size(48.dp)
            .testTag("mini_player_play_pause")
        ) {
          AnimatedContent(
            targetState = playerState.isPlaying,
            transitionSpec = { bidirectionalIconSpec(lowEnd) },
            label = "mini_play_pause_icon"
          ) { playing ->
            Icon(
              imageVector = if (playing) Icons.Rounded.Pause else Icons.Rounded.PlayArrow,
              contentDescription = "Play or pause",
              tint = MaterialTheme.colorScheme.primary
            )
          }
        }

        IconButton(
          onClick = onSkipNext,
          modifier = Modifier
            .size(48.dp)
            .testTag("mini_player_next")
        ) {
          Icon(
            imageVector = Icons.Rounded.SkipNext,
            contentDescription = "Next track",
            tint = MaterialTheme.colorScheme.onSurface
          )
        }
      }

      MiniPlayerProgressBar(progressFlow = progressFlow)
    }
  }
}

@Composable
private fun MiniPlayerProgressBar(progressFlow: StateFlow<PlaybackProgress>) {
  val progressState by progressFlow.collectAsStateWithLifecycle()
  val progress = if (progressState.durationMs > 0L) {
    (progressState.positionMs.toFloat() / progressState.durationMs.toFloat()).coerceIn(0f, 1f)
  } else 0f
  LinearProgressIndicator(
    progress = { progress },
    modifier = Modifier
      .fillMaxWidth()
      .height(2.5.dp),
    color = MaterialTheme.colorScheme.primary,
    trackColor = MaterialTheme.colorScheme.surfaceVariant
  )
}

@Composable
fun NowPlayingSheet(
  playerState: MusicPlayerUiState,
  progressFlow: StateFlow<PlaybackProgress>,
  activeParty: WatchPartyStateDto?,
  offlineMap: Map<String, OfflineMediaEntity> = emptyMap(),
  onTogglePlayPause: () -> Unit,
  onSeekTo: (Long) -> Unit,
  onSkipNext: () -> Unit,
  onSkipPrev: () -> Unit,
  onToggleShuffle: () -> Unit,
  onCycleRepeat: () -> Unit,
  onToggleFavorite: () -> Unit,
  onToggleAutoMix: () -> Unit,
  onToggleVibeMode: () -> Unit,
  onToggleNormalize: () -> Unit,
  onRefreshLyrics: () -> Unit,
  onPlayQueueIndex: (Int) -> Unit,
  onRemoveQueueIndex: (Int) -> Unit,
  onSaveQueueAsPlaylist: (String) -> Unit,
  onDownloadTrack: (MediaItemDto) -> Unit,
  onStartMusicParty: (MediaItemDto, Double) -> Unit,
  onOpenWatchPartyChat: () -> Unit,
  onClose: () -> Unit
) {
  val track = playerState.currentTrack
  val lowEnd = rememberIsLowEndDevice()
  var selectedTab by rememberSaveable { mutableIntStateOf(0) } // 0 = Player, 1 = Lyrics, 2 = Queue
  var showSaveQueueDialog by rememberSaveable { mutableStateOf(false) }

  if (showSaveQueueDialog) {
    CreatePlaylistDialog(
      title = "Save Queue as Playlist",
      onDismiss = { showSaveQueueDialog = false },
      onConfirm = { name ->
        showSaveQueueDialog = false
        onSaveQueueAsPlaylist(name)
      }
    )
  }

  SwipeBackContainer(onBack = onClose) {
    Column(
      modifier = Modifier
        .fillMaxSize()
        .background(MaterialTheme.colorScheme.background)
        .statusBarsPadding()
        .navigationBarsPadding()
        .padding(horizontal = 20.dp)
        .testTag("now_playing_sheet")
    ) {
      // Top Sheet Handle Bar
      Row(
        modifier = Modifier
          .fillMaxWidth()
          .padding(vertical = 8.dp),
        horizontalArrangement = Arrangement.SpaceBetween,
        verticalAlignment = Alignment.CenterVertically
      ) {
        IconButton(onClick = onClose, modifier = Modifier.size(48.dp)) {
          Icon(
            imageVector = Icons.Rounded.KeyboardArrowDown,
            contentDescription = "Minimize player",
            tint = MaterialTheme.colorScheme.onBackground
          )
        }

        // Mode switcher pills
        Surface(
          shape = RoundedCornerShape(50),
          color = MaterialTheme.colorScheme.surfaceVariant
        ) {
          Row(modifier = Modifier.padding(4.dp)) {
            listOf("Player", "Lyrics", "Queue (${playerState.queue.size})").forEachIndexed { idx, label ->
              val active = selectedTab == idx
              Surface(
                shape = RoundedCornerShape(50),
                color = if (active) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.surfaceVariant,
                modifier = Modifier
                  .clip(RoundedCornerShape(50))
                  .clickable { selectedTab = idx }
                  .testTag("now_playing_tab_$idx")
              ) {
                Text(
                  text = label,
                  style = MaterialTheme.typography.labelLarge,
                  color = if (active) MaterialTheme.colorScheme.onPrimary else MaterialTheme.colorScheme.onSurfaceVariant,
                  modifier = Modifier.padding(horizontal = 12.dp, vertical = 6.dp)
                )
              }
            }
          }
        }

        if (track != null) {
          val progressState by progressFlow.collectAsStateWithLifecycle()
          IconButton(
            onClick = {
              if (activeParty != null) onOpenWatchPartyChat()
              else onStartMusicParty(track, progressState.positionMs / 1000.0)
            },
            modifier = Modifier.size(48.dp)
          ) {
            Icon(
              imageVector = Icons.Rounded.Groups,
              contentDescription = "Music Watch Party",
              tint = if (activeParty != null) MaterialTheme.colorScheme.tertiary else MaterialTheme.colorScheme.onBackground
            )
          }
        } else {
          Spacer(modifier = Modifier.size(48.dp))
        }
      }

      if (track == null) {
        Box(modifier = Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
          Text("No track playing", style = MaterialTheme.typography.titleLarge)
        }
        return@SwipeBackContainer
      }

      AnimatedContent(
        targetState = selectedTab,
        transitionSpec = {
          bidirectionalHorizontalSpec(forward = targetState >= initialState, lowEnd = lowEnd)
        },
        modifier = Modifier.weight(1f),
        label = "now_playing_tab_switch"
      ) { tabIdx ->
        when (tabIdx) {
          0 -> {
            // Artwork + Metadata + Controls
            Column(
              modifier = Modifier.fillMaxSize(),
              verticalArrangement = Arrangement.SpaceEvenly,
              horizontalAlignment = Alignment.CenterHorizontally
            ) {
              AnimatedContent(
                targetState = playerState.currentIndex to track,
                contentKey = { it.second.id },
                transitionSpec = {
                  bidirectionalHorizontalSpec(forward = targetState.first >= initialState.first, lowEnd = lowEnd)
                },
                label = "now_playing_artwork_track_switch"
              ) { (_, shownTrack) ->
                Surface(
                  shape = RoundedCornerShape(28.dp),
                  shadowElevation = if (lowEnd) 4.dp else 14.dp,
                  modifier = Modifier
                    .fillMaxWidth(0.86f)
                    .height(300.dp)
                ) {
                  PiFlixArtwork(
                    remotePathOrUrl = shownTrack.poster ?: "/api/poster/${shownTrack.id}?w=720",
                    localFilePath = offlineMap["audio_${shownTrack.id}"]?.localCoverPath,
                    contentDescription = shownTrack.title,
                    fallbackIcon = Icons.Rounded.MusicNote,
                    modifier = Modifier.fillMaxSize()
                  )
                }
              }

              Column(
                modifier = Modifier.fillMaxWidth(),
                horizontalAlignment = Alignment.Start
              ) {
                Row(
                  modifier = Modifier.fillMaxWidth(),
                  verticalAlignment = Alignment.CenterVertically,
                  horizontalArrangement = Arrangement.SpaceBetween
                ) {
                  AnimatedContent(
                    targetState = playerState.currentIndex to track,
                    contentKey = { it.second.id },
                    transitionSpec = {
                      bidirectionalHorizontalSpec(forward = targetState.first >= initialState.first, lowEnd = lowEnd)
                    },
                    modifier = Modifier.weight(1f),
                    label = "now_playing_meta_track_switch"
                  ) { (_, shownTrack) ->
                    Column {
                      Text(
                        text = shownTrack.title,
                        style = MaterialTheme.typography.headlineMedium,
                        color = MaterialTheme.colorScheme.onBackground,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis
                      )
                      Text(
                        text = buildString {
                          append(shownTrack.artist ?: "Unknown Artist")
                          if (!shownTrack.album.isNullOrBlank() && shownTrack.album != "Unknown Album") {
                            append(" • ${shownTrack.album}")
                          }
                        },
                        style = MaterialTheme.typography.bodyLarge,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis
                      )
                    }
                  }

                  Row {
                    IconButton(onClick = onToggleFavorite, modifier = Modifier.size(48.dp)) {
                      AnimatedContent(
                        targetState = playerState.isCurrentFavorite,
                        transitionSpec = { bidirectionalIconSpec(lowEnd) },
                        label = "now_playing_fav_icon"
                      ) { isFav ->
                        Icon(
                          imageVector = if (isFav) Icons.Rounded.Favorite else Icons.Rounded.FavoriteBorder,
                          contentDescription = "Favorite",
                          tint = if (isFav) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurfaceVariant
                        )
                      }
                    }
                    IconButton(onClick = { onDownloadTrack(track) }, modifier = Modifier.size(48.dp)) {
                      Icon(
                        imageVector = Icons.Rounded.Download,
                        contentDescription = "Download offline",
                        tint = MaterialTheme.colorScheme.onSurfaceVariant
                      )
                    }
                  }
                }

                Spacer(modifier = Modifier.height(10.dp))

                NowPlayingScrubber(
                  progressFlow = progressFlow,
                  onSeekTo = onSeekTo
                )
              }

              // Primary Playback Controls
              Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceEvenly,
                verticalAlignment = Alignment.CenterVertically
              ) {
                IconButton(onClick = onToggleShuffle, modifier = Modifier.size(48.dp)) {
                  Icon(
                    imageVector = Icons.Rounded.Shuffle,
                    contentDescription = "Shuffle",
                    tint = if (playerState.shuffleEnabled) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurfaceVariant
                  )
                }
                IconButton(onClick = onSkipPrev, modifier = Modifier.size(54.dp)) {
                  Icon(Icons.Rounded.SkipPrevious, contentDescription = "Previous", modifier = Modifier.size(34.dp))
                }
                Surface(
                  shape = CircleShape,
                  color = MaterialTheme.colorScheme.primary,
                  shadowElevation = if (lowEnd) 2.dp else 8.dp,
                  modifier = Modifier
                    .size(72.dp)
                    .clip(CircleShape)
                    .clickable(onClick = onTogglePlayPause)
                    .testTag("now_playing_play_pause")
                ) {
                  Box(contentAlignment = Alignment.Center) {
                    AnimatedContent(
                      targetState = playerState.isPlaying,
                      transitionSpec = { bidirectionalIconSpec(lowEnd) },
                      label = "now_playing_play_pause_icon"
                    ) { playing ->
                      Icon(
                        imageVector = if (playing) Icons.Rounded.Pause else Icons.Rounded.PlayArrow,
                        contentDescription = "Play or pause",
                        tint = MaterialTheme.colorScheme.onPrimary,
                        modifier = Modifier.size(36.dp)
                      )
                    }
                  }
                }
                IconButton(onClick = onSkipNext, modifier = Modifier.size(54.dp)) {
                  Icon(Icons.Rounded.SkipNext, contentDescription = "Next", modifier = Modifier.size(34.dp))
                }
                IconButton(onClick = onCycleRepeat, modifier = Modifier.size(48.dp)) {
                  Icon(
                    imageVector = if (playerState.repeatMode == Player.REPEAT_MODE_ONE) Icons.Rounded.RepeatOne else Icons.Rounded.Repeat,
                    contentDescription = "Repeat mode",
                    tint = if (playerState.repeatMode != Player.REPEAT_MODE_OFF) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurfaceVariant
                  )
                }
              }

              // Smart Audio Feature Chips (AutoMix / Vibe / LUFS Normalization)
              Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(8.dp, Alignment.CenterHorizontally)
              ) {
                FilterChip(
                  selected = playerState.autoMixEnabled,
                  onClick = onToggleAutoMix,
                  leadingIcon = { Icon(Icons.Rounded.AutoAwesome, contentDescription = null, modifier = Modifier.size(16.dp)) },
                  label = { Text("AutoMix") }
                )
                FilterChip(
                  selected = playerState.vibeMode,
                  onClick = onToggleVibeMode,
                  leadingIcon = { Icon(Icons.Rounded.Lyrics, contentDescription = null, modifier = Modifier.size(16.dp)) },
                  label = { Text(if (playerState.vibeMode) "Vibe" else "BPM") }
                )
                FilterChip(
                  selected = playerState.normalizeVolume,
                  onClick = onToggleNormalize,
                  leadingIcon = { Icon(Icons.Rounded.Equalizer, contentDescription = null, modifier = Modifier.size(16.dp)) },
                  label = { Text("LUFS") }
                )
              }
            }
          }

          1 -> {
            // Synced Lyrics HUD
            LyricsHudPane(
              playerState = playerState,
              progressFlow = progressFlow,
              onSeekTo = onSeekTo,
              onRefresh = onRefreshLyrics
            )
          }

          else -> {
          // Queue Pane
          Column(modifier = Modifier.fillMaxSize()) {
            Row(
              modifier = Modifier
                .fillMaxWidth()
                .padding(vertical = 8.dp),
              horizontalArrangement = Arrangement.SpaceBetween,
              verticalAlignment = Alignment.CenterVertically
            ) {
              Text("Up Next", style = MaterialTheme.typography.titleLarge)
              Surface(
                shape = RoundedCornerShape(50),
                color = MaterialTheme.colorScheme.primaryContainer,
                modifier = Modifier
                  .clip(RoundedCornerShape(50))
                  .clickable { showSaveQueueDialog = true }
              ) {
                Row(
                  modifier = Modifier.padding(horizontal = 12.dp, vertical = 8.dp),
                  verticalAlignment = Alignment.CenterVertically,
                  horizontalArrangement = Arrangement.spacedBy(6.dp)
                ) {
                  Icon(Icons.AutoMirrored.Rounded.PlaylistAdd, contentDescription = null, modifier = Modifier.size(18.dp))
                  Text("Save as Playlist", style = MaterialTheme.typography.labelLarge)
                }
              }
            }

            LazyColumn(
              modifier = Modifier.fillMaxSize(),
              contentPadding = PaddingValues(bottom = 24.dp)
            ) {
              itemsIndexed(playerState.queue, key = { i, t -> "${t.id}_$i" }) { idx, qTrack ->
                val isCurrent = idx == playerState.currentIndex
                Surface(
                  shape = RoundedCornerShape(16.dp),
                  color = if (isCurrent) MaterialTheme.colorScheme.primaryContainer.copy(alpha = 0.6f)
                  else MaterialTheme.colorScheme.surface,
                  modifier = Modifier
                    .fillMaxWidth()
                    .padding(vertical = 4.dp)
                    .clip(RoundedCornerShape(16.dp))
                    .clickable { onPlayQueueIndex(idx) }
                ) {
                  Row(
                    modifier = Modifier.padding(10.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(10.dp)
                  ) {
                    PiFlixArtwork(
                      remotePathOrUrl = qTrack.poster ?: "/api/poster/${qTrack.id}?w=160",
                      localFilePath = offlineMap["audio_${qTrack.id}"]?.localCoverPath,
                      contentDescription = qTrack.title,
                      modifier = Modifier
                        .size(44.dp)
                        .clip(RoundedCornerShape(10.dp))
                    )
                    Column(modifier = Modifier.weight(1f)) {
                      Text(
                        text = qTrack.title,
                        style = MaterialTheme.typography.titleMedium,
                        color = if (isCurrent) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurface,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis
                      )
                      Text(
                        text = qTrack.artist ?: "Unknown Artist",
                        style = MaterialTheme.typography.bodyMedium,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                        maxLines = 1
                      )
                    }
                    if (!isCurrent) {
                      IconButton(onClick = { onRemoveQueueIndex(idx) }, modifier = Modifier.size(44.dp)) {
                        Icon(Icons.Rounded.Close, contentDescription = "Remove from queue")
                      }
                    }
                  }
                }
              }
            }
          }
        }
      }
    }
  }
}
}

@Composable
private fun NowPlayingScrubber(
  progressFlow: StateFlow<PlaybackProgress>,
  onSeekTo: (Long) -> Unit
) {
  val progressState by progressFlow.collectAsStateWithLifecycle()
  val duration = progressState.durationMs.coerceAtLeast(1L)
  val pos = progressState.positionMs.coerceIn(0L, duration)
  Slider(
    value = pos.toFloat(),
    onValueChange = { onSeekTo(it.toLong()) },
    valueRange = 0f..duration.toFloat(),
    colors = SliderDefaults.colors(
      thumbColor = MaterialTheme.colorScheme.primary,
      activeTrackColor = MaterialTheme.colorScheme.primary
    ),
    modifier = Modifier.fillMaxWidth()
  )
  Row(
    modifier = Modifier.fillMaxWidth(),
    horizontalArrangement = Arrangement.SpaceBetween
  ) {
    Text(formatTimeMs(pos), style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
    Text(formatTimeMs(duration), style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
  }
}

@Composable
private fun LyricsHudPane(
  playerState: MusicPlayerUiState,
  progressFlow: StateFlow<PlaybackProgress>,
  onSeekTo: (Long) -> Unit,
  onRefresh: () -> Unit
) {
  val lyrics = playerState.lyrics
  val listState = rememberLazyListState()
  val progressState by progressFlow.collectAsStateWithLifecycle()
  val posSec = progressState.positionMs / 1000.0
  val activeIdx = remember(lyrics, posSec) {
    if (lyrics != null && lyrics.synced) {
      PiFlixRepository.findActiveLyricIndex(lyrics.lines, posSec)
    } else -1
  }

  LaunchedEffect(activeIdx) {
    if (activeIdx >= 2) {
      listState.animateScrollToItem((activeIdx - 2).coerceAtLeast(0))
    }
  }

  Column(modifier = Modifier.fillMaxSize()) {
    Row(
      modifier = Modifier
        .fillMaxWidth()
        .padding(vertical = 8.dp),
      horizontalArrangement = Arrangement.SpaceBetween,
      verticalAlignment = Alignment.CenterVertically
    ) {
      Text(
        text = when {
          lyrics?.generating == true -> "Syncing lyrics on Pi Flix..."
          lyrics?.synced == true -> "Synced Lyrics • ${lyrics.source ?: "HUD"}"
          lyrics?.found == true -> "Lyrics"
          else -> "Lyrics HUD"
        },
        style = MaterialTheme.typography.labelMedium,
        color = MaterialTheme.colorScheme.primary
      )
      IconButton(onClick = onRefresh, modifier = Modifier.size(44.dp)) {
        Icon(Icons.Rounded.Refresh, contentDescription = "Refresh lyrics")
      }
    }

    when {
      playerState.lyricsLoading || lyrics?.generating == true -> {
        Box(modifier = Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
          Column(horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(12.dp)) {
            CircularProgressIndicator(color = MaterialTheme.colorScheme.primary)
            Text(
              text = if (lyrics?.generating == true) "Generating synced lyrics on server..." else "Fetching lyrics...",
              style = MaterialTheme.typography.bodyLarge,
              color = MaterialTheme.colorScheme.onSurfaceVariant
            )
          }
        }
      }

      lyrics == null || !lyrics.found || lyrics.lines.isEmpty() -> {
        Box(modifier = Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
          Text(
            text = if (lyrics?.instrumental == true) "Instrumental track" else "No lyrics found for this track.",
            style = MaterialTheme.typography.titleMedium,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            textAlign = TextAlign.Center
          )
        }
      }

      else -> {
        LazyColumn(
          state = listState,
          modifier = Modifier.fillMaxSize(),
          contentPadding = PaddingValues(vertical = 32.dp),
          verticalArrangement = Arrangement.spacedBy(14.dp)
        ) {
          itemsIndexed(lyrics.lines) { idx, line ->
            val isActive = idx == activeIdx
            val textColor by animateColorAsState(
              targetValue = when {
                !lyrics.synced -> MaterialTheme.colorScheme.onBackground
                isActive -> MaterialTheme.colorScheme.primary
                else -> MaterialTheme.colorScheme.onSurfaceVariant.copy(alpha = 0.62f)
              },
              label = "lyric_color"
            )
            Text(
              text = line.text.ifBlank { "♪" },
              style = if (isActive) {
                MaterialTheme.typography.headlineMedium.copy(fontWeight = FontWeight.Bold)
              } else {
                MaterialTheme.typography.titleLarge
              },
              color = textColor,
              modifier = Modifier
                .fillMaxWidth()
                .clip(RoundedCornerShape(12.dp))
                .clickable(enabled = line.t != null) {
                  line.t?.let { sec -> onSeekTo((sec * 1000.0).toLong()) }
                }
                .padding(horizontal = 8.dp, vertical = 4.dp)
            )
          }
        }
      }
    }
  }
}
