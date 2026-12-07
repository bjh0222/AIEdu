package ai.edu.reader.mobile

import android.app.Activity
import android.content.Intent
import android.content.Context
import android.net.Uri
import android.print.PrintAttributes
import android.provider.OpenableColumns
import android.view.WindowManager
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.FrameLayout
import androidx.activity.result.ActivityResult
import androidx.appcompat.app.AppCompatActivity
import androidx.documentfile.provider.DocumentFile
import app.tauri.annotation.ActivityCallback
import app.tauri.annotation.Command
import app.tauri.annotation.InvokeArg
import app.tauri.annotation.TauriPlugin
import app.tauri.plugin.Invoke
import app.tauri.plugin.JSObject
import app.tauri.plugin.Plugin
import java.io.File
import java.io.FileOutputStream
import java.io.InputStream
import java.util.Locale
import java.util.UUID
import java.util.concurrent.Executors
import java.text.Normalizer

@InvokeArg
internal class PickFilesArgs {
    var multiple: Boolean = false
    lateinit var stagingRoot: String
    var maxFiles: Int = 500
    var maxFileBytes: Long = 64L * 1024L * 1024L
    var maxTotalBytes: Long = 512L * 1024L * 1024L
}

@InvokeArg
internal class PickFolderArgs {
    lateinit var stagingRoot: String
    var maxFiles: Int = 10000
    var maxFileBytes: Long = 64L * 1024L * 1024L
    var maxTotalBytes: Long = 512L * 1024L * 1024L
}

@InvokeArg
internal class PdfExportArgs {
    lateinit var htmlPath: String
    lateinit var rootName: String
}

@InvokeArg
internal class ExportArgs {
    lateinit var stagingRoot: String
    lateinit var rootName: String
}

@InvokeArg
internal class ScreenAwakeArgs {
    var enabled: Boolean = false
}

@TauriPlugin
class ReaderMobilePlugin(private val activity: Activity) : Plugin(activity) {
    private val io = Executors.newSingleThreadExecutor()
    private var pendingImportRoot: File? = null
    private var pendingImportDisplayName: String = "Markdown"
    private var pendingImportMaxFiles: Int = 500
    private var pendingImportMaxFileBytes: Long = 64L * 1024L * 1024L
    private var pendingImportMaxTotalBytes: Long = 512L * 1024L * 1024L
    private var pendingExportSource: File? = null
    private var pendingExportRootName: String = ""
    private var pendingExportSingleFile: File? = null
    private var pendingPdfHtml: File? = null
    private var pendingPdfRootName: String = ""
    private var pendingPdfHost: FrameLayout? = null
    private var pendingPdfWebView: WebView? = null
    private var keepScreenOn: Boolean = false

