package com.example.ui

import android.app.Application
import android.net.Uri
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import com.example.PiFlixApplication
import com.example.data.local.OfflineMediaEntity
import com.example.data.preferences.ServerProfile
import com.example.data.preferences.SessionState
import com.example.data.preferences.ThemeMode
import com.example.data.remote.BookDto
import com.example.data.remote.ContinueItemDto
import com.example.data.remote.MediaItemDto
import com.example.data.remote.PlaylistDetailDto
import com.example.data.remote.PlaylistDto
import com.example.data.remote.SmartMixDetailDto
import com.example.data.remote.SmartMixDto
import com.example.data.remote.StatsResponseDto
import com.example.data.remote.WatchPartyStateDto
import com.example.data.repository.ServerStatus
import com.example.data.repository.SubtitleTrackInfo
import com.example.media.MusicPlayerUiState
import com.example.media.PlaybackProgress
import kotlinx.coroutines.Job
import kotlinx.coroutines.async
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharingStarted
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.distinctUntilChangedBy
import kotlinx.coroutines.flow.stateIn
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch

sealed interface ActiveOverlay {
  data object None : ActiveOverlay
  data object NowPlaying : ActiveOverlay
  data class SmartMix(val slug: String, val title: String) : ActiveOverlay
  data class Playlist(val playlistId: Int, val title: String) : ActiveOverlay
  data class Series(val showTitle: String) : ActiveOverlay
  data class VideoPlayer(
    val itemId: Int,
    val title: String,
    val startAtSec: Double = 0.0,
    val showTitle: String? = null,
    val partyCode: String? = null
  ) : ActiveOverlay
  data class BookReader(val book: BookDto) : ActiveOverlay
  data object Stats : ActiveOverlay
  data object WatchPartyLobby : ActiveOverlay
}

data class PiFlixUiState(
  val isAuthLoading: Boolean = false,
  val authError: String? = null,
  val authNotice: String? = null,
  val isCheckingServer: Boolean = false,
  val serverStatus: ServerStatus? = null,
  val isLibraryLoading: Boolean = false,
  val libraryError: String? = null,
  val audioTracks: List<MediaItemDto> = emptyList(),
  val recentlyAddedTracks: List<MediaItemDto> = emptyList(),
  val recentlyListenedTracks: List<MediaItemDto> = emptyList(),
  val favoriteTracks: List<MediaItemDto> = emptyList(),
  val smartMixes: List<SmartMixDto> = emptyList(),
  val playlists: List<PlaylistDto> = emptyList(),
  val videoItems: List<MediaItemDto> = emptyList(),
  val continueWatching: List<ContinueItemDto> = emptyList(),
  val books: List<BookDto> = emptyList(),
  val booksPending: Boolean = false,
  val activeOverlay: ActiveOverlay = ActiveOverlay.None,
  val smartMixDetail: SmartMixDetailDto? = null,
  val playlistDetail: PlaylistDetailDto? = null,
  val seriesEpisodes: List<MediaItemDto> = emptyList(),
  val videoSubtitles: List<SubtitleTrackInfo> = emptyList(),
  val videoNextEpisode: MediaItemDto? = null,
  val activePdfBytes: ByteArray? = null,
  val activePdfLoading: Boolean = false,
  val activePdfError: String? = null,
  val statsPeriod: String = "month",
  val stats: StatsResponseDto? = null,
  val activeParty: WatchPartyStateDto? = null,
  val partyError: String? = null,
  val snackbarMessage: String? = null
)

class PiFlixViewModel(application: Application) : AndroidViewModel(application) {

  private val app = application as PiFlixApplication
  private val repo = app.repository
  private val offlineRepo = app.offlineRepository
  val playerHolder = app.playerHolder

  val sessionState: StateFlow<SessionState> = repo.preferences.sessionFlow.stateIn(
    scope = viewModelScope,
    started = SharingStarted.Eagerly,
    initialValue = SessionState()
  )

