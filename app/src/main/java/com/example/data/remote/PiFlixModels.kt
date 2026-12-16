package com.example.data.remote

import com.squareup.moshi.FromJson
import com.squareup.moshi.Json
import com.squareup.moshi.JsonClass
import com.squareup.moshi.JsonQualifier
import com.squareup.moshi.JsonReader
import com.squareup.moshi.ToJson

@Retention(AnnotationRetention.RUNTIME)
@Target(
  AnnotationTarget.VALUE_PARAMETER,
  AnnotationTarget.FIELD,
  AnnotationTarget.PROPERTY,
  AnnotationTarget.FUNCTION
)
@JsonQualifier
annotation class FlexibleText

class FlexibleTextAdapter {
  @FromJson
  @FlexibleText
  fun fromJson(reader: JsonReader): String? {
    return when (reader.peek()) {
      JsonReader.Token.NULL -> {
        reader.nextNull<Unit>()
        null
      }
      JsonReader.Token.STRING -> reader.nextString()
      JsonReader.Token.NUMBER -> {
        val raw = reader.nextString()
        raw.removeSuffix(".0")
      }
      JsonReader.Token.BOOLEAN -> reader.nextBoolean().toString()
      else -> {
        reader.skipValue()
        null
      }
    }
  }

  @ToJson
  fun toJson(@FlexibleText value: String?): String? = value
}

@JsonClass(generateAdapter = true)
data class LoginRequest(
  val username: String,
  val password: String
)

@JsonClass(generateAdapter = true)
data class LoginResponseDto(
  val success: Boolean = false,
  val token: String? = null,
  val username: String? = null,
  val role: String? = null,
  val error: String? = null
)

@JsonClass(generateAdapter = true)
data class MeResponseDto(
  val success: Boolean = false,
  val username: String? = null,
  val role: String? = null,
  val app: String? = null
)

data class MediaItemDto(
  val id: Int,
  val title: String,
  @Json(name = "media_type") val mediaType: String? = "audio",
  val artist: String? = null,
  val album: String? = null,
  @Json(name = "is_available") val isAvailable: Boolean = true,
  @FlexibleText val year: String? = null,
  val overview: String? = null,
  @Json(name = "play_count") val playCount: Int = 0,
  val poster: String? = null,
  val loudness: Double? = null,
  @Json(name = "peak_db") val peakDb: Double? = null,
  val bpm: Double? = null,
  @Json(name = "musical_key") val musicalKey: String? = null,
  @Json(name = "intro_end") val introEnd: Double? = null,
  @Json(name = "outro_start") val outroStart: Double? = null,
  val analyzed: Boolean = false,
  val duration: Double? = null,
  @Json(name = "is_series") val isSeries: Boolean = false,
  @Json(name = "show_title") val showTitle: String? = null,
  @Json(name = "season_num") val seasonNum: Int? = null,
  @Json(name = "episode_num") val episodeNum: Int? = null,
  val watched: Boolean = false,
  val pct: Int = 0,
  @Json(name = "is_next") val isNext: Boolean = false
)

@JsonClass(generateAdapter = true)
data class ContinueItemDto(
  val id: Int,
  val title: String,
  val label: String? = null,
  @Json(name = "is_next") val isNext: Boolean = false,
  val left: String? = null,
  val pct: Int = 0,
  val poster: String? = null,
  @Json(name = "is_available") val isAvailable: Boolean = true
)

@JsonClass(generateAdapter = true)
data class ResumeStateDto(
  @Json(name = "has_resume") val hasResume: Boolean = false,
  @Json(name = "media_type") val mediaType: String? = null,
  @Json(name = "track_id") val trackId: Int? = null,
  val title: String? = null,
  val artist: String? = null,
  val position: Double = 0.0,
  val duration: Double = 0.0,
  val poster: String? = null
)

@JsonClass(generateAdapter = true)
data class LyricLineDto(
  val t: Double? = null,
  val text: String = ""
)

data class LyricsResponseDto(
  val id: Int = 0,
  val found: Boolean = false,
  val generating: Boolean = false,
  val synced: Boolean = false,
  val instrumental: Boolean = false,
  val source: String? = null,
  val lines: List<LyricLineDto> = emptyList(),
  @FlexibleText val error: String? = null
)

@JsonClass(generateAdapter = true)
data class FavoriteToggleResponseDto(
  val ok: Boolean = false,
  val favorited: Boolean = false
)

@JsonClass(generateAdapter = true)
data class FavoriteCheckResponseDto(
  val favorited: Boolean = false
)

@JsonClass(generateAdapter = true)
data class LoudnessResponseDto(
  val loudness: Double? = null,
  @Json(name = "peak_db") val peakDb: Double? = null
)

@JsonClass(generateAdapter = true)
data class PlaylistDto(
  val id: Int,
  val name: String,
  @Json(name = "count") val count: Int = 0,
  @Json(name = "track_count") val trackCountLegacy: Int = 0,
  val poster: String? = null,
  @Json(name = "posters") val posters: List<String>? = null
) {
  val trackCount: Int
    get() = if (count > 0) count else trackCountLegacy
}

