package com.relay.operator

import android.content.Context
import android.view.MotionEvent
import android.view.ViewConfiguration
import androidx.swiperefreshlayout.widget.SwipeRefreshLayout
import kotlin.math.abs

/**
 * Pull to refresh that never takes a sideways swipe. The plain layout
 * watched every touch at the top of the page and took it over as soon as
 * the finger drifted down a little, so swiping the shift cards (or any
 * sideways row) stuck now and then in the app while it was smooth in
 * Chrome. A touch that moves more sideways than down stays with the page.
 */
class SideSwipeRefresh(context: Context) : SwipeRefreshLayout(context) {
    private val slop = ViewConfiguration.get(context).scaledTouchSlop
    private var startX = 0f
    private var startY = 0f
    private var sideways = false

    override fun onInterceptTouchEvent(event: MotionEvent): Boolean {
        when (event.actionMasked) {
            MotionEvent.ACTION_DOWN -> {
                startX = event.x
                startY = event.y
                sideways = false
            }
            MotionEvent.ACTION_MOVE -> {
                val dx = abs(event.x - startX)
                val dy = abs(event.y - startY)
                if (!sideways && dx > slop && dx > dy) sideways = true
                if (sideways) return false
            }
        }
        return super.onInterceptTouchEvent(event)
    }
}
