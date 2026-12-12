package com.example.ui.components

import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.core.Animatable
import androidx.compose.animation.core.FastOutSlowInEasing
import androidx.compose.animation.core.Spring
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.spring
import androidx.compose.animation.core.tween
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.PlayArrow
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.drawWithContent
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.BlendMode
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.CompositingStrategy
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.TextUnit
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.example.ui.theme.LightBackground
import com.example.ui.theme.LogoSerifFontFamily
import com.example.ui.theme.PiFlixBurgundy
import com.example.ui.theme.PiFlixBurgundyShimmer
import com.example.ui.theme.LocalPiFlixColors
import kotlinx.coroutines.delay

@Composable
fun PiFlixWordmark(
  modifier: Modifier = Modifier,
  fontSize: TextUnit = 26.sp,
  showBadge: Boolean = true,
  tint: Color = LocalPiFlixColors.current.logoInk
) {
  Row(
    modifier = modifier,
    verticalAlignment = Alignment.CenterVertically,
    horizontalArrangement = Arrangement.spacedBy(8.dp)
  ) {
    if (showBadge) {
      Surface(
        shape = RoundedCornerShape(8.dp),
        color = MaterialTheme.colorScheme.primary,
        modifier = Modifier.size(26.dp)
      ) {
        Box(contentAlignment = Alignment.Center) {
          Icon(
            imageVector = Icons.Rounded.PlayArrow,
            contentDescription = "Pi Flix logo",
            tint = MaterialTheme.colorScheme.onPrimary,
            modifier = Modifier.size(18.dp)
          )
        }
      }
    }
    Text(
      text = "piflix",
      style = TextStyle(
        fontFamily = LogoSerifFontFamily,
        fontWeight = FontWeight.Black,
        fontSize = fontSize,
        letterSpacing = (-1.1).sp,
        color = tint
      )
    )
  }
}

@Composable
fun PiFlixIntroSplash(
  visible: Boolean,
  onFinished: () -> Unit
) {
  var showTail by remember { mutableStateOf(false) }
  var showSubtitle by remember { mutableStateOf(false) }
  val pScale = remember { Animatable(0.72f) }
  val pAlpha = remember { Animatable(0f) }
  val tailFraction by animateFloatAsState(
    targetValue = if (showTail) 1f else 0f,
    animationSpec = spring(dampingRatio = 0.78f, stiffness = Spring.StiffnessMediumLow),
    label = "piflix_tail_reveal"
  )
  val shimmerOffset = remember { Animatable(-0.6f) }

  LaunchedEffect(visible) {
    if (!visible) return@LaunchedEffect
    pAlpha.animateTo(1f, animationSpec = tween(260))
    pScale.animateTo(1f, animationSpec = spring(dampingRatio = 0.65f, stiffness = Spring.StiffnessMedium))
    delay(240L)
    showTail = true
    delay(420L)
    showSubtitle = true
    shimmerOffset.animateTo(
      targetValue = 1.6f,
      animationSpec = tween(durationMillis = 900, easing = FastOutSlowInEasing)
    )
    delay(420L)
    onFinished()
  }

  val isDark = LocalPiFlixColors.current.isDark
  val introBg = if (isDark) com.example.ui.theme.DarkBackground else LightBackground
  val introInk = if (isDark) com.example.ui.theme.PiFlixCreamLogo else com.example.ui.theme.PiFlixMaroonLogo
  val shimmerPeak = if (isDark) com.example.ui.theme.PiFlixCopperHover else com.example.ui.theme.PiFlixCherryHover

  AnimatedVisibility(
    visible = visible,
    enter = fadeIn(tween(150)),
    exit = fadeOut(tween(420))
  ) {
    Box(
      modifier = Modifier
        .fillMaxSize()
        .background(introBg)
        .clickable(
          interactionSource = remember { MutableInteractionSource() },
          indication = null,
          onClick = onFinished
        )
        .testTag("piflix_intro_splash"),
      contentAlignment = Alignment.Center
    ) {
      Column(
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.Center
      ) {
        val wordStyle = TextStyle(
          fontFamily = LogoSerifFontFamily,
          fontWeight = FontWeight.Black,
          fontSize = 68.sp,
          letterSpacing = (-2.2).sp,
          color = introInk
        )

        Row(
          verticalAlignment = Alignment.CenterVertically,
          modifier = Modifier
            .graphicsLayer {
              compositingStrategy = CompositingStrategy.Offscreen
              scaleX = pScale.value
              scaleY = pScale.value
              alpha = pAlpha.value
            }
            .drawWithContent {
              drawContent()
              val x = size.width * shimmerOffset.value
              val brush = Brush.linearGradient(
                colors = listOf(
                  Color.Transparent,
                  shimmerPeak.copy(alpha = 0.85f),
                  Color.Transparent
                ),
                start = Offset(x - 140f, 0f),
                end = Offset(x + 140f, size.height)
              )
              drawRect(brush = brush, blendMode = BlendMode.SrcAtop)
            }
        ) {
          Text(text = "p", style = wordStyle)
          Box(
            modifier = Modifier
              .clip(RoundedCornerShape(4.dp))
              .graphicsLayer {
                alpha = tailFraction.coerceIn(0f, 1f)
                translationX = (1f - tailFraction.coerceIn(0f, 1f)) * -28f
              }
          ) {
            if (tailFraction > 0.02f) {
              Text(
                text = "iflix",
                style = wordStyle,
                maxLines = 1
              )
            }
          }
        }

        Spacer(modifier = Modifier.height(14.dp))

        Text(
          text = "PI FLIX",
          style = MaterialTheme.typography.labelMedium.copy(
            letterSpacing = 6.sp,
            fontSize = 12.sp,
            color = introInk.copy(alpha = if (showSubtitle) 0.72f else 0f)
          ),
          modifier = Modifier
            .padding(top = 4.dp)
            .alpha(if (showSubtitle) 1f else 0f)
        )
      }
    }
  }
}
