package com.example.ui.screens

import androidx.compose.animation.AnimatedContent
import androidx.compose.foundation.BorderStroke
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
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.Logout
import androidx.compose.material.icons.automirrored.rounded.Send
import androidx.compose.material.icons.rounded.AutoStories
import androidx.compose.material.icons.rounded.BarChart
import androidx.compose.material.icons.rounded.CloudDone
import androidx.compose.material.icons.rounded.DarkMode
import androidx.compose.material.icons.rounded.Delete
import androidx.compose.material.icons.rounded.Dns
import androidx.compose.material.icons.rounded.Equalizer
import androidx.compose.material.icons.rounded.Groups
import androidx.compose.material.icons.rounded.LightMode
import androidx.compose.material.icons.rounded.Movie
import androidx.compose.material.icons.rounded.MusicNote
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material.icons.rounded.SettingsBrightness
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.FilterChip
import androidx.compose.material3.FilterChipDefaults
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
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
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.example.data.local.OfflineMediaEntity
import com.example.data.local.OfflineStatus
import com.example.data.preferences.ServerProfile
import com.example.data.preferences.SessionState
import com.example.data.preferences.ThemeMode
import com.example.data.remote.BookDto
import com.example.data.remote.MediaItemDto
import com.example.data.remote.StatsResponseDto
import com.example.data.remote.WatchPartyStateDto
import com.example.ui.components.DetailTopBar
import com.example.ui.components.PiFlixArtwork
import com.example.ui.components.PiFlixWordmark
import com.example.ui.components.StatusPillBadge
import com.example.ui.components.SwipeBackContainer
import com.example.ui.components.bidirectionalHorizontalSpec
import com.example.ui.components.defaultFallbackIconFor
import com.example.ui.components.formatFileSize
import com.example.ui.components.rememberIsLowEndDevice

enum class OfflineFilter(val label: String, val type: String?) {
  ALL("All", null),
  AUDIO("Music", "audio"),
  VIDEO("Movies", "video"),
  BOOK("Books", "book")
}

