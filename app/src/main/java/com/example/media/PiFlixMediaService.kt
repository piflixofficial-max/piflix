package com.example.media

import android.app.PendingIntent
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.util.LruCache
import androidx.annotation.OptIn
import androidx.media3.common.AudioAttributes
import androidx.media3.common.C
import androidx.media3.common.MediaItem
import androidx.media3.common.MediaMetadata
import androidx.media3.common.Player
import androidx.media3.common.util.UnstableApi
import androidx.media3.datasource.DefaultDataSource
import androidx.media3.datasource.okhttp.OkHttpDataSource
import androidx.media3.exoplayer.DefaultLoadControl
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.exoplayer.source.DefaultMediaSourceFactory
import androidx.media3.session.DefaultMediaNotificationProvider
import androidx.media3.session.LibraryResult
import androidx.media3.session.MediaLibraryService
import androidx.media3.session.MediaSession
import com.example.MainActivity
import com.example.PiFlixApplication
import com.example.data.local.OfflineMediaEntity
import com.example.data.remote.MediaItemDto
import com.example.data.repository.PiFlixRepository
import com.google.common.collect.ImmutableList
import com.google.common.util.concurrent.Futures
import com.google.common.util.concurrent.ListenableFuture
import com.google.common.util.concurrent.SettableFuture
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch
import java.io.File

@OptIn(UnstableApi::class)
class PiFlixMediaService : MediaLibraryService() {

  private var mediaLibrarySession: MediaLibrarySession? = null
  private val serviceScope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
  private val trackCache = LruCache<Int, MediaItemDto>(200)

  private val app: PiFlixApplication
    get() = application as PiFlixApplication

  override fun onCreate() {
    super.onCreate()

    val okHttpFactory = OkHttpDataSource.Factory(app.networkModule.okHttpClient)
    val dataSourceFactory = DefaultDataSource.Factory(this, okHttpFactory)
    val mediaSourceFactory = DefaultMediaSourceFactory(dataSourceFactory)

    val audioAttributes = AudioAttributes.Builder()
      .setUsage(C.USAGE_MEDIA)
      .setContentType(C.AUDIO_CONTENT_TYPE_MUSIC)
      .build()

    val loadControl = DefaultLoadControl.Builder()
      .setBufferDurationsMs(10_000, 25_000, 1_500, 3_000)
      .setTargetBufferBytes(8 * 1024 * 1024)
      .setPrioritizeTimeOverSizeThresholds(false)
      .build()

    val player = ExoPlayer.Builder(this)
      .setLoadControl(loadControl)
      .setMediaSourceFactory(mediaSourceFactory)
      .setAudioAttributes(audioAttributes, true)
      .setHandleAudioBecomingNoisy(true)
      .build()

    player.addListener(object : Player.Listener {
      override fun onMediaItemTransition(mediaItem: MediaItem?, reason: Int) {
        val itemId = parseAudioId(mediaItem?.mediaId) ?: return
        serviceScope.launch {
          app.repository.recordPlay(itemId)
          val prefs = app.sessionPreferences.getCurrentSession()
          val track = trackCache.get(itemId)
          val gain = if (prefs.normalizeVolume) {
            PiFlixRepository.computeLufsGain(track?.loudness, track?.peakDb)
          } else {
            1.0f
          }
          launch(Dispatchers.Main) {
            player.volume = gain
          }
        }
      }
    })

    setMediaNotificationProvider(DefaultMediaNotificationProvider(this))

    val launchIntent = PendingIntent.getActivity(
      this,
      1001,
      Intent(this, MainActivity::class.java).apply {
        flags = Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP
      },
      PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT
    )

    mediaLibrarySession = MediaLibrarySession.Builder(this, player, LibrarySessionCallback())
      .setSessionActivity(launchIntent)
      .build()
  }

  override fun onGetSession(controllerInfo: MediaSession.ControllerInfo): MediaLibrarySession? =
    mediaLibrarySession

  override fun onTaskRemoved(rootIntent: Intent?) {
    val player = mediaLibrarySession?.player
    if (player != null && !player.playWhenReady) {
      stopSelf()
    }
  }

