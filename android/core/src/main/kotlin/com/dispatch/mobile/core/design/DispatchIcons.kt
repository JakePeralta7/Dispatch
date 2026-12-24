package com.dispatch.mobile.core.design

import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.graphics.vector.PathBuilder
import androidx.compose.ui.unit.dp

/**
 * Dispatch-owned and domain icons, built locally on the shared 24 dp / 1.8 dp
 * round-stroke line language so `:core` does not pull `material-icons-extended`.
 *
 * Generic navigation/action/security/status glyphs live in the shared
 * `EcosystemIcons`; this object keeps only app/domain glyphs (navigation
 * destinations, project/server workflow, task sort/priority/due/tag and the
 * status mapping icons).
 */
object DispatchIcons {
    val Projects: ImageVector = icon("projects") {
        stroke {
            moveTo(4f, 5f)
            lineTo(20f, 5f)
            lineTo(20f, 19f)
            lineTo(4f, 19f)
            close()
            moveTo(9.33f, 5f)
            lineTo(9.33f, 19f)
            moveTo(14.66f, 5f)
            lineTo(14.66f, 19f)
        }
    }

    val Inbox: ImageVector = icon("inbox") {
        stroke {
            moveTo(4f, 13f)
            lineTo(4f, 19f)
            lineTo(20f, 19f)
            lineTo(20f, 13f)
            moveTo(4f, 13f)
            lineTo(8f, 5.5f)
            lineTo(16f, 5.5f)
            lineTo(20f, 13f)
            moveTo(4f, 13f)
            lineTo(9f, 13f)
            lineTo(10.5f, 15.5f)
            lineTo(13.5f, 15.5f)
            lineTo(15f, 13f)
            lineTo(20f, 13f)
        }
    }

    val Approvals: ImageVector = icon("approvals") {
        stroke {
            circle(12f, 12f, 9f)
            moveTo(7.8f, 12.3f)
            lineTo(10.7f, 15.2f)
            lineTo(16.3f, 9.2f)
        }
    }

    val Calendar: ImageVector = icon("calendar") {
        stroke {
            moveTo(4f, 7f)
            lineTo(20f, 7f)
            lineTo(20f, 20f)
            lineTo(4f, 20f)
            close()
            moveTo(4f, 11f)
            lineTo(20f, 11f)
            moveTo(8f, 4f)
            lineTo(8f, 8f)
            moveTo(16f, 4f)
            lineTo(16f, 8f)
        }
    }

    val Flag: ImageVector = icon("flag") {
        stroke {
            moveTo(6f, 21f)
            lineTo(6f, 4f)
            moveTo(6f, 4f)
            lineTo(17f, 4f)
            lineTo(14f, 8f)
            lineTo(17f, 12f)
            lineTo(6f, 12f)
        }
    }

    val Sort: ImageVector = icon("sort") {
        stroke {
            moveTo(4f, 7f)
            lineTo(20f, 7f)
            moveTo(4f, 12f)
            lineTo(14f, 12f)
            moveTo(4f, 17f)
            lineTo(9f, 17f)
        }
    }

    val Tag: ImageVector = icon("tag") {
        stroke {
            moveTo(4f, 11f)
            lineTo(11f, 4f)
            lineTo(20f, 4f)
            lineTo(20f, 13f)
            lineTo(13f, 20f)
            close()
        }
        fill { circle(16f, 8f, 1.4f) }
    }

    val CheckCircle: ImageVector = icon("check_circle") {
        stroke {
            circle(12f, 12f, 9f)
            moveTo(7.8f, 12.3f)
            lineTo(10.7f, 15.2f)
            lineTo(16.3f, 9.2f)
        }
    }

    val CircleOutline: ImageVector = icon("circle_outline") {
        stroke { circle(12f, 12f, 8f) }
    }

    val Clock: ImageVector = icon("clock") {
        stroke {
            circle(12f, 12f, 8f)
            moveTo(12f, 7.5f)
            lineTo(12f, 12.5f)
            lineTo(15.5f, 14.5f)
        }
    }

    val Server: ImageVector = icon("server") {
        stroke {
            moveTo(4f, 6f)
            lineTo(20f, 6f)
            lineTo(20f, 10f)
            lineTo(4f, 10f)
            close()
            moveTo(4f, 14f)
            lineTo(20f, 14f)
            lineTo(20f, 18f)
            lineTo(4f, 18f)
            close()
        }
        fill {
            circle(7.5f, 8f, 0.9f)
            circle(7.5f, 16f, 0.9f)
        }
    }

    val SignOut: ImageVector = icon("sign_out") {
        stroke {
            moveTo(14f, 4f)
            lineTo(5f, 4f)
            lineTo(5f, 20f)
            lineTo(14f, 20f)
            moveTo(10f, 12f)
            lineTo(21f, 12f)
            moveTo(17.5f, 8.5f)
            lineTo(21f, 12f)
            lineTo(17.5f, 15.5f)
        }
    }
}

private class IconBuilder(private val name: String) {
    private val builder = ImageVector.Builder(
        name = name,
        defaultWidth = 24.dp,
        defaultHeight = 24.dp,
        viewportWidth = 24f,
        viewportHeight = 24f,
    )

    fun stroke(block: PathBuilder.() -> Unit) {
        builder.addPath(
            pathData = PathBuilder().apply(block).nodes,
            stroke = SolidColor(Color.Black),
            strokeLineWidth = 1.8f,
            strokeLineCap = StrokeCap.Round,
            strokeLineJoin = StrokeJoin.Round,
        )
    }

    fun fill(block: PathBuilder.() -> Unit) {
        builder.addPath(
            pathData = PathBuilder().apply(block).nodes,
            fill = SolidColor(Color.Black),
        )
    }

    fun build(): ImageVector = builder.build()
}

private fun icon(name: String, block: IconBuilder.() -> Unit): ImageVector =
    IconBuilder(name).apply(block).build()

/** A circle as four cubic segments (PathBuilder has no addOval). */
private fun PathBuilder.circle(cx: Float, cy: Float, r: Float) {
    val k = r * 0.5522848f
    moveTo(cx, cy - r)
    curveTo(cx + k, cy - r, cx + r, cy - k, cx + r, cy)
    curveTo(cx + r, cy + k, cx + k, cy + r, cx, cy + r)
    curveTo(cx - k, cy + r, cx - r, cy + k, cx - r, cy)
    curveTo(cx - r, cy - k, cx - k, cy - r, cx, cy - r)
    close()
}
