package com.example.ui.screens

import android.annotation.SuppressLint
import android.content.Intent
import android.net.Uri
import android.webkit.CookieManager
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.CheckCircle
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.DarkMode
import androidx.compose.material.icons.rounded.Dns
import androidx.compose.material.icons.rounded.ErrorOutline
import androidx.compose.material.icons.rounded.Language
import androidx.compose.material.icons.rounded.LightMode
import androidx.compose.material.icons.rounded.Lock
import androidx.compose.material.icons.rounded.OpenInBrowser
import androidx.compose.material.icons.rounded.Person
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material.icons.rounded.Visibility
import androidx.compose.material.icons.rounded.VisibilityOff
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.FilterChip
import androidx.compose.material3.FilterChipDefaults
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import com.example.data.preferences.ServerProfile
import com.example.data.preferences.SessionPreferences
import com.example.data.preferences.ThemeMode
import com.example.data.repository.ServerStatus
import com.example.ui.components.PiFlixWordmark
import com.example.ui.theme.LocalPiFlixColors
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch

@OptIn(ExperimentalLayoutApi::class)
@Composable
fun AuthScreen(
  initialServerUrl: String,
  savedServers: List<ServerProfile>,
  themeMode: ThemeMode,
  isLoading: Boolean,
  isCheckingServer: Boolean,
  serverStatus: ServerStatus?,
  errorMessage: String?,
  noticeMessage: String?,
  onCheckServer: (String) -> Unit,
  onLogin: (String, String, String) -> Unit,
  onRegister: (String, String, String) -> Unit,
  onVerifyWebCookie: suspend (String, String) -> Boolean,
  onSelectSavedServer: (ServerProfile) -> Unit,
  onCycleThemeMode: () -> Unit
) {
  val context = LocalContext.current
  val extColors = LocalPiFlixColors.current
  val scope = rememberCoroutineScope()

  var serverUrl by rememberSaveable {
    mutableStateOf(initialServerUrl.ifBlank { SessionPreferences.DEFAULT_SERVER_URL })
  }
  var username by rememberSaveable { mutableStateOf("") }
  var password by rememberSaveable { mutableStateOf("") }
  var passwordVisible by rememberSaveable { mutableStateOf(false) }
  var isRegisterMode by rememberSaveable { mutableStateOf(false) }
  var showWebLoginDialog by rememberSaveable { mutableStateOf(false) }

  LaunchedEffect(initialServerUrl) {
    if (serverUrl.isBlank() && initialServerUrl.isNotBlank()) {
      serverUrl = initialServerUrl
    }
  }

  val submitAction = {
    if (isRegisterMode) {
      onRegister(serverUrl, username, password)
    } else {
      onLogin(serverUrl, username, password)
    }
  }

  Box(
    modifier = Modifier
      .fillMaxSize()
      .background(MaterialTheme.colorScheme.background)
      .statusBarsPadding()
      .navigationBarsPadding()
      .imePadding()
  ) {
    Column(
      modifier = Modifier
        .fillMaxSize()
        .verticalScroll(rememberScrollState())
        .padding(horizontal = 24.dp, vertical = 20.dp)
        .widthIn(max = 520.dp)
        .align(Alignment.TopCenter),
      verticalArrangement = Arrangement.spacedBy(18.dp)
    ) {
      Row(
        modifier = Modifier.fillMaxWidth(),
        horizontalArrangement = Arrangement.SpaceBetween,
        verticalAlignment = Alignment.CenterVertically
      ) {
        PiFlixWordmark(fontSize = 32.sp, showBadge = true)
        Surface(
          shape = RoundedCornerShape(50),
          color = MaterialTheme.colorScheme.surfaceVariant,
          modifier = Modifier
            .clickable(onClick = onCycleThemeMode)
            .testTag("auth_theme_toggle")
        ) {
          Row(
            modifier = Modifier.padding(horizontal = 12.dp, vertical = 8.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(6.dp)
          ) {
            Icon(
              imageVector = if (themeMode == ThemeMode.DARK) Icons.Rounded.DarkMode else Icons.Rounded.LightMode,
              contentDescription = "Switch theme",
              tint = MaterialTheme.colorScheme.primary,
              modifier = Modifier.size(18.dp)
            )
            Text(
              text = themeMode.label,
              style = MaterialTheme.typography.labelLarge,
              color = MaterialTheme.colorScheme.onSurface
            )
          }
        }
      }

      Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Text(
          text = "Connect to Pi Flix",
          style = MaterialTheme.typography.displaySmall,
          color = MaterialTheme.colorScheme.onBackground
        )
        Text(
          text = "Native mobile streaming for your Music, Movies, Series, Books, Watch Parties, and Android Auto.",
          style = MaterialTheme.typography.bodyLarge,
          color = MaterialTheme.colorScheme.onSurfaceVariant
        )
      }

      if (savedServers.isNotEmpty()) {
        Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
          Text(
            text = "SAVED SERVERS",
            style = MaterialTheme.typography.labelMedium,
            color = MaterialTheme.colorScheme.primary
          )
          FlowRow(
            horizontalArrangement = Arrangement.spacedBy(8.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp)
          ) {
            savedServers.forEach { srv ->
              Surface(
                shape = RoundedCornerShape(16.dp),
                color = MaterialTheme.colorScheme.surface,
                border = BorderStroke(1.dp, MaterialTheme.colorScheme.outline),
                modifier = Modifier
                  .clickable { onSelectSavedServer(srv) }
                  .testTag("saved_server_${srv.label}")
              ) {
                Column(modifier = Modifier.padding(horizontal = 14.dp, vertical = 10.dp)) {
                  Text(
                    text = srv.label,
                    style = MaterialTheme.typography.titleMedium,
                    color = MaterialTheme.colorScheme.onSurface
                  )
                  Text(
                    text = "@${srv.username}",
                    style = MaterialTheme.typography.bodyMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant
                  )
                }
              }
            }
          }
        }
      }

      Surface(
        shape = RoundedCornerShape(26.dp),
        color = MaterialTheme.colorScheme.surface,
        border = BorderStroke(1.dp, MaterialTheme.colorScheme.outlineVariant),
        shadowElevation = 6.dp
      ) {
        Column(
          modifier = Modifier
            .fillMaxWidth()
            .padding(20.dp),
          verticalArrangement = Arrangement.spacedBy(14.dp)
        ) {
          Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            FilterChip(
              selected = !isRegisterMode,
              onClick = { isRegisterMode = false },
              label = { Text("Sign In") },
              colors = FilterChipDefaults.filterChipColors(
                selectedContainerColor = MaterialTheme.colorScheme.primary,
                selectedLabelColor = MaterialTheme.colorScheme.onPrimary
              )
            )
            FilterChip(
              selected = isRegisterMode,
              onClick = { isRegisterMode = true },
              label = { Text("Request Access") },
              colors = FilterChipDefaults.filterChipColors(
                selectedContainerColor = MaterialTheme.colorScheme.primary,
                selectedLabelColor = MaterialTheme.colorScheme.onPrimary
              )
            )
          }

          OutlinedTextField(
            value = serverUrl,
            onValueChange = { serverUrl = it },
            label = { Text("Pi Flix Server Domain") },
            placeholder = { Text(SessionPreferences.DEFAULT_SERVER_URL) },
            leadingIcon = { Icon(Icons.Rounded.Dns, contentDescription = null) },
            trailingIcon = {
              IconButton(
                onClick = { onCheckServer(serverUrl) },
                enabled = !isCheckingServer
              ) {
                if (isCheckingServer) {
                  CircularProgressIndicator(strokeWidth = 2.dp, modifier = Modifier.size(18.dp))
                } else {
                  Icon(
                    imageVector = Icons.Rounded.Refresh,
                    contentDescription = "Test server connection"
                  )
                }
              }
            },
            singleLine = true,
            keyboardOptions = KeyboardOptions(
              keyboardType = KeyboardType.Uri,
              capitalization = KeyboardCapitalization.None,
              autoCorrectEnabled = false,
              imeAction = ImeAction.Next
            ),
            shape = RoundedCornerShape(16.dp),
            modifier = Modifier
              .fillMaxWidth()
              .testTag("server_url_input")
          )

          if (serverStatus != null) {
            Row(
              modifier = Modifier
                .fillMaxWidth()
                .clickable { onCheckServer(serverUrl) }
                .padding(horizontal = 4.dp),
              verticalAlignment = Alignment.CenterVertically,
              horizontalArrangement = Arrangement.spacedBy(6.dp)
            ) {
              Icon(
                imageVector = if (serverStatus.reachable) Icons.Rounded.CheckCircle else Icons.Rounded.ErrorOutline,
                contentDescription = null,
                tint = if (serverStatus.reachable) extColors.liveAccent else MaterialTheme.colorScheme.primary,
                modifier = Modifier.size(16.dp)
              )
              Text(
                text = serverStatus.message,
                style = MaterialTheme.typography.bodySmall,
                color = if (serverStatus.reachable) extColors.liveAccent else MaterialTheme.colorScheme.onSurfaceVariant
              )
            }
          }

          OutlinedTextField(
            value = username,
            onValueChange = { username = it },
            label = { Text("Username (exact, case-sensitive)") },
            leadingIcon = { Icon(Icons.Rounded.Person, contentDescription = null) },
            singleLine = true,
            keyboardOptions = KeyboardOptions(
              keyboardType = KeyboardType.Ascii,
              capitalization = KeyboardCapitalization.None,
              autoCorrectEnabled = false,
              imeAction = ImeAction.Next
            ),
            shape = RoundedCornerShape(16.dp),
            modifier = Modifier
              .fillMaxWidth()
              .testTag("username_input")
          )

          OutlinedTextField(
            value = password,
            onValueChange = { password = it },
            label = { Text("Passcode") },
            leadingIcon = { Icon(Icons.Rounded.Lock, contentDescription = null) },
            trailingIcon = {
              IconButton(onClick = { passwordVisible = !passwordVisible }) {
                Icon(
                  imageVector = if (passwordVisible) Icons.Rounded.VisibilityOff else Icons.Rounded.Visibility,
                  contentDescription = if (passwordVisible) "Hide passcode" else "Show passcode"
                )
              }
            },
            singleLine = true,
            visualTransformation = if (passwordVisible) VisualTransformation.None else PasswordVisualTransformation(),
            keyboardOptions = KeyboardOptions(
              keyboardType = KeyboardType.Password,
              capitalization = KeyboardCapitalization.None,
              autoCorrectEnabled = false,
              imeAction = ImeAction.Done
            ),
            keyboardActions = KeyboardActions(
              onDone = { submitAction() }
            ),
            shape = RoundedCornerShape(16.dp),
            modifier = Modifier
              .fillMaxWidth()
              .testTag("password_input")
          )

          if (!noticeMessage.isNullOrBlank()) {
            Surface(
              shape = RoundedCornerShape(14.dp),
              color = MaterialTheme.colorScheme.secondaryContainer
            ) {
              Text(
                text = noticeMessage,
                style = MaterialTheme.typography.bodyMedium,
                color = MaterialTheme.colorScheme.onSecondaryContainer,
                modifier = Modifier
                  .fillMaxWidth()
                  .padding(horizontal = 12.dp, vertical = 10.dp)
              )
            }
          }

          if (!errorMessage.isNullOrBlank()) {
            Surface(
              shape = RoundedCornerShape(14.dp),
              color = MaterialTheme.colorScheme.primaryContainer
            ) {
              Text(
                text = errorMessage,
                style = MaterialTheme.typography.bodyMedium,
                color = MaterialTheme.colorScheme.onPrimaryContainer,
                modifier = Modifier
                  .fillMaxWidth()
                  .padding(horizontal = 12.dp, vertical = 10.dp)
              )
            }
          }

          Button(
            onClick = submitAction,
            enabled = !isLoading,
            shape = RoundedCornerShape(18.dp),
            colors = ButtonDefaults.buttonColors(
              containerColor = MaterialTheme.colorScheme.primary,
              contentColor = MaterialTheme.colorScheme.onPrimary
            ),
            modifier = Modifier
              .fillMaxWidth()
              .height(54.dp)
              .testTag("login_button")
          ) {
            if (isLoading) {
              CircularProgressIndicator(
                color = MaterialTheme.colorScheme.onPrimary,
                strokeWidth = 2.5.dp,
                modifier = Modifier.size(22.dp)
              )
            } else {
              Text(
                text = if (isRegisterMode) "Request Node Access" else "Sign In to Pi Flix",
                style = MaterialTheme.typography.titleMedium,
                fontWeight = FontWeight.Bold
              )
            }
          }

          if (!isRegisterMode) {
            OutlinedButton(
              onClick = { showWebLoginDialog = true },
              enabled = !isLoading,
              shape = RoundedCornerShape(16.dp),
              border = BorderStroke(1.dp, MaterialTheme.colorScheme.outline),
              modifier = Modifier
                .fillMaxWidth()
                .height(48.dp)
                .testTag("web_signin_button")
            ) {
              Icon(
                imageVector = Icons.Rounded.Language,
                contentDescription = null,
                modifier = Modifier
                  .size(18.dp)
                  .padding(end = 4.dp)
              )
              Text(
                text = "Sign In via Website (Auto-Sync)",
                style = MaterialTheme.typography.labelLarge
              )
            }
          }

          Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically
          ) {
            TextButton(
              onClick = {
                val base = SessionPreferences.normalizeServerUrl(serverUrl)
                  .ifBlank { SessionPreferences.DEFAULT_SERVER_URL }
                runCatching {
                  context.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse("$base/forgot-password")))
                }
              }
            ) {
              Text("Forgot passcode?")
            }

            TextButton(
              onClick = {
                val base = SessionPreferences.normalizeServerUrl(serverUrl)
                  .ifBlank { SessionPreferences.DEFAULT_SERVER_URL }
                runCatching {
                  context.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(base)))
                }
              }
            ) {
              Icon(
                imageVector = Icons.Rounded.OpenInBrowser,
                contentDescription = null,
                modifier = Modifier
                  .size(16.dp)
                  .padding(end = 2.dp)
              )
              Text("Open Website")
            }
          }
        }
      }

      Spacer(modifier = Modifier.height(12.dp))
    }
  }

  if (showWebLoginDialog) {
    val targetUrl = remember(serverUrl) {
      SessionPreferences.normalizeServerUrl(serverUrl)
        .ifBlank { SessionPreferences.DEFAULT_SERVER_URL }
    }
    WebLoginCaptureDialog(
      baseUrl = targetUrl,
      onVerifyCookie = { cookie ->
        scope.launch {
          val ok = onVerifyWebCookie(targetUrl, cookie)
          if (ok) showWebLoginDialog = false
        }
      },
      onCheckCookieSuspend = { cookie -> onVerifyWebCookie(targetUrl, cookie) },
      onDismiss = { showWebLoginDialog = false }
    )
  }
}

