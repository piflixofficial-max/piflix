package com.example.ui.screens

import androidx.compose.animation.AnimatedContent
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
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
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.PlaylistAdd
import androidx.compose.material.icons.automirrored.rounded.QueueMusic
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.AutoAwesome
import androidx.compose.material.icons.rounded.BarChart
import androidx.compose.material.icons.rounded.CheckCircle
import androidx.compose.material.icons.rounded.Delete
import androidx.compose.material.icons.rounded.Download
import androidx.compose.material.icons.rounded.Favorite
import androidx.compose.material.icons.rounded.FavoriteBorder
import androidx.compose.material.icons.rounded.MusicNote
import androidx.compose.material.icons.rounded.PlayArrow
import androidx.compose.material.icons.rounded.Shuffle
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.FilterChip
import androidx.compose.material3.FilterChipDefaults
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.example.data.local.OfflineMediaEntity
import com.example.data.local.OfflineStatus
import com.example.data.remote.MediaItemDto
import com.example.data.remote.PlaylistDetailDto
import com.example.data.remote.PlaylistDto
import com.example.data.remote.SmartMixDetailDto
import com.example.data.remote.SmartMixDto
import com.example.ui.components.DetailTopBar
import com.example.ui.components.PiFlixArtwork
import com.example.ui.components.SwipeBackContainer
import com.example.ui.components.bidirectionalHorizontalSpec
import com.example.ui.components.formatTimeSec
import com.example.ui.components.rememberIsLowEndDevice

enum class MusicSubFilter(val label: String) {
  ALL("All Songs"),
  SMART("Smart Mixes"),
  PLAYLISTS("Playlists"),
  FAVORITES("Favorites")
}

