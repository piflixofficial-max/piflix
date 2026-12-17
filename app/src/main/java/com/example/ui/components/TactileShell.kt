package com.example.ui.components

import androidx.activity.compose.BackHandler
import androidx.compose.animation.AnimatedContent
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.SizeTransform
import androidx.compose.animation.core.Animatable
import androidx.compose.animation.core.FastOutSlowInEasing
import androidx.compose.animation.core.Spring
import androidx.compose.animation.core.animateDpAsState
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.spring
import androidx.compose.animation.core.tween
import androidx.compose.animation.expandVertically
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.scaleIn
import androidx.compose.animation.scaleOut
import androidx.compose.animation.shrinkVertically
import androidx.compose.animation.slideInHorizontally
import androidx.compose.animation.slideInVertically
import androidx.compose.animation.slideOutHorizontally
import androidx.compose.animation.slideOutVertically
import androidx.compose.animation.togetherWith
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.gestures.detectHorizontalDragGestures
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxScope
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Menu
import androidx.compose.material.icons.rounded.Search
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.hapticfeedback.HapticFeedbackType
import androidx.compose.ui.input.nestedscroll.NestedScrollConnection
import androidx.compose.ui.input.nestedscroll.NestedScrollSource
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalHapticFeedback
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.example.ui.theme.LocalPiFlixColors
import kotlinx.coroutines.launch

data class NavTabSpec(
  val id: String,
  val label: String,
  val filledIcon: ImageVector,
  val outlinedIcon: ImageVector,
  val shortcuts: List<TabShortcut>
)

data class TabShortcut(
  val label: String,
  val icon: ImageVector,
  val onClick: () -> Unit
)

data class QuickMenuAction(
  val id: String,
  val label: String,
  val subtitle: String,
  val icon: ImageVector,
  val onClick: () -> Unit
)

/**
 * Pattern 7: Push-over Drawer that physically translates, scales, and rounds the main content screen.
 */
@Composable
fun PushOverDrawerLayout(
  isDrawerOpen: Boolean,
  onDismissDrawer: () -> Unit,
  drawerContent: @Composable () -> Unit,
  content: @Composable () -> Unit
) {
  BackHandler(enabled = isDrawerOpen) { onDismissDrawer() }

  val lowEnd = rememberIsLowEndDevice()
  val rawProgress by animateFloatAsState(
    targetValue = if (isDrawerOpen) 1f else 0f,
    animationSpec = if (lowEnd) {
      tween(170, easing = FastOutSlowInEasing)
    } else {
      spring(dampingRatio = Spring.DampingRatioNoBouncy, stiffness = Spring.StiffnessMediumLow)
    },
    label = "push_drawer_progress"
  )
  val progress = rawProgress.coerceIn(0f, 1f)

  Box(
    modifier = Modifier
      .fillMaxSize()
      .background(MaterialTheme.colorScheme.surfaceVariant)
  ) {
    // Drawer panel revealed underneath on the left (only composed while open/animating)
    if (isDrawerOpen || progress > 0.01f) {
      Box(
        modifier = Modifier
          .fillMaxHeight()
          .width(276.dp)
          .statusBarsPadding()
          .navigationBarsPadding()
          .graphicsLayer {
            alpha = (0.4f + (0.6f * progress)).coerceIn(0f, 1f)
            translationX = (1f - progress) * -40f
          }
      ) {
        drawerContent()
      }
    }

    // Main viewport pushed right, scaled down, and rounded
    val corner = (28f * progress).coerceAtLeast(0f).dp
    Box(
      modifier = Modifier
        .fillMaxSize()
        .graphicsLayer {
          val scale = 1f - (0.14f * progress)
          scaleX = scale
          scaleY = scale
          translationX = size.width * 0.68f * progress
          shadowElevation = if (!lowEnd && progress > 0.01f) 24f else 0f
          shape = RoundedCornerShape(corner)
          clip = progress > 0.01f
        }
        .background(MaterialTheme.colorScheme.background)
    ) {
      content()

      if (isDrawerOpen || progress > 0.01f) {
        Box(
          modifier = Modifier
            .fillMaxSize()
            .drawBehind {
              drawRect(Color.Black.copy(alpha = (0.22f * progress).coerceIn(0f, 1f)))
            }
            .then(
              if (isDrawerOpen) {
                Modifier.clickable(
                  interactionSource = remember { MutableInteractionSource() },
                  indication = null,
                  onClick = onDismissDrawer
                )
              } else {
                Modifier
              }
            )
        )
      }
    }
  }
}

