package ai.edu.reader

import android.os.Bundle
import android.webkit.WebSettings
import android.webkit.WebView
import androidx.activity.enableEdgeToEdge
import androidx.core.view.WindowCompat
import java.io.File

class MainActivity : TauriActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        clearWebViewCache()
        enableEdgeToEdge()
        super.onCreate(savedInstanceState)
        WindowCompat.setDecorFitsSystemWindows(window, false)
    }

    override fun onWebViewCreate(webView: WebView) {
        super.onWebViewCreate(webView)
        webView.settings.cacheMode = WebSettings.LOAD_NO_CACHE
        webView.clearCache(true)
    }

    private fun clearWebViewCache() {
        WebView(this).clearCache(true)
        listOf(
            File(dataDir, "app_webview/Cache"),
            File(dataDir, "app_webview/Code Cache"),
            File(dataDir, "app_webview/Default/Cache"),
            File(dataDir, "app_webview/Default/Code Cache"),
            File(dataDir, "app_webview/Default/HTTP Cache"),
            File(dataDir, "app_webview/Service Worker/CacheStorage"),
            File(dataDir, "app_webview/Service Worker/ScriptCache"),
        ).forEach { cache ->
            if (cache.isDirectory) cache.deleteRecursively()
        }
    }
}