@SuppressLint("SetJavaScriptEnabled")
@Composable
private fun WebLoginCaptureDialog(
  baseUrl: String,
  onVerifyCookie: (String) -> Unit,
  onCheckCookieSuspend: suspend (String) -> Boolean,
  onDismiss: () -> Unit
) {
  var isSyncing by remember { mutableStateOf(false) }

  LaunchedEffect(baseUrl) {
    val cm = CookieManager.getInstance()
    while (isActive) {
      delay(1400L)
      val cookie = cm.getCookie(baseUrl).orEmpty()
      if (cookie.contains("session=")) {
        val ok = onCheckCookieSuspend(cookie)
        if (ok) {
          onDismiss()
          return@LaunchedEffect
        }
      }
    }
  }

  Dialog(
    onDismissRequest = onDismiss,
    properties = DialogProperties(usePlatformDefaultWidth = false)
  ) {
    Surface(
      modifier = Modifier
        .fillMaxSize()
        .statusBarsPadding()
        .navigationBarsPadding(),
      color = MaterialTheme.colorScheme.background
    ) {
      Column(modifier = Modifier.fillMaxSize()) {
        Row(
          modifier = Modifier
            .fillMaxWidth()
            .padding(horizontal = 12.dp, vertical = 8.dp),
          verticalAlignment = Alignment.CenterVertically,
          horizontalArrangement = Arrangement.SpaceBetween
        ) {
          Column(modifier = Modifier.weight(1f)) {
            Text(
              text = "Sign In on Pi Flix Website",
              style = MaterialTheme.typography.titleMedium,
              color = MaterialTheme.colorScheme.onBackground
            )
            Text(
              text = "Sign in below — the native app syncs automatically",
              style = MaterialTheme.typography.bodySmall,
              color = MaterialTheme.colorScheme.onSurfaceVariant
            )
          }
          TextButton(
            enabled = !isSyncing,
            onClick = {
              isSyncing = true
              val cookie = CookieManager.getInstance().getCookie(baseUrl).orEmpty()
              onVerifyCookie(cookie)
              isSyncing = false
            }
          ) {
            Text("Sync Now")
          }
          IconButton(onClick = onDismiss) {
            Icon(Icons.Rounded.Close, contentDescription = "Close website sign-in")
          }
        }

        AndroidView(
          factory = { ctx ->
            WebView(ctx).apply {
              val cm = CookieManager.getInstance()
              cm.setAcceptCookie(true)
              cm.setAcceptThirdPartyCookies(this, true)
              settings.javaScriptEnabled = true
              settings.domStorageEnabled = true
              webViewClient = object : WebViewClient() {
                override fun onPageFinished(view: WebView?, url: String?) {
                  super.onPageFinished(view, url)
                  val cookie = CookieManager.getInstance().getCookie(baseUrl).orEmpty()
                  if (cookie.contains("session=")) {
                    onVerifyCookie(cookie)
                  }
                }
              }
              loadUrl(baseUrl)
            }
          },
          modifier = Modifier
            .weight(1f)
            .fillMaxWidth()
        )
      }
    }
  }
}