/**
 * Pattern 1 & 9 coordinator: tracks scroll delta to shrink floating pill & collapse editorial title.
 */
class TactileScrollCoordinator {
  var isPillCompact = false
  var collapseFraction = 0f
}

@Composable
fun rememberTactileNestedScroll(
  onCompactChanged: (Boolean) -> Unit,
  onCollapseFractionChanged: (Float) -> Unit
): NestedScrollConnection {
  var accumulated = remember { 0f }
  var lastCompact = remember { false }
  var lastFraction = remember { 0f }
  return remember {
    object : NestedScrollConnection {
      override fun onPreScroll(available: Offset, source: NestedScrollSource): Offset {
        val dy = available.y
        if (dy < -8f && !lastCompact) {
          lastCompact = true
          onCompactChanged(true)
        } else if (dy > 8f && lastCompact) {
          lastCompact = false
          onCompactChanged(false)
        }
        accumulated = (accumulated - dy).coerceIn(0f, 180f)
        val nextFraction = (accumulated / 180f).coerceIn(0f, 1f)
        if (kotlin.math.abs(nextFraction - lastFraction) >= 0.02f || nextFraction == 0f || nextFraction == 1f) {
          lastFraction = nextFraction
          onCollapseFractionChanged(nextFraction)
        }
        return Offset.Zero
      }
    }
  }
}

/**
 * Pattern 9: Collapsing editorial title that smoothly shrinks into the pinned top bar.
 */
@Composable
fun CollapsingEditorialHeader(
  title: String,
  subtitle: String,
  pageIndex: Int = 0,
  collapseFraction: () -> Float,
  onOpenDrawer: () -> Unit,
  trailingContent: @Composable () -> Unit = {}
) {
  val lowEnd = rememberIsLowEndDevice()
  val clamped = collapseFraction().coerceIn(0f, 1f)
  val titleSize = (34f - (14f * clamped)).sp
  val expandedHeight by animateDpAsState(
    targetValue = (96f - (40f * clamped)).dp,
    animationSpec = if (lowEnd) {
      tween(140, easing = FastOutSlowInEasing)
    } else {
      spring(dampingRatio = Spring.DampingRatioNoBouncy, stiffness = Spring.StiffnessMediumLow)
    },
    label = "header_height"
  )

  Surface(
    color = MaterialTheme.colorScheme.background.copy(alpha = 0.94f),
    modifier = Modifier.fillMaxWidth()
  ) {
    Column(
      modifier = Modifier
        .statusBarsPadding()
        .padding(horizontal = 16.dp, vertical = 6.dp)
        .height(expandedHeight.coerceAtLeast(48.dp)),
      verticalArrangement = Arrangement.SpaceBetween
    ) {
      Row(
        modifier = Modifier.fillMaxWidth(),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.SpaceBetween
      ) {
        Row(
          verticalAlignment = Alignment.CenterVertically,
          horizontalArrangement = Arrangement.spacedBy(8.dp)
        ) {
          IconButton(
            onClick = onOpenDrawer,
            modifier = Modifier
              .size(48.dp)
              .testTag("drawer_menu_button")
          ) {
            Icon(
              imageVector = Icons.Rounded.Menu,
              contentDescription = "Open drawer",
              tint = MaterialTheme.colorScheme.onBackground
            )
          }
          AnimatedContent(
            targetState = clamped > 0.55f,
            transitionSpec = {
              val ms = if (lowEnd) 120 else 160
              (fadeIn(tween(ms)) + slideInVertically(tween(ms)) { if (targetState) it / 3 else -it / 3 }) togetherWith
                (fadeOut(tween(ms)) + slideOutVertically(tween(ms)) { if (targetState) -it / 3 else it / 3 })
            },
            label = "header_top_title_morph"
          ) { isCollapsed ->
            if (isCollapsed) {
              Text(
                text = title,
                style = MaterialTheme.typography.titleLarge,
                color = MaterialTheme.colorScheme.onBackground,
                maxLines = 1
              )
            } else {
              PiFlixWordmark(fontSize = 21.sp, showBadge = true)
            }
          }
        }
        trailingContent()
      }

      if (clamped < 0.72f) {
        AnimatedContent(
          targetState = pageIndex,
          transitionSpec = {
            bidirectionalHorizontalSpec(forward = targetState >= initialState, lowEnd = lowEnd)
          },
          label = "editorial_header_tab_switch"
        ) { _ ->
          Row(
            modifier = Modifier
              .fillMaxWidth()
              .padding(start = 8.dp, bottom = 2.dp)
              .graphicsLayer { alpha = (1f - clamped * 1.4f).coerceIn(0f, 1f) },
            verticalAlignment = Alignment.Bottom,
            horizontalArrangement = Arrangement.SpaceBetween
          ) {
            Text(
              text = title,
              style = MaterialTheme.typography.displayLarge.copy(fontSize = titleSize),
              color = MaterialTheme.colorScheme.onBackground,
              maxLines = 1,
              overflow = TextOverflow.Ellipsis
            )
            Text(
              text = subtitle,
              style = MaterialTheme.typography.labelMedium,
              color = MaterialTheme.colorScheme.onSurfaceVariant,
              modifier = Modifier.padding(bottom = 6.dp)
            )
          }
        }
      }
    }
  }
}

