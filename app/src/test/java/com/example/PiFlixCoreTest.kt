package com.example

import com.example.data.preferences.SessionPreferences
import com.example.data.remote.FlexibleTextAdapter
import com.example.data.remote.LyricLineDto
import com.example.data.remote.LyricsResponseDto
import com.example.data.remote.MediaItemDto
import com.example.data.remote.NetworkModule
import com.example.data.repository.PiFlixRepository
import com.squareup.moshi.Moshi
import com.squareup.moshi.kotlin.reflect.KotlinJsonAdapterFactory
import okhttp3.HttpUrl.Companion.toHttpUrl
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class PiFlixCoreTest {

  private val moshi = Moshi.Builder()
    .add(FlexibleTextAdapter())
    .addLast(KotlinJsonAdapterFactory())
    .build()

  @Test
  fun normalizeServerUrl_handlesDomainsAndLanIps() {
    assertEquals("https://piflix.example.com", SessionPreferences.normalizeServerUrl("piflix.example.com/"))
    assertEquals("http://192.168.1.42:5000", SessionPreferences.normalizeServerUrl("192.168.1.42:5000/"))
    assertEquals("https://media.home.net", SessionPreferences.normalizeServerUrl("https://media.home.net///"))
    assertEquals("https://piflixofficial.dpdns.org", SessionPreferences.normalizeServerUrl("piflixofficial.dpdns.org"))
    assertEquals("https://piflixofficial.dpdns.org", SessionPreferences.normalizeServerUrl("https://piflixofficial.dpdns.org/login?next=/#top"))
  }

  @Test
  fun networkModule_rewriteUrlTargetsPiFlixDomainCleanly() {
    val loginOrig = "http://piflix.local/api/app/login".toHttpUrl()
    val rewrittenLogin = NetworkModule.rewriteUrl(loginOrig, "https://piflixofficial.dpdns.org")
    assertEquals("https://piflixofficial.dpdns.org/api/app/login", rewrittenLogin?.toString())

    val itemsOrig = "http://piflix.local/api/items?tab=audio&sort=added".toHttpUrl()
    val rewrittenItems = NetworkModule.rewriteUrl(itemsOrig, "https://piflixofficial.dpdns.org/")
    assertEquals("https://piflixofficial.dpdns.org/api/items?tab=audio&sort=added", rewrittenItems?.toString())

    val htmlMeta = """<html><head><meta name="csrf-token" content="abc123_XYZ"></head></html>"""
    assertEquals("abc123_XYZ", NetworkModule.extractCsrfFromHtml(htmlMeta))
    val htmlInput = """<form><input type="hidden" name="csrf_token" value="formToken99"></form>"""
    assertEquals("formToken99", NetworkModule.extractCsrfFromHtml(htmlInput))
  }

  @Test
  fun flexibleTextAdapter_handlesPolymorphicYearAndErrorFields() {
    val itemAdapter = moshi.adapter(MediaItemDto::class.java)
    val movie = itemAdapter.fromJson("""{"id":1,"title":"Inception","year":2010}""")
    val series = itemAdapter.fromJson("""{"id":2,"title":"Dark","year":"Series • 26 Ep","is_series":true}""")
    assertEquals("2010", movie?.year)
    assertEquals("Series • 26 Ep", series?.year)

    val lyricsAdapter = moshi.adapter(LyricsResponseDto::class.java)
    val lrc = lyricsAdapter.fromJson("""{"id":5,"found":true,"error":false}""")
    assertEquals("false", lrc?.error)
  }

  @Test
  fun lufsGainAndLyricSyncBehaveCorrectly() {
    val gain = PiFlixRepository.computeLufsGain(loudnessDb = -8.0, peakDb = -0.5)
    assertTrue(gain in 0.18f..1.0f)

    val lines = listOf(
      LyricLineDto(0.0, "Intro"),
      LyricLineDto(10.0, "Verse 1"),
      LyricLineDto(25.5, "Chorus")
    )
    assertEquals(1, PiFlixRepository.findActiveLyricIndex(lines, 14.0))
    assertEquals(2, PiFlixRepository.findActiveLyricIndex(lines, 26.0))
  }

  @Test
  fun getItems_omitsLimitWhenUnbounded_andIncludesPositiveLimit() = kotlinx.coroutines.test.runTest {
    val capturedUrls = mutableListOf<okhttp3.HttpUrl>()
    val client = okhttp3.OkHttpClient.Builder()
      .addInterceptor { chain ->
        capturedUrls += chain.request().url
        okhttp3.Response.Builder()
          .request(chain.request())
          .protocol(okhttp3.Protocol.HTTP_1_1)
          .code(200)
          .message("OK")
          .body(okhttp3.ResponseBody.create(null, "[]"))
          .build()
      }
      .build()
    val api = retrofit2.Retrofit.Builder()
      .baseUrl("http://piflix.local/")
      .client(client)
      .addConverterFactory(retrofit2.converter.moshi.MoshiConverterFactory.create(moshi))
      .build()
      .create(com.example.data.remote.PiFlixApi::class.java)

    api.getItems(tab = "video", sort = "added")
    api.getItems(tab = "audio", sort = "added", limit = 20)

    assertEquals(null, capturedUrls[0].queryParameter("limit"))
    assertEquals("video", capturedUrls[0].queryParameter("tab"))
    assertEquals("20", capturedUrls[1].queryParameter("limit"))
  }
}
