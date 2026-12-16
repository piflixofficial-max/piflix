package com.example.ui.components

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.AutoStories
import androidx.compose.material.icons.rounded.Movie
import androidx.compose.material.icons.rounded.MusicNote
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import coil.compose.SubcomposeAsyncImage
import coil.request.ImageRequest
import com.example.PiFlixApplication
import java.io.File
import java.util.Locale

@Composable
fun PiFlixArtwork(
  remotePathOrUrl: String?,
  localFilePath: String? = null,
  contentDescription: String?,
  modifier: Modifier = Modifier,
  fallbackIcon: ImageVector = Icons.Rounded.MusicNote,
  contentScale: ContentScale = ContentScale.Crop
) {
  val context = LocalContext.current
  val app = remember(context) { context.applicationContext as PiFlixApplication }
  val dataModel: Any? = remember(remotePathOrUrl, localFilePath) {
    val directLocal = localFilePath?.takeIf { it.isNotBlank() }?.let(::File)?.takeIf { it.exists() && it.length() > 0 }
    if (directLocal != null) {
      directLocal
    } else if (!remotePathOrUrl.isNullOrBlank() && remotePathOrUrl.startsWith("/") && File(remotePathOrUrl).exists()) {
      File(remotePathOrUrl)
    } else if (!remotePathOrUrl.isNullOrBlank() && remotePathOrUrl.startsWith("file://")) {
      remotePathOrUrl
    } else {
      app.networkModule.resolveUrl(remotePathOrUrl)
    }
  }

  Box(
    modifier = modifier.background(
      Brush.linearGradient(
        listOf(
          MaterialTheme.colorScheme.surfaceVariant,
          MaterialTheme.colorScheme.primaryContainer.copy(alpha = 0.55f)
        )
      )
    ),
    contentAlignment = Alignment.Center
  ) {
    if (dataModel != null) {
      SubcomposeAsyncImage(
        model = ImageRequest.Builder(context)
          .data(dataModel)
          .crossfade(true)
          .build(),
        imageLoader = app.networkModule.imageLoader,
        contentDescription = contentDescription,
        contentScale = contentScale,
        modifier = Modifier.fillMaxSize(),
        error = {
          Icon(
            imageVector = fallbackIcon,
            contentDescription = null,
            tint = MaterialTheme.colorScheme.primary.copy(alpha = 0.65f)
          )
        }
      )
    } else {
      Icon(
        imageVector = fallbackIcon,
        contentDescription = contentDescription,
        tint = MaterialTheme.colorScheme.primary.copy(alpha = 0.65f)
      )
    }
  }
}

fun defaultFallbackIconFor(mediaType: String?): ImageVector = when (mediaType) {
  "video" -> Icons.Rounded.Movie
  "book" -> Icons.Rounded.AutoStories
  else -> Icons.Rounded.MusicNote
}

@Composable
fun StatusPillBadge(
  text: String,
  containerColor: Color = MaterialTheme.colorScheme.primaryContainer,
  contentColor: Color = MaterialTheme.colorScheme.onPrimaryContainer,
  modifier: Modifier = Modifier
) {
  Surface(
    shape = RoundedCornerShape(50),
    color = containerColor,
    modifier = modifier
  ) {
    Text(
      text = text,
      style = MaterialTheme.typography.labelSmall,
      color = contentColor,
      modifier = Modifier.padding(horizontal = 8.dp, vertical = 3.dp)
    )
  }
}

fun formatTimeMs(ms: Long): String {
  val totalSec = (ms / 1000L).coerceAtLeast(0L)
  val hours = totalSec / 3600L
  val mins = (totalSec % 3600L) / 60L
  val secs = totalSec % 60L
  return if (hours > 0) {
    String.format(Locale.US, "%d:%02d:%02d", hours, mins, secs)
  } else {
    String.format(Locale.US, "%d:%02d", mins, secs)
  }
}

fun formatTimeSec(sec: Double?): String = formatTimeMs(((sec ?: 0.0) * 1000.0).toLong())

fun formatFileSize(bytes: Long): String {
  if (bytes <= 0L) return "0 MB"
  val kb = bytes / 1024.0
  val mb = kb / 1024.0
  val gb = mb / 1024.0
  return when {
    gb >= 1.0 -> String.format(Locale.US, "%.2f GB", gb)
    mb >= 1.0 -> String.format(Locale.US, "%.1f MB", mb)
    else -> String.format(Locale.US, "%.0f KB", kb)
  }
}