    @Command
    fun pickMarkdownFiles(invoke: Invoke) {
        try {
            val args = invoke.parseArgs(PickFilesArgs::class.java)
            val root = prepareStagingRoot(activity, args.stagingRoot, "staging")
            pendingImportRoot = root
            pendingImportDisplayName = "Markdown"
            pendingImportMaxFiles = args.maxFiles
            pendingImportMaxFileBytes = args.maxFileBytes
            pendingImportMaxTotalBytes = args.maxTotalBytes

            val intent = Intent(Intent.ACTION_OPEN_DOCUMENT).apply {
                addCategory(Intent.CATEGORY_OPENABLE)
                type = "*/*"
                putExtra(
                    Intent.EXTRA_MIME_TYPES,
                    arrayOf("text/markdown", "text/x-markdown", "text/plain", "application/octet-stream")
                )
                putExtra(Intent.EXTRA_ALLOW_MULTIPLE, args.multiple)
                addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION)
            }
            startActivityForResult(invoke, intent, "pickMarkdownFilesResult")
        } catch (error: Exception) {
            cleanupPendingImport()
            invoke.reject(error.message ?: "Unable to open Markdown picker")
        }
    }

    @ActivityCallback
    fun pickMarkdownFilesResult(invoke: Invoke, result: ActivityResult) {
        if (result.resultCode != Activity.RESULT_OK) {
            cleanupPendingImport()
            resolveCancelled(invoke)
            return
        }
        val root = pendingImportRoot
        if (root == null) {
            invoke.reject("Import staging is unavailable")
            return
        }
        val uris = selectedUris(result.data)
        if (uris.isEmpty()) {
            cleanupPendingImport()
            resolveCancelled(invoke)
            return
        }
        val limits = ImportLimits(pendingImportMaxFiles, pendingImportMaxFileBytes, pendingImportMaxTotalBytes)
        io.execute {
            try {
                val copied = copySelectedUris(activity, uris, root, limits)
                val response = JSObject().apply {
                    put("cancelled", false)
                    put("ticketId", root.name.removePrefix("import-"))
                    put("rootPath", root.absolutePath)
                    put("displayName", copied.displayName)
                }
                pendingImportRoot = null
                activity.runOnUiThread { invoke.resolve(response) }
            } catch (error: Exception) {
                root.deleteRecursively()
                pendingImportRoot = null
                activity.runOnUiThread { invoke.reject(error.message ?: "Unable to import Markdown") }
            }
        }
    }

    @Command
    fun pickLibraryFolder(invoke: Invoke) {
        try {
            val args = invoke.parseArgs(PickFolderArgs::class.java)
            val root = prepareStagingRoot(activity, args.stagingRoot, "staging")
            pendingImportRoot = root
            pendingImportDisplayName = "Markdown"
            pendingImportMaxFiles = args.maxFiles
            pendingImportMaxFileBytes = args.maxFileBytes
            pendingImportMaxTotalBytes = args.maxTotalBytes

            val intent = Intent(Intent.ACTION_OPEN_DOCUMENT_TREE).apply {
                addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION)
            }
            startActivityForResult(invoke, intent, "pickLibraryFolderResult")
        } catch (error: Exception) {
            cleanupPendingImport()
            invoke.reject(error.message ?: "Unable to open folder picker")
        }
    }

    @ActivityCallback
    fun pickLibraryFolderResult(invoke: Invoke, result: ActivityResult) {
        if (result.resultCode != Activity.RESULT_OK) {
            cleanupPendingImport()
            resolveCancelled(invoke)
            return
        }
        val root = pendingImportRoot
        val uri = result.data?.data
        if (root == null || uri == null) {
            cleanupPendingImport()
            resolveCancelled(invoke)
            return
        }
        val tree = DocumentFile.fromTreeUri(activity, uri)
        if (tree == null || !tree.isDirectory) {
            cleanupPendingImport()
            invoke.reject("The selected folder is not readable")
            return
        }
        val limits = ImportLimits(pendingImportMaxFiles, pendingImportMaxFileBytes, pendingImportMaxTotalBytes)
        io.execute {
            try {
                val copied = copyDocumentTree(activity, tree, root, limits)
                val response = JSObject().apply {
                    put("cancelled", false)
                    put("ticketId", root.name.removePrefix("import-"))
                    put("rootPath", root.absolutePath)
                    put("displayName", copied.displayName)
                }
                pendingImportRoot = null
                activity.runOnUiThread { invoke.resolve(response) }
            } catch (error: Exception) {
                root.deleteRecursively()
                pendingImportRoot = null
                activity.runOnUiThread { invoke.reject(error.message ?: "Unable to import folder") }
            }
        }
    }

    @Command
    fun writeMarkdownExport(invoke: Invoke) {
        try {
            val args = invoke.parseArgs(ExportArgs::class.java)
            val source = File(args.stagingRoot).canonicalFile
            ensureUnderReaderRoot(activity, source, "exports")
            if (!source.isDirectory) {
                invoke.reject("Export staging is unavailable")
                return
            }
            val files = source.walkTopDown().filter { it.isFile }.toList()
            if (files.isEmpty()) {
                invoke.reject("Export staging is empty")
                return
            }
            val singleMarkdown = files.singleOrNull()?.takeIf { it.extension.equals("md", ignoreCase = true) }
            pendingExportSource = source
            pendingExportSingleFile = singleMarkdown
            pendingExportRootName = sanitizeName(args.rootName)
            val intent = if (singleMarkdown != null) {
                Intent(Intent.ACTION_CREATE_DOCUMENT).apply {
                    addCategory(Intent.CATEGORY_OPENABLE)
                    type = "text/markdown"
                    putExtra(Intent.EXTRA_TITLE, "${pendingExportRootName}.md")
                    addFlags(Intent.FLAG_GRANT_WRITE_URI_PERMISSION)
                }
            } else {
                Intent(Intent.ACTION_OPEN_DOCUMENT_TREE).apply {
                    addFlags(
                        Intent.FLAG_GRANT_READ_URI_PERMISSION or
                            Intent.FLAG_GRANT_WRITE_URI_PERMISSION or
                            Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION
                    )
                }
            }
            startActivityForResult(invoke, intent, "writeMarkdownExportResult")
        } catch (error: Exception) {
            pendingExportSource = null
            pendingExportSingleFile = null
            invoke.reject(error.message ?: "Unable to open export destination")
        }
    }

    @ActivityCallback
    fun writeMarkdownExportResult(invoke: Invoke, result: ActivityResult) {
        val source = pendingExportSource
        val rootName = pendingExportRootName
        val singleMarkdown = pendingExportSingleFile
        pendingExportSource = null
        pendingExportSingleFile = null
        if (result.resultCode != Activity.RESULT_OK) {
            resolveCancelled(invoke)
            return
        }
        val uri = result.data?.data
        if (source == null || uri == null) {
            invoke.reject("Export staging is unavailable")
            return
        }
        if (singleMarkdown != null) {
            io.execute {
                try {
                    activity.contentResolver.openOutputStream(uri, "w")?.use { output ->
                        singleMarkdown.inputStream().use { input -> input.copyTo(output) }
                    } ?: throw IllegalStateException("The selected file is not writable")
                    val response = JSObject().apply {
                        put("cancelled", false)
                        put("rootName", rootName)
                    }
                    activity.runOnUiThread { invoke.resolve(response) }
                } catch (error: Exception) {
                    activity.runOnUiThread { invoke.reject(error.message ?: "Unable to export Markdown") }
                }
            }
            return
        }
        val parent = DocumentFile.fromTreeUri(activity, uri)
        if (parent == null || !parent.isDirectory) {
            invoke.reject("The selected export folder is not writable")
            return
        }
        io.execute {
            var temporary: DocumentFile? = null
            try {
                if (parent.findFile(rootName) != null) {
                    throw IllegalStateException("The export folder already exists")
                }
                val temporaryName = ".reader-export-${UUID.randomUUID()}"
                temporary = parent.createDirectory(temporaryName)
                    ?: throw IllegalStateException("Unable to create export staging folder")
                copyFileTreeToSaf(activity, source, temporary)
                if (!temporary.renameTo(rootName)) {
                    temporary.delete()
                    throw IllegalStateException("Unable to finalize export folder")
                }
                val response = JSObject().apply {
                    put("cancelled", false)
                    put("rootName", rootName)
                }
                activity.runOnUiThread { invoke.resolve(response) }
            } catch (error: Exception) {
                temporary?.delete()
                activity.runOnUiThread { invoke.reject(error.message ?: "Unable to export Markdown") }
            }
        }
    }

    @Command
    fun printPdfExport(invoke: Invoke) {
        try {
            val args = invoke.parseArgs(PdfExportArgs::class.java)
            val html = File(args.htmlPath).canonicalFile
            if (!html.isFile || html.length() <= 0L || html.length() > 32L * 1024L * 1024L) {
                throw IllegalArgumentException("PDF HTML staging is invalid")
            }
            val exportsRoot = File(activity.filesDir, "reader/exports").canonicalFile
            if (!html.path.startsWith(exportsRoot.path + File.separator)) {
                throw IllegalArgumentException("PDF HTML staging is outside Reader exports")
            }
            val title = sanitizeName(args.rootName.ifBlank { "Reader" })
            pendingPdfHtml = html
            pendingPdfRootName = title
            activity.runOnUiThread {
                try {
                    destroyPendingPdf()
                    val host = FrameLayout(activity)
                    val webView = WebView(activity)
                    pendingPdfHost = host
                    pendingPdfWebView = webView
                    host.addView(
                        webView,
                        FrameLayout.LayoutParams(
                            FrameLayout.LayoutParams.MATCH_PARENT,
                            FrameLayout.LayoutParams.MATCH_PARENT
                        )
                    )
                    activity.addContentView(
                        host,
                        FrameLayout.LayoutParams(1, 1).apply {
                            leftMargin = -2
                            topMargin = -2
                        }
                    )
                    webView.setBackgroundColor(0xFFFFFFFF.toInt())
                    webView.settings.javaScriptEnabled = false
                    webView.settings.allowFileAccess = false
                    webView.settings.allowContentAccess = false
                    webView.settings.blockNetworkLoads = true
                    webView.measure(
                        android.view.View.MeasureSpec.makeMeasureSpec(1240, android.view.View.MeasureSpec.EXACTLY),
                        android.view.View.MeasureSpec.makeMeasureSpec(1754, android.view.View.MeasureSpec.EXACTLY)
                    )
                    webView.layout(0, 0, 1240, 1754)
                    var launched = false
                    webView.webViewClient = object : WebViewClient() {
                        override fun onPageFinished(view: WebView, url: String) {
                            if (launched) return
                            launched = true
                            launchSystemPrint(invoke, view, title)
                        }
                    }
                    webView.loadDataWithBaseURL(
                        "file:///android_asset/",
                        html.readText(Charsets.UTF_8),
                        "text/html",
                        "UTF-8",
                        null
                    )
                } catch (error: Exception) {
                    destroyPendingPdf()
                    invoke.reject(error.message ?: "Unable to render PDF")
                }
            }
        } catch (error: Exception) {
            destroyPendingPdf()
            invoke.reject(error.message ?: "Unable to start PDF export")
        }
    }

    private fun launchSystemPrint(invoke: Invoke, webView: WebView, title: String) {
        try {
            val printManager = activity.getSystemService(Context.PRINT_SERVICE) as android.print.PrintManager
            val attributes = PrintAttributes.Builder()
                .setMediaSize(PrintAttributes.MediaSize.ISO_A4)
                .setMinMargins(PrintAttributes.Margins.NO_MARGINS)
                .build()
            printManager.print(title, webView.createPrintDocumentAdapter(title), attributes)
            invoke.resolve(JSObject().apply { put("cancelled", false) })
        } catch (error: Exception) {
            destroyPendingPdf()
            invoke.reject(error.message ?: "Unable to open the Android print dialog")
        }
    }

    private fun destroyPendingPdf() {
        pendingPdfWebView?.destroy()
        pendingPdfHost?.removeAllViews()
        (pendingPdfHost?.parent as? android.view.ViewGroup)?.removeView(pendingPdfHost)
        pendingPdfHtml = null
        pendingPdfRootName = ""
        pendingPdfWebView = null
        pendingPdfHost = null
    }
    @Command
    fun setScreenAwake(invoke: Invoke) {
        try {
            val args = invoke.parseArgs(ScreenAwakeArgs::class.java)
            keepScreenOn = args.enabled
            activity.runOnUiThread {
                if (keepScreenOn) {
                    activity.window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
                } else {
                    activity.window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
                }
                val response = JSObject().apply {
                    put("supported", true)
                    put("enabled", keepScreenOn)
                }
                invoke.resolve(response)
            }
        } catch (error: Exception) {
            invoke.reject(error.message ?: "Unable to change screen-awake state")
        }
    }

    override fun onResume(activity: AppCompatActivity) {
        super.onResume(activity)
        if (keepScreenOn) {
            activity.window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        }
    }

    override fun onPause(activity: AppCompatActivity) {
        super.onPause(activity)
        activity.window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
    }

    override fun onDestroy(activity: AppCompatActivity) {
        activity.window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        io.shutdownNow()
        super.onDestroy(activity)
    }
    private fun cleanupPendingImport() {
        pendingImportRoot?.deleteRecursively()
        pendingImportRoot = null
    }

    private fun resolveCancelled(invoke: Invoke) {
        val response = JSObject().apply { put("cancelled", true) }
        invoke.resolve(response)
    }
}

