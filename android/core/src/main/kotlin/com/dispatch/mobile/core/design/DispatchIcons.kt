package com.dispatch.mobile.core.design

import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.graphics.vector.PathBuilder
import androidx.compose.ui.unit.dp

/**
 * Hand-picked 24 dp line icons, built locally so `:core` does not pull the
 * heavy `material-icons-extended` artifact. One 1.8 dp round stroke on a 24 dp
 * grid; [androidx.compose.material3.Icon] tints them.
 */
object DispatchIcons {
    val ArrowBack: ImageVector = icon("arrow_back") {
        stroke {
            moveTo(20f, 12f)
            lineTo(4f, 12f)
            moveTo(10f, 6f)
            lineTo(4f, 12f)
            lineTo(10f, 18f)
        }
    }

    val ChevronRight: ImageVector = icon("chevron_right") {
        stroke {
            moveTo(9f, 6f)
            lineTo(15f, 12f)
            lineTo(9f, 18f)
        }
    }

    val ChevronDown: ImageVector = icon("chevron_down") {
        stroke {
            moveTo(6f, 9f)
            lineTo(12f, 15f)
            lineTo(18f, 9f)
        }
    }

    val Search: ImageVector = icon("search") {
        stroke {
            circle(10.5f, 10.5f, 6.5f)
            moveTo(15.3f, 15.3f)
            lineTo(20f, 20f)
        }
    }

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

    val Settings: ImageVector = icon("settings") {
        stroke {
            moveTo(4f, 7f)
            lineTo(20f, 7f)
            moveTo(4f, 12f)
            lineTo(20f, 12f)
            moveTo(4f, 17f)
            lineTo(20f, 17f)
            circle(9f, 7f, 2f)
            circle(15f, 12f, 2f)
            circle(8f, 17f, 2f)
        }
    }

    val Refresh: ImageVector = icon("refresh") {
        stroke {
            moveTo(5f, 9f)
            lineTo(17f, 9f)
            moveTo(14f, 6f)
            lineTo(17f, 9f)
            lineTo(14f, 12f)
            moveTo(19f, 15f)
            lineTo(7f, 15f)
            moveTo(10f, 12f)
            lineTo(7f, 15f)
            lineTo(10f, 18f)
        }
    }

    val MoreVert: ImageVector = icon("more_vert") {
        fill { circle(12f, 5.5f, 1.7f) }
        fill { circle(12f, 12f, 1.7f) }
        fill { circle(12f, 18.5f, 1.7f) }
    }

    val Lock: ImageVector = icon("lock") {
        stroke {
            moveTo(6f, 11f)
            lineTo(6f, 20f)
            lineTo(18f, 20f)
            lineTo(18f, 11f)
            close()
            moveTo(9f, 11f)
            lineTo(9f, 8f)
            curveTo(9f, 4.4f, 15f, 4.4f, 15f, 8f)
            lineTo(15f, 11f)
        }
    }

    val Key: ImageVector = icon("key") {
        stroke {
            circle(8f, 12f, 3.5f)
            moveTo(11.5f, 12f)
            lineTo(20f, 12f)
            moveTo(17f, 12f)
            lineTo(17f, 15f)
            moveTo(20f, 12f)
            lineTo(20f, 14.5f)
        }
    }

    val Visibility: ImageVector = icon("visibility") {
        stroke {
            moveTo(2.5f, 12f)
            curveTo(6f, 6.5f, 18f, 6.5f, 21.5f, 12f)
            curveTo(18f, 17.5f, 6f, 17.5f, 2.5f, 12f)
            close()
            circle(12f, 12f, 3f)
        }
    }

    val VisibilityOff: ImageVector = icon("visibility_off") {
        stroke {
            moveTo(2.5f, 12f)
            curveTo(6f, 6.5f, 18f, 6.5f, 21.5f, 12f)
            curveTo(18f, 17.5f, 6f, 17.5f, 2.5f, 12f)
            close()
            circle(12f, 12f, 3f)
            moveTo(4f, 4f)
            lineTo(20f, 20f)
        }
    }

    val ErrorCircle: ImageVector = icon("error_circle") {
        stroke {
            circle(12f, 12f, 9f)
            moveTo(12f, 7.5f)
            lineTo(12f, 13f)
        }
        fill { circle(12f, 16.5f, 1.1f) }
    }

    val Offline: ImageVector = icon("offline") {
        stroke {
            moveTo(4f, 9f)
            curveTo(9f, 4.5f, 15f, 4.5f, 20f, 9f)
            moveTo(7f, 12.5f)
            curveTo(10f, 10f, 14f, 10f, 17f, 12.5f)
            moveTo(10f, 16f)
            curveTo(11f, 15f, 13f, 15f, 14f, 16f)
            moveTo(4f, 4f)
            lineTo(20f, 20f)
        }
        fill { circle(12f, 19f, 1.4f) }
    }

    val Person: ImageVector = icon("person") {
        stroke {
            circle(12f, 8f, 3.5f)
            moveTo(5f, 20f)
            curveTo(5f, 15.5f, 19f, 15.5f, 19f, 20f)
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

    val Check: ImageVector = icon("check") {
        stroke {
            moveTo(5f, 12.5f)
            lineTo(10f, 17.5f)
            lineTo(19f, 7f)
        }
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

    val Info: ImageVector = icon("info") {
        stroke {
            circle(12f, 12f, 9f)
            moveTo(12f, 11f)
            lineTo(12f, 16.5f)
        }
        fill { circle(12f, 8f, 1.1f) }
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

    val Folder: ImageVector = icon("folder") {
        stroke {
            moveTo(3.5f, 6f)
            lineTo(9.5f, 6f)
            lineTo(11.5f, 8.5f)
            lineTo(20.5f, 8.5f)
            lineTo(20.5f, 19f)
            lineTo(3.5f, 19f)
            close()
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
