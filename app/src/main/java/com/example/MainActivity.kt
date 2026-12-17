package com.example

import android.Manifest
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.animation.AnimatedContent
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.EnterTransition
import androidx.compose.animation.ExitTransition
import androidx.compose.animation.SizeTransform
import androidx.compose.animation.core.FastOutSlowInEasing
import androidx.compose.animation.core.tween
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.slideInHorizontally
import androidx.compose.animation.slideInVertically
import androidx.compose.animation.slideOutHorizontally
import androidx.compose.animation.slideOutVertically
import androidx.compose.animation.togetherWith
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.pager.HorizontalPager
import androidx.compose.foundation.pager.rememberPagerState
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.AutoStories
import androidx.compose.material.icons.outlined.CloudDownload
import androidx.compose.material.icons.outlined.LibraryMusic
import androidx.compose.material.icons.outlined.Movie
import androidx.compose.material.icons.rounded.AutoStories
import androidx.compose.material.icons.rounded.BarChart
import androidx.compose.material.icons.rounded.CloudDownload
import androidx.compose.material.icons.rounded.DarkMode
import androidx.compose.material.icons.rounded.Favorite
import androidx.compose.material.icons.rounded.Groups
import androidx.compose.material.icons.rounded.LibraryMusic
import androidx.compose.material.icons.rounded.LightMode
import androidx.compose.material.icons.rounded.Movie
import androidx.compose.material.icons.rounded.PlayArrow
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material.icons.rounded.Shuffle
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.input.nestedscroll.nestedScroll
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import com.example.data.preferences.ThemeMode
import com.example.data.remote.BookDto
import com.example.data.remote.MediaItemDto
import com.example.ui.ActiveOverlay
import com.example.ui.PiFlixViewModel
import com.example.ui.components.BottomSearchOverlay
import com.example.ui.components.CollapsingEditorialHeader
import com.example.ui.components.FloatingPillNavBar
import com.example.ui.components.NavTabSpec
import com.example.ui.components.PiFlixIntroSplash
import com.example.ui.components.PushOverDrawerLayout
import com.example.ui.components.QuickMenuAction
import com.example.ui.components.StatusPillBadge
import com.example.ui.components.TabShortcut
import com.example.ui.components.bidirectionalHorizontalSpec
import com.example.ui.components.rememberIsLowEndDevice
import com.example.ui.components.rememberTactileNestedScroll
import com.example.ui.screens.AuthScreen
import com.example.ui.screens.BooksTabContent
import com.example.ui.screens.MiniPlayerPill
import com.example.ui.screens.MusicSubFilter
import com.example.ui.screens.MusicTabContent
import com.example.ui.screens.NowPlayingSheet
import com.example.ui.screens.OfflineTabContent
import com.example.ui.screens.PdfReaderOverlay
import com.example.ui.screens.PiFlixDrawerContent
import com.example.ui.screens.PlaylistDetailOverlay
import com.example.ui.screens.SeriesDetailOverlay
import com.example.ui.screens.SmartMixDetailOverlay
import com.example.ui.screens.StatsOverlay
import com.example.ui.screens.UnifiedSearchResults
import com.example.ui.screens.VideoPlayerScreen
import com.example.ui.screens.WatchPartyLobbyOverlay
import com.example.ui.screens.WatchTabContent
import com.example.ui.theme.PiFlixTheme
import kotlinx.coroutines.launch

class MainActivity : ComponentActivity() {
  override fun onCreate(savedInstanceState: Bundle?) {
    super.onCreate(savedInstanceState)
    enableEdgeToEdge()
    setContent {
      PiFlixRootApp()
    }
  }
}

