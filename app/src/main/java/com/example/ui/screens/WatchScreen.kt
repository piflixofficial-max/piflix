package com.example.ui.screens

import androidx.compose.animation.AnimatedContent
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.GridItemSpan
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.items
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.CheckCircle
import androidx.compose.material.icons.rounded.CheckCircleOutline
import androidx.compose.material.icons.rounded.Download
import androidx.compose.material.icons.rounded.Groups
import androidx.compose.material.icons.rounded.Movie
import androidx.compose.material.icons.rounded.PlayArrow
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.FilterChip
import androidx.compose.material3.FilterChipDefaults
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import com.example.data.local.OfflineMediaEntity
import com.example.data.local.OfflineStatus
import com.example.data.remote.ContinueItemDto
import com.example.data.remote.MediaItemDto
import com.example.ui.components.DetailTopBar
import com.example.ui.components.PiFlixArtwork
import com.example.ui.components.StatusPillBadge
import com.example.ui.components.SwipeBackContainer
import com.example.ui.components.bidirectionalHorizontalSpec
import com.example.ui.components.rememberIsLowEndDevice

enum class WatchFilter(val label: String) {
  ALL("All"),
  MOVIES("Movies"),
  SERIES("Series")
}

@Composable
fun WatchTabContent(
  videoItems: List<MediaItemDto>,
  continueWatching: List<ContinueItemDto>,
  offlineMap: Map<String, OfflineMediaEntity>,
  isLoading: Boolean,
  onPlayVideo: (Int, String, Double, String?) -> Unit,
  onOpenSeries: (String) -> Unit,
  onDownloadVideo: (MediaItemDto) -> Unit,
  onStartWatchParty: (MediaItemDto) -> Unit,
  onOpenWatchPartyLobby: () -> Unit,
  onRescanLibrary: () -> Unit,
  bottomContentPadding: Dp
) {
  var filter by rememberSaveable { mutableStateOf(WatchFilter.ALL) }
  val lowEnd = rememberIsLowEndDevice()

  BoxWithConstraints(modifier = Modifier.fillMaxSize()) {
    val columns = when {
      maxWidth >= 840.dp -> 4
      maxWidth >= 600.dp -> 3
      else -> 2
    }

    Column(modifier = Modifier.fillMaxSize()) {
      LazyRow(
        contentPadding = PaddingValues(horizontal = 16.dp),
        horizontalArrangement = Arrangement.spacedBy(8.dp),
        modifier = Modifier.padding(top = 6.dp, bottom = 4.dp)
      ) {
        items(WatchFilter.entries, key = { it.name }) { item ->
          FilterChip(
            selected = filter == item,
            onClick = { filter = item },
            label = { Text(item.label) },
            colors = FilterChipDefaults.filterChipColors(
              selectedContainerColor = MaterialTheme.colorScheme.primary,
              selectedLabelColor = MaterialTheme.colorScheme.onPrimary
            ),
            modifier = Modifier.testTag("watch_filter_${item.name.lowercase()}")
          )
        }
        item {
          FilterChip(
            selected = false,
            onClick = onOpenWatchPartyLobby,
            leadingIcon = {
              Icon(Icons.Rounded.Groups, contentDescription = null, modifier = Modifier.size(18.dp))
            },
            label = { Text("Watch Party") },
            modifier = Modifier.testTag("watch_party_chip")
          )
        }
        item {
          FilterChip(
            selected = false,
            onClick = onRescanLibrary,
            leadingIcon = {
              Icon(Icons.Rounded.Refresh, contentDescription = null, modifier = Modifier.size(18.dp))
            },
            label = { Text("Rescan") },
            modifier = Modifier.testTag("rescan_library_chip")
          )
        }
      }

      AnimatedContent(
        targetState = filter,
        transitionSpec = {
          bidirectionalHorizontalSpec(forward = targetState.ordinal >= initialState.ordinal, lowEnd = lowEnd)
        },
        modifier = Modifier.weight(1f),
        label = "watch_filter_switch"
      ) { activeFilter ->
        val filtered = remember(videoItems, activeFilter) {
          when (activeFilter) {
            WatchFilter.ALL -> videoItems
            WatchFilter.MOVIES -> videoItems.filter { !it.isSeries }
            WatchFilter.SERIES -> videoItems.filter { it.isSeries }
          }
        }

        LazyVerticalGrid(
          columns = GridCells.Fixed(columns),
          contentPadding = PaddingValues(start = 16.dp, end = 16.dp, top = 6.dp, bottom = bottomContentPadding),
          horizontalArrangement = Arrangement.spacedBy(12.dp),
          verticalArrangement = Arrangement.spacedBy(14.dp),
          modifier = Modifier
            .fillMaxSize()
            .testTag("watch_tab_grid")
        ) {
          if (activeFilter == WatchFilter.ALL && continueWatching.isNotEmpty()) {
            item(span = { GridItemSpan(maxLineSpan) }) {
              Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(
                  text = "Continue Watching",
                  style = MaterialTheme.typography.headlineMedium,
                  color = MaterialTheme.colorScheme.onBackground
                )
                LazyRow(
                  horizontalArrangement = Arrangement.spacedBy(12.dp)
                ) {
                  items(continueWatching, key = { it.id }) { cw ->
                    ContinueWatchingCard(
                      item = cw,
                      onClick = {
                        onPlayVideo(cw.id, cw.title, 0.0, null)
                      }
                    )
                  }
                }
              }
            }
          }

          item(span = { GridItemSpan(maxLineSpan) }) {
            Row(
              modifier = Modifier
                .fillMaxWidth()
                .padding(top = 4.dp),
              horizontalArrangement = Arrangement.SpaceBetween,
              verticalAlignment = Alignment.Bottom
            ) {
              Text(
                text = when (activeFilter) {
                  WatchFilter.ALL -> "Movies & Series"
                  WatchFilter.MOVIES -> "Movies"
                  WatchFilter.SERIES -> "Web Series"
                },
                style = MaterialTheme.typography.headlineMedium,
                color = MaterialTheme.colorScheme.onBackground
              )
              Text(
                text = "${filtered.size} titles",
                style = MaterialTheme.typography.labelMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant
              )
            }
          }

          if (isLoading && filtered.isEmpty()) {
            item(span = { GridItemSpan(maxLineSpan) }) {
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

          items(filtered, key = { "${it.id}_${it.showTitle.orEmpty()}" }) { item ->
            val offline = offlineMap["video_${item.id}"]
            VideoPosterCard(
              item = item,
              offlineStatus = offline?.status,
              onClick = {
                if (item.isSeries && !item.showTitle.isNullOrBlank()) {
                  onOpenSeries(item.showTitle)
                } else {
                  onPlayVideo(item.id, item.title, 0.0, null)
                }
              },
              onDownload = { onDownloadVideo(item) },
              onStartWatchParty = { onStartWatchParty(item) }
            )
          }
        }
      }
    }
  }
}

@Composable
private fun ContinueWatchingCard(
  item: ContinueItemDto,
  onClick: () -> Unit
) {
  Surface(
    shape = RoundedCornerShape(20.dp),
    color = MaterialTheme.colorScheme.surface,
    border = BorderStroke(1.dp, MaterialTheme.colorScheme.outlineVariant),
    modifier = Modifier
      .width(232.dp)
      .clip(RoundedCornerShape(20.dp))
      .clickable(onClick = onClick)
      .testTag("continue_card_${item.id}")
  ) {
    Column {
      Box(
        modifier = Modifier
          .fillMaxWidth()
          .height(126.dp)
      ) {
        PiFlixArtwork(
          remotePathOrUrl = item.poster ?: "/api/poster/${item.id}?w=420",
          contentDescription = item.title,
          fallbackIcon = Icons.Rounded.Movie,
          modifier = Modifier.fillMaxSize()
        )
        Box(
          modifier = Modifier
            .fillMaxSize()
            .background(
              Brush.verticalGradient(
                listOf(Color.Transparent, Color.Black.copy(alpha = 0.72f))
              )
            )
        )
        if (!item.isAvailable) {
          StatusPillBadge(
            text = "UNAVAILABLE",
            containerColor = MaterialTheme.colorScheme.error,
            contentColor = MaterialTheme.colorScheme.onError,
            modifier = Modifier
              .align(Alignment.TopEnd)
              .padding(8.dp)
          )
        }
        if (item.isNext) {
          StatusPillBadge(
            text = "UP NEXT",
            containerColor = MaterialTheme.colorScheme.primary,
            contentColor = MaterialTheme.colorScheme.onPrimary,
            modifier = Modifier
              .align(Alignment.TopStart)
              .padding(8.dp)
          )
        }
        Surface(
          shape = CircleShape,
          color = MaterialTheme.colorScheme.primary,
          modifier = Modifier
            .align(Alignment.Center)
            .size(44.dp)
        ) {
          Box(contentAlignment = Alignment.Center) {
            Icon(
              imageVector = Icons.Rounded.PlayArrow,
              contentDescription = "Resume",
              tint = MaterialTheme.colorScheme.onPrimary
            )
          }
        }
        if (!item.label.isNullOrBlank()) {
          Text(
            text = item.label,
            style = MaterialTheme.typography.labelMedium,
            color = Color.White,
            modifier = Modifier
              .align(Alignment.BottomStart)
              .padding(10.dp)
          )
        }
      }
      LinearProgressIndicator(
        progress = { (item.pct / 100f).coerceIn(0.03f, 1f) },
        modifier = Modifier
          .fillMaxWidth()
          .height(3.dp),
        color = MaterialTheme.colorScheme.primary
      )
      Text(
        text = item.title,
        style = MaterialTheme.typography.titleMedium,
        maxLines = 1,
        overflow = TextOverflow.Ellipsis,
        modifier = Modifier.padding(horizontal = 12.dp, vertical = 10.dp)
      )
    }
  }
}

@Composable
private fun VideoPosterCard(
  item: MediaItemDto,
  offlineStatus: String?,
  onClick: () -> Unit,
  onDownload: () -> Unit,
  onStartWatchParty: () -> Unit
) {
  Surface(
    shape = RoundedCornerShape(20.dp),
    color = MaterialTheme.colorScheme.surface,
    border = BorderStroke(1.dp, MaterialTheme.colorScheme.outlineVariant),
    modifier = Modifier
      .fillMaxWidth()
      .clip(RoundedCornerShape(20.dp))
      .clickable(onClick = onClick)
      .testTag("video_card_${item.id}")
  ) {
    Column {
      Box(
        modifier = Modifier
          .fillMaxWidth()
          .aspectRatio(0.68f)
      ) {
        PiFlixArtwork(
          remotePathOrUrl = item.poster ?: "/api/poster/${item.id}?w=420",
          contentDescription = item.title,
          fallbackIcon = Icons.Rounded.Movie,
          modifier = Modifier.fillMaxSize()
        )
        Box(
          modifier = Modifier
            .fillMaxSize()
            .background(
              Brush.verticalGradient(
                listOf(Color.Transparent, Color.Transparent, Color.Black.copy(alpha = 0.78f))
              )
            )
        )
        if (!item.year.isNullOrBlank()) {
          StatusPillBadge(
            text = item.year,
            containerColor = MaterialTheme.colorScheme.surface.copy(alpha = 0.9f),
            contentColor = MaterialTheme.colorScheme.onSurface,
            modifier = Modifier
              .align(Alignment.TopStart)
              .padding(8.dp)
          )
        }
        if (offlineStatus == OfflineStatus.COMPLETED) {
          Surface(
            shape = CircleShape,
            color = MaterialTheme.colorScheme.tertiary,
            modifier = Modifier
              .align(Alignment.TopEnd)
              .padding(8.dp)
              .size(26.dp)
          ) {
            Box(contentAlignment = Alignment.Center) {
              Icon(
                imageVector = Icons.Rounded.CheckCircle,
                contentDescription = "Offline available",
                tint = Color.White,
                modifier = Modifier.size(16.dp)
              )
            }
          }
        }
        if (!item.isAvailable) {
          StatusPillBadge(
            text = "UNAVAILABLE",
            containerColor = MaterialTheme.colorScheme.error,
            contentColor = MaterialTheme.colorScheme.onError,
            modifier = Modifier
              .align(Alignment.TopEnd)
              .padding(8.dp)
          )
        }
        Column(
          modifier = Modifier
            .align(Alignment.BottomStart)
            .padding(10.dp)
        ) {
          Text(
            text = item.title,
            style = MaterialTheme.typography.titleMedium,
            fontWeight = FontWeight.Bold,
            color = Color.White,
            maxLines = 2,
            overflow = TextOverflow.Ellipsis
          )
        }
      }

      if (!item.isSeries) {
        Row(
          modifier = Modifier
            .fillMaxWidth()
            .padding(horizontal = 6.dp, vertical = 2.dp),
          horizontalArrangement = Arrangement.SpaceBetween,
          verticalAlignment = Alignment.CenterVertically
        ) {
          IconButton(onClick = onStartWatchParty, modifier = Modifier.size(40.dp)) {
            Icon(
              imageVector = Icons.Rounded.Groups,
              contentDescription = "Start Watch Party",
              tint = MaterialTheme.colorScheme.primary,
              modifier = Modifier.size(18.dp)
            )
          }
          IconButton(
            onClick = onDownload,
            enabled = offlineStatus != OfflineStatus.COMPLETED && offlineStatus != OfflineStatus.DOWNLOADING,
            modifier = Modifier.size(40.dp)
          ) {
            Icon(
              imageVector = if (offlineStatus == OfflineStatus.COMPLETED) Icons.Rounded.CheckCircle else Icons.Rounded.Download,
              contentDescription = "Download movie",
              tint = if (offlineStatus == OfflineStatus.COMPLETED) MaterialTheme.colorScheme.tertiary else MaterialTheme.colorScheme.onSurfaceVariant,
              modifier = Modifier.size(18.dp)
            )
          }
        }
      }
    }
  }
}

@Composable
fun SeriesDetailOverlay(
  showTitle: String,
  episodes: List<MediaItemDto>,
  offlineMap: Map<String, OfflineMediaEntity>,
  onPlayEpisode: (MediaItemDto) -> Unit,
  onMarkWatched: (Int, Boolean) -> Unit,
  onMarkSeasonWatched: (Int?, Boolean) -> Unit,
  onDownloadEpisode: (MediaItemDto) -> Unit,
  onStartWatchParty: (MediaItemDto) -> Unit,
  onBack: () -> Unit
) {
  val seasons = remember(episodes) {
    episodes.map { it.seasonNum ?: 1 }.distinct().sorted()
  }
  var selectedSeason by rememberSaveable(showTitle) { mutableIntStateOf(1) }
  val activeSeason = if (selectedSeason in seasons) selectedSeason else seasons.firstOrNull() ?: 1
  val seasonEpisodes = remember(episodes, activeSeason) {
    episodes.filter { (it.seasonNum ?: 1) == activeSeason }
  }
  val allWatched = seasonEpisodes.isNotEmpty() && seasonEpisodes.all { it.watched }

  SwipeBackContainer(onBack = onBack) {
    Column(
      modifier = Modifier
        .fillMaxSize()
        .navigationBarsPadding()
    ) {
      DetailTopBar(
        title = showTitle,
        subtitle = "${episodes.size} episodes",
        onBack = onBack,
        trailing = {
          if (seasonEpisodes.isNotEmpty()) {
            TextButton(
              onClick = { onMarkSeasonWatched(activeSeason, !allWatched) }
            ) {
              Text(if (allWatched) "Unmark S$activeSeason" else "Mark S$activeSeason")
            }
          }
        }
      )

      if (seasons.size > 1) {
        LazyRow(
          contentPadding = PaddingValues(horizontal = 16.dp, vertical = 6.dp),
          horizontalArrangement = Arrangement.spacedBy(8.dp)
        ) {
          items(seasons) { s ->
            FilterChip(
              selected = activeSeason == s,
              onClick = { selectedSeason = s },
              label = { Text("Season $s") },
              colors = FilterChipDefaults.filterChipColors(
                selectedContainerColor = MaterialTheme.colorScheme.primary,
                selectedLabelColor = MaterialTheme.colorScheme.onPrimary
              )
            )
          }
        }
      }

      if (episodes.isEmpty()) {
        Box(modifier = Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
          CircularProgressIndicator()
        }
      } else {
        val lowEnd = rememberIsLowEndDevice()
        AnimatedContent(
          targetState = activeSeason,
          transitionSpec = {
            bidirectionalHorizontalSpec(forward = targetState >= initialState, lowEnd = lowEnd)
          },
          modifier = Modifier.weight(1f),
          label = "series_season_switch"
        ) { shownSeason ->
          val shownEpisodes = remember(episodes, shownSeason) {
            episodes.filter { (it.seasonNum ?: 1) == shownSeason }
          }
          LazyColumn(
            modifier = Modifier.fillMaxSize(),
            contentPadding = PaddingValues(horizontal = 16.dp, vertical = 8.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp)
          ) {
            items(shownEpisodes, key = { it.id }) { ep ->
              val offline = offlineMap["video_${ep.id}"]
              Surface(
                shape = RoundedCornerShape(18.dp),
                color = MaterialTheme.colorScheme.surface,
                border = BorderStroke(
                  1.dp,
                  if (ep.isNext) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.outlineVariant
                ),
                modifier = Modifier
                  .fillMaxWidth()
                  .clip(RoundedCornerShape(18.dp))
                  .clickable { onPlayEpisode(ep) }
                  .testTag("episode_row_${ep.id}")
              ) {
                Column {
                  Row(
                    modifier = Modifier.padding(10.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(12.dp)
                  ) {
                    Box(
                      modifier = Modifier
                        .width(98.dp)
                        .height(62.dp)
                        .clip(RoundedCornerShape(12.dp))
                    ) {
                      PiFlixArtwork(
                        remotePathOrUrl = ep.poster ?: "/api/poster/${ep.id}?w=320",
                        contentDescription = ep.title,
                        fallbackIcon = Icons.Rounded.Movie,
                        modifier = Modifier.fillMaxSize()
                      )
                      Surface(
                        shape = CircleShape,
                        color = Color.Black.copy(alpha = 0.6f),
                        modifier = Modifier
                          .align(Alignment.Center)
                          .size(30.dp)
                      ) {
                        Box(contentAlignment = Alignment.Center) {
                          Icon(Icons.Rounded.PlayArrow, contentDescription = null, tint = Color.White, modifier = Modifier.size(18.dp))
                        }
                      }
                    }

                    Column(modifier = Modifier.weight(1f)) {
                      Row(
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(6.dp)
                      ) {
                        Text(
                          text = "S%02dE%02d".format(ep.seasonNum ?: 1, ep.episodeNum ?: 0),
                          style = MaterialTheme.typography.labelMedium,
                          color = MaterialTheme.colorScheme.primary
                        )
                        if (ep.isNext) {
                          StatusPillBadge(text = "UP NEXT")
                        }
                      }
                      Text(
                        text = ep.title,
                        style = MaterialTheme.typography.titleMedium,
                        maxLines = 2,
                        overflow = TextOverflow.Ellipsis
                      )
                    }

                    IconButton(
                      onClick = { onMarkWatched(ep.id, !ep.watched) },
                      modifier = Modifier.size(40.dp)
                    ) {
                      Icon(
                        imageVector = if (ep.watched) Icons.Rounded.CheckCircle else Icons.Rounded.CheckCircleOutline,
                        contentDescription = "Mark watched",
                        tint = if (ep.watched) MaterialTheme.colorScheme.tertiary else MaterialTheme.colorScheme.onSurfaceVariant
                      )
                    }

                    IconButton(
                      onClick = { onStartWatchParty(ep) },
                      modifier = Modifier.size(40.dp)
                    ) {
                      Icon(Icons.Rounded.Groups, contentDescription = "Watch party")
                    }

                    IconButton(
                      onClick = { onDownloadEpisode(ep) },
                      enabled = offline?.status != OfflineStatus.COMPLETED && offline?.status != OfflineStatus.DOWNLOADING,
                      modifier = Modifier.size(40.dp)
                    ) {
                      Icon(
                        imageVector = if (offline?.status == OfflineStatus.COMPLETED) Icons.Rounded.CheckCircle else Icons.Rounded.Download,
                        contentDescription = "Download episode",
                        tint = if (offline?.status == OfflineStatus.COMPLETED) MaterialTheme.colorScheme.tertiary else MaterialTheme.colorScheme.onSurfaceVariant
                      )
                    }
                  }
                  if (ep.pct > 0) {
                    LinearProgressIndicator(
                      progress = { (ep.pct / 100f).coerceIn(0f, 1f) },
                      modifier = Modifier
                        .fillMaxWidth()
                        .height(3.dp),
                      color = MaterialTheme.colorScheme.primary
                    )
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
