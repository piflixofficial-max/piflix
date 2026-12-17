package com.example.ui.screens

import android.app.ActivityManager
import android.content.Context
import android.graphics.Bitmap
import android.graphics.pdf.PdfRenderer
import android.os.ParcelFileDescriptor
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.detectTransformGestures
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.NavigateBefore
import androidx.compose.material.icons.automirrored.rounded.NavigateNext
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Slider
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ColorFilter
import androidx.compose.ui.graphics.ColorMatrix
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.unit.dp
import com.example.data.remote.BookDto
import com.example.ui.components.DetailTopBar
import com.example.ui.components.SwipeBackContainer
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.io.File

enum class ReaderFilter(val label: String) {
  DAY("Day"),
  SEPIA("Sepia"),
  NIGHT("Night")
}

@Composable
fun PdfReaderOverlay(
  book: BookDto,
  pdfBytes: ByteArray?,
  isLoading: Boolean,
  errorMessage: String?,
  onSaveProgress: (Int, Int) -> Unit,
  onBack: () -> Unit
) {
  val context = LocalContext.current
  val isLowRam = remember(context) {
    val am = context.getSystemService(Context.ACTIVITY_SERVICE) as? ActivityManager
    am?.isLowRamDevice == true || (am?.memoryClass ?: 256) <= 192
  }
  var currentPage by remember(book.id) { mutableIntStateOf((book.page - 1).coerceAtLeast(0)) }
  var sliderPage by remember(book.id) { mutableIntStateOf((book.page - 1).coerceAtLeast(0)) }
  var pageCount by remember(book.id) { mutableIntStateOf(book.pages.coerceAtLeast(1)) }
  var renderedBitmap by remember { mutableStateOf<Bitmap?>(null) }
  var readerFilter by remember { mutableStateOf(ReaderFilter.DAY) }
  var zoomScale by remember { mutableFloatStateOf(1f) }
  var panX by remember { mutableFloatStateOf(0f) }
  var panY by remember { mutableFloatStateOf(0f) }

  var rendererHolder by remember { mutableStateOf<Pair<ParcelFileDescriptor, PdfRenderer>?>(null) }

  DisposableEffect(pdfBytes) {
    var tempFile: File? = null
    var pfd: ParcelFileDescriptor? = null
    var renderer: PdfRenderer? = null
    if (pdfBytes != null && pdfBytes.isNotEmpty()) {
      runCatching {
        tempFile = File(context.cacheDir, "reader_${book.id}.pdf").apply {
          writeBytes(pdfBytes)
        }
        pfd = ParcelFileDescriptor.open(tempFile, ParcelFileDescriptor.MODE_READ_ONLY)
        renderer = PdfRenderer(pfd!!)
        pageCount = renderer!!.pageCount.coerceAtLeast(1)
        currentPage = currentPage.coerceIn(0, pageCount - 1)
        sliderPage = currentPage
        rendererHolder = pfd!! to renderer!!
      }
    }
    onDispose {
      runCatching { renderer?.close() }
      runCatching { pfd?.close() }
      tempFile?.delete()
      rendererHolder = null
      renderedBitmap = null
    }
  }

  LaunchedEffect(rendererHolder, currentPage) {
    val pair = rendererHolder ?: return@LaunchedEffect
    val renderer = pair.second
    if (currentPage !in 0 until renderer.pageCount) return@LaunchedEffect
    sliderPage = currentPage

    val maxDim = if (isLowRam) 1280 else 1800
    val bmp = withContext(Dispatchers.IO) {
      renderer.openPage(currentPage).use { page ->
        val rawW = (page.width * 2).coerceAtLeast(720)
        val rawH = (page.height * 2).coerceAtLeast(960)
        val scaleDown = minOf(1f, maxDim.toFloat() / maxOf(rawW, rawH).toFloat())
        val w = (rawW * scaleDown).toInt().coerceAtLeast(1)
        val h = (rawH * scaleDown).toInt().coerceAtLeast(1)
        Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888).apply {
          eraseColor(android.graphics.Color.WHITE)
          page.render(this, null, null, PdfRenderer.Page.RENDER_MODE_FOR_DISPLAY)
        }
      }
    }
    renderedBitmap = bmp
    zoomScale = 1f
    panX = 0f
    panY = 0f
    onSaveProgress(currentPage + 1, pageCount)
  }

  val colorFilter = remember(readerFilter) {
    when (readerFilter) {
      ReaderFilter.DAY -> null
      ReaderFilter.SEPIA -> ColorFilter.colorMatrix(
        ColorMatrix(
          floatArrayOf(
            0.96f, 0f, 0f, 0f, 0f,
            0f, 0.90f, 0f, 0f, -6f,
            0f, 0f, 0.78f, 0f, -12f,
            0f, 0f, 0f, 1f, 0f
          )
        )
      )
      ReaderFilter.NIGHT -> ColorFilter.colorMatrix(
        ColorMatrix(
          floatArrayOf(
            -1f, 0f, 0f, 0f, 255f,
            0f, -1f, 0f, 0f, 250f,
            0f, 0f, -1f, 0f, 240f,
            0f, 0f, 0f, 1f, 0f
          )
        )
      )
    }
  }

  SwipeBackContainer(onBack = onBack, enableDrag = zoomScale <= 1.05f) {
    Column(
      modifier = Modifier
        .fillMaxSize()
        .navigationBarsPadding()
        .testTag("pdf_reader_screen")
    ) {
      DetailTopBar(
        title = book.title,
        subtitle = "Page ${sliderPage + 1} of $pageCount",
        onBack = onBack,
        trailing = {
          Surface(
            shape = RoundedCornerShape(50),
            color = MaterialTheme.colorScheme.surfaceVariant
          ) {
            Row(modifier = Modifier.padding(3.dp)) {
              ReaderFilter.entries.forEach { mode ->
                val active = readerFilter == mode
                Surface(
                  shape = RoundedCornerShape(50),
                  color = if (active) MaterialTheme.colorScheme.primary else Color.Transparent,
                  modifier = Modifier
                    .clip(RoundedCornerShape(50))
                    .clickable { readerFilter = mode }
                ) {
                  Text(
                    text = mode.label,
                    style = MaterialTheme.typography.labelSmall,
                    color = if (active) MaterialTheme.colorScheme.onPrimary else MaterialTheme.colorScheme.onSurfaceVariant,
                    modifier = Modifier.padding(horizontal = 8.dp, vertical = 5.dp)
                  )
                }
              }
            }
          }
        }
      )

      Box(
        modifier = Modifier
          .weight(1f)
          .fillMaxWidth()
          .background(
            when (readerFilter) {
              ReaderFilter.NIGHT -> Color(0xFF100E0F)
              ReaderFilter.SEPIA -> Color(0xFFE7DEC9)
              ReaderFilter.DAY -> MaterialTheme.colorScheme.background
            }
          )
          .pointerInput(Unit) {
            detectTransformGestures { _, pan, zoom, _ ->
              val nextScale = (zoomScale * zoom).coerceIn(1f, 3.5f)
              zoomScale = nextScale
              if (nextScale > 1f) {
                panX += pan.x
                panY += pan.y
              } else {
                panX = 0f
                panY = 0f
              }
            }
          },
        contentAlignment = Alignment.Center
      ) {
        when {
          isLoading -> CircularProgressIndicator(color = MaterialTheme.colorScheme.primary)
          !errorMessage.isNullOrBlank() -> Text(
            text = errorMessage,
            style = MaterialTheme.typography.titleMedium,
            color = MaterialTheme.colorScheme.primary,
            modifier = Modifier.padding(24.dp)
          )
          renderedBitmap != null -> {
            Image(
              bitmap = renderedBitmap!!.asImageBitmap(),
              contentDescription = "Book page ${currentPage + 1}",
              contentScale = ContentScale.Fit,
              colorFilter = colorFilter,
              modifier = Modifier
                .fillMaxSize()
                .padding(8.dp)
                .graphicsLayer {
                  scaleX = zoomScale
                  scaleY = zoomScale
                  translationX = panX
                  translationY = panY
                }
            )
          }
        }
      }

      // Bottom Page Scrubber Bar
      Surface(
        color = MaterialTheme.colorScheme.surface,
        tonalElevation = 4.dp,
        modifier = Modifier.fillMaxWidth()
      ) {
        Row(
          modifier = Modifier
            .fillMaxWidth()
            .padding(horizontal = 12.dp, vertical = 6.dp),
          verticalAlignment = Alignment.CenterVertically,
          horizontalArrangement = Arrangement.spacedBy(8.dp)
        ) {
          IconButton(
            onClick = { if (currentPage > 0) currentPage-- },
            enabled = currentPage > 0,
            modifier = Modifier.size(48.dp)
          ) {
            Icon(Icons.AutoMirrored.Rounded.NavigateBefore, contentDescription = "Previous page")
          }

          Slider(
            value = sliderPage.toFloat(),
            onValueChange = { sliderPage = it.toInt().coerceIn(0, pageCount - 1) },
            onValueChangeFinished = { currentPage = sliderPage },
            valueRange = 0f..(pageCount - 1).coerceAtLeast(1).toFloat(),
            modifier = Modifier.weight(1f)
          )

          IconButton(
            onClick = { if (currentPage + 1 < pageCount) currentPage++ },
            enabled = currentPage + 1 < pageCount,
            modifier = Modifier.size(48.dp)
          ) {
            Icon(Icons.AutoMirrored.Rounded.NavigateNext, contentDescription = "Next page")
          }
        }
      }
    }
  }
}