@Composable
fun MusicTabContent(
  audioTracks: List<MediaItemDto>,
  recentlyAddedTracks: List<MediaItemDto>,
  recentlyListenedTracks: List<MediaItemDto>,
  favoriteTracks: List<MediaItemDto>,
  smartMixes: List<SmartMixDto>,
  playlists: List<PlaylistDto>,
  offlineMap: Map<String, OfflineMediaEntity>,
  currentPlayingId: Int?,
  isLoading: Boolean,
  selectedFilter: MusicSubFilter,
  onSelectFilter: (MusicSubFilter) -> Unit,
  onPlayQueue: (List<MediaItemDto>, Int) -> Unit,
  onOpenSmartMix: (SmartMixDto) -> Unit,
  onOpenPlaylist: (PlaylistDto) -> Unit,
  onCreatePlaylist: (String) -> Unit,
  onImportPlaylist: (String) -> Unit,
  onAddTrackToPlaylist: (Int, Int) -> Unit,
  onToggleFavorite: (Int) -> Unit,
  onDownloadOffline: (MediaItemDto) -> Unit,
  onOpenStats: () -> Unit,
  bottomContentPadding: androidx.compose.ui.unit.Dp
) {
  var showCreatePlaylistDialog by rememberSaveable { mutableStateOf(false) }
  var showImportPlaylistDialog by rememberSaveable { mutableStateOf(false) }
  var addTargetTrack by remember { mutableStateOf<MediaItemDto?>(null) }

  val favIds = remember(favoriteTracks) { favoriteTracks.map { it.id }.toSet() }
  val trackIndexById = remember(audioTracks) { audioTracks.withIndex().associate { it.value.id to it.index } }

  if (showCreatePlaylistDialog) {
    CreatePlaylistDialog(
      title = "Create Playlist",
      onDismiss = { showCreatePlaylistDialog = false },
      onConfirm = { name ->
        showCreatePlaylistDialog = false
        onCreatePlaylist(name)
      }
    )
  }

  if (showImportPlaylistDialog) {
    ImportPlaylistDialog(
      onDismiss = { showImportPlaylistDialog = false },
      onConfirm = { url ->
        showImportPlaylistDialog = false
        onImportPlaylist(url)
      }
    )
  }

  addTargetTrack?.let { track ->
    AddToPlaylistDialog(
      trackTitle = track.title,
      playlists = playlists,
      onDismiss = { addTargetTrack = null },
      onSelectPlaylist = { plId ->
        addTargetTrack = null
        onAddTrackToPlaylist(plId, track.id)
      },
      onCreateNew = {
        addTargetTrack = null
        showCreatePlaylistDialog = true
      }
    )
  }

  val lowEnd = rememberIsLowEndDevice()

  Column(modifier = Modifier.fillMaxSize()) {
    // Filter chips + Quick Actions row stays pinned while filtered content slides bidirectionally
    LazyRow(
      contentPadding = PaddingValues(horizontal = 16.dp, vertical = 10.dp),
      horizontalArrangement = Arrangement.spacedBy(8.dp)
    ) {
      items(MusicSubFilter.entries, key = { it.name }) { filter ->
        FilterChip(
          selected = selectedFilter == filter,
          onClick = { onSelectFilter(filter) },
          label = { Text(filter.label) },
          colors = FilterChipDefaults.filterChipColors(
            selectedContainerColor = MaterialTheme.colorScheme.primary,
            selectedLabelColor = MaterialTheme.colorScheme.onPrimary
          ),
          modifier = Modifier.testTag("music_filter_${filter.name.lowercase()}")
        )
      }
      item {
        FilterChip(
          selected = false,
          onClick = onOpenStats,
          leadingIcon = {
            Icon(Icons.Rounded.BarChart, contentDescription = null, modifier = Modifier.size(16.dp))
          },
          label = { Text("Stats") },
          modifier = Modifier.testTag("open_stats_chip")
        )
      }
    }

    AnimatedContent(
      targetState = selectedFilter,
      transitionSpec = {
        bidirectionalHorizontalSpec(
          forward = targetState.ordinal >= initialState.ordinal,
          lowEnd = lowEnd
        )
      },
      modifier = Modifier
        .weight(1f)
        .fillMaxWidth(),
      label = "music_filter_transition"
    ) { activeFilter ->
      LazyColumn(
        modifier = Modifier
          .fillMaxSize()
          .testTag("music_tab_list"),
        contentPadding = PaddingValues(top = 2.dp, bottom = bottomContentPadding)
      ) {
        if (isLoading && audioTracks.isEmpty()) {
          item {
            Box(
              modifier = Modifier
                .fillMaxWidth()
                .padding(40.dp),
              contentAlignment = Alignment.Center
            ) {
              CircularProgressIndicator(color = MaterialTheme.colorScheme.primary)
            }
          }
        }

        // Smart Mixes Carousel
        if ((activeFilter == MusicSubFilter.ALL || activeFilter == MusicSubFilter.SMART) && smartMixes.isNotEmpty()) {
          item {
            SectionHeader(title = "Smart Mixes", trailing = "Auto-curated")
          }
      item {
        LazyRow(
          contentPadding = PaddingValues(horizontal = 16.dp),
          horizontalArrangement = Arrangement.spacedBy(12.dp)
        ) {
          items(smartMixes, key = { it.slug }) { mix ->
            Surface(
              shape = RoundedCornerShape(22.dp),
              color = MaterialTheme.colorScheme.surface,
              border = BorderStroke(1.dp, MaterialTheme.colorScheme.outlineVariant),
              modifier = Modifier
                .width(168.dp)
                .clickable { onOpenSmartMix(mix) }
                .testTag("smart_mix_card_${mix.slug}")
            ) {
              Column(modifier = Modifier.padding(10.dp)) {
                Box(
                  modifier = Modifier
                    .fillMaxWidth()
                    .height(112.dp)
                    .clip(RoundedCornerShape(16.dp))
                ) {
                  PiFlixArtwork(
                    remotePathOrUrl = mix.poster,
                    contentDescription = mix.title,
                    fallbackIcon = Icons.Rounded.AutoAwesome,
                    modifier = Modifier.fillMaxSize()
                  )
                  Surface(
                    shape = CircleShape,
                    color = MaterialTheme.colorScheme.primary,
                    modifier = Modifier
                      .align(Alignment.BottomEnd)
                      .padding(6.dp)
                      .size(32.dp)
                  ) {
                    Box(contentAlignment = Alignment.Center) {
                      Icon(
                        imageVector = Icons.Rounded.PlayArrow,
                        contentDescription = null,
                        tint = MaterialTheme.colorScheme.onPrimary,
                        modifier = Modifier.size(18.dp)
                      )
                    }
                  }
                }
                Spacer(modifier = Modifier.height(8.dp))
                Text(
                  text = mix.title,
                  style = MaterialTheme.typography.titleMedium,
                  maxLines = 1,
                  overflow = TextOverflow.Ellipsis
                )
                Text(
                  text = "${mix.count} tracks",
                  style = MaterialTheme.typography.bodyMedium,
                  color = MaterialTheme.colorScheme.onSurfaceVariant,
                  maxLines = 1
                )
              }
            }
          }
        }
      }
    }

    // Playlists Row
    if (activeFilter == MusicSubFilter.ALL || activeFilter == MusicSubFilter.PLAYLISTS) {
      item {
        Row(
          modifier = Modifier
            .fillMaxWidth()
            .padding(start = 16.dp, end = 12.dp, top = 16.dp, bottom = 6.dp),
          horizontalArrangement = Arrangement.SpaceBetween,
          verticalAlignment = Alignment.CenterVertically
        ) {
          Text(
            text = "Playlists",
            style = MaterialTheme.typography.headlineMedium,
            color = MaterialTheme.colorScheme.onBackground
          )
          Row(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
            TextButton(
              onClick = { showImportPlaylistDialog = true },
              modifier = Modifier.testTag("import_playlist_button")
            ) {
              Icon(Icons.AutoMirrored.Rounded.PlaylistAdd, contentDescription = null, modifier = Modifier.size(18.dp))
              Spacer(modifier = Modifier.width(4.dp))
              Text("Import")
            }
            TextButton(
              onClick = { showCreatePlaylistDialog = true },
              modifier = Modifier.testTag("create_playlist_button")
            ) {
              Icon(Icons.Rounded.Add, contentDescription = null, modifier = Modifier.size(18.dp))
              Spacer(modifier = Modifier.width(4.dp))
              Text("New")
            }
          }
        }
      }

      if (playlists.isEmpty()) {
        item {
          Surface(
            shape = RoundedCornerShape(18.dp),
            color = MaterialTheme.colorScheme.surface,
            border = BorderStroke(1.dp, MaterialTheme.colorScheme.outlineVariant),
            modifier = Modifier
              .fillMaxWidth()
              .padding(horizontal = 16.dp)
              .clickable { showCreatePlaylistDialog = true }
          ) {
            Row(
              modifier = Modifier.padding(16.dp),
              verticalAlignment = Alignment.CenterVertically,
              horizontalArrangement = Arrangement.spacedBy(12.dp)
            ) {
              Icon(Icons.AutoMirrored.Rounded.QueueMusic, contentDescription = null, tint = MaterialTheme.colorScheme.primary)
              Text("No playlists yet. Tap to create your first playlist.", style = MaterialTheme.typography.bodyMedium)
            }
          }
        }
      } else {
        item {
          LazyRow(
            contentPadding = PaddingValues(horizontal = 16.dp),
            horizontalArrangement = Arrangement.spacedBy(12.dp)
          ) {
            items(playlists, key = { it.id }) { pl ->
              Surface(
                shape = RoundedCornerShape(20.dp),
                color = MaterialTheme.colorScheme.surface,
                border = BorderStroke(1.dp, MaterialTheme.colorScheme.outlineVariant),
                modifier = Modifier
                  .width(152.dp)
                  .clickable { onOpenPlaylist(pl) }
                  .testTag("playlist_card_${pl.id}")
              ) {
                Column(modifier = Modifier.padding(10.dp)) {
                  PlaylistArtworkView(
                    posters = pl.posters,
                    singlePoster = pl.poster,
                    fallbackIcon = Icons.AutoMirrored.Rounded.QueueMusic,
                    modifier = Modifier
                      .fillMaxWidth()
                      .height(102.dp)
                      .clip(RoundedCornerShape(14.dp))
                  )
                  Spacer(modifier = Modifier.height(8.dp))
                  Text(
                    text = pl.name,
                    style = MaterialTheme.typography.titleMedium,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis
                  )
                  Text(
                    text = "${pl.trackCount} songs",
                    style = MaterialTheme.typography.bodyMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant
                  )
                }
              }
            }
          }
        }
      }
    }

    // Recently Added Row
    if (activeFilter == MusicSubFilter.ALL && recentlyAddedTracks.isNotEmpty()) {
      item {
        SectionHeader(title = "Recently Added", trailing = "${recentlyAddedTracks.size} new")
      }
      item {
        LazyRow(
          contentPadding = PaddingValues(horizontal = 16.dp),
          horizontalArrangement = Arrangement.spacedBy(12.dp)
        ) {
          items(recentlyAddedTracks, key = { it.id }) { track ->
            val globalIdx = trackIndexById[track.id] ?: 0
            TrackHorizontalCard(
              track = track,
              isCurrent = currentPlayingId == track.id,
              onClick = { onPlayQueue(audioTracks.ifEmpty { recentlyAddedTracks }, globalIdx) }
            )
          }
        }
      }
    }

    // Recently Listened Row
    if (activeFilter == MusicSubFilter.ALL && recentlyListenedTracks.isNotEmpty()) {
      item {
        SectionHeader(title = "Recently Listened", trailing = "Suggested")
      }
      item {
        LazyRow(
          contentPadding = PaddingValues(horizontal = 16.dp),
          horizontalArrangement = Arrangement.spacedBy(12.dp)
        ) {
          items(recentlyListenedTracks, key = { it.id }) { track ->
            val globalIdx = trackIndexById[track.id] ?: 0
            TrackHorizontalCard(
              track = track,
              isCurrent = currentPlayingId == track.id,
              onClick = { onPlayQueue(audioTracks.ifEmpty { recentlyListenedTracks }, globalIdx) }
            )
          }
        }
      }
    }

    // Track List (All or Favorites)
    val displayedTracks = when (activeFilter) {
      MusicSubFilter.FAVORITES -> favoriteTracks
      else -> audioTracks
    }

    if (activeFilter == MusicSubFilter.ALL || activeFilter == MusicSubFilter.FAVORITES) {
      item {
        Row(
          modifier = Modifier
            .fillMaxWidth()
            .padding(start = 16.dp, end = 12.dp, top = 18.dp, bottom = 6.dp),
          horizontalArrangement = Arrangement.SpaceBetween,
          verticalAlignment = Alignment.CenterVertically
        ) {
          Column {
            Text(
              text = if (activeFilter == MusicSubFilter.FAVORITES) "Favorite Tracks" else "Library",
              style = MaterialTheme.typography.headlineMedium,
              color = MaterialTheme.colorScheme.onBackground
            )
            Text(
              text = "${displayedTracks.size} tracks",
              style = MaterialTheme.typography.labelMedium,
              color = MaterialTheme.colorScheme.onSurfaceVariant
            )
          }
          if (displayedTracks.isNotEmpty()) {
            Button(
              onClick = { onPlayQueue(displayedTracks.shuffled(), 0) },
              shape = RoundedCornerShape(50),
              contentPadding = PaddingValues(horizontal = 14.dp, vertical = 8.dp),
              modifier = Modifier.testTag("shuffle_music_button")
            ) {
              Icon(Icons.Rounded.Shuffle, contentDescription = null, modifier = Modifier.size(18.dp))
              Spacer(modifier = Modifier.width(6.dp))
              Text("Shuffle")
            }
          }
        }
      }

      itemsIndexed(displayedTracks, key = { _, item -> item.id }) { idx, track ->
        val offline = offlineMap["audio_${track.id}"]
        TrackRowCard(
          track = track,
          isPlaying = currentPlayingId == track.id,
          isFavorite = track.id in favIds,
          offlineStatus = offline?.status,
          onClick = { onPlayQueue(displayedTracks, idx) },
          onToggleFavorite = { onToggleFavorite(track.id) },
          onAddToPlaylist = { addTargetTrack = track },
          onDownload = { onDownloadOffline(track) }
        )
      }
    }
      }
    }
  }
}