@Composable
private fun PiFlixRootApp(viewModel: PiFlixViewModel = viewModel()) {
  val session by viewModel.sessionState.collectAsStateWithLifecycle()
  val uiState by viewModel.uiState.collectAsStateWithLifecycle()
  val playerState by viewModel.playerState.collectAsStateWithLifecycle()
  val offlineItems by viewModel.offlineItems.collectAsStateWithLifecycle()

  var showIntroSplash by rememberSaveable { mutableStateOf(true) }

  val context = LocalContext.current
  val notifPermissionLauncher = rememberLauncherForActivityResult(
    contract = ActivityResultContracts.RequestPermission()
  ) { }

  LaunchedEffect(session.isAuthenticated) {
    if (session.isAuthenticated && Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
      val granted = ContextCompat.checkSelfPermission(
        context,
        Manifest.permission.POST_NOTIFICATIONS
      ) == PackageManager.PERMISSION_GRANTED
      if (!granted) {
        notifPermissionLauncher.launch(Manifest.permission.POST_NOTIFICATIONS)
      }
    }
  }

  PiFlixTheme(themeMode = session.themeMode) {
    val lowEnd = rememberIsLowEndDevice()
    Box(modifier = Modifier.fillMaxSize()) {
      AnimatedContent(
        targetState = session.isAuthenticated,
        transitionSpec = {
          bidirectionalHorizontalSpec(forward = targetState, lowEnd = lowEnd)
        },
        label = "root_auth_transition"
      ) { authenticated ->
        if (!authenticated) {
          AuthScreen(
            initialServerUrl = session.baseUrl,
            savedServers = session.savedServers,
            themeMode = session.themeMode,
            isLoading = uiState.isAuthLoading,
            isCheckingServer = uiState.isCheckingServer,
            serverStatus = uiState.serverStatus,
            errorMessage = uiState.authError,
            noticeMessage = uiState.authNotice,
            onCheckServer = { url -> viewModel.checkServer(url) },
            onLogin = { url, user, pass -> viewModel.login(url, user, pass) },
            onRegister = { url, user, pass -> viewModel.registerAccount(url, user, pass) },
            onVerifyWebCookie = { url, cookie -> viewModel.completeWebLogin(url, cookie) },
            onSelectSavedServer = { profile -> viewModel.switchServer(profile) },
            onCycleThemeMode = {
              val next = when (session.themeMode) {
                ThemeMode.SYSTEM -> ThemeMode.DARK
                ThemeMode.DARK -> ThemeMode.LIGHT
                ThemeMode.LIGHT -> ThemeMode.SYSTEM
              }
              viewModel.setThemeMode(next)
            }
          )
        } else {
          PiFlixMainExperience(
            viewModel = viewModel,
            session = session,
            uiState = uiState,
            playerState = playerState,
            offlineItems = offlineItems
          )
        }
      }

      PiFlixIntroSplash(
        visible = showIntroSplash,
        onFinished = { showIntroSplash = false }
      )
    }
  }
}