private data class ImportLimits(
    val maxFiles: Int,
    val maxFileBytes: Long,
    val maxTotalBytes: Long
)

private data class CopyResult(
    val displayName: String,
    val fileCount: Int,
    val totalBytes: Long
)


private fun prepareStagingRoot(activity: Activity, configured: String, lane: String): File {
    val readerRoot = File(activity.dataDir, "reader").canonicalFile
    val laneRoot = File(readerRoot, lane).canonicalFile
    val configuredRoot = File(configured).canonicalFile
    if (configuredRoot != laneRoot) {
        throw IllegalArgumentException("Invalid Reader staging root")
    }
    val root = File(laneRoot, "import-${UUID.randomUUID()}").canonicalFile
    val source = File(root, "snapshot/source")
    if (!source.mkdirs()) {
        throw IllegalStateException("Unable to create import staging")
    }
    return root
}

private fun ensureUnderReaderRoot(activity: Activity, path: File, lane: String) {
    val readerRoot = File(activity.dataDir, "reader").canonicalFile
    val laneRoot = File(readerRoot, lane).canonicalFile
    val canonical = path.canonicalFile
    if (!canonical.path.startsWith(laneRoot.path + File.separator)) {
        throw IllegalArgumentException("Path is outside the Reader staging area")
    }
}

