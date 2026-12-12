package com.example.data.remote

import android.content.Context
import coil.ImageLoader
import com.squareup.moshi.Moshi
import com.squareup.moshi.kotlin.reflect.KotlinJsonAdapterFactory
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.asSharedFlow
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

  private val activeBaseUrlRef = AtomicReference("")
  private val activeTokenRef = AtomicReference("")
  private val csrfTokenRef = AtomicReference("")

  private val _unauthorizedEvents = MutableSharedFlow<Unit>(extraBufferCapacity = 1)
  val unauthorizedEvents: SharedFlow<Unit> = _unauthorizedEvents.asSharedFlow()

  val moshi: Moshi = Moshi.Builder()
    .add(FlexibleTextAdapter())
    .addLast(KotlinJsonAdapterFactory())
    .build()

  private val helperClient: OkHttpClient = OkHttpClient.Builder()
    .followRedirects(true)
    .followSslRedirects(true)
    .connectTimeout(15, TimeUnit.SECONDS)
    .readTimeout(20, TimeUnit.SECONDS)
    .build()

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
    level = HttpLoggingInterceptor.Level.BASIC
  }

  val okHttpClient: OkHttpClient = OkHttpClient.Builder()
    .addInterceptor(dynamicBaseUrlInterceptor)
    .addInterceptor(authInterceptor)
    .addInterceptor(loggingInterceptor)
    .followRedirects(true)
    .followSslRedirects(true)
    .connectTimeout(20, TimeUnit.SECONDS)
    .readTimeout(60, TimeUnit.SECONDS)
    .writeTimeout(120, TimeUnit.SECONDS)
    .build()

  val retrofit: Retrofit = Retrofit.Builder()
    .baseUrl("http://$PLACEHOLDER_HOST/")
    .client(okHttpClient)
    .addConverterFactory(MoshiConverterFactory.create(moshi))
    .build()

  val api: PiFlixApi = retrofit.create(PiFlixApi::class.java)

  val imageLoader: ImageLoader = ImageLoader.Builder(context.applicationContext)
    .okHttpClient(okHttpClient)
    .crossfade(true)
    .build()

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
      pathOrUrl.startsWith("file://", ignoreCase = true)
    ) {
      return pathOrUrl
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
      val metaMatch = Regex("""<meta\s+name=["']csrf-token["']\s+content=["']([^"']+)["']""", RegexOption.IGNORE_CASE)
        .find(html)
        ?: Regex("""content=["']([^"']+)["'][^>]*name=["']csrf-token["']""", RegexOption.IGNORE_CASE).find(html)
      if (metaMatch != null) return metaMatch.groupValues[1]

      val inputMatch = Regex("""name=["']csrf_token["'][^>]*value=["']([^"']+)["']""", RegexOption.IGNORE_CASE)
        .find(html)
        ?: Regex("""value=["']([^"']+)["'][^>]*name=["']csrf_token["']""", RegexOption.IGNORE_CASE).find(html)
      return inputMatch?.groupValues?.getOrNull(1)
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
