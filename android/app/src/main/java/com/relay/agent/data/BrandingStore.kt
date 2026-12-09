package com.relay.agent.data

import android.content.Context
import androidx.core.content.edit
import com.relay.agent.domain.ApiFailure
import com.relay.agent.domain.RelayApi
import java.io.File
import java.io.IOException
import java.util.logging.Logger
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonPrimitive

/** The company's look on this phone: its name, main colour (ARGB) and logo file. */
data class CompanyBrand(
    val name: String,
    val color: Int?,
    val logo: File?,
    val logoVersion: String?
)

/**
 * Keeps the company's look that the platform owner set (GET /device/branding),
 * so the app shows it from the start, offline too. No look: Relay's own.
 */
class BrandingStore(private val context: Context, private val api: RelayApi) {
    private val prefs = context.getSharedPreferences("relay_branding", Context.MODE_PRIVATE)
    private val logoFile get() = File(context.filesDir, "branding-logo")
    private val mutable = MutableStateFlow(load())
    val brand: StateFlow<CompanyBrand?> = mutable.asStateFlow()

    private fun load(): CompanyBrand? {
        val name = prefs.getString(NAME, null) ?: return null
        val version = prefs.getString(LOGO_VERSION, null)
        return CompanyBrand(
            name,
            if (prefs.contains(COLOR)) prefs.getInt(COLOR, 0) else null,
            logoFile.takeIf { version != null && it.isFile },
            version
        )
    }

    /** The server's answer after a sync; null or unreadable: no change. */
    suspend fun update(json: String?) {
        if (json == null) return
        val root = runCatching { Json.parseToJsonElement(json) as? JsonObject }.getOrNull()
            ?: return

        fun text(key: String): String? =
            runCatching { root[key]?.jsonPrimitive?.contentOrNull }.getOrNull()
        val name = text("name")
        if (name.isNullOrBlank()) {
            clear()
            return
        }
        val color = text("color")?.let(::parseColor)
        val path = text("logo_url")
        val version = text("logo_version")
        var shownVersion = prefs.getString(LOGO_VERSION, null)
        if (path == null || version == null) {
            withContext(Dispatchers.IO) { logoFile.delete() }
            shownVersion = null
        } else if (version != shownVersion || !logoFile.isFile) {
            // Kept as before if it cannot be fetched now: tried again next sync.
            val bytes = try {
                api.download(path, MAX_LOGO_BYTES)
            } catch (error: ApiFailure) {
                logger.fine("Logo not fetched: ${error.statusCode}")
                null
            } catch (error: IOException) {
                logger.fine("Logo not fetched: ${error.javaClass.simpleName}")
                null
            }
            if (bytes != null && write(bytes)) shownVersion = version
        }
        prefs.edit {
            putString(NAME, name)
            if (color != null) putInt(COLOR, color) else remove(COLOR)
            if (shownVersion != null) {
                putString(LOGO_VERSION, shownVersion)
            } else {
                remove(LOGO_VERSION)
            }
        }
        mutable.value = load()
    }

    private suspend fun write(bytes: ByteArray): Boolean = withContext(Dispatchers.IO) {
        try {
            val part = File(context.filesDir, "branding-logo.part")
            part.writeBytes(bytes)
            if (part.renameTo(logoFile)) return@withContext true
            logoFile.delete()
            part.renameTo(logoFile)
        } catch (error: IOException) {
            logger.fine("Logo not kept: ${error.javaClass.simpleName}")
            false
        }
    }

    private suspend fun clear() {
        withContext(Dispatchers.IO) { logoFile.delete() }
        prefs.edit { clear() }
        mutable.value = null
    }

    companion object {
        private const val NAME = "name"
        private const val COLOR = "color"
        private const val LOGO_VERSION = "logo_version"
        private const val MAX_LOGO_BYTES = 256 * 1024
        private val logger: Logger = Logger.getLogger(BrandingStore::class.java.name)

        /** "#rrggbb" as opaque ARGB; anything else: null. */
        fun parseColor(value: String): Int? {
            if (!Regex("^#[0-9a-fA-F]{6}$").matches(value)) return null
            return (0xFF000000 or value.substring(1).toLong(16)).toInt()
        }
    }
}