@Composable
fun TrackRowCard(
  track: MediaItemDto,
  isPlaying: Boolean,
  isFavorite: Boolean,
  offlineStatus: String?,
  onClick: () -> Unit,
  onToggleFavorite: () -> Unit,
  onAddToPlaylist: (() -> Unit)? = null,
  onRemoveFromPlaylist: (() -> Unit)? = null,
  onDownload: () -> Unit
) {
  Surface(
    shape = RoundedCornerShape(18.dp),
    color = if (isPlaying) MaterialTheme.colorScheme.primaryContainer.copy(alpha = 0.55f)
    else MaterialTheme.colorScheme.surface,
    border = BorderStroke(
      1.dp,
      if (isPlaying) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.outlineVariant.copy(alpha = 0.7f)
    ),
    modifier = Modifier
      .fillMaxWidth()
      .padding(horizontal = 16.dp, vertical = 4.dp)
      .clip(RoundedCornerShape(18.dp))
      .clickable(onClick = onClick)
      .testTag("track_row_${track.id}")
  ) {
    Row(
      modifier = Modifier
        .fillMaxWidth()
        .padding(10.dp),
      verticalAlignment = Alignment.CenterVertically,
      horizontalArrangement = Arrangement.spacedBy(12.dp)
    ) {
      PiFlixArtwork(
        remotePathOrUrl = track.poster ?: "/api/poster/${track.id}?w=200",
        contentDescription = track.title,
        fallbackIcon = Icons.Rounded.MusicNote,
        modifier = Modifier
          .size(54.dp)
          .clip(RoundedCornerShape(14.dp))
      )

      Column(modifier = Modifier.weight(1f)) {
        Text(
          text = track.title,
          style = MaterialTheme.typography.titleMedium,
          color = if (isPlaying) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurface,
          maxLines = 1,
          overflow = TextOverflow.Ellipsis
        )
        Text(
          text = buildString {
            append(track.artist ?: "Unknown Artist")
            track.bpm?.let { append(" • ${it.toInt()} BPM") }
            track.duration?.let { append(" • ${formatTimeSec(it)}") }
          },
          style = MaterialTheme.typography.bodyMedium,
          color = MaterialTheme.colorScheme.onSurfaceVariant,
          maxLines = 1,
          overflow = TextOverflow.Ellipsis
        )
      }

      IconButton(onClick = onToggleFavorite, modifier = Modifier.size(44.dp)) {
        Icon(
          imageVector = if (isFavorite) Icons.Rounded.Favorite else Icons.Rounded.FavoriteBorder,
          contentDescription = "Favorite",
          tint = if (isFavorite) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurfaceVariant,
          modifier = Modifier.size(20.dp)
        )
      }

      if (onAddToPlaylist != null) {
        IconButton(onClick = onAddToPlaylist, modifier = Modifier.size(44.dp)) {
          Icon(
            imageVector = Icons.AutoMirrored.Rounded.PlaylistAdd,
            contentDescription = "Add to playlist",
            tint = MaterialTheme.colorScheme.onSurfaceVariant,
            modifier = Modifier.size(20.dp)
          )
        }
      }

      if (onRemoveFromPlaylist != null) {
        IconButton(onClick = onRemoveFromPlaylist, modifier = Modifier.size(44.dp)) {
          Icon(
            imageVector = Icons.Rounded.Delete,
            contentDescription = "Remove from playlist",
            tint = MaterialTheme.colorScheme.onSurfaceVariant,
            modifier = Modifier.size(20.dp)
          )
        }
      }

      IconButton(
        onClick = onDownload,
        enabled = offlineStatus != OfflineStatus.COMPLETED && offlineStatus != OfflineStatus.DOWNLOADING,
        modifier = Modifier.size(44.dp)
      ) {
        when (offlineStatus) {
          OfflineStatus.COMPLETED -> Icon(
            imageVector = Icons.Rounded.CheckCircle,
            contentDescription = "Downloaded",
            tint = MaterialTheme.colorScheme.tertiary,
            modifier = Modifier.size(20.dp)
          )
          OfflineStatus.DOWNLOADING, OfflineStatus.QUEUED -> CircularProgressIndicator(
            strokeWidth = 2.dp,
            modifier = Modifier.size(18.dp)
          )
          else -> Icon(
            imageVector = Icons.Rounded.Download,
            contentDescription = "Download offline",
            tint = MaterialTheme.colorScheme.onSurfaceVariant,
            modifier = Modifier.size(20.dp)
          )
        }
      }
    }
  }
}