/**
 * Patterns 1, 2, 3, 5, 8: Floating frosted pill bottom bar that shrinks on scroll,
 * animates icons on tap, shows long-press shortcuts, and grows into a quick-actions menu.
 */
@OptIn(ExperimentalFoundationApi::class)
@Composable
fun FloatingPillNavBar(
  tabs: List<NavTabSpec>,
  selectedIndex: Int,
  isCompact: Boolean,
  isMenuExpanded: Boolean,
  quickMenuActions: List<QuickMenuAction>,
  shortcutTabIndex: Int?,
  onSelectTab: (Int) -> Unit,
  onLongPressTab: (Int?) -> Unit,
  onToggleMenu: () -> Unit,
  onOpenSearch: () -> Unit,
  modifier: Modifier = Modifier
) {
  val haptics = LocalHapticFeedback.current
  val extColors = LocalPiFlixColors.current
  val pillHorizontalPad by animateDpAsState(
    targetValue = if (isCompact) 36.dp else 14.dp,
    animationSpec = spring(dampingRatio = 0.8f, stiffness = Spring.StiffnessMedium),
    label = "pill_pad"
  )

  Column(
    modifier = modifier
      .fillMaxWidth()
      .navigationBarsPadding()
      .padding(horizontal = pillHorizontalPad, vertical = 10.dp),
    horizontalAlignment = Alignment.CenterHorizontally
  ) {
    // Pattern 8: Long-press shortcut popover above the pill
    val activeShortcutTab = shortcutTabIndex?.let { tabs.getOrNull(it) }
    AnimatedVisibility(
      visible = activeShortcutTab != null && !isMenuExpanded,
      enter = fadeIn(tween(150)) + scaleIn(initialScale = 0.88f) + slideInVertically { it / 3 },
      exit = fadeOut(tween(120)) + scaleOut(targetScale = 0.9f)
    ) {
      if (activeShortcutTab != null) {
        Surface(
          shape = RoundedCornerShape(22.dp),
          color = extColors.glassPill,
          border = BorderStroke(1.dp, extColors.glassBorder),
          shadowElevation = 14.dp,
          modifier = Modifier
            .padding(bottom = 10.dp)
            .widthIn(max = 320.dp)
        ) {
          Column(modifier = Modifier.padding(10.dp)) {
            Row(
              modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = 8.dp, vertical = 4.dp),
              horizontalArrangement = Arrangement.SpaceBetween,
              verticalAlignment = Alignment.CenterVertically
            ) {
              Text(
                text = "${activeShortcutTab.label} Shortcuts",
                style = MaterialTheme.typography.labelMedium,
                color = MaterialTheme.colorScheme.primary
              )
              Icon(
                imageVector = Icons.Rounded.Close,
                contentDescription = "Dismiss shortcuts",
                tint = MaterialTheme.colorScheme.onSurfaceVariant,
                modifier = Modifier
                  .size(18.dp)
                  .clickable { onLongPressTab(null) }
              )
            }
            activeShortcutTab.shortcuts.forEach { shortcut ->
              Row(
                modifier = Modifier
                  .fillMaxWidth()
                  .clip(RoundedCornerShape(14.dp))
                  .clickable {
                    onLongPressTab(null)
                    shortcut.onClick()
                  }
                  .padding(horizontal = 10.dp, vertical = 10.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(10.dp)
              ) {
                Icon(
                  imageVector = shortcut.icon,
                  contentDescription = null,
                  tint = MaterialTheme.colorScheme.primary,
                  modifier = Modifier.size(20.dp)
                )
                Text(
                  text = shortcut.label,
                  style = MaterialTheme.typography.labelLarge,
                  color = MaterialTheme.colorScheme.onSurface
                )
              }
            }
          }
        }
      }
    }

    // Pattern 3: Bottom bar grows upward into a quick-actions menu
    AnimatedVisibility(
      visible = isMenuExpanded,
      enter = fadeIn(tween(180)) + slideInVertically { it / 2 } + scaleIn(initialScale = 0.9f),
      exit = fadeOut(tween(140)) + slideOutVertically { it / 2 } + scaleOut(targetScale = 0.92f)
    ) {
      Surface(
        shape = RoundedCornerShape(28.dp),
        color = extColors.glassPill,
        border = BorderStroke(1.dp, extColors.glassBorder),
        shadowElevation = 18.dp,
        modifier = Modifier
          .fillMaxWidth()
          .padding(bottom = 10.dp)
          .testTag("morph_quick_menu")
      ) {
        Column(modifier = Modifier.padding(14.dp)) {
          Text(
            text = "QUICK ACTIONS",
            style = MaterialTheme.typography.labelMedium,
            color = MaterialTheme.colorScheme.primary,
            modifier = Modifier.padding(horizontal = 8.dp, vertical = 6.dp)
          )
          quickMenuActions.forEach { action ->
            Row(
              modifier = Modifier
                .fillMaxWidth()
                .clip(RoundedCornerShape(16.dp))
                .clickable {
                  onToggleMenu()
                  action.onClick()
                }
                .padding(horizontal = 10.dp, vertical = 10.dp)
                .testTag("quick_action_${action.id}"),
              verticalAlignment = Alignment.CenterVertically,
              horizontalArrangement = Arrangement.spacedBy(12.dp)
            ) {
              Surface(
                shape = CircleShape,
                color = MaterialTheme.colorScheme.primaryContainer,
                modifier = Modifier.size(38.dp)
              ) {
                Box(contentAlignment = Alignment.Center) {
                  Icon(
                    imageVector = action.icon,
                    contentDescription = null,
                    tint = MaterialTheme.colorScheme.onPrimaryContainer,
                    modifier = Modifier.size(20.dp)
                  )
                }
              }
              Column(modifier = Modifier.weight(1f)) {
                Text(
                  text = action.label,
                  style = MaterialTheme.typography.titleMedium,
                  color = MaterialTheme.colorScheme.onSurface
                )
                Text(
                  text = action.subtitle,
                  style = MaterialTheme.typography.bodyMedium,
                  color = MaterialTheme.colorScheme.onSurfaceVariant
                )
              }
            }
          }
        }
      }
    }

    // Pattern 2: Floating pill container
    Surface(
      shape = RoundedCornerShape(32.dp),
      color = extColors.glassPill,
      border = BorderStroke(1.dp, extColors.glassBorder),
      shadowElevation = 14.dp,
      modifier = Modifier
        .fillMaxWidth()
        .height(if (isCompact) 56.dp else 66.dp)
        .testTag("floating_pill_nav")
    ) {
      Row(
        modifier = Modifier
          .fillMaxSize()
          .padding(horizontal = 6.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.SpaceBetween
      ) {
        tabs.forEachIndexed { idx, tab ->
          val selected = idx == selectedIndex
          val iconScale by animateFloatAsState(
            targetValue = if (selected) 1.16f else 1.0f,
            animationSpec = spring(dampingRatio = 0.5f, stiffness = Spring.StiffnessMedium),
            label = "tab_icon_scale_$idx"
          )
          val iconTilt by animateFloatAsState(
            targetValue = if (selected) -4f else 0f,
            animationSpec = spring(dampingRatio = 0.55f),
            label = "tab_icon_tilt_$idx"
          )

          Box(
            modifier = Modifier
              .weight(1f)
              .height(52.dp)
              .clip(RoundedCornerShape(26.dp))
              .background(
                if (selected) MaterialTheme.colorScheme.primaryContainer.copy(alpha = 0.85f)
                else Color.Transparent
              )
              .combinedClickable(
                onClick = {
                  onLongPressTab(null)
                  onSelectTab(idx)
                },
                onLongClick = {
                  haptics.performHapticFeedback(HapticFeedbackType.LongPress)
                  onLongPressTab(if (shortcutTabIndex == idx) null else idx)
                }
              )
              .testTag("nav_tab_${tab.id}"),
            contentAlignment = Alignment.Center
          ) {
            Column(
              horizontalAlignment = Alignment.CenterHorizontally,
              verticalArrangement = Arrangement.Center
            ) {
              Icon(
                imageVector = if (selected) tab.filledIcon else tab.outlinedIcon,
                contentDescription = tab.label,
                tint = if (selected) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurfaceVariant,
                modifier = Modifier
                  .size(22.dp)
                  .graphicsLayer {
                    scaleX = iconScale
                    scaleY = iconScale
                    rotationZ = iconTilt
                  }
              )
              AnimatedVisibility(
                visible = !isCompact,
                enter = fadeIn(tween(130)) + expandVertically(tween(150)),
                exit = fadeOut(tween(110)) + shrinkVertically(tween(130))
              ) {
                Text(
                  text = tab.label,
                  style = MaterialTheme.typography.labelSmall,
                  fontWeight = if (selected) FontWeight.Bold else FontWeight.Medium,
                  color = if (selected) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurfaceVariant,
                  maxLines = 1
                )
              }
            }
          }
        }

        // Pattern 6 trigger: Bottom Search button
        IconButton(
          onClick = onOpenSearch,
          modifier = Modifier
            .size(48.dp)
            .testTag("open_bottom_search_button")
        ) {
          Icon(
            imageVector = Icons.Rounded.Search,
            contentDescription = "Search",
            tint = MaterialTheme.colorScheme.onSurface
          )
        }

        // Pattern 3 trigger: Action pill button that morphs into quick-actions menu
        val plusRotation by animateFloatAsState(
          targetValue = if (isMenuExpanded) 45f else 0f,
          animationSpec = spring(dampingRatio = 0.65f),
          label = "menu_plus_rot"
        )
        Surface(
          shape = CircleShape,
          color = MaterialTheme.colorScheme.primary,
          modifier = Modifier
            .size(46.dp)
            .clip(CircleShape)
            .clickable(onClick = onToggleMenu)
            .testTag("morph_menu_button")
        ) {
          Box(contentAlignment = Alignment.Center) {
            Icon(
              imageVector = Icons.Rounded.Add,
              contentDescription = if (isMenuExpanded) "Close actions" else "Quick actions",
              tint = MaterialTheme.colorScheme.onPrimary,
              modifier = Modifier
                .size(22.dp)
                .graphicsLayer { rotationZ = plusRotation }
            )
          }
        }
      }
    }
  }
}

/**
 * Pattern 6: Thumb-friendly bottom-anchored search capsule with live results rising above the bar.
 */
@Composable
fun BottomSearchOverlay(
  visible: Boolean,
  query: String,
  onQueryChange: (String) -> Unit,
  onDismiss: () -> Unit,
  resultsContent: @Composable BoxScope.() -> Unit
) {
  BackHandler(enabled = visible) { onDismiss() }

  AnimatedVisibility(
    visible = visible,
    enter = fadeIn(tween(180)) + slideInVertically(tween(190, easing = FastOutSlowInEasing)) { it / 10 },
    exit = fadeOut(tween(140)) + slideOutVertically(tween(150, easing = FastOutSlowInEasing)) { it / 10 }
  ) {
    Box(
      modifier = Modifier
        .fillMaxSize()
        .background(MaterialTheme.colorScheme.background.copy(alpha = 0.92f))
        .statusBarsPadding()
        .navigationBarsPadding()
        .imePadding()
        .testTag("bottom_search_overlay")
    ) {
      Column(
        modifier = Modifier
          .fillMaxSize()
          .padding(horizontal = 16.dp, vertical = 10.dp),
        verticalArrangement = Arrangement.Bottom
      ) {
        Box(
          modifier = Modifier
            .weight(1f)
            .fillMaxWidth()
        ) {
          resultsContent()
        }

        Spacer(modifier = Modifier.height(10.dp))

        Surface(
          shape = RoundedCornerShape(28.dp),
          color = MaterialTheme.colorScheme.surface,
          border = BorderStroke(1.5.dp, MaterialTheme.colorScheme.primary.copy(alpha = 0.45f)),
          shadowElevation = 16.dp,
          modifier = Modifier
            .fillMaxWidth()
            .height(58.dp)
        ) {
          Row(
            modifier = Modifier
              .fillMaxSize()
              .padding(horizontal = 14.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(10.dp)
          ) {
            Icon(
              imageVector = Icons.Rounded.Search,
              contentDescription = null,
              tint = MaterialTheme.colorScheme.primary
            )
            Box(modifier = Modifier.weight(1f), contentAlignment = Alignment.CenterStart) {
              if (query.isEmpty()) {
                Text(
                  text = "Search music, movies, shows, books...",
                  style = MaterialTheme.typography.bodyLarge,
                  color = MaterialTheme.colorScheme.onSurfaceVariant,
                  maxLines = 1,
                  overflow = TextOverflow.Ellipsis
                )
              }
              BasicTextField(
                value = query,
                onValueChange = onQueryChange,
                singleLine = true,
                textStyle = MaterialTheme.typography.bodyLarge.copy(
                  color = MaterialTheme.colorScheme.onSurface
                ),
                cursorBrush = SolidColor(MaterialTheme.colorScheme.primary),
                modifier = Modifier
                  .fillMaxWidth()
                  .testTag("bottom_search_input")
              )
            }
            IconButton(
              onClick = {
                if (query.isNotEmpty()) onQueryChange("") else onDismiss()
              },
              modifier = Modifier.size(48.dp)
            ) {
              Icon(
                imageVector = Icons.Rounded.Close,
                contentDescription = "Close search",
                tint = MaterialTheme.colorScheme.onSurfaceVariant
              )
            }
          }
        }
      }
    }
  }
}

/**
 * Pattern 10: Interactive drag-anywhere horizontal swipe-back wrapper for detail views & overlays.
 */
@Composable
fun SwipeBackContainer(
  onBack: () -> Unit,
  modifier: Modifier = Modifier,
  enableDrag: Boolean = true,
  content: @Composable () -> Unit
) {
  BackHandler(onBack = onBack)

  val scope = rememberCoroutineScope()
  val offsetX = remember { Animatable(0f) }
  var containerWidth by remember { mutableFloatStateOf(1080f) }

  Box(
    modifier = modifier
      .fillMaxSize()
      .drawBehind {
        val alpha = (0.36f * (1f - (offsetX.value / containerWidth))).coerceIn(0f, 0.36f)
        if (alpha > 0.005f) {
          drawRect(Color.Black.copy(alpha = alpha))
        }
      }
      .then(
        if (enableDrag) {
          Modifier.pointerInput(Unit) {
            containerWidth = size.width.toFloat().coerceAtLeast(1f)
            detectHorizontalDragGestures(
              onDragEnd = {
                scope.launch {
                  if (offsetX.value > containerWidth * 0.28f) {
                    offsetX.animateTo(containerWidth, tween(160, easing = FastOutSlowInEasing))
                    onBack()
                  } else {
                    offsetX.animateTo(0f, tween(170, easing = FastOutSlowInEasing))
                  }
                }
              },
              onDragCancel = {
                scope.launch {
                  offsetX.animateTo(0f, tween(160, easing = FastOutSlowInEasing))
                }
              },
              onHorizontalDrag = { _, dragAmount ->
                scope.launch {
                  val next = (offsetX.value + dragAmount).coerceAtLeast(0f)
                  offsetX.snapTo(next)
                }
              }
            )
          }
        } else Modifier
      )
  ) {
    Box(
      modifier = Modifier
        .fillMaxSize()
        .graphicsLayer { translationX = offsetX.value }
        .background(MaterialTheme.colorScheme.background)
    ) {
      content()
    }
  }
}

@Composable
fun DetailTopBar(
  title: String,
  subtitle: String? = null,
  onBack: () -> Unit,
  trailing: @Composable () -> Unit = {}
) {
  Row(
    modifier = Modifier
      .fillMaxWidth()
      .statusBarsPadding()
      .padding(horizontal = 8.dp, vertical = 6.dp),
    verticalAlignment = Alignment.CenterVertically,
    horizontalArrangement = Arrangement.SpaceBetween
  ) {
    Row(
      verticalAlignment = Alignment.CenterVertically,
      modifier = Modifier.weight(1f)
    ) {
      IconButton(
        onClick = onBack,
        modifier = Modifier
          .size(48.dp)
          .testTag("detail_back_button")
      ) {
        Icon(
          imageVector = Icons.AutoMirrored.Rounded.ArrowBack,
          contentDescription = "Back",
          tint = MaterialTheme.colorScheme.onBackground
        )
      }
      Column(modifier = Modifier.padding(end = 8.dp)) {
        Text(
          text = title,
          style = MaterialTheme.typography.titleLarge,
          color = MaterialTheme.colorScheme.onBackground,
          maxLines = 1,
          overflow = TextOverflow.Ellipsis
        )
        if (!subtitle.isNullOrBlank()) {
          Text(
            text = subtitle,
            style = MaterialTheme.typography.bodyMedium,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis
          )
        }
      }
    }
    trailing()
  }
}
