package com.example.data.remote

import android.app.ActivityManager
import android.content.Context
import coil.ImageLoader
import com.example.BuildConfig
import com.squareup.moshi.Moshi
import com.squareup.moshi.kotlin.reflect.KotlinJsonAdapterFactory
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.asSharedFlow
import okhttp3.ConnectionPool
import okhttp3.Dispatcher
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import okhttp3.Interceptor
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.logging.HttpLoggingInterceptor
import retrofit2.Retrofit
import retrofit2.converter.moshi.MoshiConverterFactory
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicReference

class NetworkModule(context: Context) {

  private val appContext = context.applicationContext
  private val isLowRamDevice: Boolean by lazy {
    val am = appContext.getSystemService(Context.ACTIVITY_SERVICE) as? ActivityManager
    am?.isLowRamDevice == true || (am?.memoryClass ?: 256) <= 192
  }

  private val activeBaseUrlRef = AtomicReference("")
  private val activeTokenRef = AtomicReference("")
  private val csrfTokenRef = AtomicReference("")

  private val _unauthorizedEvents = MutableSharedFlow<Unit>(extraBufferCapacity = 1)
  val unauthorizedEvents: SharedFlow<Unit> = _unauthorizedEvents.asSharedFlow()

  val moshi: Moshi by lazy {
    Moshi.Builder()
      .add(FlexibleTextAdapter())
      .addLast(KotlinJsonAdapterFactory())
      .build()
  }

  private val sharedPool: ConnectionPool by lazy {
    ConnectionPool(5, 3, TimeUnit.MINUTES)
  }

  private val sharedDispatcher: Dispatcher by lazy {
    Dispatcher().apply {
      maxRequests = if (isLowRamDevice) 24 else 48
      maxRequestsPerHost = if (isLowRamDevice) 6 else 10
    }
  }

  private val helperClient: OkHttpClient by lazy {
    OkHttpClient.Builder()
      .connectionPool(sharedPool)
      .dispatcher(sharedDispatcher)
      .followRedirects(true)
      .followSslRedirects(true)
      .connectTimeout(15, TimeUnit.SECONDS)
      .readTimeout(20, TimeUnit.SECONDS)
      .build()
  }

  private val dynamicBaseUrlInterceptor = Interceptor { chain ->
    val original = chain.request()
    val overrideBase = original.header("X-PiFlix-Base-Url")
    val targetBase = (overrideBase ?: activeBaseUrlRef.get()).trim().trimEnd('/')

    val builder = original.newBuilder().removeHeader("X-PiFlix-Base-Url")
    val rewrittenUrl = rewriteUrl(original.url, targetBase)
    if (rewrittenUrl != null) {
      builder.url(rewrittenUrl)
    }
    chain.proceed(builder.build())
  }

  private val authInterceptor = Interceptor { chain ->
    val original = chain.request()
    val token = activeTokenRef.get()
    val isCookieAuth = token.startsWith(COOKIE_PREFIX)
    val cookieHeader = if (isCookieAuth) token.removePrefix(COOKIE_PREFIX) else ""

    val reqBuilder = original.newBuilder()
    if (original.header("User-Agent") == null) {
      reqBuilder.header("User-Agent", "PiFlixAndroid/1.0")
    }

    val path = original.url.encodedPath
    val isLoginCall = path.endsWith("/api/app/login") || path.endsWith("/login")
    val isMeCheck = path.endsWith("/api/app/me")

    if (!isLoginCall && token.isNotBlank()) {
      if (isCookieAuth) {
        if (original.header("Cookie") == null && cookieHeader.isNotBlank()) {
          reqBuilder.header("Cookie", cookieHeader)
        }
        val method = original.method.uppercase()
        if (method in MUTATING_METHODS && original.header("X-CSRF-Token") == null) {
          val baseUrl = activeBaseUrlRef.get()
          var csrf = csrfTokenRef.get()
          if (csrf.isBlank() && baseUrl.isNotBlank()) {
            csrf = fetchCsrfTokenSync(baseUrl, cookieHeader).orEmpty()
            if (csrf.isNotBlank()) csrfTokenRef.set(csrf)
          }
          if (csrf.isNotBlank()) {
            reqBuilder.header("X-CSRF-Token", csrf)
          }
        }
      } else if (original.header("Authorization") == null) {
        reqBuilder.header("Authorization", "Bearer $token")
      }
    }

    var response = chain.proceed(reqBuilder.build())

    // If cookie-session CSRF rotated, refresh once from root HTML and retry
    if (isCookieAuth && !isLoginCall && response.code == 400 && original.method.uppercase() in MUTATING_METHODS) {
      val baseUrl = activeBaseUrlRef.get()
      if (baseUrl.isNotBlank()) {
        val freshCsrf = fetchCsrfTokenSync(baseUrl, cookieHeader).orEmpty()
        if (freshCsrf.isNotBlank()) {
          csrfTokenRef.set(freshCsrf)
          response.close()
          val retryReq = original.newBuilder()
            .header("User-Agent", "PiFlixAndroid/1.0")
            .header("Cookie", cookieHeader)
            .header("X-CSRF-Token", freshCsrf)
            .build()
          response = chain.proceed(retryReq)
        }
      }
    }

    if (response.code == 401 && !isLoginCall && !isMeCheck && token.isNotBlank()) {
      _unauthorizedEvents.tryEmit(Unit)
    }
    response
  }