@Composable
fun SmartMixDetailOverlay(
  title: String,
  detail: SmartMixDetailDto?,
  currentPlayingId: Int?,
  favoriteIds: Set<Int>,
  offlineMap: Map<String, OfflineMediaEntity>,
  onPlayQueue: (List<MediaItemDto>, Int) -> Unit,
  onToggleFavorite: (Int) -> Unit,
  onDownload: (MediaItemDto) -> Unit,
  onBack: () -> Unit
) {
  SwipeBackContainer(onBack = onBack) {
    Column(modifier = Modifier.fillMaxSize()) {
      DetailTopBar(
        title = detail?.title ?: title,
        subtitle = detail?.subtitle ?: "Smart Mix",
        onBack = onBack,
        trailing = {
          val tracks = detail?.tracks.orEmpty()
          if (tracks.isNotEmpty()) {
            Button(
              onClick = { onPlayQueue(tracks, 0) },
              shape = RoundedCornerShape(50),
              contentPadding = PaddingValues(horizontal = 14.dp, vertical = 6.dp)
            ) {
              Icon(Icons.Rounded.PlayArrow, contentDescription = null, modifier = Modifier.size(18.dp))
              Spacer(modifier = Modifier.width(4.dp))
              Text("Play")
            }
          }
        }
      )

      if (detail == null) {
        Box(modifier = Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
          CircularProgressIndicator()
        }
      } else {
        LazyColumn(
          modifier = Modifier.fillMaxSize(),
          contentPadding = PaddingValues(bottom = 110.dp)
        ) {
          itemsIndexed(detail.tracks, key = { _, t -> t.id }) { idx, track ->
            TrackRowCard(
              track = track,
              isPlaying = currentPlayingId == track.id,
              isFavorite = track.id in favoriteIds,
              offlineStatus = offlineMap["audio_${track.id}"]?.status,
              onClick = { onPlayQueue(detail.tracks, idx) },
              onToggleFavorite = { onToggleFavorite(track.id) },
              onDownload = { onDownload(track) }
            )
          }
        }
      }
    }
  }
}

