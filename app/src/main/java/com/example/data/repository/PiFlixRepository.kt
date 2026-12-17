package com.example.data.repository

import android.content.Context
import android.net.Uri
import android.provider.OpenableColumns
import com.example.data.local.OfflineMediaDao
import com.example.data.local.OfflineMediaEntity
import com.example.data.local.OfflineStatus
import com.example.data.preferences.ServerProfile
import com.example.data.preferences.SessionPreferences
import com.example.data.preferences.ThemeMode
import com.example.data.remote.BookDto
import com.example.data.remote.BookProgressRequest
import com.example.data.remote.BooksResponseDto
import com.example.data.remote.ContinueItemDto
import com.example.data.remote.CreatePlaylistRequest
import com.example.data.remote.FromQueuePlaylistRequest
import com.example.data.remote.LoginRequest
import com.example.data.remote.LoudnessResponseDto
import com.example.data.remote.LyricsResponseDto
import com.example.data.remote.MarkSeasonRequest
import com.example.data.remote.MarkWatchedRequest
import com.example.data.remote.MediaItemDto
import com.example.data.remote.NetworkModule
import com.example.data.remote.PartyChatRequest
import com.example.data.remote.PartyCreateRequest
import com.example.data.remote.PartyJoinRequest
import com.example.data.remote.PartyStateUpdateRequest
import com.example.data.remote.PiFlixApi
import com.example.data.remote.PlaybackSaveRequest
import com.example.data.remote.PlaylistDetailDto
import com.example.data.remote.PlaylistDto
import com.example.data.remote.PlaylistTrackRequest
import com.example.data.remote.ResumeStateDto
import com.example.data.remote.SmartMixDetailDto
import com.example.data.remote.SmartMixDto
import com.example.data.remote.StatsResponseDto
import com.example.data.remote.WatchPartyStateDto
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.MediaType.Companion.toMediaTypeOrNull
import okhttp3.MultipartBody
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import kotlin.math.pow

data class SubtitleTrackInfo(
  val index: Int,
  val label: String,
  val url: String
)

data class ServerStatus(
  val reachable: Boolean,
  val normalizedUrl: String,
  val message: String
)

