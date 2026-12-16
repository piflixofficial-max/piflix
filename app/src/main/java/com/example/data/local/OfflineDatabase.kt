package com.example.data.local

import android.content.Context
import androidx.room.Dao
import androidx.room.Database
import androidx.room.Entity
import androidx.room.Insert
import androidx.room.OnConflictStrategy
import androidx.room.Query
import androidx.room.Room
import androidx.room.RoomDatabase
import kotlinx.coroutines.flow.Flow

object OfflineStatus {
  const val QUEUED = "QUEUED"
  const val DOWNLOADING = "DOWNLOADING"
  const val COMPLETED = "COMPLETED"
  const val FAILED = "FAILED"
}

@Entity(tableName = "offline_media")
data class OfflineMediaEntity(
  @androidx.room.PrimaryKey val localKey: String,
  val itemId: Int,
  val mediaType: String, // "audio", "video", "book"
  val title: String,
  val subtitle: String = "",
  val albumOrMeta: String = "",
  val serverUrl: String = "",
  val durationSeconds: Double = 0.0,
  val totalPages: Int = 0,
  val localMediaPath: String = "",
  val localCoverPath: String = "",
  val localLyricsJson: String = "",
  val localSubtitlePath: String = "",
  val fileSizeBytes: Long = 0L,
  val status: String = OfflineStatus.QUEUED,
  val progressPercent: Int = 0,
  val errorMessage: String? = null,
  val updatedAt: Long = System.currentTimeMillis()
)

@Dao
interface OfflineMediaDao {

  @Query("SELECT * FROM offline_media ORDER BY updatedAt DESC")
  fun observeAll(): Flow<List<OfflineMediaEntity>>

  @Query("SELECT * FROM offline_media WHERE status = 'COMPLETED' ORDER BY updatedAt DESC")
  fun observeCompleted(): Flow<List<OfflineMediaEntity>>

  @Query("SELECT * FROM offline_media WHERE status = 'COMPLETED' AND mediaType = :mediaType ORDER BY title ASC")
  fun observeCompletedByType(mediaType: String): Flow<List<OfflineMediaEntity>>

  @Query("SELECT * FROM offline_media WHERE localKey = :localKey LIMIT 1")
  suspend fun getByKey(localKey: String): OfflineMediaEntity?

  @Query("SELECT * FROM offline_media WHERE itemId = :itemId AND mediaType = :mediaType LIMIT 1")
  suspend fun getByItem(itemId: Int, mediaType: String): OfflineMediaEntity?

  @Query("SELECT * FROM offline_media WHERE status = 'COMPLETED' AND mediaType = 'audio' ORDER BY title ASC")
  suspend fun getCompletedAudioSync(): List<OfflineMediaEntity>

  @Query("SELECT * FROM offline_media WHERE status = 'QUEUED' ORDER BY updatedAt ASC LIMIT 1")
  suspend fun getNextQueued(): OfflineMediaEntity?

  @Query("SELECT COUNT(*) FROM offline_media WHERE status = 'DOWNLOADING'")
  suspend fun hasDownloading(): Int

  @Insert(onConflict = OnConflictStrategy.REPLACE)
  suspend fun upsert(entity: OfflineMediaEntity)

  @Query("UPDATE offline_media SET status = :status, progressPercent = :progress, errorMessage = :error, updatedAt = :updatedAt WHERE localKey = :localKey")
  suspend fun updateProgress(
    localKey: String,
    status: String,
    progress: Int,
    error: String? = null,
    updatedAt: Long = System.currentTimeMillis()
  )

  @Query("DELETE FROM offline_media WHERE localKey = :localKey")
  suspend fun deleteByKey(localKey: String)
}

@Database(
  entities = [OfflineMediaEntity::class],
  version = 1,
  exportSchema = false
)
abstract class OfflineDatabase : RoomDatabase() {
  abstract fun offlineMediaDao(): OfflineMediaDao

  companion object {
    @Volatile
    private var INSTANCE: OfflineDatabase? = null

    fun getInstance(context: Context): OfflineDatabase {
      return INSTANCE ?: synchronized(this) {
        INSTANCE ?: Room.databaseBuilder(
          context.applicationContext,
          OfflineDatabase::class.java,
          "piflix_offline.db"
        ).fallbackToDestructiveMigration(true)
          .build()
          .also { INSTANCE = it }
      }
    }
  }
}
