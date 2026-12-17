package com.example.ui.components

import android.app.ActivityManager
import android.content.Context
import android.provider.Settings
import androidx.compose.animation.ContentTransform
import androidx.compose.animation.SizeTransform
import androidx.compose.animation.core.FastOutSlowInEasing
import androidx.compose.animation.core.tween
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.scaleIn
import androidx.compose.animation.scaleOut
import androidx.compose.animation.slideInHorizontally
import androidx.compose.animation.slideInVertically
import androidx.compose.animation.slideOutHorizontally
import androidx.compose.animation.slideOutVertically
import androidx.compose.animation.togetherWith
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.platform.LocalContext

/**
 * Detects low-RAM devices or users who reduced system animator scale so
 * bidirectional transitions stay snappy and GPU-friendly without frame drops.
 */
@Composable
fun rememberIsLowEndDevice(): Boolean {
  val context = LocalContext.current
  return remember(context) {
    val am = context.getSystemService(Context.ACTIVITY_SERVICE) as? ActivityManager
    val lowRam = am?.isLowRamDevice == true || (am?.memoryClass ?: 256) <= 192
    val animScale = runCatching {
      Settings.Global.getFloat(context.contentResolver, Settings.Global.ANIMATOR_DURATION_SCALE, 1f)
    }.getOrDefault(1f)
    lowRam || animScale <= 0.1f
  }
}

/**
 * Lightweight GPU-only horizontal bidirectional transition (slide + alpha).
 * Uses fractional translation without layout re-measurement or shadows.
 */
fun bidirectionalHorizontalSpec(
  forward: Boolean,
  lowEnd: Boolean
): ContentTransform {
  val enterMs = if (lowEnd) 140 else 210
  val exitMs = if (lowEnd) 110 else 160
  val enterShift = if (lowEnd) 7 else 5
  val exitShift = if (lowEnd) 8 else 6
  return if (forward) {
    ContentTransform(
      targetContentEnter = slideInHorizontally(tween(enterMs, easing = FastOutSlowInEasing)) { it / enterShift } +
        fadeIn(tween(enterMs)),
      initialContentExit = slideOutHorizontally(tween(exitMs, easing = FastOutSlowInEasing)) { -it / exitShift } +
        fadeOut(tween(exitMs)),
      sizeTransform = SizeTransform(clip = false)
    )
  } else {
    ContentTransform(
      targetContentEnter = slideInHorizontally(tween(enterMs, easing = FastOutSlowInEasing)) { -it / enterShift } +
        fadeIn(tween(enterMs)),
      initialContentExit = slideOutHorizontally(tween(exitMs, easing = FastOutSlowInEasing)) { it / exitShift } +
        fadeOut(tween(exitMs)),
      sizeTransform = SizeTransform(clip = false)
    )
  }
}

/**
 * Lightweight GPU-only vertical bidirectional transition for sheets and pills.
 */
fun bidirectionalVerticalSpec(
  upward: Boolean,
  lowEnd: Boolean
): ContentTransform {
  val enterMs = if (lowEnd) 150 else 220
  val exitMs = if (lowEnd) 120 else 170
  val shift = if (lowEnd) 6 else 5
  return if (upward) {
    ContentTransform(
      targetContentEnter = slideInVertically(tween(enterMs, easing = FastOutSlowInEasing)) { it / shift } +
        fadeIn(tween(enterMs)),
      initialContentExit = slideOutVertically(tween(exitMs, easing = FastOutSlowInEasing)) { it / shift } +
        fadeOut(tween(exitMs)),
      sizeTransform = SizeTransform(clip = false)
    )
  } else {
    ContentTransform(
      targetContentEnter = slideInVertically(tween(enterMs, easing = FastOutSlowInEasing)) { -it / shift } +
        fadeIn(tween(enterMs)),
      initialContentExit = slideOutVertically(tween(exitMs, easing = FastOutSlowInEasing)) { -it / shift } +
        fadeOut(tween(exitMs)),
      sizeTransform = SizeTransform(clip = false)
    )
  }
}

/**
 * Crisp scale+fade bidirectional morph for compact stateful icons (Play/Pause, Favorite).
 */
fun bidirectionalIconSpec(lowEnd: Boolean): ContentTransform {
  val ms = if (lowEnd) 110 else 150
  return (scaleIn(tween(ms, easing = FastOutSlowInEasing), initialScale = 0.84f) +
    fadeIn(tween(ms))) togetherWith
    (scaleOut(tween(ms, easing = FastOutSlowInEasing), targetScale = 0.84f) +
      fadeOut(tween(ms)))
}