@Composable
fun PlaylistDetailOverlay(
  title: String,
  detail: PlaylistDetailDto?,
  currentPlayingId: Int?,
  favoriteIds: Set<Int>,
  offlineMap: Map<String, OfflineMediaEntity>,
  onPlayQueue: (List<MediaItemDto>, Int) -> Unit,
  onToggleFavorite: (Int) -> Unit,
  onRemoveTrack: (Int, Int) -> Unit,
  onDeletePlaylist: (Int) -> Unit,
  onDownload: (MediaItemDto) -> Unit,
  onDownloadPlaylist: (List<MediaItemDto>) -> Unit,
  onBack: () -> Unit
) {
  SwipeBackContainer(onBack = onBack) {
    Column(modifier = Modifier.fillMaxSize()) {
      DetailTopBar(
        title = detail?.name ?: title,
        subtitle = detail?.let { "${it.tracks.size} songs" },
        onBack = onBack,
        trailing = {
          Row(verticalAlignment = Alignment.CenterVertically) {
            if (detail != null) {
              IconButton(onClick = { onDeletePlaylist(detail.id) }) {
                Icon(Icons.Rounded.Delete, contentDescription = "Delete playlist")
              }
              if (detail.tracks.isNotEmpty()) {
                Button(
                  onClick = { onPlayQueue(detail.tracks, 0) },
                  shape = RoundedCornerShape(50),
                  contentPadding = PaddingValues(horizontal = 12.dp, vertical = 6.dp)
                ) {
                  Text("Play")
                }
              }
            }
          }
        }
      )

      if (detail == null) {
        Box(modifier = Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
          CircularProgressIndicator()
        }
      } else {
        LazyColumn(
          modifier = Modifier.fillMaxSize().navigationBarsPadding(),
          contentPadding = PaddingValues(bottom = 110.dp)
        ) {
          item {
            Column(
              modifier = Modifier
                .fillMaxWidth()
                .padding(20.dp),
              horizontalAlignment = Alignment.CenterHorizontally
            ) {
              PlaylistArtworkView(
                posters = detail.effectivePosters,
                singlePoster = detail.poster,
                modifier = Modifier
                  .size(180.dp)
                  .clip(RoundedCornerShape(20.dp))
              )
              Spacer(modifier = Modifier.height(16.dp))
              Text(
                text = detail.name,
                style = MaterialTheme.typography.headlineSmall,
                fontWeight = FontWeight.Bold,
                textAlign = TextAlign.Center
              )
              Spacer(modifier = Modifier.height(4.dp))
              Text(
                text = "${detail.tracks.size} songs",
                style = MaterialTheme.typography.bodyMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant
              )
              Spacer(modifier = Modifier.height(16.dp))
              if (detail.tracks.isNotEmpty()) {
                Row(
                  modifier = Modifier.fillMaxWidth(),
                  horizontalArrangement = Arrangement.spacedBy(10.dp, Alignment.CenterHorizontally),
                  verticalAlignment = Alignment.CenterVertically
                ) {
                  Button(
                    onClick = { onPlayQueue(detail.tracks, 0) },
                    shape = RoundedCornerShape(50),
                    contentPadding = PaddingValues(horizontal = 20.dp, vertical = 10.dp)
                  ) {
                    Icon(Icons.Rounded.PlayArrow, contentDescription = null, modifier = Modifier.size(18.dp))
                    Spacer(modifier = Modifier.width(4.dp))
                    Text("Play")
                  }
                  OutlinedButton(
                    onClick = { onPlayQueue(detail.tracks.shuffled(), 0) },
                    shape = RoundedCornerShape(50),
                    contentPadding = PaddingValues(horizontal = 16.dp, vertical = 10.dp)
                  ) {
                    Icon(Icons.Rounded.Shuffle, contentDescription = null, modifier = Modifier.size(18.dp))
                    Spacer(modifier = Modifier.width(4.dp))
                    Text("Shuffle")
                  }
                  OutlinedButton(
                    onClick = {
                      onDownloadPlaylist(detail.tracks)
                    },
                    shape = RoundedCornerShape(50),
                    contentPadding = PaddingValues(horizontal = 16.dp, vertical = 10.dp)
                  ) {
                    Icon(Icons.Rounded.Download, contentDescription = null, modifier = Modifier.size(18.dp))
                    Spacer(modifier = Modifier.width(4.dp))
                    Text("Download")
                  }
                }
              }
            }
          }

          itemsIndexed(detail.tracks, key = { idx, t -> "${t.id}_$idx" }) { idx, track ->
            TrackRowCard(
              track = track,
              isPlaying = currentPlayingId == track.id,
              isFavorite = track.id in favoriteIds,
              offlineStatus = offlineMap["audio_${track.id}"]?.status,
              onClick = { onPlayQueue(detail.tracks, idx) },
              onToggleFavorite = { onToggleFavorite(track.id) },
              onRemoveFromPlaylist = { onRemoveTrack(detail.id, track.id) },
              onDownload = { onDownload(track) }
            )
          }
        }
      }
    }
  }
}

