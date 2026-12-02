package com.arena.companion

import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Outline
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.Shape
import androidx.compose.ui.unit.Density
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.LayoutDirection

/**
 * 连续曲率圆角：每个三次曲线的两个控制点都落在原本的直角顶点，
 * 因此在与直边相接处，切线方向连续且曲率从零开始/回到零。
 * 半径始终限制在短边的一半，窄屏不会自交。
 */
class ContinuousCornerShape(private val radius: Dp) : Shape {
    override fun createOutline(
        size: Size,
        layoutDirection: LayoutDirection,
        density: Density,
    ): Outline {
        val r = with(density) { radius.toPx() }.coerceAtMost(minOf(size.width, size.height) / 2f)
        val w = size.width
        val h = size.height
        val p = Path().apply {
            moveTo(r, 0f)
            lineTo(w - r, 0f)
            cubicTo(w, 0f, w, 0f, w, r)
            lineTo(w, h - r)
            cubicTo(w, h, w, h, w - r, h)
            lineTo(r, h)
            cubicTo(0f, h, 0f, h, 0f, h - r)
            lineTo(0f, r)
            cubicTo(0f, 0f, 0f, 0f, r, 0f)
            close()
        }
        return Outline.Generic(p)
    }
}
