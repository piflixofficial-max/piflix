package com.example.ui.theme

import android.app.Activity
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Shapes
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.Immutable
import androidx.compose.runtime.SideEffect
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.unit.dp
import androidx.core.view.WindowCompat
import com.example.data.preferences.ThemeMode

private val PiFlixDarkScheme = darkColorScheme(
  primary = PiFlixCopper,
  onPrimary = PiFlixCopperInk,
  primaryContainer = PiFlixCopperContainer,
  onPrimaryContainer = PiFlixCopperSoft,
  secondary = PiFlixCopperHover,
  onSecondary = PiFlixCopperInk,
  secondaryContainer = DarkSurfaceElevated,
  onSecondaryContainer = DarkInk,
  tertiary = DarkLiveGreen,
  onTertiary = DarkBackground,
  background = DarkBackground,
  onBackground = DarkInk,
  surface = DarkSurface,
  onSurface = DarkInk,
  surfaceVariant = DarkSurfaceElevated,
  onSurfaceVariant = DarkMutedInk,
  surfaceContainer = DarkSurfaceCard,
  surfaceContainerHigh = DarkSurfaceElevated,
  outline = DarkOutline,
  outlineVariant = Color(0xFF2E2E31)
)

private val PiFlixLightScheme = lightColorScheme(
  primary = PiFlixCherry,
  onPrimary = Color.White,
  primaryContainer = PiFlixCherrySoft,
  onPrimaryContainer = PiFlixMaroonLogo,
  secondary = Color(0xFF8C1D28),
  onSecondary = Color.White,
  secondaryContainer = LightSurfaceElevated,
  onSecondaryContainer = LightInk,
  tertiary = LightLiveGreen,
  onTertiary = Color.White,
  background = LightBackground,
  onBackground = LightInk,
  surface = LightSurface,
  onSurface = LightInk,
  surfaceVariant = LightSurfaceElevated,
  onSurfaceVariant = LightMutedInk,
  surfaceContainer = LightSurfaceCard,
  surfaceContainerHigh = LightSurfaceElevated,
  outline = LightOutline,
  outlineVariant = Color(0xFFE2D9CE)
)

@Immutable
data class PiFlixExtendedColors(
  val isDark: Boolean,
  val glassPill: Color,
  val glassBorder: Color,
  val liveAccent: Color,
  val logoInk: Color,
  val cardElevated: Color
)

val LocalPiFlixColors = staticCompositionLocalOf {
  PiFlixExtendedColors(
    isDark = false,
    glassPill = LightSurface.copy(alpha = 0.94f),
    glassBorder = LightOutline.copy(alpha = 0.75f),
    liveAccent = LightLiveGreen,
    logoInk = PiFlixMaroonLogo,
    cardElevated = LightSurfaceCard
  )
}

private val PiFlixShapes = Shapes(
  small = RoundedCornerShape(14.dp),
  medium = RoundedCornerShape(20.dp),
  large = RoundedCornerShape(26.dp),
  extraLarge = RoundedCornerShape(32.dp)
)

@Composable
fun PiFlixTheme(
  themeMode: ThemeMode = ThemeMode.SYSTEM,
  content: @Composable () -> Unit
) {
  val systemDark = isSystemInDarkTheme()
  val isDark = when (themeMode) {
    ThemeMode.DARK -> true
    ThemeMode.LIGHT -> false
    ThemeMode.SYSTEM -> systemDark
  }

  val colorScheme = if (isDark) PiFlixDarkScheme else PiFlixLightScheme
  val extended = if (isDark) {
    PiFlixExtendedColors(
      isDark = true,
      glassPill = Color(0xEB262628),
      glassBorder = Color(0x44B87333),
      liveAccent = DarkLiveGreen,
      logoInk = PiFlixCreamLogo,
      cardElevated = DarkSurfaceCard
    )
  } else {
    PiFlixExtendedColors(
      isDark = false,
      glassPill = Color(0xF0FAF7F2),
      glassBorder = Color(0x45C1121F),
      liveAccent = LightLiveGreen,
      logoInk = PiFlixMaroonLogo,
      cardElevated = LightSurfaceCard
    )
  }

  val view = LocalView.current
  if (!view.isInEditMode) {
    SideEffect {
      val window = (view.context as? Activity)?.window
      if (window != null) {
        WindowCompat.getInsetsController(window, view).isAppearanceLightStatusBars = !isDark
        WindowCompat.getInsetsController(window, view).isAppearanceLightNavigationBars = !isDark
      }
    }
  }

  CompositionLocalProvider(LocalPiFlixColors provides extended) {
    MaterialTheme(
      colorScheme = colorScheme,
      typography = PiFlixTypography,
      shapes = PiFlixShapes,
      content = content
    )
  }
}
