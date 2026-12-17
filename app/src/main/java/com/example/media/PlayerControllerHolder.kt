package com.example.media

import android.content.ComponentName
import android.content.Context
import android.net.Uri
import android.os.Bundle
import androidx.media3.common.MediaItem
import androidx.media3.common.MediaMetadata
import androidx.media3.common.PlaybackException
import androidx.media3.common.Player
import androidx.media3.common.util.UnstableApi
import androidx.media3.datasource.HttpDataSource
import androidx.media3.session.MediaBrowser
import androidx.media3.session.SessionToken
import com.example.data.remote.LyricsResponseDto
import com.example.data.remote.MediaItemDto
import com.example.data.repository.PiFlixRepository
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asSharedFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.guava.await
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

data class PlaybackProgress(
  val positionMs: Long = 0L,
  val durationMs: Long = 0L
)

data class MusicPlayerUiState(
  val currentTrack: MediaItemDto? = null,
  val queue: List<MediaItemDto> = emptyList(),
  val currentIndex: Int = -1,
  val isPlaying: Boolean = false,
  val positionMs: Long = 0L,
  val durationMs: Long = 0L,
  val shuffleEnabled: Boolean = false,
  val repeatMode: Int = Player.REPEAT_MODE_OFF,
  val autoMixEnabled: Boolean = true,
  val vibeMode: Boolean = false,
  val normalizeVolume: Boolean = true,
  val isCurrentFavorite: Boolean = false,
  val lyrics: LyricsResponseDto? = null,
  val lyricsLoading: Boolean = false
)

