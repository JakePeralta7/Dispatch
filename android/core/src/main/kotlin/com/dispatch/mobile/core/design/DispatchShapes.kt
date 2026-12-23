package com.dispatch.mobile.core.design

import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Shapes

/** Named shapes for the Dispatch design system. */
object DispatchShapes {
    /** Chips, key badges, tiny marks. */
    val chip = RoundedCornerShape(DispatchRadius.xs)

    /** Inputs and buttons. */
    val control = RoundedCornerShape(DispatchRadius.sm)

    /** Cards, grouped surfaces, banners. */
    val card = RoundedCornerShape(DispatchRadius.md)

    /** Dialogs and sheets. */
    val sheet = RoundedCornerShape(DispatchRadius.lg)

    /** Filter pills and fully rounded chips. */
    val pill = RoundedCornerShape(percent = 50)

    val avatar = CircleShape
    val dot = CircleShape
}

/** Material 3 shape roles: 4 / 8 / 12 / 16 / 24. */
val DispatchM3Shapes: Shapes = Shapes(
    extraSmall = RoundedCornerShape(DispatchRadius.xs),
    small = RoundedCornerShape(DispatchRadius.sm),
    medium = RoundedCornerShape(DispatchRadius.md),
    large = RoundedCornerShape(DispatchRadius.lg),
    extraLarge = RoundedCornerShape(DispatchRadius.xl),
)