  val playerState: StateFlow<MusicPlayerUiState> = playerHolder.uiState
  val playbackProgress: StateFlow<PlaybackProgress> = playerHolder.playbackProgress

  val offlineItems: StateFlow<List<OfflineMediaEntity>> = offlineRepo.observeAll().stateIn(
    scope = viewModelScope,
    started = SharingStarted.Eagerly,
    initialValue = emptyList()
  )

  private val _uiState = MutableStateFlow(PiFlixUiState())
  val uiState: StateFlow<PiFlixUiState> = _uiState.asStateFlow()

  private var partyPollJob: Job? = null
  private var refreshJob: Job? = null

  init {
    viewModelScope.launch {
      app.networkModule.unauthorizedEvents.collect {
        _uiState.update {
          it.copy(snackbarMessage = "Session expired on server. Please sign in again.")
        }
        repo.signOut()
      }
    }

    viewModelScope.launch {
      playerHolder.playbackErrors.collect { msg ->
        _uiState.update { it.copy(snackbarMessage = msg) }
      }
    }

    viewModelScope.launch {
      repo.preferences.sessionFlow
        .distinctUntilChangedBy { it.baseUrl to it.token }
        .collect { session ->
          if (session.isAuthenticated) {
            refreshAll()
          } else if (session.baseUrl.isNotBlank()) {
            checkServer(session.baseUrl)
          }
        }
    }
  }

  fun clearMessage() {
    _uiState.update { it.copy(snackbarMessage = null, authError = null, authNotice = null, partyError = null) }
  }

  fun showMessage(msg: String) {
    _uiState.update { it.copy(snackbarMessage = msg) }
  }

  // --- Auth & Settings ---

  fun checkServer(rawUrl: String) {
    viewModelScope.launch {
      _uiState.update { it.copy(isCheckingServer = true) }
      val status = repo.checkServerConnection(rawUrl)
      _uiState.update { it.copy(isCheckingServer = false, serverStatus = status) }
    }
  }

  fun login(serverUrl: String, username: String, password: String) {
    if (serverUrl.isBlank() || username.isBlank() || password.isBlank()) {
      _uiState.update { it.copy(authError = "Enter your server domain, username, and passcode.", authNotice = null) }
      return
    }
    viewModelScope.launch {
      _uiState.update { it.copy(isAuthLoading = true, authError = null, authNotice = null) }
      val result = repo.login(serverUrl, username, password)
      result.onSuccess {
        _uiState.update { it.copy(isAuthLoading = false, authError = null, authNotice = null) }
      }.onFailure { err ->
        _uiState.update {
          it.copy(isAuthLoading = false, authError = err.message ?: "Unable to connect to Pi Flix server")
        }
      }
    }
  }

  fun registerAccount(serverUrl: String, username: String, password: String) {
    if (serverUrl.isBlank() || username.isBlank() || password.isBlank()) {
      _uiState.update { it.copy(authError = "Enter your server domain, desired username, and passcode.", authNotice = null) }
      return
    }
    viewModelScope.launch {
      _uiState.update { it.copy(isAuthLoading = true, authError = null, authNotice = null) }
      val result = repo.registerAccount(serverUrl, username, password)
      result.onSuccess { notice ->
        _uiState.update { it.copy(isAuthLoading = false, authError = null, authNotice = notice) }
      }.onFailure { err ->
        _uiState.update {
          it.copy(isAuthLoading = false, authError = err.message ?: "Could not submit account request")
        }
      }
    }
  }

  suspend fun completeWebLogin(serverUrl: String, cookieHeader: String): Boolean {
    val result = repo.verifyAndSaveWebCookie(serverUrl, cookieHeader)
    result.onSuccess {
      _uiState.update { it.copy(isAuthLoading = false, authError = null, authNotice = null) }
    }
    return result.isSuccess
  }