@Composable
private fun PiFlixMainExperience(
  viewModel: PiFlixViewModel,
  session: com.example.data.preferences.SessionState,
  uiState: com.example.ui.PiFlixUiState,
  playerState: com.example.media.MusicPlayerUiState,
  offlineItems: List<com.example.data.local.OfflineMediaEntity>
) {
  val scope = rememberCoroutineScope()
  val snackbarHostState = remember { SnackbarHostState() }
  val pagerState = rememberPagerState(initialPage = 0, pageCount = { 4 })

  var isDrawerOpen by rememberSaveable { mutableStateOf(false) }
  var isPillCompact by rememberSaveable { mutableStateOf(false) }
  val headerCollapse = remember { mutableFloatStateOf(0f) }
  var isMenuExpanded by rememberSaveable { mutableStateOf(false) }
  var shortcutTabIndex by remember { mutableStateOf<Int?>(null) }
  var isSearchOpen by rememberSaveable { mutableStateOf(false) }
  var searchQuery by rememberSaveable { mutableStateOf("") }
  var musicFilter by rememberSaveable { mutableStateOf(MusicSubFilter.ALL) }

  val offlineMap = remember(offlineItems) { offlineItems.associateBy { it.localKey } }
  val favIds = remember(uiState.favoriteTracks) { uiState.favoriteTracks.map { it.id }.toSet() }

  LaunchedEffect(uiState.snackbarMessage) {
    val msg = uiState.snackbarMessage ?: return@LaunchedEffect
    snackbarHostState.showSnackbar(msg)
    viewModel.clearMessage()
  }

  LaunchedEffect(pagerState.currentPage) {
    headerCollapse.floatValue = 0f
    isPillCompact = false
    shortcutTabIndex = null
  }

  val nestedScroll = rememberTactileNestedScroll(
    onCompactChanged = { isPillCompact = it },
    onCollapseFractionChanged = { headerCollapse.floatValue = it }
  )

  val tabs = remember(uiState.favoriteTracks, uiState.audioTracks, uiState.smartMixes) {
    listOf(
      NavTabSpec(
        id = "music",
        label = "Music",
        filledIcon = Icons.Rounded.LibraryMusic,
        outlinedIcon = Icons.Outlined.LibraryMusic,
        shortcuts = listOf(
          TabShortcut("Shuffle All", Icons.Rounded.Shuffle) {
            if (uiState.audioTracks.isNotEmpty()) {
              viewModel.playerHolder.playQueue(uiState.audioTracks.shuffled(), 0)
            }
          },
          TabShortcut("Play Favorites", Icons.Rounded.Favorite) {
            musicFilter = MusicSubFilter.FAVORITES
            scope.launch { pagerState.animateScrollToPage(0) }
          },
          TabShortcut("Listening Stats", Icons.Rounded.BarChart) {
            viewModel.openStats()
          }
        )
      ),
      NavTabSpec(
        id = "watch",
        label = "Watch",
        filledIcon = Icons.Rounded.Movie,
        outlinedIcon = Icons.Outlined.Movie,
        shortcuts = listOf(
          TabShortcut("Join Watch Party", Icons.Rounded.Groups) {
            viewModel.openWatchPartyLobby()
          },
          TabShortcut("Resume Latest", Icons.Rounded.PlayArrow) {
            val first = uiState.continueWatching.firstOrNull()
            if (first != null) {
              viewModel.openVideoPlayer(first.id, first.title)
            } else {
              scope.launch { pagerState.animateScrollToPage(1) }
            }
          }
        )
      ),
      NavTabSpec(
        id = "books",
        label = "Books",
        filledIcon = Icons.Rounded.AutoStories,
        outlinedIcon = Icons.Outlined.AutoStories,
        shortcuts = listOf(
          TabShortcut("Rescan Bookshelf", Icons.Rounded.Refresh) {
            viewModel.rescanBooks()
          },
          TabShortcut("Open Bookshelf", Icons.Rounded.AutoStories) {
            scope.launch { pagerState.animateScrollToPage(2) }
          }
        )
      ),
      NavTabSpec(
        id = "offline",
        label = "Offline",
        filledIcon = Icons.Rounded.CloudDownload,
        outlinedIcon = Icons.Outlined.CloudDownload,
        shortcuts = listOf(
          TabShortcut("View Downloads", Icons.Rounded.CloudDownload) {
            scope.launch { pagerState.animateScrollToPage(3) }
          }
        )
      )
    )
  }

  val quickActions = remember(session.themeMode) {
    listOf(
      QuickMenuAction(
        id = "watch_party",
        label = "Watch Party",
        subtitle = "Create or join a synced room",
        icon = Icons.Rounded.Groups,
        onClick = { viewModel.openWatchPartyLobby() }
      ),
      QuickMenuAction(
        id = "stats",
        label = "Listening Stats",
        subtitle = "Plays, top songs, and top artists",
        icon = Icons.Rounded.BarChart,
        onClick = { viewModel.openStats() }
      ),
      QuickMenuAction(
        id = "theme",
        label = "Switch Theme",
        subtitle = "Currently ${session.themeMode.label}",
        icon = if (session.themeMode == ThemeMode.DARK) Icons.Rounded.LightMode else Icons.Rounded.DarkMode,
        onClick = {
          val next = when (session.themeMode) {
            ThemeMode.SYSTEM -> ThemeMode.DARK
            ThemeMode.DARK -> ThemeMode.LIGHT
            ThemeMode.LIGHT -> ThemeMode.SYSTEM
          }
          viewModel.setThemeMode(next)
        }
      ),
      QuickMenuAction(
        id = "refresh",
        label = "Sync Pi Flix Library",
        subtitle = "Reload music, shows, and books",
        icon = Icons.Rounded.Refresh,
        onClick = { viewModel.refreshAll() }
      )
    )
  }

  val pageTitle = when (pagerState.currentPage) {
    0 -> "Music"
    1 -> "Watch"
    2 -> "Books"
    else -> "Offline"
  }
  val pageSubtitle = when (pagerState.currentPage) {
    0 -> "${uiState.audioTracks.size} tracks"
    1 -> "${uiState.videoItems.size} titles"
    2 -> "${uiState.books.size} books"
    else -> "${offlineItems.count { it.status == com.example.data.local.OfflineStatus.COMPLETED }} saved"
  }

  val bottomPad = if (playerState.currentTrack != null) 168.dp else 98.dp

  PushOverDrawerLayout(
    isDrawerOpen = isDrawerOpen,
    onDismissDrawer = { isDrawerOpen = false },
    drawerContent = {
      PiFlixDrawerContent(
        session = session,
        onSwitchServer = {
          isDrawerOpen = false
          viewModel.switchServer(it)
        },
        onSetThemeMode = { viewModel.setThemeMode(it) },
        onSetNormalizeVolume = { viewModel.setNormalizeVolume(it) },
        onOpenStats = {
          isDrawerOpen = false
          viewModel.openStats()
        },
        onOpenWatchParty = {
          isDrawerOpen = false
          viewModel.openWatchPartyLobby()
        },
        onRefreshLibrary = {
          isDrawerOpen = false
          viewModel.refreshAll()
        },
        onSignOut = {
          isDrawerOpen = false
          viewModel.signOut()
        }
      )
    }
  ) {
    Box(modifier = Modifier.fillMaxSize()) {
      Scaffold(
        snackbarHost = {
          SnackbarHost(
            hostState = snackbarHostState,
            modifier = Modifier
              .navigationBarsPadding()
              .padding(bottom = if (playerState.currentTrack != null) 144.dp else 82.dp)
          )
        },
        containerColor = MaterialTheme.colorScheme.background
      ) { innerPadding ->
        Column(
          modifier = Modifier
            .fillMaxSize()
            .padding(bottom = innerPadding.calculateBottomPadding())
            .nestedScroll(nestedScroll)
        ) {
          CollapsingEditorialHeader(
            title = pageTitle,
            subtitle = pageSubtitle,
            pageIndex = pagerState.currentPage,
            collapseFraction = { headerCollapse.floatValue },
            onOpenDrawer = { isDrawerOpen = true },
            trailingContent = {
              Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(4.dp)
              ) {
                uiState.activeParty?.let { party ->
                  StatusPillBadge(
                    text = "LIVE ${party.code}",
                    containerColor = MaterialTheme.colorScheme.primary,
                    contentColor = MaterialTheme.colorScheme.onPrimary,
                    modifier = Modifier.padding(end = 4.dp)
                  )
                }
                IconButton(
                  onClick = { viewModel.openWatchPartyLobby() },
                  modifier = Modifier.size(48.dp)
                ) {
                  Icon(
                    imageVector = Icons.Rounded.Groups,
                    contentDescription = "Watch Party",
                    tint = MaterialTheme.colorScheme.onBackground
                  )
                }
              }
            }
          )

          // Pattern 4: Swipe horizontally between tabs
          HorizontalPager(
            state = pagerState,
            modifier = Modifier
              .weight(1f)
              .fillMaxWidth()
          ) { page ->
            when (page) {
              0 -> MusicTabContent(
                audioTracks = uiState.audioTracks,
                recentlyAddedTracks = uiState.recentlyAddedTracks,
                recentlyListenedTracks = uiState.recentlyListenedTracks,
                favoriteTracks = uiState.favoriteTracks,
                smartMixes = uiState.smartMixes,
                playlists = uiState.playlists,
                offlineMap = offlineMap,
                currentPlayingId = playerState.currentTrack?.id,
                isLoading = uiState.isLibraryLoading,
                selectedFilter = musicFilter,
                onSelectFilter = { musicFilter = it },
                onPlayQueue = { tracks, idx -> viewModel.playerHolder.playQueue(tracks, idx) },
                onOpenSmartMix = { viewModel.openSmartMix(it) },
                onOpenPlaylist = { viewModel.openPlaylist(it) },
                onCreatePlaylist = { viewModel.createPlaylist(it) },
                onImportPlaylist = { viewModel.importPlaylist(it) },
                onAddTrackToPlaylist = { plId, trId -> viewModel.addTrackToPlaylist(plId, trId) },
                onToggleFavorite = { viewModel.toggleFavorite(it) },
                onDownloadOffline = { viewModel.downloadMediaOffline(it) },
                onOpenStats = { viewModel.openStats() },
                bottomContentPadding = bottomPad
              )

              1 -> WatchTabContent(
                videoItems = uiState.videoItems,
                continueWatching = uiState.continueWatching,
                offlineMap = offlineMap,
                isLoading = uiState.isLibraryLoading,
                onPlayVideo = { id, title, startAt, show ->
                  viewModel.openVideoPlayer(id, title, startAt, show)
                },
                onOpenSeries = { showTitle -> viewModel.openSeries(showTitle) },
                onDownloadVideo = { viewModel.downloadMediaOffline(it) },
                onStartWatchParty = { vid ->
                  viewModel.createWatchParty(vid.id, vid.title, "video")
                },
                onOpenWatchPartyLobby = { viewModel.openWatchPartyLobby() },
                onRescanLibrary = { viewModel.refreshLibrary() },
                bottomContentPadding = bottomPad
              )

              2 -> BooksTabContent(
                books = uiState.books,
                offlineMap = offlineMap,
                isLoading = uiState.isLibraryLoading,
                onOpenBook = { viewModel.openBookReader(it) },
                onDownloadBook = { viewModel.downloadBookOffline(it) },
                onUploadPdfUri = { uri -> viewModel.uploadBookPdf(uri) },
                onRescanBooks = { viewModel.rescanBooks() },
                bottomContentPadding = bottomPad
              )

              else -> OfflineTabContent(
                offlineItems = offlineItems,
                onOpenItem = { entity ->
                  when (entity.mediaType) {
                    "audio" -> viewModel.playerHolder.playSingle(
                      MediaItemDto(
                        id = entity.itemId,
                        title = entity.title,
                        mediaType = "audio",
                        artist = entity.subtitle,
                        album = entity.albumOrMeta,
                        duration = entity.durationSeconds
                      )
                    )
                    "video" -> viewModel.openVideoPlayer(entity.itemId, entity.title)
                    "book" -> viewModel.openBookReader(
                      BookDto(
                        id = entity.itemId,
                        title = entity.title,
                        author = entity.subtitle,
                        pages = entity.totalPages
                      )
                    )
                  }
                },
                onRetry = { viewModel.retryOffline(it) },
                onDelete = { viewModel.deleteOffline(it) },
                bottomContentPadding = bottomPad
              )
            }
          }
        }
      }

      // Floating Mini-Player + Floating Pill Bottom Bar
      val lowEnd = rememberIsLowEndDevice()
      Column(
        modifier = Modifier
          .align(Alignment.BottomCenter)
          .fillMaxWidth(),
        verticalArrangement = Arrangement.spacedBy(8.dp)
      ) {
        val showMiniPlayer = !isSearchOpen && playerState.currentTrack != null
        AnimatedVisibility(
          visible = showMiniPlayer,
          enter = slideInVertically(tween(if (lowEnd) 140 else 200, easing = FastOutSlowInEasing)) { it / 2 } +
            fadeIn(tween(if (lowEnd) 140 else 180)),
          exit = slideOutVertically(tween(if (lowEnd) 110 else 160, easing = FastOutSlowInEasing)) { it / 2 } +
            fadeOut(tween(if (lowEnd) 110 else 150))
        ) {
          MiniPlayerPill(
            playerState = playerState,
            progressFlow = viewModel.playbackProgress,
            offlineMap = offlineMap,
            onTogglePlayPause = { viewModel.playerHolder.togglePlayPause() },
            onSkipNext = { viewModel.playerHolder.skipNext() },
            onExpand = { viewModel.openNowPlaying() }
          )
        }

        if (!isSearchOpen) {
          FloatingPillNavBar(
            tabs = tabs,
            selectedIndex = pagerState.currentPage,
            isCompact = isPillCompact,
            isMenuExpanded = isMenuExpanded,
            quickMenuActions = quickActions,
            shortcutTabIndex = shortcutTabIndex,
            onSelectTab = { idx ->
              isMenuExpanded = false
              scope.launch { pagerState.animateScrollToPage(idx) }
            },
            onLongPressTab = { idx -> shortcutTabIndex = idx },
            onToggleMenu = {
              shortcutTabIndex = null
              isMenuExpanded = !isMenuExpanded
            },
            onOpenSearch = {
              isMenuExpanded = false
              shortcutTabIndex = null
              isSearchOpen = true
            }
          )
        }
      }

      // Pattern 6: Bottom-anchored Search Overlay
      BottomSearchOverlay(
        visible = isSearchOpen,
        query = searchQuery,
        onQueryChange = { searchQuery = it },
        onDismiss = { isSearchOpen = false }
      ) {
        UnifiedSearchResults(
          query = searchQuery,
          songs = uiState.audioTracks,
          videos = uiState.videoItems,
          books = uiState.books,
          onPlaySong = { list, idx ->
            isSearchOpen = false
            viewModel.playerHolder.playQueue(list, idx)
          },
          onOpenVideoOrSeries = { vid ->
            isSearchOpen = false
            if (vid.isSeries && !vid.showTitle.isNullOrBlank()) {
              viewModel.openSeries(vid.showTitle)
            } else {
              viewModel.openVideoPlayer(vid.id, vid.title)
            }
          },
          onOpenBook = { book ->
            isSearchOpen = false
            viewModel.openBookReader(book)
          }
        )
      }

      // Active Detail Overlays (Pattern 10 Swipe-Back Anywhere + Bidirectional Push/Pop & Sheet Transitions)
      AnimatedContent(
        targetState = uiState.activeOverlay,
        contentKey = { overlayKey(it) },
        transitionSpec = {
          val enterMs = if (lowEnd) 150 else 210
          val exitMs = if (lowEnd) 120 else 170
          when {
            targetState is ActiveOverlay.None && initialState is ActiveOverlay.NowPlaying -> {
              EnterTransition.None togetherWith
                (slideOutVertically(tween(exitMs, easing = FastOutSlowInEasing)) { it / 4 } + fadeOut(tween(exitMs)))
            }
            targetState is ActiveOverlay.NowPlaying && initialState is ActiveOverlay.None -> {
              (slideInVertically(tween(enterMs, easing = FastOutSlowInEasing)) { it / 4 } + fadeIn(tween(enterMs))) togetherWith
                ExitTransition.None
            }
            targetState is ActiveOverlay.None -> {
              EnterTransition.None togetherWith
                (slideOutHorizontally(tween(exitMs, easing = FastOutSlowInEasing)) { it / 4 } + fadeOut(tween(exitMs)))
            }
            initialState is ActiveOverlay.None -> {
              (slideInHorizontally(tween(enterMs, easing = FastOutSlowInEasing)) { it / 4 } + fadeIn(tween(enterMs))) togetherWith
                ExitTransition.None
            }
            else -> {
              val forward = overlayDepth(targetState) >= overlayDepth(initialState)
              bidirectionalHorizontalSpec(forward = forward, lowEnd = lowEnd)
            }
          }.using(SizeTransform(clip = false))
        },
        label = "active_overlay_transition"
      ) { overlay ->
        when (overlay) {
          ActiveOverlay.None -> Unit

          ActiveOverlay.NowPlaying -> NowPlayingSheet(
            playerState = playerState,
            progressFlow = viewModel.playbackProgress,
            activeParty = uiState.activeParty,
            offlineMap = offlineMap,
            onTogglePlayPause = { viewModel.playerHolder.togglePlayPause() },
            onSeekTo = { viewModel.playerHolder.seekTo(it) },
            onSkipNext = { viewModel.playerHolder.skipNext() },
            onSkipPrev = { viewModel.playerHolder.skipPrev() },
            onToggleShuffle = { viewModel.playerHolder.toggleShuffle() },
            onCycleRepeat = { viewModel.playerHolder.cycleRepeatMode() },
            onToggleFavorite = { viewModel.playerHolder.toggleFavoriteCurrent() },
            onToggleAutoMix = { viewModel.playerHolder.toggleAutoMix() },
            onToggleVibeMode = { viewModel.playerHolder.toggleVibeMode() },
            onToggleNormalize = { viewModel.setNormalizeVolume(!playerState.normalizeVolume) },
            onRefreshLyrics = { viewModel.playerHolder.refreshLyrics() },
            onPlayQueueIndex = { viewModel.playerHolder.playQueueItem(it) },
            onRemoveQueueIndex = { viewModel.playerHolder.removeFromQueue(it) },
            onSaveQueueAsPlaylist = { viewModel.saveQueueAsPlaylist(it) },
            onDownloadTrack = { viewModel.downloadMediaOffline(it) },
            onStartMusicParty = { track, pos -> viewModel.createWatchParty(track.id, track.title, "audio", pos) },
            onOpenWatchPartyChat = { viewModel.openWatchPartyLobby() },
            onClose = { viewModel.closeOverlay() }
          )

          is ActiveOverlay.SmartMix -> SmartMixDetailOverlay(
            title = overlay.title,
            detail = uiState.smartMixDetail,
            currentPlayingId = playerState.currentTrack?.id,
            favoriteIds = favIds,
            offlineMap = offlineMap,
            onPlayQueue = { tracks, idx -> viewModel.playerHolder.playQueue(tracks, idx) },
            onToggleFavorite = { viewModel.toggleFavorite(it) },
            onDownload = { viewModel.downloadMediaOffline(it) },
            onBack = { viewModel.closeOverlay() }
          )

          is ActiveOverlay.Playlist -> PlaylistDetailOverlay(
            title = overlay.title,
            detail = uiState.playlistDetail,
            currentPlayingId = playerState.currentTrack?.id,
            favoriteIds = favIds,
            offlineMap = offlineMap,
            onPlayQueue = { tracks, idx -> viewModel.playerHolder.playQueue(tracks, idx) },
            onToggleFavorite = { viewModel.toggleFavorite(it) },
            onRemoveTrack = { plId, trId -> viewModel.removeTrackFromPlaylist(plId, trId) },
            onDeletePlaylist = { viewModel.deletePlaylist(it) },
            onDownload = { viewModel.downloadMediaOffline(it) },
            onDownloadPlaylist = { viewModel.downloadPlaylistOffline(it) },
            onBack = { viewModel.closeOverlay() }
          )

          is ActiveOverlay.Series -> SeriesDetailOverlay(
            showTitle = overlay.showTitle,
            episodes = uiState.seriesEpisodes,
            offlineMap = offlineMap,
            onPlayEpisode = { ep ->
              viewModel.openVideoPlayer(ep.id, ep.title, 0.0, overlay.showTitle)
            },
            onMarkWatched = { id, watched -> viewModel.markEpisodeWatched(id, watched, overlay.showTitle) },
            onMarkSeasonWatched = { season, watched -> viewModel.markSeasonWatched(overlay.showTitle, season, watched) },
            onDownloadEpisode = { viewModel.downloadMediaOffline(it) },
            onStartWatchParty = { ep -> viewModel.createWatchParty(ep.id, ep.title, "video") },
            onBack = { viewModel.closeOverlay() }
          )

          is ActiveOverlay.VideoPlayer -> VideoPlayerScreen(
            itemId = overlay.itemId,
            title = overlay.title,
            startAtSec = overlay.startAtSec,
            subtitles = uiState.videoSubtitles,
            nextEpisode = uiState.videoNextEpisode,
            activeParty = uiState.activeParty,
            resolveStreamUri = { id -> viewModel.resolveVideoPlaybackUri(id) },
            onSaveProgress = { id, pos, dur, fin -> viewModel.saveVideoProgress(id, pos, dur, fin) },
            onPlayNextEpisode = { nxt ->
              viewModel.openVideoPlayer(nxt.id, nxt.title, 0.0, overlay.showTitle, overlay.partyCode)
            },
            onCreateParty = { id, t, pos -> viewModel.createWatchParty(id, t, "video", pos) },
            onSyncPartyHost = { playing, pos, rate -> viewModel.syncPartyPlaybackAsHost(playing, pos, rate) },
            onSendPartyChat = { msg -> viewModel.sendPartyChat(msg) },
            onLeaveParty = { viewModel.leaveWatchParty() },
            onBack = { viewModel.closeOverlay() }
          )

          is ActiveOverlay.BookReader -> PdfReaderOverlay(
            book = overlay.book,
            pdfBytes = uiState.activePdfBytes,
            isLoading = uiState.activePdfLoading,
            errorMessage = uiState.activePdfError,
            onSaveProgress = { page, total -> viewModel.saveBookProgress(overlay.book.id, page, total) },
            onBack = { viewModel.closeOverlay() }
          )

          ActiveOverlay.Stats -> StatsOverlay(
            period = uiState.statsPeriod,
            stats = uiState.stats,
            onChangePeriod = { viewModel.openStats(it) },
            onBack = { viewModel.closeOverlay() }
          )

          ActiveOverlay.WatchPartyLobby -> WatchPartyLobbyOverlay(
            activeParty = uiState.activeParty,
            partyError = uiState.partyError,
            recentVideos = uiState.videoItems.filter { !it.isSeries },
            recentSongs = uiState.audioTracks,
            onJoinParty = { code -> viewModel.joinWatchParty(code) },
            onCreateParty = { id, t, type -> viewModel.createWatchParty(id, t, type) },
            onSendChat = { msg -> viewModel.sendPartyChat(msg) },
            onLeaveParty = { viewModel.leaveWatchParty() },
            onBack = { viewModel.closeOverlay() }
          )
        }
      }
    }
  }
}

private fun overlayKey(overlay: ActiveOverlay): String = when (overlay) {
  ActiveOverlay.None -> "none"
  ActiveOverlay.NowPlaying -> "now_playing"
  is ActiveOverlay.SmartMix -> "smart_${overlay.slug}"
  is ActiveOverlay.Playlist -> "playlist_${overlay.playlistId}"
  is ActiveOverlay.Series -> "series_${overlay.showTitle}"
  is ActiveOverlay.VideoPlayer -> "video_${overlay.itemId}"
  is ActiveOverlay.BookReader -> "book_${overlay.book.id}"
  ActiveOverlay.Stats -> "stats"
  ActiveOverlay.WatchPartyLobby -> "party"
}

private fun overlayDepth(overlay: ActiveOverlay): Int = when (overlay) {
  ActiveOverlay.None -> 0
  ActiveOverlay.NowPlaying,
  is ActiveOverlay.SmartMix,
  is ActiveOverlay.Playlist,
  is ActiveOverlay.Series,
  is ActiveOverlay.BookReader,
  ActiveOverlay.Stats,
  ActiveOverlay.WatchPartyLobby -> 1
  is ActiveOverlay.VideoPlayer -> 2
}
