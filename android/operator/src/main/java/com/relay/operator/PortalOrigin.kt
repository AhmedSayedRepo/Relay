package com.relay.operator

/**
 * The portal's origin: scheme, host and port, the port filled in from the
 * scheme when the address leaves it out. Plain values, so JUnit can check
 * it without Android's Uri.
 */
internal object PortalOrigin {
    fun port(scheme: String?, port: Int): Int = when {
        port != -1 -> port
        scheme == "https" -> 443
        else -> 80
    }

    /** Only a page from exactly this origin, port too, may use the bridges. */
    fun same(
        aScheme: String?,
        aHost: String?,
        aPort: Int,
        bScheme: String?,
        bHost: String?,
        bPort: Int
    ): Boolean =
        aScheme == bScheme && aHost == bHost && port(aScheme, aPort) == port(bScheme, bPort)
}