@Composable
fun OfflineTabContent(
  offlineItems: List<OfflineMediaEntity>,
  onOpenItem: (OfflineMediaEntity) -> Unit,
  onRetry: (OfflineMediaEntity) -> Unit,
  onDelete: (String) -> Unit,
  bottomContentPadding: Dp
) {
  var filter by rememberSaveable { mutableStateOf(OfflineFilter.ALL) }
  val lowEnd = rememberIsLowEndDevice()
  val totalBytes = remember(offlineItems) {
    offlineItems.filter { it.status == OfflineStatus.COMPLETED }.sumOf { it.fileSizeBytes }
  }

  Column(modifier = Modifier.fillMaxSize()) {
    Column(
      modifier = Modifier
        .fillMaxWidth()
        .padding(start = 16.dp, end = 16.dp, top = 8.dp),
      verticalArrangement = Arrangement.spacedBy(10.dp)
    ) {
      Surface(
        shape = RoundedCornerShape(22.dp),
        color = MaterialTheme.colorScheme.primaryContainer.copy(alpha = 0.7f),
        border = BorderStroke(1.dp, MaterialTheme.colorScheme.primary.copy(alpha = 0.25f))
      ) {
        Row(
          modifier = Modifier
            .fillMaxWidth()
            .padding(16.dp),
          verticalAlignment = Alignment.CenterVertically,
          horizontalArrangement = Arrangement.spacedBy(12.dp)
        ) {
          Icon(
            imageVector = Icons.Rounded.CloudDone,
            contentDescription = null,
            tint = MaterialTheme.colorScheme.primary,
            modifier = Modifier.size(32.dp)
          )
          Column(modifier = Modifier.weight(1f)) {
            Text(
              text = "Offline Vault",
              style = MaterialTheme.typography.titleLarge,
              color = MaterialTheme.colorScheme.onPrimaryContainer
            )
            Text(
              text = "${offlineItems.count { it.status == OfflineStatus.COMPLETED }} saved • ${formatFileSize(totalBytes)} used",
              style = MaterialTheme.typography.bodyMedium,
              color = MaterialTheme.colorScheme.onPrimaryContainer.copy(alpha = 0.85f)
            )
          }
        }
      }

      LazyRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        items(OfflineFilter.entries, key = { it.name }) { f ->
          FilterChip(
            selected = filter == f,
            onClick = { filter = f },
            label = { Text(f.label) },
            colors = FilterChipDefaults.filterChipColors(
              selectedContainerColor = MaterialTheme.colorScheme.primary,
              selectedLabelColor = MaterialTheme.colorScheme.onPrimary
            )
          )
        }
      }
    }

    AnimatedContent(
      targetState = filter,
      transitionSpec = {
        bidirectionalHorizontalSpec(
          forward = targetState.ordinal >= initialState.ordinal,
          lowEnd = lowEnd
        )
      },
      modifier = Modifier
        .weight(1f)
        .fillMaxWidth(),
      label = "offline_filter_transition"
    ) { activeFilter ->
      val filtered = remember(offlineItems, activeFilter) {
        activeFilter.type?.let { t -> offlineItems.filter { it.mediaType == t } } ?: offlineItems
      }

      LazyColumn(
        modifier = Modifier
          .fillMaxSize()
          .testTag("offline_tab_list"),
        contentPadding = PaddingValues(start = 16.dp, end = 16.dp, top = 8.dp, bottom = bottomContentPadding),
        verticalArrangement = Arrangement.spacedBy(10.dp)
      ) {
        if (filtered.isEmpty()) {
          item {
            Surface(
              shape = RoundedCornerShape(20.dp),
              color = MaterialTheme.colorScheme.surface,
              border = BorderStroke(1.dp, MaterialTheme.colorScheme.outlineVariant)
            ) {
              Column(
                modifier = Modifier
                  .fillMaxWidth()
                  .padding(24.dp),
                horizontalAlignment = Alignment.CenterHorizontally,
                verticalArrangement = Arrangement.spacedBy(6.dp)
              ) {
                Text("Nothing saved offline yet", style = MaterialTheme.typography.titleLarge)
                Text(
                  text = "Tap the download icon on any song, movie, episode, or book to save it for flights and Android Auto.",
                  style = MaterialTheme.typography.bodyMedium,
                  color = MaterialTheme.colorScheme.onSurfaceVariant
                )
              }
            }
          }
        }

        items(filtered, key = { it.localKey }) { item ->
          Surface(
            shape = RoundedCornerShape(18.dp),
            color = MaterialTheme.colorScheme.surface,
            border = BorderStroke(1.dp, MaterialTheme.colorScheme.outlineVariant),
            modifier = Modifier
              .fillMaxWidth()
              .clip(RoundedCornerShape(18.dp))
              .clickable(enabled = item.status == OfflineStatus.COMPLETED) { onOpenItem(item) }
              .testTag("offline_item_${item.localKey}")
          ) {
            Column {
              Row(
                modifier = Modifier.padding(10.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(12.dp)
              ) {
                PiFlixArtwork(
                  remotePathOrUrl = null,
                  localFilePath = item.localCoverPath,
                  contentDescription = item.title,
                  fallbackIcon = defaultFallbackIconFor(item.mediaType),
                  modifier = Modifier
                    .size(54.dp)
                    .clip(RoundedCornerShape(12.dp))
                )

                Column(modifier = Modifier.weight(1f)) {
                  Text(
                    text = item.title,
                    style = MaterialTheme.typography.titleMedium,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis
                  )
                  Text(
                    text = when (item.status) {
                      OfflineStatus.COMPLETED -> "${item.mediaType.uppercase()} • ${formatFileSize(item.fileSizeBytes)}"
                      OfflineStatus.DOWNLOADING -> "Downloading ${item.progressPercent}%"
                      OfflineStatus.FAILED -> item.errorMessage ?: "Download failed"
                      else -> "Queued..."
                    },
                    style = MaterialTheme.typography.bodyMedium,
                    color = if (item.status == OfflineStatus.FAILED) MaterialTheme.colorScheme.primary
                    else MaterialTheme.colorScheme.onSurfaceVariant,
                    maxLines = 1
                  )
                }

                if (item.status == OfflineStatus.FAILED) {
                  IconButton(onClick = { onRetry(item) }) {
                    Icon(Icons.Rounded.Refresh, contentDescription = "Retry download")
                  }
                }
                IconButton(onClick = { onDelete(item.localKey) }) {
                  Icon(Icons.Rounded.Delete, contentDescription = "Remove offline")
                }
              }

              if (item.status == OfflineStatus.DOWNLOADING || item.status == OfflineStatus.QUEUED) {
                LinearProgressIndicator(
                  progress = { (item.progressPercent / 100f).coerceIn(0.05f, 1f) },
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

@Composable
fun StatsOverlay(
  period: String,
  stats: StatsResponseDto?,
  onChangePeriod: (String) -> Unit,
  onBack: () -> Unit
) {
  val lowEnd = rememberIsLowEndDevice()
  val periodKeys = remember { listOf("month", "year", "all") }

  SwipeBackContainer(onBack = onBack) {
    Column(
      modifier = Modifier
        .fillMaxSize()
        .navigationBarsPadding()
        .testTag("stats_screen")
    ) {
      DetailTopBar(title = "Listening Stats", subtitle = "Your Pi Flix music activity", onBack = onBack)

      Row(
        modifier = Modifier.padding(horizontal = 16.dp, vertical = 6.dp),
        horizontalArrangement = Arrangement.spacedBy(8.dp)
      ) {
        listOf("month" to "30 Days", "year" to "1 Year", "all" to "All Time").forEach { (key, label) ->
          FilterChip(
            selected = period == key,
            onClick = { onChangePeriod(key) },
            label = { Text(label) },
            colors = FilterChipDefaults.filterChipColors(
              selectedContainerColor = MaterialTheme.colorScheme.primary,
              selectedLabelColor = MaterialTheme.colorScheme.onPrimary
            )
          )
        }
      }

      AnimatedContent(
        targetState = period,
        transitionSpec = {
          val forward = periodKeys.indexOf(targetState) >= periodKeys.indexOf(initialState)
          bidirectionalHorizontalSpec(forward = forward, lowEnd = lowEnd)
        },
        modifier = Modifier
          .weight(1f)
          .fillMaxWidth(),
        label = "stats_period_transition"
      ) { _ ->
        if (stats == null) {
          Box(modifier = Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
            CircularProgressIndicator()
          }
        } else {
          LazyColumn(
            modifier = Modifier.fillMaxSize(),
            contentPadding = PaddingValues(16.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp)
          ) {
            item {
              Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(10.dp)
              ) {
                StatMetricCard("Plays", stats.totalPlays.toString(), Modifier.weight(1f))
                StatMetricCard("Songs", stats.uniqueSongs.toString(), Modifier.weight(1f))
                StatMetricCard("Minutes", stats.minutes.toString(), Modifier.weight(1f))
              }
            }

            item {
              Text("Top Songs", style = MaterialTheme.typography.headlineMedium, modifier = Modifier.padding(top = 6.dp))
            }
            items(stats.songs, key = { "song_${it.id}" }) { s ->
              Surface(
                shape = RoundedCornerShape(16.dp),
                color = MaterialTheme.colorScheme.surface,
                border = BorderStroke(1.dp, MaterialTheme.colorScheme.outlineVariant)
              ) {
                Row(
                  modifier = Modifier
                    .fillMaxWidth()
                    .padding(12.dp),
                  horizontalArrangement = Arrangement.SpaceBetween,
                  verticalAlignment = Alignment.CenterVertically
                ) {
                  Column(modifier = Modifier.weight(1f)) {
                    Text(s.title, style = MaterialTheme.typography.titleMedium, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    Text(s.artist ?: "Unknown", style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
                  }
                  StatusPillBadge(text = "${s.plays} plays")
                }
              }
            }

            item {
              Text("Top Artists", style = MaterialTheme.typography.headlineMedium, modifier = Modifier.padding(top = 6.dp))
            }
            items(stats.artists, key = { "artist_${it.artist}" }) { a ->
              Surface(
                shape = RoundedCornerShape(16.dp),
                color = MaterialTheme.colorScheme.surface,
                border = BorderStroke(1.dp, MaterialTheme.colorScheme.outlineVariant)
              ) {
                Row(
                  modifier = Modifier
                    .fillMaxWidth()
                    .padding(12.dp),
                  horizontalArrangement = Arrangement.SpaceBetween,
                  verticalAlignment = Alignment.CenterVertically
                ) {
                  Column(modifier = Modifier.weight(1f)) {
                    Text(a.artist.ifBlank { "Unknown" }, style = MaterialTheme.typography.titleMedium)
                    Text("${a.songs} tracks", style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
                  }
                  StatusPillBadge(text = "${a.plays} plays")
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
private fun StatMetricCard(label: String, value: String, modifier: Modifier = Modifier) {
  Surface(
    shape = RoundedCornerShape(18.dp),
    color = MaterialTheme.colorScheme.surface,
    border = BorderStroke(1.dp, MaterialTheme.colorScheme.outlineVariant),
    modifier = modifier
  ) {
    Column(
      modifier = Modifier.padding(14.dp),
      horizontalAlignment = Alignment.CenterHorizontally
    ) {
      Text(value, style = MaterialTheme.typography.displaySmall, color = MaterialTheme.colorScheme.primary)
      Text(label, style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
    }
  }
}

@Composable
fun WatchPartyLobbyOverlay(
  activeParty: WatchPartyStateDto?,
  partyError: String?,
  recentVideos: List<MediaItemDto>,
  recentSongs: List<MediaItemDto>,
  onJoinParty: (String) -> Unit,
  onCreateParty: (Int, String, String) -> Unit,
  onSendChat: (String) -> Unit,
  onLeaveParty: () -> Unit,
  onBack: () -> Unit
) {
  var roomCode by rememberSaveable { mutableStateOf("") }
  var chatDraft by rememberSaveable { mutableStateOf("") }
  val lowEnd = rememberIsLowEndDevice()

  SwipeBackContainer(onBack = onBack) {
    Column(
      modifier = Modifier
        .fillMaxSize()
        .navigationBarsPadding()
        .imePadding()
        .testTag("watch_party_lobby")
    ) {
      DetailTopBar(
        title = "Watch Party",
        subtitle = if (activeParty != null) "Room ${activeParty.code}" else "Watch or listen in sync",
        onBack = onBack
      )

      AnimatedContent(
        targetState = activeParty,
        contentKey = { it != null },
        transitionSpec = {
          bidirectionalHorizontalSpec(forward = targetState != null, lowEnd = lowEnd)
        },
        modifier = Modifier
          .weight(1f)
          .fillMaxWidth(),
        label = "watch_party_room_transition"
      ) { party ->
        if (party != null) {
          Column(
            modifier = Modifier
              .fillMaxSize()
              .padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp)
          ) {
            Surface(
              shape = RoundedCornerShape(20.dp),
              color = MaterialTheme.colorScheme.primaryContainer
            ) {
              Row(
                modifier = Modifier
                  .fillMaxWidth()
                  .padding(16.dp),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
              ) {
                Column {
                  Text("Room Code: ${party.code}", style = MaterialTheme.typography.headlineMedium)
                  Text(
                    text = "${party.members.size} connected • Host: ${party.hostName.orEmpty()}",
                    style = MaterialTheme.typography.bodyMedium
                  )
                }
                OutlinedButton(onClick = onLeaveParty) {
                  Text("Leave")
                }
              }
            }

            LazyColumn(
              modifier = Modifier
                .weight(1f)
                .fillMaxWidth(),
              verticalArrangement = Arrangement.spacedBy(8.dp)
            ) {
              items(party.chat, key = { it.id }) { msg ->
                Surface(
                  shape = RoundedCornerShape(14.dp),
                  color = MaterialTheme.colorScheme.surface
                ) {
                  Column(modifier = Modifier.padding(horizontal = 12.dp, vertical = 8.dp)) {
                    if (msg.user != "SYS") {
                      Text(
                        msg.user,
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
              horizontalArrangement = Arrangement.spacedBy(8.dp)
            ) {
              OutlinedTextField(
                value = chatDraft,
                onValueChange = { chatDraft = it },
                placeholder = { Text("Chat with party...") },
                singleLine = true,
                modifier = Modifier.weight(1f)
              )
              IconButton(
                onClick = {
                  if (chatDraft.isNotBlank()) {
                    onSendChat(chatDraft)
                    chatDraft = ""
                  }
                }
              ) {
                Icon(Icons.AutoMirrored.Rounded.Send, contentDescription = "Send message")
              }
            }
          }
        } else {
          LazyColumn(
            modifier = Modifier.fillMaxSize(),
            contentPadding = PaddingValues(16.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp)
          ) {
            item {
              Surface(
                shape = RoundedCornerShape(22.dp),
                color = MaterialTheme.colorScheme.surface,
                border = BorderStroke(1.dp, MaterialTheme.colorScheme.outlineVariant)
              ) {
                Column(
                  modifier = Modifier.padding(16.dp),
                  verticalArrangement = Arrangement.spacedBy(10.dp)
                ) {
                  Text("Join a Room", style = MaterialTheme.typography.titleLarge)
                  OutlinedTextField(
                    value = roomCode,
                    onValueChange = { roomCode = it.uppercase().take(6) },
                    label = { Text("6-Character Room Code") },
                    placeholder = { Text("e.g. X7K9M2") },
                    singleLine = true,
                    modifier = Modifier
                      .fillMaxWidth()
                      .testTag("party_code_input")
                  )
                  if (!partyError.isNullOrBlank()) {
                    Text(partyError, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.primary)
                  }
                  Button(
                    onClick = { onJoinParty(roomCode) },
                    modifier = Modifier
                      .fillMaxWidth()
                      .testTag("join_party_button")
                  ) {
                    Text("Join Watch Party")
                  }
                }
              }
            }

            if (recentVideos.isNotEmpty()) {
              item { Text("Host a Video Watch Party", style = MaterialTheme.typography.titleLarge) }
              items(recentVideos.take(6), key = { "wp_v_${it.id}" }) { vid ->
                Surface(
                  shape = RoundedCornerShape(16.dp),
                  color = MaterialTheme.colorScheme.surface,
                  border = BorderStroke(1.dp, MaterialTheme.colorScheme.outlineVariant),
                  modifier = Modifier
                    .fillMaxWidth()
                    .clip(RoundedCornerShape(16.dp))
                    .clickable { onCreateParty(vid.id, vid.title, "video") }
                ) {
                  Row(
                    modifier = Modifier.padding(12.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(10.dp)
                  ) {
                    Icon(Icons.Rounded.Movie, contentDescription = null, tint = MaterialTheme.colorScheme.primary)
                    Text(vid.title, style = MaterialTheme.typography.titleMedium, modifier = Modifier.weight(1f), maxLines = 1, overflow = TextOverflow.Ellipsis)
                    StatusPillBadge(text = "Host")
                  }
                }
              }
            }

            if (recentSongs.isNotEmpty()) {
              item { Text("Host a Music Listening Party", style = MaterialTheme.typography.titleLarge) }
              items(recentSongs.take(6), key = { "wp_a_${it.id}" }) { song ->
                Surface(
                  shape = RoundedCornerShape(16.dp),
                  color = MaterialTheme.colorScheme.surface,
                  border = BorderStroke(1.dp, MaterialTheme.colorScheme.outlineVariant),
                  modifier = Modifier
                    .fillMaxWidth()
                    .clip(RoundedCornerShape(16.dp))
                    .clickable { onCreateParty(song.id, song.title, "audio") }
                ) {
                  Row(
                    modifier = Modifier.padding(12.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(10.dp)
                  ) {
                    Icon(Icons.Rounded.MusicNote, contentDescription = null, tint = MaterialTheme.colorScheme.primary)
                    Column(modifier = Modifier.weight(1f)) {
                      Text(song.title, style = MaterialTheme.typography.titleMedium, maxLines = 1, overflow = TextOverflow.Ellipsis)
                      Text(song.artist ?: "Unknown", style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    }
                    StatusPillBadge(text = "Host")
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
fun PiFlixDrawerContent(
  session: SessionState,
  onSwitchServer: (ServerProfile) -> Unit,
  onSetThemeMode: (ThemeMode) -> Unit,
  onSetNormalizeVolume: (Boolean) -> Unit,
  onOpenStats: () -> Unit,
  onOpenWatchParty: () -> Unit,
  onRefreshLibrary: () -> Unit,
  onSignOut: () -> Unit
) {
  Column(
    modifier = Modifier
      .fillMaxSize()
      .verticalScroll(rememberScrollState())
      .padding(horizontal = 18.dp, vertical = 20.dp)
      .testTag("push_over_drawer_content"),
    verticalArrangement = Arrangement.spacedBy(14.dp)
  ) {
    PiFlixWordmark(fontSize = 30.sp, showBadge = true)

    Surface(
      shape = RoundedCornerShape(18.dp),
      color = MaterialTheme.colorScheme.surface,
      border = BorderStroke(1.dp, MaterialTheme.colorScheme.outlineVariant)
    ) {
      Column(modifier = Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Text(
          text = "@${session.username.ifBlank { "Member" }}",
          style = MaterialTheme.typography.titleMedium,
          fontWeight = FontWeight.Bold
        )
        Text(
          text = session.baseUrl,
          style = MaterialTheme.typography.bodyMedium,
          color = MaterialTheme.colorScheme.onSurfaceVariant,
          maxLines = 1,
          overflow = TextOverflow.Ellipsis
        )
      }
    }

    Text("THEME", style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.primary)
    Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
      ThemeMode.entries.forEach { mode ->
        val selected = session.themeMode == mode
        Surface(
          shape = RoundedCornerShape(14.dp),
          color = if (selected) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.surface,
          border = BorderStroke(1.dp, MaterialTheme.colorScheme.outlineVariant),
          modifier = Modifier
            .weight(1f)
            .clip(RoundedCornerShape(14.dp))
            .clickable { onSetThemeMode(mode) }
            .testTag("drawer_theme_${mode.name.lowercase()}")
        ) {
          Column(
            modifier = Modifier.padding(vertical = 10.dp, horizontal = 4.dp),
            horizontalAlignment = Alignment.CenterHorizontally,
            verticalArrangement = Arrangement.spacedBy(4.dp)
          ) {
            Icon(
              imageVector = when (mode) {
                ThemeMode.DARK -> Icons.Rounded.DarkMode
                ThemeMode.LIGHT -> Icons.Rounded.LightMode
                ThemeMode.SYSTEM -> Icons.Rounded.SettingsBrightness
              },
              contentDescription = mode.label,
              tint = if (selected) MaterialTheme.colorScheme.onPrimary else MaterialTheme.colorScheme.onSurface,
              modifier = Modifier.size(18.dp)
            )
            Text(
              text = when (mode) {
                ThemeMode.SYSTEM -> "Auto"
                ThemeMode.DARK -> "Dark"
                ThemeMode.LIGHT -> "Light"
              },
              style = MaterialTheme.typography.labelSmall,
              color = if (selected) MaterialTheme.colorScheme.onPrimary else MaterialTheme.colorScheme.onSurface
            )
          }
        }
      }
    }

    Surface(
      shape = RoundedCornerShape(16.dp),
      color = MaterialTheme.colorScheme.surface
    ) {
      Row(
        modifier = Modifier
          .fillMaxWidth()
          .padding(horizontal = 12.dp, vertical = 6.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.SpaceBetween
      ) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
          Icon(Icons.Rounded.Equalizer, contentDescription = null, tint = MaterialTheme.colorScheme.primary)
          Column {
            Text("Normalize Volume", style = MaterialTheme.typography.titleMedium)
            Text("LUFS leveling", style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
          }
        }
        Switch(checked = session.normalizeVolume, onCheckedChange = onSetNormalizeVolume)
      }
    }

    HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)

    DrawerActionRow(icon = Icons.Rounded.BarChart, label = "Listening Stats", onClick = onOpenStats)
    DrawerActionRow(icon = Icons.Rounded.Groups, label = "Watch Party", onClick = onOpenWatchParty)
    DrawerActionRow(icon = Icons.Rounded.Refresh, label = "Refresh Library", onClick = onRefreshLibrary)

    if (session.savedServers.size > 1) {
      Text("SERVERS", style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.primary)
      session.savedServers.forEach { srv ->
        val isActive = srv.id == session.activeServerId
        Surface(
          shape = RoundedCornerShape(14.dp),
          color = if (isActive) MaterialTheme.colorScheme.primaryContainer else MaterialTheme.colorScheme.surface,
          modifier = Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(14.dp))
            .clickable { onSwitchServer(srv) }
        ) {
          Row(
            modifier = Modifier.padding(10.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(8.dp)
          ) {
            Icon(Icons.Rounded.Dns, contentDescription = null, modifier = Modifier.size(18.dp))
            Column(modifier = Modifier.weight(1f)) {
              Text(srv.label, style = MaterialTheme.typography.titleMedium, maxLines = 1)
              Text("@${srv.username}", style = MaterialTheme.typography.bodyMedium)
            }
          }
        }
      }
    }

    Spacer(modifier = Modifier.height(6.dp))

    OutlinedButton(
      onClick = onSignOut,
      shape = RoundedCornerShape(16.dp),
      modifier = Modifier
        .fillMaxWidth()
        .testTag("drawer_sign_out")
    ) {
      Icon(Icons.AutoMirrored.Rounded.Logout, contentDescription = null, modifier = Modifier.size(18.dp))
      Spacer(modifier = Modifier.width(8.dp))
      Text("Sign Out / Switch Domain")
    }
  }
}

@Composable
private fun DrawerActionRow(
  icon: androidx.compose.ui.graphics.vector.ImageVector,
  label: String,
  onClick: () -> Unit
) {
  Row(
    modifier = Modifier
      .fillMaxWidth()
      .clip(RoundedCornerShape(14.dp))
      .clickable(onClick = onClick)
      .padding(horizontal = 10.dp, vertical = 12.dp),
    verticalAlignment = Alignment.CenterVertically,
    horizontalArrangement = Arrangement.spacedBy(12.dp)
  ) {
    Icon(icon, contentDescription = null, tint = MaterialTheme.colorScheme.primary)
    Text(label, style = MaterialTheme.typography.titleMedium, color = MaterialTheme.colorScheme.onSurface)
  }
}

@Composable
fun UnifiedSearchResults(
  query: String,
  songs: List<MediaItemDto>,
  videos: List<MediaItemDto>,
  books: List<BookDto>,
  onPlaySong: (List<MediaItemDto>, Int) -> Unit,
  onOpenVideoOrSeries: (MediaItemDto) -> Unit,
  onOpenBook: (BookDto) -> Unit
) {
  val q = query.trim()
  val matchedSongs = remember(songs, q) {
    if (q.isEmpty()) songs.take(6)
    else songs.filter {
      it.title.contains(q, true) || (it.artist ?: "").contains(q, true) || (it.album ?: "").contains(q, true)
    }.take(20)
  }
  val matchedVideos = remember(videos, q) {
    if (q.isEmpty()) videos.take(4)
    else videos.filter {
      it.title.contains(q, true) || (it.showTitle ?: "").contains(q, true)
    }.take(12)
  }
  val matchedBooks = remember(books, q) {
    if (q.isEmpty()) books.take(4)
    else books.filter {
      it.title.contains(q, true) || it.author.contains(q, true)
    }.take(10)
  }

  LazyColumn(
    modifier = Modifier.fillMaxSize(),
    reverseLayout = true,
    verticalArrangement = Arrangement.spacedBy(8.dp),
    contentPadding = PaddingValues(vertical = 8.dp)
  ) {
    itemsIndexed(matchedSongs, key = { _, s -> "sr_s_${s.id}" }) { idx, song ->
      Surface(
        shape = RoundedCornerShape(16.dp),
        color = MaterialTheme.colorScheme.surface,
        border = BorderStroke(1.dp, MaterialTheme.colorScheme.outlineVariant),
        modifier = Modifier
          .fillMaxWidth()
          .clip(RoundedCornerShape(16.dp))
          .clickable { onPlaySong(matchedSongs, idx) }
      ) {
        Row(
          modifier = Modifier.padding(10.dp),
          verticalAlignment = Alignment.CenterVertically,
          horizontalArrangement = Arrangement.spacedBy(10.dp)
        ) {
          PiFlixArtwork(
            remotePathOrUrl = song.poster ?: "/api/poster/${song.id}?w=160",
            contentDescription = song.title,
            modifier = Modifier
              .size(44.dp)
              .clip(RoundedCornerShape(10.dp))
          )
          Column(modifier = Modifier.weight(1f)) {
            Text(song.title, style = MaterialTheme.typography.titleMedium, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Text(song.artist ?: "Song", style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
          }
          StatusPillBadge(text = "Music")
        }
      }
    }

    items(matchedVideos, key = { "sr_v_${it.id}_${it.showTitle.orEmpty()}" }) { vid ->
      Surface(
        shape = RoundedCornerShape(16.dp),
        color = MaterialTheme.colorScheme.surface,
        border = BorderStroke(1.dp, MaterialTheme.colorScheme.outlineVariant),
        modifier = Modifier
          .fillMaxWidth()
          .clip(RoundedCornerShape(16.dp))
          .clickable { onOpenVideoOrSeries(vid) }
      ) {
        Row(
          modifier = Modifier.padding(10.dp),
          verticalAlignment = Alignment.CenterVertically,
          horizontalArrangement = Arrangement.spacedBy(10.dp)
        ) {
          PiFlixArtwork(
            remotePathOrUrl = vid.poster ?: "/api/poster/${vid.id}?w=160",
            contentDescription = vid.title,
            fallbackIcon = Icons.Rounded.Movie,
            modifier = Modifier
              .size(44.dp)
              .clip(RoundedCornerShape(10.dp))
          )
          Column(modifier = Modifier.weight(1f)) {
            Text(vid.title, style = MaterialTheme.typography.titleMedium, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Text(if (vid.isSeries) "Web Series" else "Movie", style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
          }
          StatusPillBadge(text = "Watch")
        }
      }
    }

    items(matchedBooks, key = { "sr_b_${it.id}" }) { book ->
      Surface(
        shape = RoundedCornerShape(16.dp),
        color = MaterialTheme.colorScheme.surface,
        border = BorderStroke(1.dp, MaterialTheme.colorScheme.outlineVariant),
        modifier = Modifier
          .fillMaxWidth()
          .clip(RoundedCornerShape(16.dp))
          .clickable { onOpenBook(book) }
      ) {
        Row(
          modifier = Modifier.padding(10.dp),
          verticalAlignment = Alignment.CenterVertically,
          horizontalArrangement = Arrangement.spacedBy(10.dp)
        ) {
          PiFlixArtwork(
            remotePathOrUrl = book.cover ?: "/api/books/${book.id}/cover",
            contentDescription = book.title,
            fallbackIcon = Icons.Rounded.AutoStories,
            modifier = Modifier
              .size(44.dp)
              .clip(RoundedCornerShape(10.dp))
          )
          Column(modifier = Modifier.weight(1f)) {
            Text(book.title, style = MaterialTheme.typography.titleMedium, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Text(book.author.ifBlank { "PDF Book" }, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
          }
          StatusPillBadge(text = "Book")
        }
      }
    }
  }
}