  fun switchServer(profile: ServerProfile) {
    viewModelScope.launch {
      repo.switchServer(profile)
      _uiState.update { it.copy(activeOverlay = ActiveOverlay.None) }
      refreshAll()
    }
  }

  fun removeServer(serverId: String) {
    viewModelScope.launch {
      repo.removeServer(serverId)
    }
  }

  fun signOut() {
    viewModelScope.launch {
      playerHolder.pauseIfPlaying()
      leaveWatchParty()
      repo.signOut()
      _uiState.update { PiFlixUiState() }
    }
  }

  fun setThemeMode(mode: ThemeMode) {
    viewModelScope.launch { repo.setThemeMode(mode) }
  }

  fun setNormalizeVolume(enabled: Boolean) {
    playerHolder.setNormalizeVolume(enabled)
  }

  // --- Library Refresh ---

  fun refreshAll() {
    if (!sessionState.value.isAuthenticated) return
    refreshJob?.cancel()
    refreshJob = viewModelScope.launch {
      _uiState.update { it.copy(isLibraryLoading = true, libraryError = null) }
      coroutineScope {
        val audioDef = async { repo.getItems(tab = "audio", sort = "added") }
        val recentAddedDef = async { repo.getItems(tab = "audio", sort = "added", limit = 20) }
        val recentListenedDef = async { repo.getItems(tab = "audio", sort = "recent", limit = 20) }
        val favDef = async { repo.getItems(tab = "favorites") }
        val smartDef = async { repo.getSmartMixes() }
        val playlistDef = async { repo.getPlaylists() }
        val videoDef = async { repo.getItems(tab = "video", sort = "added") }
        val continueDef = async { repo.getContinueWatching() }
        val booksDef = async { repo.getBooks() }

        val audioRes = audioDef.await()
        val recentAddedRes = recentAddedDef.await()
        val recentListenedRes = recentListenedDef.await()
        val favRes = favDef.await()
        val smartRes = smartDef.await()
        val playlistRes = playlistDef.await()
        val videoRes = videoDef.await()
        val continueRes = continueDef.await()
        val booksRes = booksDef.await()

        _uiState.update { state ->
          state.copy(
            isLibraryLoading = false,
            libraryError = audioRes.exceptionOrNull()?.message,
            audioTracks = audioRes.getOrNull() ?: state.audioTracks,
            recentlyAddedTracks = recentAddedRes.getOrNull() ?: state.recentlyAddedTracks,
            recentlyListenedTracks = recentListenedRes.getOrNull() ?: state.recentlyListenedTracks,
            favoriteTracks = favRes.getOrNull()?.filter { it.mediaType == "audio" } ?: state.favoriteTracks,
            smartMixes = smartRes.getOrNull() ?: state.smartMixes,
            playlists = playlistRes.getOrNull() ?: state.playlists,
            videoItems = videoRes.getOrNull() ?: state.videoItems,
            continueWatching = continueRes.getOrNull() ?: state.continueWatching,
            books = booksRes.getOrNull()?.books ?: state.books,
            booksPending = booksRes.getOrNull()?.pending ?: state.booksPending
          )
        }
      }
    }
  }

  // --- Navigation Overlays ---

  fun closeOverlay() {
    _uiState.update {
      it.copy(
        activeOverlay = ActiveOverlay.None,
        activePdfBytes = null,
        activePdfError = null
      )
    }
  }

  fun openNowPlaying() {
    _uiState.update { it.copy(activeOverlay = ActiveOverlay.NowPlaying) }
  }

  fun openSmartMix(mix: SmartMixDto) {
    _uiState.update {
      it.copy(
        activeOverlay = ActiveOverlay.SmartMix(mix.slug, mix.title),
        smartMixDetail = null
      )
    }
    viewModelScope.launch {
      repo.getSmartMixDetail(mix.slug).onSuccess { detail ->
        _uiState.update { it.copy(smartMixDetail = detail) }
      }.onFailure { err ->
        showMessage(err.message ?: "Could not load smart mix")
      }
    }
  }