@Composable
fun SectionHeader(title: String, trailing: String? = null) {
  Row(
    modifier = Modifier
      .fillMaxWidth()
      .padding(horizontal = 16.dp, vertical = 10.dp),
    horizontalArrangement = Arrangement.SpaceBetween,
    verticalAlignment = Alignment.Bottom
  ) {
    Text(
      text = title,
      style = MaterialTheme.typography.headlineMedium,
      color = MaterialTheme.colorScheme.onBackground
    )
    if (!trailing.isNullOrBlank()) {
      Text(
        text = trailing,
        style = MaterialTheme.typography.labelMedium,
        color = MaterialTheme.colorScheme.onSurfaceVariant
      )
    }
  }
}

@Composable
fun CreatePlaylistDialog(
  title: String,
  onDismiss: () -> Unit,
  onConfirm: (String) -> Unit
) {
  var name by rememberSaveable { mutableStateOf("") }
  AlertDialog(
    onDismissRequest = onDismiss,
    title = { Text(title) },
    text = {
      OutlinedTextField(
        value = name,
        onValueChange = { name = it },
        label = { Text("Playlist Name") },
        singleLine = true,
        modifier = Modifier.fillMaxWidth()
      )
    },
    confirmButton = {
      Button(
        onClick = { if (name.isNotBlank()) onConfirm(name) },
        enabled = name.isNotBlank()
      ) {
        Text("Save")
      }
    },
    dismissButton = {
      TextButton(onClick = onDismiss) { Text("Cancel") }
    }
  )
}

