package com.example.data.preferences

import android.content.Context
import androidx.datastore.core.DataStore
import androidx.datastore.preferences.core.Preferences
import androidx.datastore.preferences.core.booleanPreferencesKey
import androidx.datastore.preferences.core.edit
import androidx.datastore.preferences.core.stringPreferencesKey
import androidx.datastore.preferences.preferencesDataStore
import com.squareup.moshi.JsonClass
import com.squareup.moshi.Moshi
import com.squareup.moshi.Types
import com.squareup.moshi.kotlin.reflect.KotlinJsonAdapterFactory
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.map

private val Context.dataStore: DataStore<Preferences> by preferencesDataStore(name = "piflix_prefs")

enum class ThemeMode(val label: String) {
  SYSTEM("System"),
  DARK("Charcoal Copper"),
  LIGHT("Clay Cherry")
}

@JsonClass(generateAdapter = true)
data class ServerProfile(
  val id: String,
  val label: String,
  val baseUrl: String,
  val username: String,
  val token: String,
  val role: String = "user"
)

data class SessionState(
  val activeServerId: String? = null,
  val baseUrl: String = SessionPreferences.DEFAULT_SERVER_URL,
  val token: String = "",
  val username: String = "",
  val role: String = "user",
  val savedServers: List<ServerProfile> = emptyList(),
  val themeMode: ThemeMode = ThemeMode.SYSTEM,
  val normalizeVolume: Boolean = true,
  val autoMixMode: String = "automix"
) {
  val isAuthenticated: Boolean
    get() = baseUrl.isNotBlank() && token.isNotBlank()
}

class SessionPreferences(private val context: Context) {

  private val moshi = Moshi.Builder().addLast(KotlinJsonAdapterFactory()).build()
  private val serversAdapter = moshi.adapter<List<ServerProfile>>(
    Types.newParameterizedType(List::class.java, ServerProfile::class.java)
  )

  private object Keys {
    val ACTIVE_SERVER_ID = stringPreferencesKey("active_server_id")
    val BASE_URL = stringPreferencesKey("base_url")
    val TOKEN = stringPreferencesKey("token")
    val USERNAME = stringPreferencesKey("username")
    val ROLE = stringPreferencesKey("role")
    val SAVED_SERVERS = stringPreferencesKey("saved_servers")
    val THEME_MODE = stringPreferencesKey("theme_mode")
    val NORMALIZE_VOLUME = booleanPreferencesKey("normalize_volume")
    val AUTOMIX_MODE = stringPreferencesKey("automix_mode")
  }

  val sessionFlow: Flow<SessionState> = context.dataStore.data.map { prefs ->
    val serversJson = prefs[Keys.SAVED_SERVERS]
    val servers = if (!serversJson.isNullOrBlank()) {
      runCatching { serversAdapter.fromJson(serversJson) }.getOrNull().orEmpty()
    } else {
      emptyList()
    }
    val themeModeName = prefs[Keys.THEME_MODE] ?: ThemeMode.SYSTEM.name
    val themeMode = ThemeMode.entries.firstOrNull { it.name == themeModeName } ?: ThemeMode.SYSTEM
    val storedUrl = prefs[Keys.BASE_URL]?.takeIf { it.isNotBlank() } ?: DEFAULT_SERVER_URL

    SessionState(
      activeServerId = prefs[Keys.ACTIVE_SERVER_ID],
      baseUrl = storedUrl,
      token = prefs[Keys.TOKEN].orEmpty(),
      username = prefs[Keys.USERNAME].orEmpty(),
      role = prefs[Keys.ROLE] ?: "user",
      savedServers = servers,
      themeMode = themeMode,
      normalizeVolume = prefs[Keys.NORMALIZE_VOLUME] ?: true,
      autoMixMode = prefs[Keys.AUTOMIX_MODE] ?: "automix"
    )
  }

  suspend fun getCurrentSession(): SessionState = sessionFlow.first()

  suspend fun saveLoginSession(
    rawUrl: String,
    username: String,
    token: String,
    role: String
  ) {
    val normalized = normalizeServerUrl(rawUrl)
    val id = "${normalized}__${username.lowercase()}"
    val label = extractHostLabel(normalized)
    context.dataStore.edit { prefs ->
      val currentList = prefs[Keys.SAVED_SERVERS]?.let {
        runCatching { serversAdapter.fromJson(it) }.getOrNull()
      }.orEmpty().toMutableList()
      currentList.removeAll { it.id == id }
      currentList.add(
        0,
        ServerProfile(
          id = id,
          label = label,
          baseUrl = normalized,
          username = username,
          token = token,
          role = role
        )
      )
      prefs[Keys.ACTIVE_SERVER_ID] = id
      prefs[Keys.BASE_URL] = normalized
      prefs[Keys.TOKEN] = token
      prefs[Keys.USERNAME] = username
      prefs[Keys.ROLE] = role
      prefs[Keys.SAVED_SERVERS] = serversAdapter.toJson(currentList)
    }
  }