class PiFlixRepository(
  private val context: Context,
  val preferences: SessionPreferences,
  val network: NetworkModule,
  private val offlineDao: OfflineMediaDao
) {
  private val api: PiFlixApi get() = network.api

  suspend fun checkServerConnection(rawUrl: String): ServerStatus = withContext(Dispatchers.IO) {
    val normalized = SessionPreferences.normalizeServerUrl(rawUrl)
    if (normalized.isBlank()) {
      return@withContext ServerStatus(false, "", "Enter a Pi Flix domain such as https://piflixofficial.dpdns.org")
    }
    val host = SessionPreferences.extractHostLabel(normalized)
    runCatching {
      val resp = api.meWithBase(normalized)
      val bodyText = if (resp.isSuccessful) {
        resp.body()?.let { if (it.app == "piflix" || it.success) "ok" else null }
      } else {
        resp.errorBody()?.string()
      }
      when {
        resp.code() == 200 -> ServerStatus(true, normalized, "Online • $host")
        resp.code() == 401 && bodyText?.contains("success", ignoreCase = true) == true ->
          ServerStatus(true, normalized, "Online & ready • $host")
        resp.code() == 404 ->
          ServerStatus(false, normalized, "Server reached ($host), but Pi Flix /api/app/me returned 404")
        else ->
          ServerStatus(false, normalized, "Server $host responded HTTP ${resp.code()}")
      }
    }.getOrElse { err ->
      ServerStatus(false, normalized, explainNetworkError(err, host))
    }
  }

  suspend fun login(rawUrl: String, username: String, password: String): Result<Unit> =
    withContext(Dispatchers.IO) {
      val normalizedUrl = SessionPreferences.normalizeServerUrl(rawUrl)
      if (normalizedUrl.isBlank()) {
        return@withContext Result.failure(IllegalArgumentException("Enter a valid Pi Flix server domain or IP"))
      }
      val cleanUser = username.trim()
      if (cleanUser.isBlank() || password.isEmpty()) {
        return@withContext Result.failure(IllegalArgumentException("Enter your username and passcode"))
      }

      runCatching {
        network.updateCredentials(normalizedUrl, "")
        val attemptCandidates = buildList {
          add(cleanUser to password)
          val lower = cleanUser.lowercase()
          if (lower != cleanUser) {
            add(lower to password)
          } else {
            val titled = cleanUser.replaceFirstChar { if (it.isLowerCase()) it.titlecase() else it.toString() }
            if (titled != cleanUser) add(titled to password)
          }
          val trimmedPass = password.trim()
          if (trimmedPass.isNotEmpty() && trimmedPass != password) {
            add(cleanUser to trimmedPass)
          }
        }.distinct()

        var finalError: String? = null
        var loggedInBody: com.example.data.remote.LoginResponseDto? = null
        var matchedUsername = cleanUser

        for ((candidateUser, candidatePass) in attemptCandidates) {
          val response = api.loginWithBase(
            baseUrl = normalizedUrl,
            body = LoginRequest(username = candidateUser, password = candidatePass)
          )
          if (response.isSuccessful) {
            val body = response.body()
            if (body != null && body.success && !body.token.isNullOrBlank()) {
              loggedInBody = body
              matchedUsername = body.username ?: candidateUser
              break
            }
            finalError = body?.error ?: "Invalid username or passcode."
            if (response.code() != 401) break
          } else {
            val errText = response.errorBody()?.string().orEmpty()
            val parsedErr = parseLoginError(errText)
            finalError = when {
              !parsedErr.isNullOrBlank() -> parsedErr
              errText.contains("<html", ignoreCase = true) || errText.contains("<!doctype", ignoreCase = true) ->
                "Server at ${SessionPreferences.extractHostLabel(normalizedUrl)} returned HTTP ${response.code()} instead of Pi Flix login JSON."
              else -> "Login failed (HTTP ${response.code()})"
            }
            // Only retry case/whitespace variations on 401 invalid credentials
            if (response.code() != 401) {
              break
            }
          }
        }

        if (loggedInBody == null) {
          val webLoggedIn = attemptWebFormLogin(normalizedUrl, cleanUser, password)
          if (webLoggedIn) {
            return@runCatching
          }
          val host = SessionPreferences.extractHostLabel(normalizedUrl)
          val msg = finalError ?: "Invalid username or passcode."
          val friendly = if (msg.contains("Invalid username", ignoreCase = true)) {
            "$msg Try tapping \"Sign In via Website\" below — it uses your exact browser login and auto-syncs into the app."
          } else {
            msg
          }
          throw IllegalStateException(friendly)
        }

        val token = loggedInBody.token!!
        network.updateCredentials(normalizedUrl, token)
        preferences.saveLoginSession(
          rawUrl = normalizedUrl,
          username = matchedUsername,
          token = token,
          role = loggedInBody.role ?: "user"
        )
      }.recoverCatching { err ->
        if (err is IllegalStateException || err is IllegalArgumentException) throw err
        throw IllegalStateException(explainNetworkError(err, SessionPreferences.extractHostLabel(normalizedUrl)), err)
      }
    }

  suspend fun verifyAndSaveWebCookie(rawUrl: String, rawCookieHeader: String): Result<Unit> =
    withContext(Dispatchers.IO) {
      val normalizedUrl = SessionPreferences.normalizeServerUrl(rawUrl)
      val cookieHeader = rawCookieHeader.trim()
      if (normalizedUrl.isBlank() || cookieHeader.isBlank()) {
        return@withContext Result.failure(IllegalArgumentException("No website session cookie found yet."))
      }
      runCatching {
        val meReq = Request.Builder()
          .url("$normalizedUrl/api/app/me")
          .header("User-Agent", "PiFlixAndroid/1.0")
          .header("Cookie", cookieHeader)
          .get()
          .build()
        val meBody = network.okHttpClient.newCall(meReq).execute().use { resp ->
          if (!resp.isSuccessful) {
            throw IllegalStateException("Website login not completed yet (HTTP ${resp.code})")
          }
          val json = resp.body?.string().orEmpty()
          network.moshi.adapter(com.example.data.remote.MeResponseDto::class.java).fromJson(json)
        } ?: throw IllegalStateException("Unexpected response from /api/app/me")

        if (!meBody.success || meBody.username.isNullOrBlank()) {
          throw IllegalStateException("Please finish signing in on the Pi Flix page.")
        }

        val csrf = runCatching {
          val homeReq = Request.Builder()
            .url("$normalizedUrl/")
            .header("User-Agent", "PiFlixAndroid/1.0")
            .header("Cookie", cookieHeader)
            .get()
            .build()
          network.okHttpClient.newCall(homeReq).execute().use { r ->
            NetworkModule.extractCsrfFromHtml(r.body?.string().orEmpty())
          }
        }.getOrNull()

        val storedToken = "${NetworkModule.COOKIE_PREFIX}$cookieHeader"
        network.updateCredentials(normalizedUrl, storedToken)
        if (!csrf.isNullOrBlank()) {
          network.setCsrfToken(csrf)
        }
        preferences.saveLoginSession(
          rawUrl = normalizedUrl,
          username = meBody.username,
          token = storedToken,
          role = meBody.role ?: "user"
        )
      }
    }

  private suspend fun attemptWebFormLogin(
    normalizedUrl: String,
    username: String,
    password: String
  ): Boolean {
    return runCatching {
      val cookieMap = java.util.concurrent.ConcurrentHashMap<String, okhttp3.Cookie>()
      val formClient = network.okHttpClient.newBuilder()
        .cookieJar(object : okhttp3.CookieJar {
          override fun saveFromResponse(url: okhttp3.HttpUrl, cookies: List<okhttp3.Cookie>) {
            cookies.forEach { cookieMap[it.name] = it }
          }

          override fun loadForRequest(url: okhttp3.HttpUrl): List<okhttp3.Cookie> =
            cookieMap.values.toList()
        })
        .build()

      // 1. Fetch login page or home page to get CSRF token and cookies
      val html = formClient.newCall(
        Request.Builder().url("$normalizedUrl/login").get().build()
      ).execute().use { it.body?.string().orEmpty() }

      var csrfToken = NetworkModule.extractCsrfFromHtml(html)
      if (csrfToken.isNullOrBlank()) {
        val homeHtml = formClient.newCall(
          Request.Builder().url("$normalizedUrl/").get().build()
        ).execute().use { it.body?.string().orEmpty() }
        csrfToken = NetworkModule.extractCsrfFromHtml(homeHtml)
      }

      if (csrfToken.isNullOrBlank()) {
        csrfToken = cookieMap["XSRF-TOKEN"]?.value
          ?: cookieMap["csrf_token"]?.value
          ?: cookieMap["_csrf"]?.value
          ?: cookieMap["csrf"]?.value
      }

      val tokenVal = csrfToken ?: ""

      val formBuilder = okhttp3.FormBody.Builder()
        .add("username", username)
        .add("password", password)
        .add("remember", "1")

      if (tokenVal.isNotBlank()) {
        formBuilder.add("csrf_token", tokenVal)
        formBuilder.add("_csrf", tokenVal)
        formBuilder.add("csrf", tokenVal)
        formBuilder.add("_token", tokenVal)
        formBuilder.add("csrfmiddlewaretoken", tokenVal)
      }

      val postReqBuilder = Request.Builder()
        .url("$normalizedUrl/login")
        .post(formBuilder.build())

      if (tokenVal.isNotBlank()) {
        postReqBuilder.header("X-CSRF-Token", tokenVal)
        postReqBuilder.header("X-XSRF-TOKEN", tokenVal)
      }

      formClient.newCall(postReqBuilder.build()).execute().close()

      val cookieHeader = cookieMap.values.joinToString("; ") { "${it.name}=${it.value}" }
      if (cookieHeader.isBlank()) return false
      verifyAndSaveWebCookie(normalizedUrl, cookieHeader).isSuccess
    }.getOrDefault(false)
  }

  suspend fun registerAccount(rawUrl: String, username: String, password: String): Result<String> =
    withContext(Dispatchers.IO) {
      val normalizedUrl = SessionPreferences.normalizeServerUrl(rawUrl)
      val cleanUser = username.trim()
      if (normalizedUrl.isBlank() || cleanUser.isBlank() || password.isEmpty()) {
        return@withContext Result.failure(IllegalArgumentException("Enter domain, username, and passcode"))
      }
      runCatching {
        val cookieStore = mutableMapOf<String, MutableList<okhttp3.Cookie>>()
        val regClient = network.okHttpClient.newBuilder()
          .cookieJar(object : okhttp3.CookieJar {
            override fun saveFromResponse(url: okhttp3.HttpUrl, cookies: List<okhttp3.Cookie>) {
              cookieStore[url.host] = cookies.toMutableList()
            }

            override fun loadForRequest(url: okhttp3.HttpUrl): List<okhttp3.Cookie> =
              cookieStore[url.host].orEmpty()
          })
          .build()

        val getResp = regClient.newCall(
          Request.Builder().url("$normalizedUrl/register").get().build()
        ).execute()
        val html = getResp.use { it.body?.string().orEmpty() }
        val csrfMatch = Regex("""name=["']csrf_token["'][^>]*value=["']([^"']+)["']""")
          .find(html)
          ?: Regex("""value=["']([^"']+)["'][^>]*name=["']csrf_token["']""").find(html)
        val csrfToken = csrfMatch?.groupValues?.getOrNull(1).orEmpty()

        val form = okhttp3.FormBody.Builder()
          .add("csrf_token", csrfToken)
          .add("username", cleanUser)
          .add("password", password)
          .build()

        val postResp = regClient.newCall(
          Request.Builder().url("$normalizedUrl/register").post(form).build()
        ).execute()
        postResp.use { resp ->
          val body = resp.body?.string().orEmpty()
          if (!resp.isSuccessful) {
            val clean = body.replace(Regex("<[^>]+>"), " ").replace(Regex("\\s+"), " ").trim()
            throw IllegalStateException(clean.ifBlank { "Registration failed (HTTP ${resp.code})" })
          }
          "Account submitted for \"$cleanUser\". Ask your Pi Flix admin to approve your account (or sign in right away if you are the first admin)."
        }
      }.recoverCatching { err ->
        if (err is IllegalStateException) throw err
        throw IllegalStateException(explainNetworkError(err, SessionPreferences.extractHostLabel(normalizedUrl)), err)
      }
    }

  private fun parseLoginError(errText: String): String? {
    if (errText.isBlank()) return null
    return runCatching {
      network.moshi.adapter(com.example.data.remote.LoginResponseDto::class.java).fromJson(errText)?.error
    }.getOrNull()
  }

  private fun explainNetworkError(err: Throwable, host: String): String {
    return when (err) {
      is java.net.UnknownHostException -> "Cannot find $host. Check your internet connection or domain spelling."
      is javax.net.ssl.SSLException -> "SSL/HTTPS handshake failed for $host (${err.localizedMessage ?: "certificate error"})."
      is java.net.SocketTimeoutException -> "Timed out connecting to $host. Check if your Pi Flix server is online."
      is java.net.ConnectException -> "Connection refused by $host."
      else -> err.message ?: "Unable to reach $host"
    }
  }

  suspend fun validateSession(): Boolean = withContext(Dispatchers.IO) {
    val session = preferences.getCurrentSession()
    if (!session.isAuthenticated) return@withContext false
    network.updateCredentials(session.baseUrl, session.token)
    runCatching {
      val resp = api.me()
      resp.isSuccessful && resp.body()?.success == true
    }.getOrDefault(false)
  }

  suspend fun switchServer(profile: ServerProfile) {
    network.updateCredentials(profile.baseUrl, profile.token)
    preferences.switchServer(profile)
  }

  suspend fun removeServer(serverId: String) = preferences.removeServer(serverId)

  suspend fun signOut() {
    preferences.signOutActiveSession()
    val updated = preferences.getCurrentSession()
    network.updateCredentials(updated.baseUrl, updated.token)
  }

  suspend fun setThemeMode(mode: ThemeMode) = preferences.setThemeMode(mode)

  suspend fun setNormalizeVolume(enabled: Boolean) = preferences.setNormalizeVolume(enabled)

  suspend fun setAutoMixMode(mode: String) = preferences.setAutoMixMode(mode)

  // --- Music ---

  suspend fun getItems(
    tab: String = "audio",
    sort: String = "added",
    query: String = "",
    limit: Int? = null
  ): Result<List<MediaItemDto>> = withContext(Dispatchers.IO) {
    val cleanQuery = query.trim().ifBlank { null }
    val validLimit = limit?.takeIf { it > 0 }
    runCatching { api.getItems(tab = tab, sort = sort, query = cleanQuery, limit = validLimit) }
  }

  suspend fun getSmartMixes(): Result<List<SmartMixDto>> = withContext(Dispatchers.IO) {
    runCatching { api.getSmartMixes() }
  }

  suspend fun getSmartMixDetail(slug: String): Result<SmartMixDetailDto> = withContext(Dispatchers.IO) {
    runCatching { api.getSmartMixDetail(slug) }
  }

  suspend fun getPlaylists(): Result<List<PlaylistDto>> = withContext(Dispatchers.IO) {
    runCatching { api.getPlaylists() }
  }

  suspend fun getPlaylistDetail(id: Int): Result<PlaylistDetailDto> = withContext(Dispatchers.IO) {
    runCatching { api.getPlaylistDetail(id) }
  }

  suspend fun createPlaylist(name: String): Result<Unit> = withContext(Dispatchers.IO) {
    runCatching {
      val res = api.createPlaylist(CreatePlaylistRequest(name.trim()))
      if (res.success == false) throw IllegalStateException(res.error ?: "Could not create playlist")
    }
  }

  suspend fun importPlaylist(url: String): Result<Unit> = withContext(Dispatchers.IO) {
    runCatching {
      val res = api.importPlaylist(com.example.data.remote.ImportPlaylistRequest(url.trim()))
      if (res.success == false) throw IllegalStateException(res.error ?: "Could not import playlist")
    }
  }

  suspend fun addTrackToPlaylist(playlistId: Int, trackId: Int): Result<Unit> = withContext(Dispatchers.IO) {
    runCatching {
      val res = api.addTrackToPlaylist(playlistId, PlaylistTrackRequest(trackId))
      if (res.success == false) throw IllegalStateException(res.error ?: "Could not add track")
    }
  }

  suspend fun removeTrackFromPlaylist(playlistId: Int, trackId: Int): Result<Unit> = withContext(Dispatchers.IO) {
    runCatching {
      api.removeTrackFromPlaylist(playlistId, PlaylistTrackRequest(trackId))
      Unit
    }
  }

  suspend fun deletePlaylist(playlistId: Int): Result<Unit> = withContext(Dispatchers.IO) {
    runCatching {
      api.deletePlaylist(playlistId)
      Unit
    }
  }

  suspend fun saveQueueAsPlaylist(name: String, trackIds: List<Int>): Result<Unit> = withContext(Dispatchers.IO) {
    runCatching {
      val res = api.createPlaylistFromQueue(FromQueuePlaylistRequest(name.trim(), trackIds))
      if (res.success == false) throw IllegalStateException(res.error ?: "Failed to save queue")
    }
  }

  suspend fun checkFavorite(trackId: Int): Boolean = withContext(Dispatchers.IO) {
    runCatching { api.checkFavorite(trackId).favorited }.getOrDefault(false)
  }

  suspend fun toggleFavorite(trackId: Int): Result<Boolean> = withContext(Dispatchers.IO) {
    runCatching { api.toggleFavorite(trackId).favorited }
  }

  suspend fun getSeedMix(
    seedTrackId: Int,
    vibe: Boolean = false,
    excludeIds: List<Int> = emptyList(),
    count: Int = 25
  ): Result<List<MediaItemDto>> = withContext(Dispatchers.IO) {
    runCatching {
      api.getSeedMix(
        trackId = seedTrackId,
        count = count,
        mode = if (vibe) "vibe" else null,
        exclude = if (excludeIds.isEmpty()) null else excludeIds.joinToString(",")
      )
    }
  }

  suspend fun getLyrics(trackId: Int): Result<LyricsResponseDto> = withContext(Dispatchers.IO) {
    val offline = offlineDao.getByItem(trackId, "audio")
    if (offline != null && offline.localLyricsJson.isNotBlank()) {
      val cached = runCatching {
        network.moshi.adapter(LyricsResponseDto::class.java).fromJson(offline.localLyricsJson)
      }.getOrNull()
      if (cached != null && (cached.found || cached.lines.isNotEmpty())) {
        return@withContext Result.success(cached)
      }
    }
    val remoteResult = runCatching { api.getLyrics(trackId) }
    val remoteLyrics = remoteResult.getOrNull()
    if (remoteLyrics != null && (remoteLyrics.found || remoteLyrics.lines.isNotEmpty()) && offline != null) {
      val json = runCatching {
        network.moshi.adapter(LyricsResponseDto::class.java).toJson(remoteLyrics)
      }.getOrNull()
      if (!json.isNullOrBlank()) {
        offlineDao.upsert(offline.copy(localLyricsJson = json, updatedAt = System.currentTimeMillis()))
      }
    }
    if (remoteResult.isFailure && offline != null && offline.localLyricsJson.isNotBlank()) {
      val fallbackCached = runCatching {
        network.moshi.adapter(LyricsResponseDto::class.java).fromJson(offline.localLyricsJson)
      }.getOrNull()
      if (fallbackCached != null) {
        return@withContext Result.success(fallbackCached)
      }
    }
    remoteResult
  }

  suspend fun analyzeLoudness(trackId: Int): LoudnessResponseDto? = withContext(Dispatchers.IO) {
    runCatching { api.analyzeLoudness(trackId) }.getOrNull()
  }

  suspend fun recordPlay(trackId: Int) = withContext(Dispatchers.IO) {
    runCatching { api.recordPlay(trackId) }
  }

  suspend fun getStats(period: String = "month"): Result<StatsResponseDto> = withContext(Dispatchers.IO) {
    runCatching { api.getStats(period) }
  }

  // --- Video & Series ---

  suspend fun getContinueWatching(): Result<List<ContinueItemDto>> = withContext(Dispatchers.IO) {
    runCatching { api.getContinueWatching() }
  }

  suspend fun getResumeState(): Result<ResumeStateDto> = withContext(Dispatchers.IO) {
    runCatching { api.getResumeState() }
  }

  suspend fun getSeriesEpisodes(showName: String): Result<List<MediaItemDto>> = withContext(Dispatchers.IO) {
    runCatching { api.getSeriesEpisodes(showName) }
  }

  suspend fun savePlayback(trackId: Int, positionSec: Double, durationSec: Double, finished: Boolean) =
    withContext(Dispatchers.IO) {
      runCatching {
        api.savePlayback(
          PlaybackSaveRequest(
            trackId = trackId,
            position = positionSec,
            duration = durationSec,
            finished = finished
          )
        )
      }
    }

  suspend fun markWatched(trackId: Int, watched: Boolean): Result<Unit> = withContext(Dispatchers.IO) {
    runCatching {
      api.markWatched(MarkWatchedRequest(trackId, watched))
      Unit
    }
  }

  suspend fun markSeasonWatched(showTitle: String, season: Int?, watched: Boolean): Result<Unit> =
    withContext(Dispatchers.IO) {
      runCatching {
        api.markSeasonWatched(MarkSeasonRequest(showTitle, season, watched))
        Unit
      }
    }

  suspend fun discoverSubtitles(itemId: Int): List<SubtitleTrackInfo> = withContext(Dispatchers.IO) {
    val offline = offlineDao.getByItem(itemId, "video")
    if (offline != null && offline.localSubtitlePath.isNotBlank()) {
      return@withContext listOf(
        SubtitleTrackInfo(
          index = 0,
          label = "Offline Subtitles",
          url = "file://${offline.localSubtitlePath}"
        )
      )
    }
    val tracks = mutableListOf<SubtitleTrackInfo>()
    for (idx in 0..5) {
      val resp = runCatching { api.checkSubtitleTrack(itemId, idx) }.getOrNull()
      if (resp != null && resp.isSuccessful) {
        val url = network.resolveUrl("/api/subtitles/$itemId/$idx.vtt") ?: continue
        tracks.add(SubtitleTrackInfo(idx, "Subtitle Track ${idx + 1}", url))
      } else {
        break
      }
    }
    tracks
  }

  // --- Books ---

  suspend fun getBooks(): Result<BooksResponseDto> = withContext(Dispatchers.IO) {
    runCatching { api.getBooks() }
  }

  suspend fun saveBookProgress(bookId: Int, page: Int, totalPages: Int?) = withContext(Dispatchers.IO) {
    runCatching { api.saveBookProgress(bookId, BookProgressRequest(page, totalPages)) }
  }

  suspend fun rescanBooks(): Result<Boolean> = withContext(Dispatchers.IO) {
    runCatching { api.rescanBooks().ok }
  }

  suspend fun refreshLibrary(): Result<Boolean> = withContext(Dispatchers.IO) {
    runCatching { api.refreshLibrary().ok }
  }

  suspend fun uploadBookPdf(uri: Uri): Result<String> = withContext(Dispatchers.IO) {
    runCatching {
      val resolver = context.contentResolver
      var fileName = "document.pdf"
      resolver.query(uri, null, null, null, null)?.use { cursor ->
        val nameIdx = cursor.getColumnIndex(OpenableColumns.DISPLAY_NAME)
        if (nameIdx >= 0 && cursor.moveToFirst()) {
          fileName = cursor.getString(nameIdx) ?: fileName
        }
      }
      if (!fileName.lowercase().endsWith(".pdf")) {
        fileName = "$fileName.pdf"
      }
      val bytes = resolver.openInputStream(uri)?.use { it.readBytes() }
        ?: throw IllegalStateException("Could not read selected PDF")
      val reqBody = bytes.toRequestBody("application/pdf".toMediaTypeOrNull())
      val part = MultipartBody.Part.createFormData("files", fileName, reqBody)
      val resp = api.uploadBook(listOf(part))
      if (!resp.isSuccessful) {
        throw IllegalStateException("Upload failed (${resp.code()})")
      }
      fileName
    }
  }

  suspend fun fetchBookPdfBytes(book: BookDto): Result<ByteArray> = withContext(Dispatchers.IO) {
    val offline = offlineDao.getByItem(book.id, "book")
    if (offline != null && offline.status == OfflineStatus.COMPLETED && offline.localMediaPath.isNotBlank()) {
      val file = java.io.File(offline.localMediaPath)
      if (file.exists()) {
        return@withContext Result.success(file.readBytes())
      }
    }
    runCatching {
      val url = network.resolveUrl("/api/books/${book.id}/file")
        ?: throw IllegalStateException("Not connected to server")
      val req = Request.Builder().url(url).build()
      network.okHttpClient.newCall(req).execute().use { resp ->
        if (!resp.isSuccessful) throw IllegalStateException("HTTP ${resp.code}")
        resp.body?.bytes() ?: throw IllegalStateException("Empty PDF response")
      }
    }
  }

  // --- Watch Party ---

  suspend fun createParty(itemId: Int, positionSec: Double = 0.0): Result<WatchPartyStateDto> =
    withContext(Dispatchers.IO) {
      runCatching {
        val resp = api.createParty(PartyCreateRequest(itemId, positionSec))
        if (!resp.isSuccessful) throw IllegalStateException("Failed to create party (${resp.code()})")
        resp.body() ?: throw IllegalStateException("Empty party response")
      }
    }

  suspend fun joinParty(code: String): Result<WatchPartyStateDto> = withContext(Dispatchers.IO) {
    runCatching {
      val resp = api.joinParty(PartyJoinRequest(code.trim().uppercase()))
      if (!resp.isSuccessful) {
        throw IllegalStateException("Room not found or expired")
      }
      resp.body() ?: throw IllegalStateException("Empty party response")
    }
  }

  suspend fun getPartyState(code: String): Result<WatchPartyStateDto> = withContext(Dispatchers.IO) {
    runCatching {
      val resp = api.getPartyState(code.trim().uppercase())
      if (!resp.isSuccessful) throw IllegalStateException("Room closed")
      resp.body() ?: throw IllegalStateException("Empty party state")
    }
  }

  suspend fun updatePartyState(
    code: String,
    itemId: Int? = null,
    playing: Boolean? = null,
    positionSec: Double? = null,
    rate: Double? = null
  ): Result<WatchPartyStateDto> = withContext(Dispatchers.IO) {
    runCatching {
      val resp = api.updatePartyState(
        code.trim().uppercase(),
        PartyStateUpdateRequest(itemId, playing, positionSec, rate)
      )
      if (!resp.isSuccessful) throw IllegalStateException("Failed to sync party")
      resp.body() ?: throw IllegalStateException("Empty party state")
    }
  }

  suspend fun sendPartyChat(code: String, text: String): Result<WatchPartyStateDto> =
    withContext(Dispatchers.IO) {
      runCatching {
        val resp = api.sendPartyChat(code.trim().uppercase(), PartyChatRequest(text.trim()))
        if (!resp.isSuccessful) throw IllegalStateException("Failed to send message")
        resp.body() ?: throw IllegalStateException("Empty chat response")
      }
    }

  suspend fun leaveParty(code: String) = withContext(Dispatchers.IO) {
    runCatching { api.leaveParty(code.trim().uppercase()) }
  }

  // --- Media URL & Offline Resolution ---

  suspend fun resolvePlaybackUri(itemId: Int, mediaType: String): String? {
    val offline = offlineDao.getByItem(itemId, mediaType)
    if (offline != null && offline.status == OfflineStatus.COMPLETED && offline.localMediaPath.isNotBlank()) {
      val file = java.io.File(offline.localMediaPath)
      if (file.exists()) return Uri.fromFile(file).toString()
    }
    return network.resolveUrl("/api/stream/$itemId")
  }

  suspend fun resolveArtworkUri(itemId: Int, mediaType: String, remotePosterPath: String?): String? {
    val offline = offlineDao.getByItem(itemId, mediaType)
    if (offline != null && offline.localCoverPath.isNotBlank()) {
      val file = java.io.File(offline.localCoverPath)
      if (file.exists()) return Uri.fromFile(file).toString()
    }
    val candidate = remotePosterPath ?: "/api/poster/$itemId?w=480"
    return network.resolveUrl(candidate)
  }

  suspend fun getOfflineAudioItems(): List<OfflineMediaEntity> =
    withContext(Dispatchers.IO) { offlineDao.getCompletedAudioSync() }

  companion object {
    fun computeLufsGain(loudnessDb: Double?, peakDb: Double?): Float {
      if (loudnessDb == null) return 1.0f
      val targetLufs = -14.0
      var gainDb = targetLufs - loudnessDb
      if (peakDb != null && peakDb + gainDb > -1.0) {
        gainDb = -1.0 - peakDb
      }
      val linear = 10.0.pow(gainDb / 20.0).toFloat()
      return linear.coerceIn(0.18f, 1.0f)
    }

    fun findActiveLyricIndex(lines: List<com.example.data.remote.LyricLineDto>, positionSec: Double): Int {
      var active = -1
      for (i in lines.indices) {
        val t = lines[i].t ?: continue
        if (t <= positionSec + 0.15) active = i else break
      }
      return active
    }
  }
}
