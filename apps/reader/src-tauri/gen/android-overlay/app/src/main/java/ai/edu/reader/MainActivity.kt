package ai.edu.reader

import android.os.Bundle
import android.webkit.WebView
import androidx.activity.enableEdgeToEdge
import androidx.core.view.WindowCompat
import java.io.File

class MainActivity : TauriActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        clearStaleWebViewCache()
        enableEdgeToEdge()
        super.onCreate(savedInstanceState)
        WindowCompat.setDecorFitsSystemWindows(window, false)
    }

    private fun clearStaleWebViewCache() {
        val prefs = getSharedPreferences("reader_asset_cache", MODE_PRIVATE)
        if (prefs.getInt("cleared_version", 0) == BuildConfig.VERSION_CODE) return
        WebView(this).clearCache(true)
        listOf(
            File(dataDir, "app_webview/Cache"),
            File(dataDir, "app_webview/Code Cache"),
        ).forEach { cache ->
            if (cache.isDirectory) cache.deleteRecursively()
        }
        prefs.edit().putInt("cleared_version", BuildConfig.VERSION_CODE).apply()
    }
}