  override fun onDestroy() {
    mediaLibrarySession?.run {
      player.release()
      release()
      mediaLibrarySession = null
    }
    serviceScope.cancel()
    super.onDestroy()
  }

  private inner class LibrarySessionCallback : MediaLibrarySession.Callback {

    override fun onGetLibraryRoot(
      session: MediaLibrarySession,
      browser: MediaSession.ControllerInfo,
      params: LibraryParams?
    ): ListenableFuture<LibraryResult<MediaItem>> {
      val rootItem = MediaItem.Builder()
        .setMediaId(ROOT_ID)
        .setMediaMetadata(
          MediaMetadata.Builder()
            .setTitle("Pi Flix")
            .setIsBrowsable(true)
            .setIsPlayable(false)
            .setMediaType(MediaMetadata.MEDIA_TYPE_FOLDER_MIXED)
            .build()
        )
        .build()
      return Futures.immediateFuture(LibraryResult.ofItem(rootItem, params))
    }

    override fun onGetChildren(
      session: MediaLibrarySession,
      browser: MediaSession.ControllerInfo,
      parentId: String,
      page: Int,
      pageSize: Int,
      params: LibraryParams?
    ): ListenableFuture<LibraryResult<ImmutableList<MediaItem>>> {
      val future = SettableFuture.create<LibraryResult<ImmutableList<MediaItem>>>()
      serviceScope.launch {
        try {
          val children = resolveChildren(parentId)
          future.set(LibraryResult.ofItemList(ImmutableList.copyOf(children), params))
        } catch (_: Exception) {
          future.set(LibraryResult.ofItemList(ImmutableList.of(), params))
        }
      }
      return future
    }

    override fun onGetItem(
      session: MediaLibrarySession,
      browser: MediaSession.ControllerInfo,
      mediaId: String
    ): ListenableFuture<LibraryResult<MediaItem>> {
      val future = SettableFuture.create<LibraryResult<MediaItem>>()
      serviceScope.launch {
        val item = resolveMediaItem(mediaId)
        if (item != null) {
          future.set(LibraryResult.ofItem(item, null))
        } else {
          future.set(LibraryResult.ofError(LibraryResult.RESULT_ERROR_BAD_VALUE))
        }
      }
      return future
    }

    override fun onAddMediaItems(
      mediaSession: MediaSession,
      controller: MediaSession.ControllerInfo,
      mediaItems: MutableList<MediaItem>
    ): ListenableFuture<List<MediaItem>> {
      val future = SettableFuture.create<List<MediaItem>>()
      serviceScope.launch {
        val resolved = mediaItems.mapNotNull { requested ->
          if (requested.localConfiguration != null) {
            requested
          } else {
            resolveMediaItem(requested.mediaId) ?: requested
          }
        }
        future.set(resolved)
      }
      return future
    }

    override fun onGetSearchResult(
      session: MediaLibrarySession,
      browser: MediaSession.ControllerInfo,
      query: String,
      page: Int,
      pageSize: Int,
      params: LibraryParams?
    ): ListenableFuture<LibraryResult<ImmutableList<MediaItem>>> {
      val future = SettableFuture.create<LibraryResult<ImmutableList<MediaItem>>>()
      serviceScope.launch {
        val q = query.trim()
        val offlineMatches = app.repository.getOfflineAudioItems()
          .filter {
            it.title.contains(q, ignoreCase = true) ||
              it.subtitle.contains(q, ignoreCase = true)
          }
          .map { offlineToMediaItem(it) }

        val remoteMatches = app.repository.getItems(tab = "audio", query = q, limit = 30)
          .getOrNull()
          .orEmpty()
          .mapNotNull { dto ->
            trackCache.put(dto.id, dto)
            dtoToMediaItem(dto)
          }

        val combined = (offlineMatches + remoteMatches).distinctBy { it.mediaId }
        future.set(LibraryResult.ofItemList(ImmutableList.copyOf(combined), params))
      }
      return future
    }

    override fun onSearch(
      session: MediaLibrarySession,
      browser: MediaSession.ControllerInfo,
      query: String,
      params: LibraryParams?
    ): ListenableFuture<LibraryResult<Void>> {
      serviceScope.launch {
        val q = query.trim()
        val count = app.repository.getItems(tab = "audio", query = q, limit = 30).getOrNull()?.size ?: 0
        session.notifySearchResultChanged(browser, query, count, params)
      }
      return Futures.immediateFuture(LibraryResult.ofVoid())
    }
  }

