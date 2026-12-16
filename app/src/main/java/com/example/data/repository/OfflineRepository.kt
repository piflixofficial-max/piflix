package com.example.data.repository

import android.content.Context
import androidx.work.Constraints
import androidx.work.Data
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.WorkManager
import com.example.data.local.DownloadWorker
import com.example.data.local.OfflineMediaDao
import com.example.data.local.OfflineMediaEntity
import com.example.data.local.OfflineStatus
import com.example.data.remote.BookDto
import com.example.data.remote.MediaItemDto
import kotlinx.coroutines.flow.Flow
import java.io.File

class OfflineRepository(
  private val context: Context,
  private val dao: OfflineMediaDao
) {
  private val workManager = WorkManager.getInstance(context.applicationContext)

  fun observeAll(): Flow<List<OfflineMediaEntity>> = dao.observeAll()

  fun observeCompleted(): Flow<List<OfflineMediaEntity>> = dao.observeCompleted()

  fun observeCompletedAudio(): Flow<List<OfflineMediaEntity>> = dao.observeCompletedByType("audio")

  suspend fun getByItem(itemId: Int, mediaType: String): OfflineMediaEntity? =
    dao.getByItem(itemId, mediaType)

  suspend fun getByKey(localKey: String): OfflineMediaEntity? = dao.getByKey(localKey)

  suspend fun enqueueMediaDownload(
    item: MediaItemDto,
    serverUrl: String
  ) {
    val type = if (item.mediaType == "video") "video" else "audio"
    val localKey = keyFor(type, item.id)
    val subtitle = when {
      type == "video" && !item.showTitle.isNullOrBlank() ->
        "${item.showTitle} • S%02dE%02d".format(item.seasonNum ?: 1, item.episodeNum ?: 0)
      type == "video" -> item.year ?: "Movie"
      else -> item.artist ?: "Unknown Artist"
    }
    dao.upsert(
      OfflineMediaEntity(
        localKey = localKey,
        itemId = item.id,
        mediaType = type,
        title = item.title,
        subtitle = subtitle,
        albumOrMeta = item.album ?: item.showTitle.orEmpty(),
        serverUrl = serverUrl,
        durationSeconds = item.duration ?: 0.0,
        status = OfflineStatus.QUEUED,
        progressPercent = 0,
        updatedAt = System.currentTimeMillis()
      )
    )
    triggerQueueIfNeeded()
  }

  suspend fun enqueueBookDownload(
    book: BookDto,
    serverUrl: String
  ) {
    val localKey = keyFor("book", book.id)
    dao.upsert(
      OfflineMediaEntity(
        localKey = localKey,
        itemId = book.id,
        mediaType = "book",
        title = book.title,
        subtitle = book.author.ifBlank { "PDF Book" },
        albumOrMeta = if (book.pages > 0) "${book.pages} pages" else "PDF",
        serverUrl = serverUrl,
        totalPages = book.pages,
        status = OfflineStatus.QUEUED,
        progressPercent = 0,
        updatedAt = System.currentTimeMillis()
      )
    )
    triggerQueueIfNeeded()
  }

  suspend fun enqueuePlaylistDownload(
    tracks: List<MediaItemDto>,
    serverUrl: String
  ) {
    if (tracks.isEmpty()) return
    for (item in tracks) {
      val type = if (item.mediaType == "video") "video" else "audio"
      val localKey = keyFor(type, item.id)
      val subtitle = item.artist ?: "Unknown Artist"
      val existing = dao.getByKey(localKey)
      if (existing?.status == OfflineStatus.COMPLETED) continue

      dao.upsert(
        OfflineMediaEntity(
          localKey = localKey,
          itemId = item.id,
          mediaType = type,
          title = item.title,
          subtitle = subtitle,
          albumOrMeta = item.album.orEmpty(),
          serverUrl = serverUrl,
          durationSeconds = item.duration ?: 0.0,
          status = OfflineStatus.QUEUED,
          progressPercent = 0,
          updatedAt = System.currentTimeMillis()
        )
      )
    }
    triggerQueueIfNeeded()
  }

  suspend fun retryDownload(entity: OfflineMediaEntity) {
    dao.updateProgress(entity.localKey, OfflineStatus.QUEUED, 0, null)
    triggerQueueIfNeeded()
  }

  suspend fun triggerQueueIfNeeded() {
    val downloading = dao.hasDownloading()
    if (downloading > 0) return

    val next = dao.getNextQueued()
    if (next != null) {
      workManager.cancelUniqueWork("download_${next.localKey}")
      enqueueWorker(next.localKey, next.itemId, next.mediaType, next.title, null)
    }
  }

  suspend fun deleteOffline(localKey: String) {
    workManager.cancelUniqueWork("download_$localKey")
    val itemDir = File(context.filesDir, "offline/$localKey")
    if (itemDir.exists()) {
      itemDir.deleteRecursively()
    }
    dao.deleteByKey(localKey)
  }

  private fun enqueueWorker(
    localKey: String,
    itemId: Int,
    mediaType: String,
    title: String,
    posterPath: String?
  ) {
    val input = Data.Builder()
      .putString(DownloadWorker.KEY_LOCAL_KEY, localKey)
      .putInt(DownloadWorker.KEY_ITEM_ID, itemId)
      .putString(DownloadWorker.KEY_MEDIA_TYPE, mediaType)
      .putString(DownloadWorker.KEY_TITLE, title)
      .putString(DownloadWorker.KEY_POSTER_PATH, posterPath)
      .build()

    val request = OneTimeWorkRequestBuilder<DownloadWorker>()
      .setInputData(input)
      .setConstraints(
        Constraints.Builder()
          .setRequiredNetworkType(NetworkType.CONNECTED)
          .build()
      )
      .build()

    workManager.enqueueUniqueWork(
      "download_$localKey",
      ExistingWorkPolicy.REPLACE,
      request
    )
  }

  companion object {
    fun keyFor(mediaType: String, itemId: Int): String = "${mediaType}_$itemId"
  }
}