private fun sanitizeName(value: String): String {
    val name = Normalizer.normalize(value.trim(), Normalizer.Form.NFC)
    if (name.isEmpty() || name.length > 255 || name == "." || name == ".." ||
        name.endsWith(".") || name.endsWith(" ") || name.contains('\u0000') ||
        name.any { it.isISOControl() } || name.any { it in "<>:\"/\\|?*" } ||
        name.toByteArray(Charsets.UTF_8).size > 255 || isReservedName(name)
    ) {
        throw IllegalArgumentException("Invalid file name")
    }
    return name
}

private fun isReservedName(value: String): Boolean {
    val stem = value.substringBefore('.').uppercase(Locale.ROOT)
    return stem in setOf("CON", "PRN", "AUX", "NUL") ||
        stem.matches(Regex("COM[1-9]")) || stem.matches(Regex("LPT[1-9]"))
}

private fun registerRelativePath(
    seen: MutableMap<String, Pair<String, Boolean>>,
    relative: String,
    isDirectory: Boolean
) {
    val components = relative.split('/')
    for (index in components.indices) {
        val current = components.subList(0, index + 1).joinToString("/")
        val currentIsDirectory = index != components.lastIndex || isDirectory
        val key = current.lowercase(Locale.ROOT)
        val existing = seen[key]
        if (existing != null && (existing.first != current || existing.second != currentIsDirectory)) {
            throw IllegalArgumentException("Case-insensitive path collision")
        }
        seen[key] = current to currentIsDirectory
    }
}