  private suspend fun resolveChildren(parentId: String): List<MediaItem> {
    return when {
      parentId == ROOT_ID -> listOf(
        browsableFolder(FOLDER_SMART_MIXES, "Smart Mixes", MediaMetadata.MEDIA_TYPE_FOLDER_PLAYLISTS),
        browsableFolder(FOLDER_PLAYLISTS, "Playlists", MediaMetadata.MEDIA_TYPE_FOLDER_PLAYLISTS),
        browsableFolder(FOLDER_RECENTLY_ADDED, "Recently Added", MediaMetadata.MEDIA_TYPE_FOLDER_PLAYLISTS),
        browsableFolder(FOLDER_FAVORITES, "Favorites", MediaMetadata.MEDIA_TYPE_FOLDER_PLAYLISTS),
        browsableFolder(FOLDER_OFFLINE, "Offline Downloads", MediaMetadata.MEDIA_TYPE_FOLDER_ALBUMS)
      )

      parentId == FOLDER_SMART_MIXES -> {
        app.repository.getSmartMixes().getOrNull().orEmpty().map { mix ->
          browsableFolder(
            mediaId = "smart_${mix.slug}",
            title = mix.title,
            mediaType = MediaMetadata.MEDIA_TYPE_PLAYLIST,
            subtitle = mix.subtitle,
            artworkUri = app.networkModule.resolveUrl(mix.poster)
          )
        }
      }

      parentId.startsWith("smart_") -> {
        val slug = parentId.removePrefix("smart_")
        app.repository.getSmartMixDetail(slug).getOrNull()?.tracks.orEmpty().mapNotNull { dto ->
          trackCache.put(dto.id, dto)
          dtoToMediaItem(dto)
        }
      }

      parentId == FOLDER_PLAYLISTS -> {
        app.repository.getPlaylists().getOrNull().orEmpty().map { pl ->
          browsableFolder(
            mediaId = "playlist_${pl.id}",
            title = pl.name,
            mediaType = MediaMetadata.MEDIA_TYPE_PLAYLIST,
            subtitle = "${pl.trackCount} tracks",
            artworkUri = app.networkModule.resolveUrl(pl.poster)
          )
        }
      }

      parentId.startsWith("playlist_") -> {
        val id = parentId.removePrefix("playlist_").toIntOrNull() ?: return emptyList()
        app.repository.getPlaylistDetail(id).getOrNull()?.tracks.orEmpty().mapNotNull { dto ->
          trackCache.put(dto.id, dto)
          dtoToMediaItem(dto)
        }
      }

      parentId == FOLDER_RECENTLY_ADDED -> {
        app.repository.getItems(tab = "audio", sort = "added", limit = 30).getOrNull().orEmpty()
          .mapNotNull { dto ->
            trackCache.put(dto.id, dto)
            dtoToMediaItem(dto)
          }
      }

      parentId == FOLDER_FAVORITES -> {
        app.repository.getItems(tab = "favorites", limit = 100).getOrNull().orEmpty()
          .filter { it.mediaType == "audio" }
          .mapNotNull { dto ->
            trackCache.put(dto.id, dto)
            dtoToMediaItem(dto)
          }
      }

      parentId == FOLDER_OFFLINE -> {
        app.repository.getOfflineAudioItems().map { offlineToMediaItem(it) }
      }

      else -> emptyList()
    }
  }