  fun openPlaylist(playlist: PlaylistDto) {
    _uiState.update {
      it.copy(
        activeOverlay = ActiveOverlay.Playlist(playlist.id, playlist.name),
        playlistDetail = null
      )
    }
    viewModelScope.launch {
      repo.getPlaylistDetail(playlist.id).onSuccess { detail ->
        _uiState.update { it.copy(playlistDetail = detail) }
      }.onFailure { err ->
        showMessage(err.message ?: "Could not load playlist")
      }
    }
  }

  fun createPlaylist(name: String) {
    if (name.isBlank()) return
    viewModelScope.launch {
      repo.createPlaylist(name).onSuccess {
        showMessage("Playlist \"$name\" created")
        repo.getPlaylists().onSuccess { list ->
          _uiState.update { it.copy(playlists = list) }
        }
      }.onFailure { err ->
        showMessage(err.message ?: "Failed to create playlist")
      }
    }
  }

  fun importPlaylist(url: String) {
    if (url.isBlank()) return
    viewModelScope.launch {
      repo.importPlaylist(url).onSuccess {
        showMessage("Playlist import started...")
        repo.getPlaylists().onSuccess { list ->
          _uiState.update { it.copy(playlists = list) }
        }
        refreshAll()
      }.onFailure { err ->
        showMessage(err.message ?: "Failed to import playlist")
      }
    }
  }

  fun addTrackToPlaylist(playlistId: Int, trackId: Int) {
    viewModelScope.launch {
      repo.addTrackToPlaylist(playlistId, trackId).onSuccess {
        showMessage("Added to playlist")
        repo.getPlaylists().onSuccess { list ->
          _uiState.update { it.copy(playlists = list) }
        }
      }.onFailure { err ->
        showMessage(err.message ?: "Failed to add track")
      }
    }
  }

  fun removeTrackFromPlaylist(playlistId: Int, trackId: Int) {
    viewModelScope.launch {
      repo.removeTrackFromPlaylist(playlistId, trackId).onSuccess {
        repo.getPlaylistDetail(playlistId).onSuccess { detail ->
          _uiState.update { it.copy(playlistDetail = detail) }
        }
      }
    }
  }

  fun deletePlaylist(playlistId: Int) {
    viewModelScope.launch {
      repo.deletePlaylist(playlistId).onSuccess {
        closeOverlay()
        repo.getPlaylists().onSuccess { list ->
          _uiState.update { it.copy(playlists = list) }
        }
        showMessage("Playlist deleted")
      }
    }
  }

  fun saveQueueAsPlaylist(name: String) {
    val ids = playerState.value.queue.map { it.id }
    if (ids.isEmpty() || name.isBlank()) return
    viewModelScope.launch {
      repo.saveQueueAsPlaylist(name, ids).onSuccess {
        showMessage("Saved queue as \"$name\"")
        repo.getPlaylists().onSuccess { list ->
          _uiState.update { it.copy(playlists = list) }
        }
      }.onFailure { err ->
        showMessage(err.message ?: "Could not save queue")
      }
    }
  }

  fun toggleFavorite(trackId: Int) {
    viewModelScope.launch {
      repo.toggleFavorite(trackId).onSuccess { fav ->
        showMessage(if (fav) "Added to Favorites" else "Removed from Favorites")
        repo.getItems(tab = "favorites").onSuccess { favs ->
          _uiState.update { it.copy(favoriteTracks = favs.filter { item -> item.mediaType == "audio" }) }
        }
      }
    }
  }

  // --- Video & Series ---