@JsonClass(generateAdapter = true)
data class PlaylistDetailDto(
  val id: Int,
  val name: String,
  val tracks: List<MediaItemDto> = emptyList(),
  val poster: String? = null,
  @Json(name = "posters") val posters: List<String>? = null
) {
  val effectivePosters: List<String>
    get() {
      val p = posters?.filter { it.isNotBlank() }.orEmpty()
      if (p.isNotEmpty()) return p
      if (!poster.isNullOrBlank()) return listOf(poster)
      return tracks.mapNotNull { it.poster?.takeIf { u -> u.isNotBlank() } }.distinct().take(4)
    }
}

@JsonClass(generateAdapter = true)
data class ImportPlaylistRequest(
  val url: String
)

@JsonClass(generateAdapter = true)
data class SmartMixDto(
  val slug: String,
  val title: String,
  val subtitle: String = "",
  val count: Int = 0,
  val poster: String? = null
)

@JsonClass(generateAdapter = true)
data class SmartMixDetailDto(
  val slug: String,
  val title: String,
  val subtitle: String = "",
  val tracks: List<MediaItemDto> = emptyList()
)

@JsonClass(generateAdapter = true)
data class TopSongStatDto(
  val id: Int,
  val title: String,
  val artist: String? = null,
  val plays: Int = 0
)

@JsonClass(generateAdapter = true)
data class TopArtistStatDto(
  val artist: String,
  val plays: Int = 0,
  val songs: Int = 0
)

@JsonClass(generateAdapter = true)
data class StatsResponseDto(
  val period: String = "month",
  @Json(name = "total_plays") val totalPlays: Int = 0,
  @Json(name = "unique_songs") val uniqueSongs: Int = 0,
  val minutes: Int = 0,
  val songs: List<TopSongStatDto> = emptyList(),
  val artists: List<TopArtistStatDto> = emptyList()
)

@JsonClass(generateAdapter = true)
data class BookDto(
  val id: Int,
  val title: String,
  val author: String = "",
  val pages: Int = 0,
  val size: Long = 0L,
  val added: String? = null,
  val page: Int = 1,
  @Json(name = "last_read") val lastRead: String? = null,
  val cover: String? = null
)

@JsonClass(generateAdapter = true)
data class BooksResponseDto(
  val books: List<BookDto> = emptyList(),
  val pending: Boolean = false,
  val admin: Boolean = false
)

@JsonClass(generateAdapter = true)
data class WatchPartyMemberDto(
  val id: String = "",
  val username: String = "",
  @Json(name = "is_host") val isHost: Boolean = false
)

@JsonClass(generateAdapter = true)
data class WatchPartyChatDto(
  val id: Int = 0,
  val user: String = "",
  val text: String = "",
  val ts: Double = 0.0
)

@JsonClass(generateAdapter = true)
data class WatchPartyStateDto(
  val code: String = "",
  @Json(name = "item_id") val itemId: Int? = null,
  @Json(name = "host_id") val hostId: String? = null,
  @Json(name = "host_name") val hostName: String? = null,
  @Json(name = "is_host") val isHost: Boolean = false,
  val kind: String = "video",
  val track: MediaItemDto? = null,
  val playing: Boolean = false,
  val position: Double = 0.0,
  val rate: Double = 1.0,
  val seq: Int = 0,
  val members: List<WatchPartyMemberDto> = emptyList(),
  val chat: List<WatchPartyChatDto> = emptyList(),
  val error: String? = null
)

@JsonClass(generateAdapter = true)
data class OkResponseDto(
  val ok: Boolean = false,
  val success: Boolean? = null,
  val error: String? = null,
  val id: Int? = null,
  @Json(name = "playlist_id") val playlistId: Int? = null,
  val name: String? = null
)

@JsonClass(generateAdapter = true)
data class PlaybackSaveRequest(
  @Json(name = "track_id") val trackId: Int,
  val position: Double,
  val duration: Double,
  val finished: Boolean
)

@JsonClass(generateAdapter = true)
data class MarkWatchedRequest(
  @Json(name = "track_id") val trackId: Int,
  val watched: Boolean
)

@JsonClass(generateAdapter = true)
data class MarkSeasonRequest(
  val show: String,
  val season: Int? = null,
  val watched: Boolean
)

@JsonClass(generateAdapter = true)
data class CreatePlaylistRequest(
  val name: String
)

@JsonClass(generateAdapter = true)
data class PlaylistTrackRequest(
  @Json(name = "track_id") val trackId: Int
)

@JsonClass(generateAdapter = true)
data class FromQueuePlaylistRequest(
  val name: String,
  @Json(name = "track_ids") val trackIds: List<Int>
)

@JsonClass(generateAdapter = true)
data class BookProgressRequest(
  val page: Int,
  val pages: Int? = null
)

@JsonClass(generateAdapter = true)
data class PartyCreateRequest(
  @Json(name = "item_id") val itemId: Int,
  val position: Double = 0.0
)

@JsonClass(generateAdapter = true)
data class PartyJoinRequest(
  val code: String
)

@JsonClass(generateAdapter = true)
data class PartyStateUpdateRequest(
  @Json(name = "item_id") val itemId: Int? = null,
  val playing: Boolean? = null,
  val position: Double? = null,
  val rate: Double? = null
)

@JsonClass(generateAdapter = true)
data class PartyChatRequest(
  val text: String
)