  private suspend fun resolveMediaItem(mediaId: String): MediaItem? {
    val itemId = parseAudioId(mediaId) ?: return null
    val offline = app.offlineDatabase.offlineMediaDao().getByItem(itemId, "audio")
    if (offline != null && offline.localMediaPath.isNotBlank() && File(offline.localMediaPath).exists()) {
      return offlineToMediaItem(offline)
    }
    val cached = trackCache.get(itemId)
    if (cached != null) return dtoToMediaItem(cached)

    val streamUri = app.repository.resolvePlaybackUri(itemId, "audio") ?: return null
    val artUri = app.repository.resolveArtworkUri(itemId, "audio", null)
    return MediaItem.Builder()
      .setMediaId("audio_$itemId")
      .setUri(streamUri)
      .setMediaMetadata(
        MediaMetadata.Builder()
          .setTitle("Track #$itemId")
          .setArtworkUri(artUri?.let(Uri::parse))
          .setIsBrowsable(false)
          .setIsPlayable(true)
          .setMediaType(MediaMetadata.MEDIA_TYPE_MUSIC)
          .build()
      )
      .build()
  }

  private suspend fun dtoToMediaItem(dto: MediaItemDto): MediaItem? {
    val uri = app.repository.resolvePlaybackUri(dto.id, "audio") ?: return null
    val art = app.repository.resolveArtworkUri(dto.id, "audio", dto.poster)
    val extras = Bundle().apply {
      putInt("piflix_id", dto.id)
      dto.loudness?.let { putDouble("piflix_loudness", it) }
      dto.peakDb?.let { putDouble("piflix_peak", it) }
    }
    return MediaItem.Builder()
      .setMediaId("audio_${dto.id}")
      .setUri(uri)
      .setMediaMetadata(
        MediaMetadata.Builder()
          .setTitle(dto.title)
          .setArtist(dto.artist ?: "Unknown Artist")
          .setAlbumTitle(dto.album ?: "Pi Flix")
          .setArtworkUri(art?.let(Uri::parse))
          .setIsBrowsable(false)
          .setIsPlayable(true)
          .setMediaType(MediaMetadata.MEDIA_TYPE_MUSIC)
          .setExtras(extras)
          .build()
      )
      .build()
  }

  private fun offlineToMediaItem(entity: OfflineMediaEntity): MediaItem {
    val uri = Uri.fromFile(File(entity.localMediaPath))
    val coverUri = entity.localCoverPath.takeIf { it.isNotBlank() }?.let { Uri.fromFile(File(it)) }
    return MediaItem.Builder()
      .setMediaId("audio_${entity.itemId}")
      .setUri(uri)
      .setMediaMetadata(
        MediaMetadata.Builder()
          .setTitle(entity.title)
          .setArtist(entity.subtitle.ifBlank { "Unknown Artist" })
          .setAlbumTitle(entity.albumOrMeta.ifBlank { "Offline" })
          .setArtworkUri(coverUri)
          .setIsBrowsable(false)
          .setIsPlayable(true)
          .setMediaType(MediaMetadata.MEDIA_TYPE_MUSIC)
          .build()
      )
      .build()
  }

  private fun browsableFolder(
    mediaId: String,
    title: String,
    mediaType: Int,
    subtitle: String? = null,
    artworkUri: String? = null
  ): MediaItem {
    return MediaItem.Builder()
      .setMediaId(mediaId)
      .setMediaMetadata(
        MediaMetadata.Builder()
          .setTitle(title)
          .setSubtitle(subtitle)
          .setArtworkUri(artworkUri?.let(Uri::parse))
          .setIsBrowsable(true)
          .setIsPlayable(false)
          .setMediaType(mediaType)
          .build()
      )
      .build()
  }

  companion object {
    const val ROOT_ID = "piflix_root"
    const val FOLDER_SMART_MIXES = "folder_smart_mixes"
    const val FOLDER_PLAYLISTS = "folder_playlists"
    const val FOLDER_RECENTLY_ADDED = "folder_recently_added"
    const val FOLDER_FAVORITES = "folder_favorites"
    const val FOLDER_OFFLINE = "folder_offline"

    fun parseAudioId(mediaId: String?): Int? {
      if (mediaId.isNullOrBlank()) return null
      return mediaId.removePrefix("audio_").toIntOrNull()
    }
  }
}