  fun openSeries(showTitle: String) {
    _uiState.update {
      it.copy(activeOverlay = ActiveOverlay.Series(showTitle), seriesEpisodes = emptyList())
    }
    viewModelScope.launch {
      repo.getSeriesEpisodes(showTitle).onSuccess { eps ->
        _uiState.update { it.copy(seriesEpisodes = eps) }
      }.onFailure { err ->
        showMessage(err.message ?: "Could not load series episodes")
      }
    }
  }

  fun markEpisodeWatched(trackId: Int, watched: Boolean, showTitle: String?) {
    viewModelScope.launch {
      repo.markWatched(trackId, watched).onSuccess {
        if (!showTitle.isNullOrBlank()) {
          repo.getSeriesEpisodes(showTitle).onSuccess { eps ->
            _uiState.update { it.copy(seriesEpisodes = eps) }
          }
        }
        repo.getContinueWatching().onSuccess { cw ->
          _uiState.update { it.copy(continueWatching = cw) }
        }
      }
    }
  }

  fun markSeasonWatched(showTitle: String, season: Int?, watched: Boolean) {
    viewModelScope.launch {
      repo.markSeasonWatched(showTitle, season, watched).onSuccess {
        repo.getSeriesEpisodes(showTitle).onSuccess { eps ->
          _uiState.update { it.copy(seriesEpisodes = eps) }
        }
        repo.getContinueWatching().onSuccess { cw ->
          _uiState.update { it.copy(continueWatching = cw) }
        }
      }
    }
  }

  fun openVideoPlayer(
    itemId: Int,
    title: String,
    startAtSec: Double = 0.0,
    showTitle: String? = null,
    partyCode: String? = null
  ) {
    playerHolder.pauseIfPlaying()
    _uiState.update {
      it.copy(
        activeOverlay = ActiveOverlay.VideoPlayer(
          itemId = itemId,
          title = title,
          startAtSec = startAtSec,
          showTitle = showTitle,
          partyCode = partyCode
        ),
        videoSubtitles = emptyList(),
        videoNextEpisode = null
      )
    }
    viewModelScope.launch {
      val subs = repo.discoverSubtitles(itemId)
      var nextEp: MediaItemDto? = null
      if (!showTitle.isNullOrBlank()) {
        val eps = repo.getSeriesEpisodes(showTitle).getOrNull().orEmpty()
        val idx = eps.indexOfFirst { it.id == itemId }
        if (idx >= 0 && idx + 1 < eps.size) {
          nextEp = eps[idx + 1]
        }
      }
      _uiState.update { it.copy(videoSubtitles = subs, videoNextEpisode = nextEp) }
    }
  }

  fun saveVideoProgress(itemId: Int, positionSec: Double, durationSec: Double, finished: Boolean) {
    viewModelScope.launch {
      repo.savePlayback(itemId, positionSec, durationSec, finished)
      if (finished) {
        repo.getContinueWatching().onSuccess { cw ->
          _uiState.update { it.copy(continueWatching = cw) }
        }
      }
    }
  }

  suspend fun resolveVideoPlaybackUri(itemId: Int): String? =
    repo.resolvePlaybackUri(itemId, "video")

  // --- Books ---

  fun openBookReader(book: BookDto) {
    _uiState.update {
      it.copy(
        activeOverlay = ActiveOverlay.BookReader(book),
        activePdfBytes = null,
        activePdfLoading = true,
        activePdfError = null
      )
    }
    viewModelScope.launch {
      repo.fetchBookPdfBytes(book).onSuccess { bytes ->
        _uiState.update { it.copy(activePdfBytes = bytes, activePdfLoading = false) }
      }.onFailure { err ->
        _uiState.update {
          it.copy(activePdfLoading = false, activePdfError = err.message ?: "Failed to load PDF")
        }
      }
    }
  }

  fun saveBookProgress(bookId: Int, page: Int, totalPages: Int) {
    viewModelScope.launch {
      repo.saveBookProgress(bookId, page, totalPages)
      _uiState.update { state ->
        state.copy(
          books = state.books.map { b ->
            if (b.id == bookId) b.copy(page = page, pages = totalPages) else b
          }
        )
      }
    }
  }