private fun selectedUris(data: Intent?): List<Uri> {
    if (data == null) return emptyList()
    val result = mutableListOf<Uri>()
    val clipData = data.clipData
    if (clipData != null) {
        for (index in 0 until clipData.itemCount) {
            clipData.getItemAt(index).uri?.let(result::add)
        }
    } else {
        data.data?.let(result::add)
    }
    return result.distinct()
}

private fun copySelectedUris(
    activity: Activity,
    uris: List<Uri>,
    root: File,
    limits: ImportLimits
): CopyResult {
    if (uris.size > limits.maxFiles) {
        throw IllegalArgumentException("Too many selected files")
    }
    val source = File(root, "snapshot/source")
    val seen = mutableMapOf<String, Pair<String, Boolean>>()
    var total = 0L
    var displayName = "Markdown"
    uris.forEachIndexed { index, uri ->
        val name = sanitizeName(displayNameForUri(activity, uri) ?: "document-${index + 1}.md")
        if (!name.endsWith(".md", ignoreCase = true)) {
            throw IllegalArgumentException("Only Markdown files can be selected")
        }
        registerRelativePath(seen, name, false)
        if (index == 0) displayName = name.removeSuffix(".md")
        val destination = File(source, name)
        val copied = copyUri(activity, uri, destination, limits.maxFileBytes, limits.maxTotalBytes - total)
        total += copied
    }
    return CopyResult(displayName, uris.size, total)
}

private fun displayNameForUri(activity: Activity, uri: Uri): String? {
    val projection = arrayOf(OpenableColumns.DISPLAY_NAME)
    activity.contentResolver.query(uri, projection, null, null, null)?.use { cursor ->
        if (cursor.moveToFirst()) {
            val index = cursor.getColumnIndex(OpenableColumns.DISPLAY_NAME)
            if (index >= 0) return cursor.getString(index)
        }
    }
    return uri.lastPathSegment
}

private fun copyUri(
    activity: Activity,
    uri: Uri,
    destination: File,
    maxFileBytes: Long,
    maxRemainingBytes: Long
): Long {
    val resolver = activity.contentResolver
    val input = resolver.openInputStream(uri)
        ?: throw IllegalStateException("Unable to read selected file")
    var copied = 0L
    try {
        FileOutputStream(destination).use { output ->
            input.use { stream ->
                val buffer = ByteArray(64 * 1024)
                while (true) {
                    val read = stream.read(buffer)
                    if (read < 0) break
                    copied += read
                    if (copied > maxFileBytes || copied > maxRemainingBytes) {
                        throw IllegalArgumentException("Selected file exceeds the import limit")
                    }
                    output.write(buffer, 0, read)
                }
            }
        }
    } catch (error: Exception) {
        destination.delete()
        throw error
    }
    return copied
}




private fun copyDocumentTree(
    activity: Activity,
    tree: DocumentFile,
    root: File,
    limits: ImportLimits
): CopyResult {
    val source = File(root, "snapshot/source")
    if (!source.exists() && !source.mkdirs()) {
        throw IllegalStateException("Unable to create folder staging")
    }
    val seen = mutableMapOf<String, Pair<String, Boolean>>()
    val counter = Counter()
    val displayName = try { sanitizeName(tree.name ?: "Markdown") } catch (_: Exception) { "Markdown" }
    copyDocumentChildren(activity, tree, source, "", 0, seen, limits, counter)
    return CopyResult(displayName, counter.files, counter.bytes)
}