class PlayerControllerHolder(
  private val context: Context,
  private val repository: PiFlixRepository,
  private val scope: CoroutineScope
) {
  private val _uiState = MutableStateFlow(MusicPlayerUiState())
  val uiState: StateFlow<MusicPlayerUiState> = _uiState.asStateFlow()

  private val _playbackProgress = MutableStateFlow(PlaybackProgress())
  val playbackProgress: StateFlow<PlaybackProgress> = _playbackProgress.asStateFlow()

  private val _playbackErrors = MutableSharedFlow<String>(extraBufferCapacity = 2)
  val playbackErrors: SharedFlow<String> = _playbackErrors.asSharedFlow()

  private var browser: MediaBrowser? = null
  private var tickerJob: Job? = null
  private var lyricsPollJob: Job? = null
  private var fetchingMixForTrackId: Int? = null
  private var lastLoadedTrackId: Int? = null
  private var consecutivePlaybackErrors = 0

  init {
    scope.launch(Dispatchers.IO) {
      repository.preferences.sessionFlow.collect { prefs ->
        _uiState.update {
          it.copy(
            normalizeVolume = prefs.normalizeVolume,
            vibeMode = prefs.autoMixMode == "vibe"
          )
        }
        applyCurrentVolumeGain()
      }
    }
  }

  private suspend fun ensureBrowser(): MediaBrowser? {
    browser?.let {
      if (it.isConnected) return it
    }
    return runCatching {
      val token = SessionToken(context, ComponentName(context, PiFlixMediaService::class.java))
      val built = withContext(Dispatchers.Main) {
        MediaBrowser.Builder(context, token).buildAsync().await()
      }
      attachListener(built)
      browser = built
      built
    }.getOrNull()
  }

  private fun attachListener(player: MediaBrowser) {
    player.addListener(object : Player.Listener {
      override fun onIsPlayingChanged(isPlaying: Boolean) {
        if (isPlaying) consecutivePlaybackErrors = 0
        _uiState.update { it.copy(isPlaying = isPlaying) }
        if (isPlaying) startTicker() else stopTicker()
      }

      override fun onMediaItemTransition(mediaItem: MediaItem?, reason: Int) {
        syncFromPlayer(player)
      }

      override fun onShuffleModeEnabledChanged(shuffleModeEnabled: Boolean) {
        _uiState.update { it.copy(shuffleEnabled = shuffleModeEnabled) }
      }

      override fun onRepeatModeChanged(repeatMode: Int) {
        _uiState.update { it.copy(repeatMode = repeatMode) }
      }

      override fun onPlaybackStateChanged(playbackState: Int) {
        if (playbackState == Player.STATE_READY) {
          consecutivePlaybackErrors = 0
        }
        syncFromPlayer(player)
      }

      @androidx.annotation.OptIn(UnstableApi::class)
      override fun onPlayerError(error: PlaybackException) {
        val trackTitle = _uiState.value.currentTrack?.title
        val msg = formatPlaybackError(error, trackTitle)
        _playbackErrors.tryEmit(msg)
        if (player.hasNextMediaItem() && consecutivePlaybackErrors < 2) {
          consecutivePlaybackErrors++
          player.seekToNextMediaItem()
          player.prepare()
          player.play()
        } else {
          consecutivePlaybackErrors = 0
          _uiState.update { it.copy(isPlaying = false) }
          stopTicker()
        }
      }
    })
  }

  @androidx.annotation.OptIn(UnstableApi::class)
  private fun formatPlaybackError(error: PlaybackException, title: String?): String {
    var cause: Throwable? = error.cause
    while (cause != null) {
      if (cause is HttpDataSource.InvalidResponseCodeException) {
        val suffix = title?.let { " ($it)" }.orEmpty()
        return when (cause.responseCode) {
          404 -> "Audio file not found on server (404)$suffix"
          401, 403 -> "Session expired or unauthorized (${cause.responseCode})$suffix"
          else -> "Stream error HTTP ${cause.responseCode}$suffix"
        }
      }
      cause = cause.cause
    }
    return error.localizedMessage ?: "Playback failed"
  }

  private fun syncFromPlayer(player: MediaBrowser) {
    val index = player.currentMediaItemIndex
    val currentMediaId = player.currentMediaItem?.mediaId
    val parsedId = PiFlixMediaService.parseAudioId(currentMediaId)

    val queue = _uiState.value.queue
    val matchedTrack = queue.getOrNull(index)?.takeIf { it.id == parsedId }
      ?: queue.firstOrNull { it.id == parsedId }
      ?: player.currentMediaItem?.let { mi ->
        parsedId?.let { id ->
          MediaItemDto(
            id = id,
            title = mi.mediaMetadata.title?.toString() ?: "Unknown Track",
            mediaType = "audio",
            artist = mi.mediaMetadata.artist?.toString(),
            album = mi.mediaMetadata.albumTitle?.toString(),
            poster = mi.mediaMetadata.artworkUri?.toString()
          )
        }
      }

    val dur = (player.duration.takeIf { it > 0 } ?: ((matchedTrack?.duration ?: 0.0) * 1000.0).toLong()).coerceAtLeast(0L)
    val pos = player.currentPosition.coerceAtLeast(0L)
    _playbackProgress.value = PlaybackProgress(positionMs = pos, durationMs = dur)
    _uiState.update {
      it.copy(
        currentTrack = matchedTrack,
        currentIndex = if (index in queue.indices) index else it.currentIndex,
        isPlaying = player.isPlaying,
        positionMs = pos,
        durationMs = dur
      )
    }

    if (matchedTrack != null && matchedTrack.id != lastLoadedTrackId) {
      lastLoadedTrackId = matchedTrack.id
      scope.launch {
        val fav = repository.checkFavorite(matchedTrack.id)
        _uiState.update { it.copy(isCurrentFavorite = fav) }
        applyCurrentVolumeGain()
        loadLyricsForTrack(matchedTrack.id, force = false)
        maybeAppendAutoMix(matchedTrack)
      }
    }
  }

  private fun startTicker() {
    if (tickerJob?.isActive == true) return
    tickerJob = scope.launch(Dispatchers.Main) {
      var saveTick = 0
      while (isActive) {
        val p = browser ?: break
        val pos = p.currentPosition.coerceAtLeast(0L)
        val dur = p.duration.takeIf { it > 0 } ?: _playbackProgress.value.durationMs
        _playbackProgress.value = PlaybackProgress(positionMs = pos, durationMs = dur)

        saveTick++
        if (saveTick % 12 == 0 && p.isPlaying) {
          val trackId = _uiState.value.currentTrack?.id
          if (trackId != null) {
            scope.launch(Dispatchers.IO) {
              repository.savePlayback(trackId, pos / 1000.0, dur / 1000.0, false)
            }
          }
        }
        delay(400L)
      }
    }
  }

  private fun stopTicker() {
    tickerJob?.cancel()
    tickerJob = null
  }

  fun playQueue(tracks: List<MediaItemDto>, startIndex: Int = 0) {
    if (tracks.isEmpty()) return
    val safeIndex = startIndex.coerceIn(0, tracks.lastIndex)
    scope.launch {
      val player = ensureBrowser() ?: return@launch
      val mediaItems = tracks.mapNotNull { buildMediaItem(it) }
      if (mediaItems.isEmpty()) return@launch
      _uiState.update {
        it.copy(
          queue = tracks,
          currentIndex = safeIndex,
          currentTrack = tracks[safeIndex],
          lyrics = null
        )
      }
      withContext(Dispatchers.Main) {
        player.setMediaItems(mediaItems, safeIndex, 0L)
        player.prepare()
        player.play()
        syncFromPlayer(player)
      }
    }
  }

  fun playSingle(track: MediaItemDto) = playQueue(listOf(track), 0)

  fun playQueueItem(index: Int) {
    scope.launch(Dispatchers.Main) {
      val p = browser ?: return@launch
      if (index in 0 until p.mediaItemCount) {
        p.seekToDefaultPosition(index)
        p.play()
      }
    }
  }

  fun removeFromQueue(index: Int) {
    scope.launch(Dispatchers.Main) {
      val p = browser ?: return@launch
      val q = _uiState.value.queue.toMutableList()
      if (index in q.indices && index != p.currentMediaItemIndex) {
        q.removeAt(index)
        p.removeMediaItem(index)
        _uiState.update { it.copy(queue = q) }
      }
    }
  }

  fun togglePlayPause() {
    scope.launch(Dispatchers.Main) {
      val p = ensureBrowser() ?: return@launch
      if (p.isPlaying) p.pause() else p.play()
    }
  }

  fun seekTo(positionMs: Long) {
    scope.launch(Dispatchers.Main) {
      val p = browser ?: return@launch
      val clamped = positionMs.coerceAtLeast(0L)
      p.seekTo(clamped)
      _playbackProgress.value = _playbackProgress.value.copy(positionMs = clamped)
    }
  }

  fun skipNext() {
    scope.launch(Dispatchers.Main) {
      val p = browser ?: return@launch
      if (p.hasNextMediaItem()) {
        p.seekToNextMediaItem()
        p.play()
      }
    }
  }

  fun skipPrev() {
    scope.launch(Dispatchers.Main) {
      val p = browser ?: return@launch
      if (p.currentPosition > 3500L) {
        p.seekTo(0L)
      } else if (p.hasPreviousMediaItem()) {
        p.seekToPreviousMediaItem()
        p.play()
      } else {
        p.seekTo(0L)
      }
    }
  }

  fun toggleShuffle() {
    scope.launch(Dispatchers.Main) {
      val p = browser ?: return@launch
      p.shuffleModeEnabled = !p.shuffleModeEnabled
    }
  }

  fun cycleRepeatMode() {
    scope.launch(Dispatchers.Main) {
      val p = browser ?: return@launch
      p.repeatMode = when (p.repeatMode) {
        Player.REPEAT_MODE_OFF -> Player.REPEAT_MODE_ALL
        Player.REPEAT_MODE_ALL -> Player.REPEAT_MODE_ONE
        else -> Player.REPEAT_MODE_OFF
      }
    }
  }

  fun toggleFavoriteCurrent() {
    val trackId = _uiState.value.currentTrack?.id ?: return
    scope.launch {
      val result = repository.toggleFavorite(trackId)
      result.onSuccess { fav ->
        _uiState.update { it.copy(isCurrentFavorite = fav) }
      }
    }
  }

  fun toggleAutoMix() {
    val next = !_uiState.value.autoMixEnabled
    _uiState.update { it.copy(autoMixEnabled = next) }
    if (next) {
      _uiState.value.currentTrack?.let { track ->
        scope.launch { maybeAppendAutoMix(track) }
      }
    }
  }

  fun toggleVibeMode() {
    val nextVibe = !_uiState.value.vibeMode
    _uiState.update { it.copy(vibeMode = nextVibe) }
    scope.launch {
      repository.setAutoMixMode(if (nextVibe) "vibe" else "automix")
    }
  }

  fun setNormalizeVolume(enabled: Boolean) {
    scope.launch {
      repository.setNormalizeVolume(enabled)
      _uiState.update { it.copy(normalizeVolume = enabled) }
      applyCurrentVolumeGain()
    }
  }

  fun refreshLyrics() {
    val trackId = _uiState.value.currentTrack?.id ?: return
    scope.launch { loadLyricsForTrack(trackId, force = true) }
  }

  fun pauseIfPlaying() {
    scope.launch(Dispatchers.Main) {
      if (browser?.isPlaying == true) browser?.pause()
    }
  }

  private suspend fun loadLyricsForTrack(trackId: Int, force: Boolean) {
    lyricsPollJob?.cancel()
    _uiState.update { it.copy(lyricsLoading = true, lyrics = if (force) null else it.lyrics) }
    val res = repository.getLyrics(trackId).getOrNull()
    if (_uiState.value.currentTrack?.id != trackId) return
    _uiState.update { it.copy(lyrics = res, lyricsLoading = false) }
    if (res?.generating == true) {
      lyricsPollJob = scope.launch {
        repeat(8) {
          delay(4000L)
          if (_uiState.value.currentTrack?.id != trackId) return@launch
          val updated = repository.getLyrics(trackId).getOrNull() ?: return@repeat
          _uiState.update { it.copy(lyrics = updated, lyricsLoading = false) }
          if (!updated.generating) return@launch
        }
      }
    }
  }

  private suspend fun maybeAppendAutoMix(seedTrack: MediaItemDto) {
    val state = _uiState.value
    if (!state.autoMixEnabled) return
    val remaining = state.queue.size - 1 - state.currentIndex
    if (remaining > 2) return
    if (fetchingMixForTrackId == seedTrack.id) return
    fetchingMixForTrackId = seedTrack.id

    val exclude = state.queue.map { it.id }
    val nextTracks = repository.getSeedMix(
      seedTrackId = seedTrack.id,
      vibe = state.vibeMode,
      excludeIds = exclude,
      count = 15
    ).getOrNull().orEmpty().filter { it.id !in exclude }

    if (nextTracks.isNotEmpty()) {
      val mediaItems = nextTracks.mapNotNull { buildMediaItem(it) }
      withContext(Dispatchers.Main) {
        val p = browser ?: return@withContext
        p.addMediaItems(mediaItems)
        _uiState.update { it.copy(queue = it.queue + nextTracks) }
      }
    }
    fetchingMixForTrackId = null
  }

  private suspend fun applyCurrentVolumeGain() {
    val state = _uiState.value
    val track = state.currentTrack
    val gain = if (!state.normalizeVolume || track == null) {
      1.0f
    } else {
      val loudness = track.loudness
      val peak = track.peakDb
      if (loudness != null) {
        PiFlixRepository.computeLufsGain(loudness, peak)
      } else {
        val measured = repository.analyzeLoudness(track.id)
        PiFlixRepository.computeLufsGain(measured?.loudness, measured?.peakDb)
      }
    }
    withContext(Dispatchers.Main) {
      browser?.volume = gain
    }
  }

  private suspend fun buildMediaItem(track: MediaItemDto): MediaItem? {
    val streamUri = repository.resolvePlaybackUri(track.id, "audio") ?: return null
    val artUri = repository.resolveArtworkUri(track.id, "audio", track.poster)
    val extras = Bundle().apply {
      putInt("piflix_id", track.id)
      track.loudness?.let { putDouble("piflix_loudness", it) }
      track.peakDb?.let { putDouble("piflix_peak", it) }
    }
    return MediaItem.Builder()
      .setMediaId("audio_${track.id}")
      .setUri(streamUri)
      .setMediaMetadata(
        MediaMetadata.Builder()
          .setTitle(track.title)
          .setArtist(track.artist ?: "Unknown Artist")
          .setAlbumTitle(track.album ?: "Pi Flix")
          .setArtworkUri(artUri?.let(Uri::parse))
          .setIsBrowsable(false)
          .setIsPlayable(true)
          .setMediaType(MediaMetadata.MEDIA_TYPE_MUSIC)
          .setExtras(extras)
          .build()
      )
      .build()
  }
}
