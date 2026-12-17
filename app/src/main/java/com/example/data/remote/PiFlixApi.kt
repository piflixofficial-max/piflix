package com.example.data.remote

import okhttp3.MultipartBody
import retrofit2.Response
import retrofit2.http.Body
import retrofit2.http.GET
import retrofit2.http.HEAD
import retrofit2.http.Header
import retrofit2.http.Multipart
import retrofit2.http.POST
import retrofit2.http.Part
import retrofit2.http.Path
import retrofit2.http.Query

interface PiFlixApi {

  @POST("api/app/login")
  suspend fun login(@Body body: LoginRequest): Response<LoginResponseDto>

  @POST("api/app/login")
  suspend fun loginWithBase(
    @Header("X-PiFlix-Base-Url") baseUrl: String,
    @Body body: LoginRequest
  ): Response<LoginResponseDto>

  @GET("api/app/me")
  suspend fun me(): Response<MeResponseDto>

  @GET("api/app/me")
  suspend fun meWithBase(
    @Header("X-PiFlix-Base-Url") baseUrl: String
  ): Response<MeResponseDto>

  @GET("api/items")
  suspend fun getItems(
    @Query("tab") tab: String = "audio",
    @Query("sort") sort: String = "added",
    @Query("q") query: String? = null,
    @Query("limit") limit: Int? = null
  ): List<MediaItemDto>

  @GET("api/series/{show}")
  suspend fun getSeriesEpisodes(@Path("show") showName: String): List<MediaItemDto>

  @GET("api/dashboard/continue")
  suspend fun getContinueWatching(): List<ContinueItemDto>

  @GET("api/dashboard/resume")
  suspend fun getResumeState(): ResumeStateDto

  @GET("api/lyrics/{id}")
  suspend fun getLyrics(@Path("id") trackId: Int): LyricsResponseDto

  @POST("api/track/play/{id}")
  suspend fun recordPlay(@Path("id") trackId: Int): OkResponseDto

  @POST("api/playback/save")
  suspend fun savePlayback(@Body body: PlaybackSaveRequest): OkResponseDto

  @POST("api/playback/mark")
  suspend fun markWatched(@Body body: MarkWatchedRequest): OkResponseDto

  @POST("api/playback/mark_season")
  suspend fun markSeasonWatched(@Body body: MarkSeasonRequest): OkResponseDto

  @GET("api/favorites/check/{id}")
  suspend fun checkFavorite(@Path("id") trackId: Int): FavoriteCheckResponseDto

  @POST("api/favorites/toggle/{id}")
  suspend fun toggleFavorite(@Path("id") trackId: Int): FavoriteToggleResponseDto

  @GET("api/mix/seed/{id}")
  suspend fun getSeedMix(
    @Path("id") trackId: Int,
    @Query("n") count: Int = 25,
    @Query("mode") mode: String? = null,
    @Query("exclude") exclude: String? = null
  ): List<MediaItemDto>

  @POST("api/loudness/{id}")
  suspend fun analyzeLoudness(@Path("id") trackId: Int): LoudnessResponseDto

  @GET("api/playlists")
  suspend fun getPlaylists(): List<PlaylistDto>

  @GET("api/playlists/{id}")
  suspend fun getPlaylistDetail(@Path("id") playlistId: Int): PlaylistDetailDto

  @POST("api/playlists/create")
  suspend fun createPlaylist(@Body body: CreatePlaylistRequest): OkResponseDto

  @POST("api/music/import")
  suspend fun importPlaylist(@Body body: ImportPlaylistRequest): OkResponseDto

  @POST("api/playlists/{id}/add")
  suspend fun addTrackToPlaylist(
    @Path("id") playlistId: Int,
    @Body body: PlaylistTrackRequest
  ): OkResponseDto

  @POST("api/playlists/{id}/remove")
  suspend fun removeTrackFromPlaylist(
    @Path("id") playlistId: Int,
    @Body body: PlaylistTrackRequest
  ): OkResponseDto

  @POST("api/playlists/{id}/delete")
  suspend fun deletePlaylist(@Path("id") playlistId: Int): OkResponseDto

  @POST("api/playlists/from_queue")
  suspend fun createPlaylistFromQueue(@Body body: FromQueuePlaylistRequest): OkResponseDto

  @GET("api/smart")
  suspend fun getSmartMixes(): List<SmartMixDto>

  @GET("api/smart/{slug}")
  suspend fun getSmartMixDetail(@Path("slug") slug: String): SmartMixDetailDto

  @GET("api/stats")
  suspend fun getStats(@Query("period") period: String = "month"): StatsResponseDto

  @GET("api/books")
  suspend fun getBooks(): BooksResponseDto

  @POST("api/books/{id}/progress")
  suspend fun saveBookProgress(
    @Path("id") bookId: Int,
    @Body body: BookProgressRequest
  ): OkResponseDto

  @Multipart
  @POST("api/books/upload")
  suspend fun uploadBook(@Part files: List<MultipartBody.Part>): Response<OkResponseDto>

  @POST("api/books/rescan")
  suspend fun rescanBooks(): OkResponseDto

  @POST("api/library/refresh")
  suspend fun refreshLibrary(): OkResponseDto

  @POST("api/party/create")
  suspend fun createParty(@Body body: PartyCreateRequest): Response<WatchPartyStateDto>

  @POST("api/party/join")
  suspend fun joinParty(@Body body: PartyJoinRequest): Response<WatchPartyStateDto>

  @GET("api/party/{code}/state")
  suspend fun getPartyState(@Path("code") code: String): Response<WatchPartyStateDto>

  @POST("api/party/{code}/state")
  suspend fun updatePartyState(
    @Path("code") code: String,
    @Body body: PartyStateUpdateRequest
  ): Response<WatchPartyStateDto>

  @POST("api/party/{code}/chat")
  suspend fun sendPartyChat(
    @Path("code") code: String,
    @Body body: PartyChatRequest
  ): Response<WatchPartyStateDto>

  @POST("api/party/{code}/leave")
  suspend fun leaveParty(@Path("code") code: String): OkResponseDto

  @HEAD("api/subtitles/{id}/{index}.vtt")
  suspend fun checkSubtitleTrack(
    @Path("id") itemId: Int,
    @Path("index") index: Int
  ): Response<Void>
}