private fun copyDocumentChildren(
    activity: Activity,
    parent: DocumentFile,
    destinationRoot: File,
    relativePrefix: String,
    depth: Int,
    seen: MutableMap<String, Pair<String, Boolean>>,
    limits: ImportLimits,
    counter: Counter
) {
    if (depth > 32) throw IllegalArgumentException("Folder is nested too deeply")
    val children = parent.listFiles().sortedBy { it.name ?: "" }
    for (child in children) {
        val name = sanitizeName(child.name ?: throw IllegalArgumentException("A folder entry has no name"))
        if (isJunkFile(name)) continue
        val relative = if (relativePrefix.isEmpty()) name else "$relativePrefix/$name"
        if (child.isDirectory) {
            if (isSkippedDirectory(name)) continue
            registerRelativePath(seen, relative, true)
            val destination = File(destinationRoot, relative)
            if (!destination.mkdirs() && !destination.isDirectory) {
                throw IllegalStateException("Unable to create imported folder")
            }
            copyDocumentChildren(activity, child, destinationRoot, relative, depth + 1, seen, limits, counter)
        } else if (child.isFile) {
            if (!isMarkdownName(name) && !isImageName(name)) {
                throw IllegalArgumentException("Unsupported file in import: $relative")
            }
            registerRelativePath(seen, relative, false)
            counter.files += 1
            if (counter.files > limits.maxFiles) {
                throw IllegalArgumentException("Too many import files")
            }
            val destination = File(destinationRoot, relative)
            if (destination.parentFile?.mkdirs() == false && destination.parentFile?.isDirectory == false) {
                throw IllegalStateException("Unable to create imported file folder")
            }
            val copied = copyUri(
                activity,
                child.uri,
                destination,
                if (isMarkdownName(name)) 32L * 1024L * 1024L else limits.maxFileBytes,
                limits.maxTotalBytes - counter.bytes
            )
            counter.bytes += copied
        } else {
            throw IllegalArgumentException("Unsupported provider entry: $relative")
        }
    }
}

private fun copyFileTreeToSaf(activity: Activity, source: File, destination: DocumentFile) {
    val children = source.listFiles()?.sortedBy { it.name } ?: emptyList()
    for (child in children) {
        val name = sanitizeName(child.name)
        if (child.isDirectory) {
            val directory = destination.createDirectory(name)
                ?: throw IllegalStateException("Unable to create export directory: $name")
            copyFileTreeToSaf(activity, child, directory)
        } else if (child.isFile) {
            val document = destination.createFile(mimeForName(name), name)
                ?: throw IllegalStateException("Unable to create export file: $name")
            if (document.name != name) {
                document.delete()
                throw IllegalStateException("Provider changed export file name: $name")
            }
            val input = child.inputStream()
            val output = activity.contentResolver.openOutputStream(document.uri)
                ?: throw IllegalStateException("Unable to write export file: $name")
            input.use { inputStream ->
                output.use { outputStream -> inputStream.copyTo(outputStream) }
            }
        } else {
            throw IllegalArgumentException("Unsupported export staging entry")
        }
    }
}

private fun mimeForName(name: String): String {
    return when (name.substringAfterLast('.', "").lowercase(Locale.ROOT)) {
        "md" -> "text/markdown"
        "png" -> "image/png"
        "jpg", "jpeg" -> "image/jpeg"
        "gif" -> "image/gif"
        "webp" -> "image/webp"
        "avif" -> "image/avif"
        else -> "application/octet-stream"
    }
}

private fun isMarkdownName(name: String): Boolean = name.endsWith(".md", ignoreCase = true)

private fun isImageName(name: String): Boolean {
    return name.substringAfterLast('.', "").lowercase(Locale.ROOT) in
        setOf("png", "jpg", "jpeg", "gif", "webp", "avif")
}

private fun isJunkFile(name: String): Boolean {
    return name.lowercase(Locale.ROOT) in
        setOf(".ds_store", "thumbs.db", "desktop.ini", ".picasa.ini")
}

private fun isSkippedDirectory(name: String): Boolean {
    return name.lowercase(Locale.ROOT) in
        setOf(".git", ".svn", ".hg", ".idea", "__macosx", "node_modules")
}

private data class Counter(var files: Int = 0, var bytes: Long = 0)