  private val loggingInterceptor = HttpLoggingInterceptor().apply {
    level = if (BuildConfig.DEBUG) HttpLoggingInterceptor.Level.BASIC else HttpLoggingInterceptor.Level.NONE
  }

  val okHttpClient: OkHttpClient by lazy {
    OkHttpClient.Builder()
      .connectionPool(sharedPool)
      .dispatcher(sharedDispatcher)
      .addInterceptor(dynamicBaseUrlInterceptor)
      .addInterceptor(authInterceptor)
      .addInterceptor(loggingInterceptor)
      .followRedirects(true)
      .followSslRedirects(true)
      .connectTimeout(20, TimeUnit.SECONDS)
      .readTimeout(60, TimeUnit.SECONDS)
      .writeTimeout(120, TimeUnit.SECONDS)
      .build()
  }

  val retrofit: Retrofit by lazy {
    Retrofit.Builder()
      .baseUrl("http://$PLACEHOLDER_HOST/")
      .client(okHttpClient)
      .addConverterFactory(MoshiConverterFactory.create(moshi))
      .build()
  }

  val api: PiFlixApi by lazy {
    retrofit.create(PiFlixApi::class.java)
  }

  val imageLoader: ImageLoader by lazy {
    ImageLoader.Builder(appContext)
      .okHttpClient(okHttpClient)
      .crossfade(false)
      .allowRgb565(true)
      .bitmapConfig(android.graphics.Bitmap.Config.RGB_565)
      .memoryCache {
        coil.memory.MemoryCache.Builder(appContext)
          .maxSizePercent(if (isLowRamDevice) 0.10 else 0.15)
          .build()
      }
      .diskCache {
        coil.disk.DiskCache.Builder()
          .directory(appContext.cacheDir.resolve("image_cache"))
          .maxSizeBytes(if (isLowRamDevice) 30L * 1024 * 1024 else 50L * 1024 * 1024)
          .build()
      }
      .build()
  }

  fun updateCredentials(baseUrl: String, token: String) {
    val cleanBase = baseUrl.trim().trimEnd('/')
    val cleanToken = token.trim()
    val prevToken = activeTokenRef.getAndSet(cleanToken)
    val prevBase = activeBaseUrlRef.getAndSet(cleanBase)
    if (prevToken != cleanToken || prevBase != cleanBase) {
      csrfTokenRef.set("")
    }
  }

  fun setCsrfToken(csrf: String) {
    if (csrf.isNotBlank()) {
      csrfTokenRef.set(csrf.trim())
    }
  }

  fun currentBaseUrl(): String = activeBaseUrlRef.get()

  fun currentToken(): String = activeTokenRef.get()

  fun resolveUrl(pathOrUrl: String?): String? {
    if (pathOrUrl.isNullOrBlank()) return null
    if (pathOrUrl.startsWith("http://", ignoreCase = true) ||
      pathOrUrl.startsWith("https://", ignoreCase = true) ||
      pathOrUrl.startsWith("file://", ignoreCase = true) ||
      pathOrUrl.startsWith("content://", ignoreCase = true)
    ) {
      return pathOrUrl
    }
    if (pathOrUrl.startsWith("/data/") || pathOrUrl.startsWith("/storage/")) {
      val file = java.io.File(pathOrUrl)
      if (file.exists()) {
        return android.net.Uri.fromFile(file).toString()
      }
    }
    val base = activeBaseUrlRef.get()
    if (base.isBlank()) return null
    val normalizedPath = if (pathOrUrl.startsWith("/")) pathOrUrl else "/$pathOrUrl"
    return "$base$normalizedPath"
  }

  private fun fetchCsrfTokenSync(baseUrl: String, cookieHeader: String): String? {
    return runCatching {
      val req = Request.Builder()
        .url("$baseUrl/")
        .header("User-Agent", "PiFlixAndroid/1.0")
        .header("Cookie", cookieHeader)
        .get()
        .build()
      helperClient.newCall(req).execute().use { resp ->
        val html = resp.body?.string().orEmpty()
        extractCsrfFromHtml(html)
      }
    }.getOrNull()
  }