@Composable
fun AddToPlaylistDialog(
  trackTitle: String,
  playlists: List<PlaylistDto>,
  onDismiss: () -> Unit,
  onSelectPlaylist: (Int) -> Unit,
  onCreateNew: () -> Unit
) {
  AlertDialog(
    onDismissRequest = onDismiss,
    title = { Text("Add to Playlist") },
    text = {
      Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Text(
          text = trackTitle,
          style = MaterialTheme.typography.bodyMedium,
          color = MaterialTheme.colorScheme.onSurfaceVariant,
          maxLines = 1,
          overflow = TextOverflow.Ellipsis
        )
        playlists.forEach { pl ->
          Surface(
            shape = RoundedCornerShape(12.dp),
            color = MaterialTheme.colorScheme.surfaceVariant,
            modifier = Modifier
              .fillMaxWidth()
              .clickable { onSelectPlaylist(pl.id) }
          ) {
            Row(
              modifier = Modifier.padding(12.dp),
              horizontalArrangement = Arrangement.SpaceBetween
            ) {
              Text(pl.name, style = MaterialTheme.typography.titleMedium)
              Text("${pl.trackCount} tracks", style = MaterialTheme.typography.bodyMedium)
            }
          }
        }
        TextButton(onClick = onCreateNew) {
          Icon(Icons.Rounded.Add, contentDescription = null)
          Spacer(modifier = Modifier.width(4.dp))
          Text("Create new playlist")
        }
      }
    },
    confirmButton = {},
    dismissButton = {
      TextButton(onClick = onDismiss) { Text("Close") }
    }
  )
}

@Composable
private fun TrackHorizontalCard(
  track: MediaItemDto,
  isCurrent: Boolean,
  onClick: () -> Unit
) {
  Surface(
    shape = RoundedCornerShape(18.dp),
    color = MaterialTheme.colorScheme.surface,
    border = BorderStroke(1.dp, if (isCurrent) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.outlineVariant),
    modifier = Modifier
      .width(140.dp)
      .clickable(onClick = onClick)
  ) {
    Column(modifier = Modifier.padding(10.dp)) {
      PiFlixArtwork(
        remotePathOrUrl = track.poster,
        contentDescription = track.title,
        fallbackIcon = Icons.Rounded.MusicNote,
        modifier = Modifier
          .fillMaxWidth()
          .height(100.dp)
          .clip(RoundedCornerShape(12.dp))
      )
      Spacer(modifier = Modifier.height(8.dp))
      Text(
        text = track.title,
        style = MaterialTheme.typography.titleSmall,
        maxLines = 1,
        overflow = TextOverflow.Ellipsis
      )
      Text(
        text = track.artist?.ifBlank { "Unknown Artist" } ?: "Unknown Artist",
        style = MaterialTheme.typography.bodySmall,
        color = MaterialTheme.colorScheme.onSurfaceVariant,
        maxLines = 1,
        overflow = TextOverflow.Ellipsis
      )
    }
  }
}

