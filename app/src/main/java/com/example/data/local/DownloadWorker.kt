package com.example.data.local

import android.app.NotificationChannel
import android.app.NotificationManager
import android.content.Context
import android.content.pm.ServiceInfo
import android.os.Build
import androidx.core.app.NotificationCompat
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.Data
import androidx.work.ExistingWorkPolicy
import androidx.work.ForegroundInfo
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import com.example.PiFlixApplication
import com.example.R
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.Request
import java.io.File
import java.io.FileOutputStream

class DownloadWorker(
  appContext: Context,
  params: WorkerParameters
) : CoroutineWorker(appContext, params) {

  override suspend fun doWork(): Result = withContext(Dispatchers.IO) {
    val localKey = inputData.getString(KEY_LOCAL_KEY) ?: return@withContext Result.failure()
    val itemId = inputData.getInt(KEY_ITEM_ID, -1)
    val mediaType = inputData.getString(KEY_MEDIA_TYPE) ?: return@withContext Result.failure()
    val title = inputData.getString(KEY_TITLE) ?: "Media"
    val posterPath = inputData.getString(KEY_POSTER_PATH)

    if (itemId <= 0) return@withContext Result.failure()

    val app = applicationContext as PiFlixApplication
    val dao = app.offlineDatabase.offlineMediaDao()
    val network = app.networkModule

    val existing = dao.getByKey(localKey)
    val baseUrl = network.currentBaseUrl()
    val token = network.currentToken()
    if (baseUrl.isBlank() || token.isBlank()) {
      dao.updateProgress(localKey, OfflineStatus.FAILED, 0, "Not connected to PiFlix server")
      return@withContext Result.failure()
    }

    setForegroundSafely(title, 0)
    dao.updateProgress(localKey, OfflineStatus.DOWNLOADING, 1, null)

    val itemDir = File(applicationContext.filesDir, "offline/$localKey").apply { mkdirs() }
    val mediaExt = when (mediaType) {
      "book" -> "pdf"
      "video" -> "mp4"
      else -> "mp3"
    }
    val mediaDest = File(itemDir, "media.$mediaExt")
    val mediaPart = File(itemDir, "media.$mediaExt.part")

    val streamEndpoint = if (mediaType == "book") {
      "/api/books/$itemId/file"
    } else {
      "/api/stream/$itemId"
    }
    val streamUrl = network.resolveUrl(streamEndpoint)
      ?: run {
        dao.updateProgress(localKey, OfflineStatus.FAILED, 0, "Invalid server URL")
        return@withContext Result.failure()
      }

    try {
      downloadToFile(
        client = network.okHttpClient,
        url = streamUrl,
        dest = mediaDest,
        part = mediaPart
      ) { pct ->
        dao.updateProgress(localKey, OfflineStatus.DOWNLOADING, pct, null)
        setForegroundSafely(title, pct)
      }

      // Download cover art if available
      var localCover = existing?.localCoverPath.orEmpty()
      val coverEndpoint = when {
        !posterPath.isNullOrBlank() -> posterPath
        mediaType == "book" -> "/api/books/$itemId/cover"
        else -> "/api/poster/$itemId?w=540"
      }
      val coverUrl = network.resolveUrl(coverEndpoint)
      if (!coverUrl.isNullOrBlank()) {
        val coverDest = File(itemDir, "cover.jpg")
        val coverPart = File(itemDir, "cover.jpg.part")
        runCatching {
          downloadToFile(network.okHttpClient, coverUrl, coverDest, coverPart)
          if (coverDest.exists() && coverDest.length() > 100) {
            localCover = coverDest.absolutePath
          }
        }
      }

      // Download lyrics JSON for audio tracks
      var localLyricsJson = existing?.localLyricsJson.orEmpty()
      if (mediaType == "audio") {
        runCatching {
          val lyricsUrl = network.resolveUrl("/api/lyrics/$itemId")
          if (lyricsUrl != null) {
            val req = Request.Builder().url(lyricsUrl).build()
            network.okHttpClient.newCall(req).execute().use { resp ->
              if (resp.isSuccessful) {
                localLyricsJson = resp.body?.string().orEmpty()
              }
            }
          }
        }
      }

      // Download primary VTT subtitle for videos if available
      var localSubPath = existing?.localSubtitlePath.orEmpty()
      if (mediaType == "video") {
        runCatching {
          val subUrl = network.resolveUrl("/api/subtitles/$itemId/0.vtt")
          if (subUrl != null) {
            val subDest = File(itemDir, "sub_0.vtt")
            val subPart = File(itemDir, "sub_0.vtt.part")
            downloadToFile(network.okHttpClient, subUrl, subDest, subPart)
            if (subDest.exists() && subDest.length() > 10) {
              localSubPath = subDest.absolutePath
            }
          }
        }
      }

      val updated = (existing ?: OfflineMediaEntity(
        localKey = localKey,
        itemId = itemId,
        mediaType = mediaType,
        title = title
      )).copy(
        localMediaPath = mediaDest.absolutePath,
        localCoverPath = localCover,
        localLyricsJson = localLyricsJson,
        localSubtitlePath = localSubPath,
        fileSizeBytes = mediaDest.length(),
        status = OfflineStatus.COMPLETED,
        progressPercent = 100,
        errorMessage = null,
        updatedAt = System.currentTimeMillis()
      )
      dao.upsert(updated)
      enqueueNext(dao)
      Result.success()
    } catch (e: Exception) {
      mediaPart.delete()
      dao.updateProgress(
        localKey = localKey,
        status = OfflineStatus.FAILED,
        progress = 0,
        error = e.message ?: "Download failed"
      )
      enqueueNext(dao)
      Result.failure()
    }
  }

  private suspend fun enqueueNext(dao: OfflineMediaDao) {
    runCatching {
      val next = dao.getNextQueued()
      if (next != null) {
        val workManager = WorkManager.getInstance(applicationContext)
        val input = Data.Builder()
          .putString(KEY_LOCAL_KEY, next.localKey)
          .putInt(KEY_ITEM_ID, next.itemId)
          .putString(KEY_MEDIA_TYPE, next.mediaType)
          .putString(KEY_TITLE, next.title)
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
          "download_${next.localKey}",
          ExistingWorkPolicy.REPLACE,
          request
        )
      }
    }
  }

  private suspend fun downloadToFile(
    client: okhttp3.OkHttpClient,
    url: String,
    dest: File,
    part: File,
    onProgress: (suspend (Int) -> Unit)? = null
  ) {
    val req = Request.Builder().url(url).build()
    client.newCall(req).execute().use { response ->
      if (!response.isSuccessful) {
        throw IllegalStateException("HTTP ${response.code}")
      }
      val body = response.body ?: throw IllegalStateException("Empty response body")
      val total = body.contentLength()
      var downloaded = 0L
      var lastPct = -1

      body.byteStream().use { input ->
        FileOutputStream(part).use { output ->
          val buffer = ByteArray(16 * 1024)
          while (true) {
            val read = input.read(buffer)
            if (read <= 0) break
            output.write(buffer, 0, read)
            downloaded += read
            if (onProgress != null && total > 0L) {
              val pct = ((downloaded * 100L) / total).toInt().coerceIn(1, 99)
              if (pct != lastPct && (pct - lastPct >= 3 || pct == 99)) {
                lastPct = pct
                onProgress(pct)
              }
            }
          }
          output.flush()
        }
      }
      if (dest.exists()) dest.delete()
      if (!part.renameTo(dest)) {
        part.copyTo(dest, overwrite = true)
        part.delete()
      }
    }
  }

  private suspend fun setForegroundSafely(title: String, progress: Int) {
    runCatching {
      setForeground(createForegroundInfo(title, progress))
    }
  }

  private fun createForegroundInfo(title: String, progress: Int): ForegroundInfo {
    ensureChannel()
    val notification = NotificationCompat.Builder(applicationContext, CHANNEL_ID)
      .setSmallIcon(R.drawable.ic_launcher_foreground)
      .setContentTitle("Downloading for offline")
      .setContentText(title)
      .setProgress(100, progress, progress <= 0)
      .setOngoing(true)
      .setOnlyAlertOnce(true)
      .build()

    return if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
      ForegroundInfo(
        NOTIFICATION_ID + (inputData.getString(KEY_LOCAL_KEY)?.hashCode()?.and(0xFFF) ?: 0),
        notification,
        ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC
      )
    } else {
      ForegroundInfo(NOTIFICATION_ID, notification)
    }
  }

  private fun ensureChannel() {
    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
      val manager = applicationContext.getSystemService(NotificationManager::class.java) ?: return
      if (manager.getNotificationChannel(CHANNEL_ID) == null) {
        val channel = NotificationChannel(
          CHANNEL_ID,
          "Offline Downloads",
          NotificationManager.IMPORTANCE_LOW
        )
        manager.createNotificationChannel(channel)
      }
    }
  }

  companion object {
    const val KEY_LOCAL_KEY = "local_key"
    const val KEY_ITEM_ID = "item_id"
    const val KEY_MEDIA_TYPE = "media_type"
    const val KEY_TITLE = "title"
    const val KEY_POSTER_PATH = "poster_path"
    private const val CHANNEL_ID = "piflix_downloads"
    private const val NOTIFICATION_ID = 4100
  }
}