  fun uploadBookPdf(uri: Uri) {
    viewModelScope.launch {
      showMessage("Uploading PDF to Pi Flix...")
      repo.uploadBookPdf(uri).onSuccess { name ->
        showMessage("Uploaded $name")
        repo.getBooks().onSuccess { res ->
          _uiState.update { it.copy(books = res.books, booksPending = res.pending) }
        }
      }.onFailure { err ->
        showMessage(err.message ?: "PDF upload failed")
      }
    }
  }

  fun rescanBooks() {
    viewModelScope.launch {
      repo.rescanBooks().onSuccess {
        repo.getBooks().onSuccess { res ->
          _uiState.update { it.copy(books = res.books, booksPending = res.pending) }
        }
        showMessage("Bookshelf rescanned")
      }
    }
  }

  fun refreshLibrary() {
    viewModelScope.launch {
      repo.refreshLibrary().onSuccess {
        refreshAll()
        showMessage("Library rescanned")
      }.onFailure {
        showMessage(it.message ?: "Could not rescan library")
      }
    }
  }

  // --- Stats ---

  fun openStats(period: String = _uiState.value.statsPeriod) {
    _uiState.update { it.copy(activeOverlay = ActiveOverlay.Stats, statsPeriod = period) }
    viewModelScope.launch {
      repo.getStats(period).onSuccess { res ->
        _uiState.update { it.copy(stats = res) }
      }
    }
  }

  // --- Watch Party ---

  fun openWatchPartyLobby() {
    _uiState.update { it.copy(activeOverlay = ActiveOverlay.WatchPartyLobby, partyError = null) }
  }

  fun createWatchParty(itemId: Int, title: String, mediaType: String, positionSec: Double = 0.0) {
    viewModelScope.launch {
      _uiState.update { it.copy(partyError = null) }
      repo.createParty(itemId, positionSec).onSuccess { snapshot ->
        _uiState.update { it.copy(activeParty = snapshot) }
        startPartyPolling(snapshot.code)
        if (mediaType == "video") {
          openVideoPlayer(itemId, title, snapshot.position, partyCode = snapshot.code)
        } else {
          showMessage("Music Watch Party ${snapshot.code} started!")
          val track = _uiState.value.audioTracks.firstOrNull { it.id == itemId } ?: snapshot.track
          if (track != null) playerHolder.playSingle(track)
        }
      }.onFailure { err ->
        _uiState.update { it.copy(partyError = err.message ?: "Could not start Watch Party") }
      }
    }
  }

  fun joinWatchParty(code: String) {
    val cleanCode = code.trim().uppercase()
    if (cleanCode.length < 4) {
      _uiState.update { it.copy(partyError = "Enter a valid 6-character party code") }
      return
    }
    viewModelScope.launch {
      _uiState.update { it.copy(partyError = null) }
      repo.joinParty(cleanCode).onSuccess { snapshot ->
        _uiState.update { it.copy(activeParty = snapshot) }
        startPartyPolling(snapshot.code)
        if (snapshot.kind == "video" && snapshot.itemId != null) {
          openVideoPlayer(
            itemId = snapshot.itemId,
            title = snapshot.track?.title ?: "Watch Party • ${snapshot.code}",
            startAtSec = snapshot.position,
            partyCode = snapshot.code
          )
        } else if (snapshot.kind == "audio") {
          val track = snapshot.track ?: _uiState.value.audioTracks.firstOrNull { it.id == snapshot.itemId }
          if (track != null) {
            playerHolder.playSingle(track)
            playerHolder.seekTo((snapshot.position * 1000.0).toLong())
          }
          openNowPlaying()
        }
      }.onFailure { err ->
        _uiState.update { it.copy(partyError = err.message ?: "Room not found or expired") }
      }
    }
  }