@Composable
fun PlaylistArtworkView(
  posters: List<String>?,
  singlePoster: String?,
  fallbackIcon: ImageVector = Icons.AutoMirrored.Rounded.QueueMusic,
  modifier: Modifier = Modifier
) {
  val resolvedPosters = remember(posters, singlePoster) {
    val list = posters?.filter { it.isNotBlank() }.orEmpty()
    if (list.isNotEmpty()) list else singlePoster?.takeIf { it.isNotBlank() }?.let { listOf(it) }.orEmpty()
  }

  Box(
    modifier = modifier.background(MaterialTheme.colorScheme.surfaceVariant),
    contentAlignment = Alignment.Center
  ) {
    when {
      resolvedPosters.size >= 4 -> {
        Column(modifier = Modifier.fillMaxSize()) {
          Row(modifier = Modifier.weight(1f).fillMaxWidth()) {
            PiFlixArtwork(remotePathOrUrl = resolvedPosters[0], contentDescription = null, modifier = Modifier.weight(1f).fillMaxHeight())
            PiFlixArtwork(remotePathOrUrl = resolvedPosters[1], contentDescription = null, modifier = Modifier.weight(1f).fillMaxHeight())
          }
          Row(modifier = Modifier.weight(1f).fillMaxWidth()) {
            PiFlixArtwork(remotePathOrUrl = resolvedPosters[2], contentDescription = null, modifier = Modifier.weight(1f).fillMaxHeight())
            PiFlixArtwork(remotePathOrUrl = resolvedPosters[3], contentDescription = null, modifier = Modifier.weight(1f).fillMaxHeight())
          }
        }
      }
      resolvedPosters.size in 2..3 -> {
        val p0 = resolvedPosters[0]
        val p1 = resolvedPosters[1]
        val p2 = resolvedPosters[2]
        Column(modifier = Modifier.fillMaxSize()) {
          Row(modifier = Modifier.weight(1f).fillMaxWidth()) {
            PiFlixArtwork(remotePathOrUrl = p0, contentDescription = null, modifier = Modifier.weight(1f).fillMaxHeight())
            PiFlixArtwork(remotePathOrUrl = p1, contentDescription = null, modifier = Modifier.weight(1f).fillMaxHeight())
          }
          Row(modifier = Modifier.weight(1f).fillMaxWidth()) {
            PiFlixArtwork(remotePathOrUrl = p2, contentDescription = null, modifier = Modifier.weight(1f).fillMaxHeight())
            PiFlixArtwork(remotePathOrUrl = p0, contentDescription = null, modifier = Modifier.weight(1f).fillMaxHeight())
          }
        }
      }
      resolvedPosters.size == 1 -> {
        PiFlixArtwork(
          remotePathOrUrl = resolvedPosters[0],
          contentDescription = null,
          fallbackIcon = fallbackIcon,
          modifier = Modifier.fillMaxSize()
        )
      }
      else -> {
        Box(
          modifier = Modifier.fillMaxSize(),
          contentAlignment = Alignment.Center
        ) {
          Icon(
            imageVector = fallbackIcon,
            contentDescription = null,
            tint = MaterialTheme.colorScheme.primary.copy(alpha = 0.65f)
          )
        }
      }
    }
  }
}

@Composable
fun ImportPlaylistDialog(
  onDismiss: () -> Unit,
  onConfirm: (String) -> Unit
) {
  var urlText by rememberSaveable { mutableStateOf("") }

  AlertDialog(
    onDismissRequest = onDismiss,
    title = { Text("Import Playlist") },
    text = {
      Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Text(
          "Paste a Spotify or YouTube playlist link below. The server will automatically import and match its tracks.",
          style = MaterialTheme.typography.bodyMedium,
          color = MaterialTheme.colorScheme.onSurfaceVariant
        )
        OutlinedTextField(
          value = urlText,
          onValueChange = { urlText = it },
          label = { Text("Playlist URL") },
          placeholder = { Text("https://open.spotify.com/playlist/...") },
          singleLine = true,
          modifier = Modifier.fillMaxWidth()
        )
      }
    },
    confirmButton = {
      Button(
        onClick = { onConfirm(urlText) },
        enabled = urlText.isNotBlank()
      ) {
        Text("Import")
      }
    },
    dismissButton = {
      TextButton(onClick = onDismiss) { Text("Cancel") }
    }
  )
}