  companion object {
    const val PLACEHOLDER_HOST = "piflix.local"
    const val COOKIE_PREFIX = "COOKIE::"
    private val MUTATING_METHODS = setOf("POST", "PUT", "PATCH", "DELETE")

    fun extractCsrfFromHtml(html: String): String? {
      if (html.isBlank()) return null

      // 1. Meta tag patterns
      val metaPatterns = listOf(
        Regex("""<meta\s+name=["'](csrf-token|csrf_token|_csrf|xsrf-token|X-CSRF-Token|X-XSRF-TOKEN)["']\s+content=["']([^"']+)["']""", RegexOption.IGNORE_CASE),
        Regex("""<meta\s+content=["']([^"']+)["']\s+name=["'](csrf-token|csrf_token|_csrf|xsrf-token|X-CSRF-Token|X-XSRF-TOKEN)["']""", RegexOption.IGNORE_CASE)
      )
      for (pattern in metaPatterns) {
        val match = pattern.find(html)
        if (match != null) {
          val valGroup = match.groupValues.getOrNull(2)?.ifBlank { null } ?: match.groupValues.getOrNull(1)
          if (!valGroup.isNullOrBlank() && !valGroup.contains("content", ignoreCase = true) && !valGroup.contains("name", ignoreCase = true)) {
            return valGroup
          }
        }
      }

      // 2. Input/hidden field patterns
      val inputPatterns = listOf(
        Regex("""name=["'](csrf_token|_csrf|csrf|_token|csrfmiddlewaretoken|authenticity_token|token|_csrf_token|X-CSRF-Token)["'][^>]*value=["']([^"']+)["']""", RegexOption.IGNORE_CASE),
        Regex("""value=["']([^"']+)["'][^>]*name=["'](csrf_token|_csrf|csrf|_token|csrfmiddlewaretoken|authenticity_token|token|_csrf_token|X-CSRF-Token)["']""", RegexOption.IGNORE_CASE),
        Regex("""input[^>]*value=["']([^"']+)["'][^>]*name=["'](csrf|token|csrf_token|_csrf|authenticity_token)["']""", RegexOption.IGNORE_CASE),
        Regex("""input[^>]*name=["'](csrf|token|csrf_token|_csrf|authenticity_token)["'][^>]*value=["']([^"']+)["']""", RegexOption.IGNORE_CASE)
      )
      for (pattern in inputPatterns) {
        val match = pattern.find(html)
        if (match != null) {
          val valGroup = match.groupValues.getOrNull(2)?.ifBlank { null } ?: match.groupValues.getOrNull(1)
          if (!valGroup.isNullOrBlank() && !valGroup.contains("name", ignoreCase = true) && !valGroup.contains("value", ignoreCase = true)) {
            return valGroup
          }
        }
      }

      // 3. General catch-all for csrf or xsrf or token values
      val generalMatch = Regex("""(csrf|xsrf|token)[^>]*value=["']([^"']+)["']""", RegexOption.IGNORE_CASE).find(html)
        ?: Regex("""value=["']([^"']+)["'][^>]*(csrf|xsrf|token)""", RegexOption.IGNORE_CASE).find(html)
      if (generalMatch != null) {
        val v = generalMatch.groupValues.getOrNull(2)?.ifBlank { null } ?: generalMatch.groupValues.getOrNull(1)
        if (!v.isNullOrBlank() && !v.contains("csrf", ignoreCase = true) && !v.contains("token", ignoreCase = true)) {
          return v
        }
      }

      return null
    }

    fun rewriteUrl(originalUrl: okhttp3.HttpUrl, rawBaseUrl: String): okhttp3.HttpUrl? {
      val targetBase = rawBaseUrl.trim().trimEnd('/')
      if (originalUrl.host != PLACEHOLDER_HOST || targetBase.isBlank()) return null
      val parsedBase = targetBase.toHttpUrlOrNull() ?: return null
      val baseSegments = parsedBase.encodedPathSegments.filter { it.isNotEmpty() }
      val origSegments = originalUrl.encodedPathSegments.filter { it.isNotEmpty() }
      val newUrlBuilder = originalUrl.newBuilder()
        .scheme(parsedBase.scheme)
        .host(parsedBase.host)
        .port(parsedBase.port)
        .encodedPath("/")
      (baseSegments + origSegments).forEach { seg ->
        newUrlBuilder.addEncodedPathSegment(seg)
      }
      return newUrlBuilder.build()
    }
  }
}