  fun syncPartyPlaybackAsHost(playing: Boolean? = null, positionSec: Double? = null, rate: Double? = null, itemId: Int? = null) {
    val party = _uiState.value.activeParty ?: return
    if (!party.isHost) return
    viewModelScope.launch {
      repo.updatePartyState(party.code, itemId, playing, positionSec, rate).onSuccess { snap ->
        _uiState.update { it.copy(activeParty = snap) }
      }
    }
  }

  fun sendPartyChat(text: String) {
    val party = _uiState.value.activeParty ?: return
    if (text.isBlank()) return
    viewModelScope.launch {
      repo.sendPartyChat(party.code, text).onSuccess { snap ->
        _uiState.update { it.copy(activeParty = snap) }
      }
    }
  }

  fun leaveWatchParty() {
    partyPollJob?.cancel()
    partyPollJob = null
    val code = _uiState.value.activeParty?.code ?: return
    _uiState.update { it.copy(activeParty = null) }
    viewModelScope.launch {
      repo.leaveParty(code)
    }
  }

  private fun startPartyPolling(code: String) {
    partyPollJob?.cancel()
    partyPollJob = viewModelScope.launch {
      while (isActive) {
        delay(2000L)
        val res = repo.getPartyState(code)
        res.onSuccess { snap ->
          val prev = _uiState.value.activeParty
          _uiState.update { it.copy(activeParty = snap) }

          // Sync guest music playback when in an audio party
          if (!snap.isHost && snap.kind == "audio") {
            val currentTrack = playerState.value.currentTrack
            if (snap.itemId != null && currentTrack?.id != snap.itemId) {
              val track = snap.track ?: _uiState.value.audioTracks.firstOrNull { it.id == snap.itemId }
              if (track != null) playerHolder.playSingle(track)
            }
            if (snap.playing != playerState.value.isPlaying) {
              playerHolder.togglePlayPause()
            }
            val driftMs = kotlin.math.abs((snap.position * 1000.0).toLong() - playbackProgress.value.positionMs)
            if (driftMs > 2500L) {
              playerHolder.seekTo((snap.position * 1000.0).toLong())
            }
          } else if (!snap.isHost && snap.kind == "video" && prev?.itemId != snap.itemId && snap.itemId != null) {
            openVideoPlayer(snap.itemId, "Watch Party • ${snap.code}", snap.position, partyCode = snap.code)
          }
        }.onFailure {
          _uiState.update { it.copy(activeParty = null, snackbarMessage = "Watch Party ended") }
          return@launch
        }
      }
    }
  }

  // --- Offline Downloads ---

  fun downloadMediaOffline(item: MediaItemDto) {
    val serverUrl = sessionState.value.baseUrl
    viewModelScope.launch {
      offlineRepo.enqueueMediaDownload(item, serverUrl)
      showMessage("Queued \"${item.title}\" for offline")
    }
  }

  fun downloadPlaylistOffline(tracks: List<MediaItemDto>) {
    val serverUrl = sessionState.value.baseUrl
    viewModelScope.launch {
      offlineRepo.enqueuePlaylistDownload(tracks, serverUrl)
      showMessage("Queued playlist (${tracks.size} songs) for download one by one")
    }
  }

  fun downloadBookOffline(book: BookDto) {
    val serverUrl = sessionState.value.baseUrl
    viewModelScope.launch {
      offlineRepo.enqueueBookDownload(book, serverUrl)
      showMessage("Downloading \"${book.title}\"")
    }
  }

  fun retryOffline(entity: OfflineMediaEntity) {
    viewModelScope.launch { offlineRepo.retryDownload(entity) }
  }

  fun deleteOffline(localKey: String) {
    viewModelScope.launch {
      offlineRepo.deleteOffline(localKey)
      showMessage("Removed from offline storage")
    }
  }

  override fun onCleared() {
    partyPollJob?.cancel()
    super.onCleared()
  }
}