  suspend fun switchServer(profile: ServerProfile) {
    context.dataStore.edit { prefs ->
      prefs[Keys.ACTIVE_SERVER_ID] = profile.id
      prefs[Keys.BASE_URL] = profile.baseUrl
      prefs[Keys.TOKEN] = profile.token
      prefs[Keys.USERNAME] = profile.username
      prefs[Keys.ROLE] = profile.role
    }
  }

  suspend fun removeServer(serverId: String) {
    context.dataStore.edit { prefs ->
      val updated = prefs[Keys.SAVED_SERVERS]?.let {
        runCatching { serversAdapter.fromJson(it) }.getOrNull()
      }.orEmpty().filterNot { it.id == serverId }
      prefs[Keys.SAVED_SERVERS] = serversAdapter.toJson(updated)
      if (prefs[Keys.ACTIVE_SERVER_ID] == serverId) {
        val next = updated.firstOrNull()
        if (next != null) {
          prefs[Keys.ACTIVE_SERVER_ID] = next.id
          prefs[Keys.BASE_URL] = next.baseUrl
          prefs[Keys.TOKEN] = next.token
          prefs[Keys.USERNAME] = next.username
          prefs[Keys.ROLE] = next.role
        } else {
          prefs.remove(Keys.ACTIVE_SERVER_ID)
          prefs[Keys.BASE_URL] = DEFAULT_SERVER_URL
          prefs.remove(Keys.TOKEN)
          prefs.remove(Keys.USERNAME)
          prefs.remove(Keys.ROLE)
        }
      }
    }
  }

  suspend fun signOutActiveSession() {
    context.dataStore.edit { prefs ->
      val activeId = prefs[Keys.ACTIVE_SERVER_ID]
      if (activeId != null) {
        val updated = prefs[Keys.SAVED_SERVERS]?.let {
          runCatching { serversAdapter.fromJson(it) }.getOrNull()
        }.orEmpty().filterNot { it.id == activeId }
        prefs[Keys.SAVED_SERVERS] = serversAdapter.toJson(updated)
      }
      prefs.remove(Keys.ACTIVE_SERVER_ID)
      prefs.remove(Keys.TOKEN)
      prefs.remove(Keys.USERNAME)
      prefs.remove(Keys.ROLE)
    }
  }

  suspend fun setThemeMode(mode: ThemeMode) {
    context.dataStore.edit { prefs ->
      prefs[Keys.THEME_MODE] = mode.name
    }
  }

  suspend fun setNormalizeVolume(enabled: Boolean) {
    context.dataStore.edit { prefs ->
      prefs[Keys.NORMALIZE_VOLUME] = enabled
    }
  }

  suspend fun setAutoMixMode(mode: String) {
    context.dataStore.edit { prefs ->
      prefs[Keys.AUTOMIX_MODE] = mode
    }
  }

  companion object {
    const val DEFAULT_SERVER_URL = "https://piflixofficial.dpdns.org"

    fun normalizeServerUrl(raw: String): String {
      val trimmed = raw.trim().substringBefore('#').substringBefore('?').trimEnd('/')
      if (trimmed.isBlank()) return ""
      val withScheme = if (trimmed.startsWith("http://", ignoreCase = true) ||
        trimmed.startsWith("https://", ignoreCase = true)
      ) {
        trimmed
      } else {
        val hostPart = trimmed.substringBefore('/')
        val isLocal = hostPart.startsWith("localhost", ignoreCase = true) ||
          hostPart.startsWith("192.168.") ||
          hostPart.startsWith("10.") ||
          hostPart.startsWith("127.") ||
          hostPart.matches(Regex("^\\d+\\.\\d+\\.\\d+\\.\\d+(:\\d+)?$"))
        if (isLocal) "http://$trimmed" else "https://$trimmed"
      }

      val parsed = runCatching { java.net.URI(withScheme) }.getOrNull()
      val scheme = parsed?.scheme?.lowercase()
      val host = parsed?.host
      if (!scheme.isNullOrBlank() && !host.isNullOrBlank()) {
        val portPart = if (parsed.port > 0 &&
          !((scheme == "https" && parsed.port == 443) || (scheme == "http" && parsed.port == 80))
        ) {
          ":${parsed.port}"
        } else {
          ""
        }
        val cleanPath = (parsed.rawPath ?: "").trimEnd('/')
        val isAuthSubpath = cleanPath.equals("/login", ignoreCase = true) ||
          cleanPath.equals("/register", ignoreCase = true) ||
          cleanPath.equals("/forgot-password", ignoreCase = true) ||
          cleanPath.equals("/index.html", ignoreCase = true)
        val pathPart = if (cleanPath.isBlank() || isAuthSubpath) "" else cleanPath
        return "$scheme://$host$portPart$pathPart"
      }
      return withScheme.trimEnd('/')
    }

    fun extractHostLabel(url: String): String {
      return url.removePrefix("https://")
        .removePrefix("http://")
        .substringBefore('/')
    }
  }
}
