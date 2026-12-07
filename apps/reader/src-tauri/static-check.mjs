import { readFile, readdir } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.dirname(fileURLToPath(import.meta.url));
const read = (relative) => readFile(path.join(root, relative), "utf8");
let assertions = 0;
const failures = [];

function must(condition, message) {
  assertions += 1;
  if (!condition) failures.push(message);
}

function validateRelativePath(value) {
  if (!value || value.length > 4096 || value.startsWith("/") || value.startsWith("\\") ||
      value.includes("\\") || value.includes("\0") || /^[A-Za-z]:/.test(value)) return false;
  const parts = value.split("/");
  if (parts.length > 32 || parts.some((part) => !part)) return false;
  for (const part of parts) {
    if (part === "." || part === ".." || part !== part.trim() || part.endsWith(".") ||
        part.length > 255 || /[\u0000-\u001f\u007f<>:"|?*]/.test(part)) return false;
    const stem = part.split(".")[0].toUpperCase();
    if (["CON", "PRN", "AUX", "NUL"].includes(stem) || /^(COM|LPT)[1-9]$/.test(stem)) return false;
  }
  return true;
}

async function main() {
  const config = JSON.parse(await read("tauri.conf.json"));
  must(config.productName === "Reader", "productName must be Reader");
  must(config.version === "0.1.2", "Reader version must be 0.1.2 for r6");
  must(config.identifier === "ai.edu.reader", "identifier must be ai.edu.reader");
  must(config.build?.devUrl === "http://127.0.0.1:1420", "devUrl must use port 1420");
  must(config.build?.frontendDist === "../dist", "frontendDist must be ../dist");
  must(config.app?.withGlobalTauri === false, "withGlobalTauri must be disabled");
  must(Array.isArray(config.app?.security?.capabilities) && config.app.security.capabilities.length === 6, "six split capabilities must be explicitly enabled");
  must(config.bundle?.android?.minSdkVersion === 26, "Android minSdkVersion must be 26");
  must(config.bundle?.iOS?.minimumSystemVersion === "15.0", "iOS minimumSystemVersion must be 15.0");

  const androidVersion = await read("gen/android/app/tauri.properties");
  must(androidVersion.includes("tauri.android.versionName=0.1.2"), "Android versionName must be 0.1.2");
  must(androidVersion.includes("tauri.android.versionCode=1002"), "Android versionCode must be 1002");
  const csp = config.app?.security?.csp;
  must(typeof csp === "string", "CSP must be a string");
  if (typeof csp === "string") {
    must(csp.includes("default-src 'self'"), "CSP default-src must be self");
    must(csp.includes("connect-src 'none'"), "CSP connect-src must be none");
    must(csp.includes("script-src 'self'"), "CSP script-src must be self");
    must(csp.includes("object-src 'none'"), "CSP object-src must be none");
    must(csp.includes("frame-src 'none'"), "CSP frame-src must be none");
    must(!/(^|[;\s])(?:https?|wss?):/.test(csp), "CSP must not contain remote schemes");
  }

  const capabilityNames = ["reader-core", "reader-import", "reader-library", "reader-export", "reader-runtime", "reader-sync"];
  const expectedByCapability = {
    "reader-core": ["core:app:default", "core:app:allow-exit"],
    "reader-import": ["allow-pick-markdown-files", "allow-pick-library-folder", "allow-read-import-file-tree", "allow-read-import-file", "allow-commit-import"],
    "reader-library": ["allow-storage-root", "allow-library-tree", "allow-read-library-file"],
    "reader-export": ["allow-write-markdown-export", "allow-print-pdf-export"],
    "reader-runtime": ["allow-set-screen-awake", "allow-reset-screen-awake", "allow-system-back-contract"],
    "reader-sync": ["allow-reader-sync-status", "allow-reader-sync-login", "allow-reader-sync-snapshot", "allow-reader-sync-material-text", "allow-reader-sync-material-content", "allow-reader-sync-asset", "allow-reader-sync-logout", "allow-reader-sync-forget"],
  };
  const permissions = [];
  for (const name of capabilityNames) {
    const capability = JSON.parse(await read(`capabilities/${name}.json`));
    must(capability.identifier === name, `capability ${name} identifier mismatch`);
    must(Array.isArray(capability.permissions), `capability ${name} must declare permissions`);
    must(JSON.stringify(capability.windows) === JSON.stringify(["main"]), `capability ${name} must target main only`);
    must(capability.remote === undefined, `capability ${name} must not grant remote origins`);
    const actual = [...(capability.permissions ?? [])].sort();
    const expected = [...expectedByCapability[name]].sort();
    must(JSON.stringify(actual) === JSON.stringify(expected), `capability ${name} permission set is not minimal/expected`);
    permissions.push(...(capability.permissions ?? []));
  }
  const expectedCustom = [
    "allow-pick-markdown-files", "allow-pick-library-folder", "allow-read-import-file-tree",
    "allow-read-import-file", "allow-commit-import", "allow-storage-root", "allow-library-tree",
    "allow-read-library-file", "allow-write-markdown-export", "allow-print-pdf-export", "allow-set-screen-awake",
    "allow-reset-screen-awake", "allow-system-back-contract", "allow-reader-sync-status",
    "allow-reader-sync-login", "allow-reader-sync-snapshot", "allow-reader-sync-material-text",
    "allow-reader-sync-material-content", "allow-reader-sync-asset", "allow-reader-sync-logout", "allow-reader-sync-forget",
  ];
  for (const permission of ["shell", "process", "http", "websocket"]) {
    must(!permissions.some((value) => value.startsWith(`${permission}:`)), `capabilities must not grant ${permission}`);
  }
  for (const permission of expectedCustom) {
    must(permissions.includes(permission), `missing app command permission ${permission}`);
  }
  must(permissions.includes("core:app:default") && permissions.includes("core:app:allow-exit"), "explicit app core permissions missing");

  const buildRs = await read("build.rs");
  const libRs = await read("src/lib.rs");
  const commandNames = [
    "pick_markdown_files", "pick_library_folder", "read_import_file_tree", "read_import_file",
    "commit_import", "storage_root", "library_tree", "read_library_file", "write_markdown_export",
    "set_screen_awake", "reset_screen_awake", "system_back_contract",
    "reader_sync_status", "reader_sync_login", "reader_sync_snapshot", "reader_sync_material_text",
    "reader_sync_material_content", "reader_sync_asset", "reader_sync_logout", "reader_sync_forget",
  ];
  for (const command of commandNames) {
    must(buildRs.includes(`\"${command}\"`), `build.rs missing command ${command}`);
    must(libRs.includes(`commands::${command}`), `lib.rs handler missing command ${command}`);
  }

  const cargo = await read("Cargo.toml");
  for (const forbidden of ["tauri-plugin-shell", "tauri-plugin-process", "tauri-plugin-http", "tauri-plugin-websocket"]) {
    must(!cargo.includes(forbidden), `Cargo.toml must not contain ${forbidden}`);
  }
  const reqwestLine = cargo.split(/\r?\n/).find((line) => /^\s*reqwest\s*=/.test(line));
  must(Boolean(reqwestLine), "Cargo.toml must declare reqwest for native HTTPS synchronization");
  if (reqwestLine) {
    must(/default-features\s*=\s*false/.test(reqwestLine), "reqwest must disable default features");
    must(/features\s*=\s*\[[^\]]*"blocking"/.test(reqwestLine), "reqwest must enable blocking");
    must(/features\s*=\s*\[[^\]]*"json"/.test(reqwestLine), "reqwest must enable json");
    must(/features\s*=\s*\[[^\]]*"rustls"/.test(reqwestLine), "reqwest must use rustls; reqwest 0.13 does not provide rustls-tls");
    for (const feature of ["native-tls", "default-tls", "rustls-tls"]) {
      must(!reqwestLine.includes(`"${feature}"`), `reqwest must not enable ${feature}`);
    }
  }
  const lock = await read("Cargo.lock");
  const lockPackages = lock.split("[[package]]");
  const readerPackage = lockPackages.find((block) => /^\s*name = "reader"\s*$/m.test(block));
  const reqwestPackage = lockPackages.find((block) => /^\s*name = "reqwest"\s*$/m.test(block));
  must(Boolean(readerPackage) && readerPackage.includes('"reqwest"'), "Cargo.lock reader package must include reqwest");
  must(Boolean(reqwestPackage) && /^\s*version = "0\.13\./m.test(reqwestPackage), "Cargo.lock must pin reqwest 0.13.x");
  const rustSources = await Promise.all((await readdir(path.join(root, "src")))
    .filter((file) => file.endsWith(".rs"))
    .map((file) => read(`src/${file}`)));
  const rustText = rustSources.join("\n");
  must(!rustText.includes("std::process") && !rustText.includes("Command::new"), "Rust must not launch shell/process");
  for (const marker of [
    "danger_accept_invalid_certs", "danger_accept_invalid_hostnames",
    "tls_built_in_root_certs(false)", "accept_invalid_certs", "NoVerifier",
  ]) {
    must(!rustText.includes(marker), `Rust must not bypass TLS certificate verification: ${marker}`);
  }
  const syncSource = await read("src/sync_service.rs");
  must(syncSource.includes("validate_server_url"), "Native sync URL validation missing");
  must(syncSource.includes("is_debug_http_host") && syncSource.includes("debug_assertions"), "Native sync must constrain HTTP to debug private networks");
  must(syncSource.includes("Policy::none()"), "Native sync redirects must be disabled");
  must(syncSource.includes("bearer_auth"), "Native sync bearer authentication missing");

  const manifest = await read("gen/android-overlay/app/src/main/AndroidManifest.xml");
  must(manifest.includes("android.permission.INTERNET"), "Android manifest must request INTERNET for owner-scoped synchronization");
  must(!manifest.includes("READ_EXTERNAL_STORAGE") && !manifest.includes("WRITE_EXTERNAL_STORAGE"), "Android manifest must not request external storage");
  must((manifest.match(/<uses-permission\b/g) ?? []).length === 1, "Android manifest must request only INTERNET");
  must(manifest.includes('android:allowBackup="false"'), "Android backup must be disabled");
  must(manifest.includes('android:usesCleartextTraffic="false"'), "Release cleartext traffic must be disabled");
  must(manifest.includes('android:networkSecurityConfig="@xml/network_security_config"'), "Release network security config missing");
  must(manifest.includes('android:enableOnBackInvokedCallback="true"'), "Android back callback must be enabled");
  must(!/android\.intent\.action\.(VIEW|SEND)/.test(manifest), "Android must not declare file associations");
  must(!manifest.includes('<provider'), "Android manifest must not add a file provider");

  const debugManifest = await read("gen/android-overlay/app/src/debug/AndroidManifest.xml");
  const debugNetwork = await read("gen/android-overlay/app/src/debug/res/xml/network_security_config_debug.xml");
  must(debugManifest.includes("android.permission.INTERNET"), "Debug manifest must retain INTERNET");
  must(debugManifest.includes('android:networkSecurityConfig="@xml/network_security_config_debug"'), "Debug network security config missing");
  must(debugManifest.includes('android:usesCleartextTraffic="true"'), "Debug cleartext fallback missing");
  must(debugManifest.includes('tools:replace="android:networkSecurityConfig,android:usesCleartextTraffic"'), "Debug network overrides must be explicit");
  must(!debugManifest.includes("READ_EXTERNAL_STORAGE") && !debugManifest.includes("WRITE_EXTERNAL_STORAGE"), "Debug manifest must not request external storage");
  must(debugNetwork.includes('<base-config cleartextTrafficPermitted="true">'), "Debug network base must allow private-network HTTP");
  must(debugNetwork.includes('<certificates src="system" />'), "Debug network must use system trust anchors");

  const androidScript = await read("tools/apply-android-overlay.ps1");
  must(androidScript.includes("minSdk = 26"), "Android overlay must enforce minSdk 26");
  must(androidScript.includes("targetSdk = 36"), "Android overlay must enforce targetSdk 36");
  must(androidScript.includes("compileSdk = 36"), "Android overlay must enforce compileSdk 36");
  must(androidScript.includes("network_security_config_debug.xml"), "Android overlay must install debug network config");
  must(androidScript.includes("were not normalized to compileSdk=36"), "Android overlay must verify normalized SDK declarations");
  must(!androidScript.includes("manifest has no INTERNET"), "Android overlay must not claim the manifest lacks INTERNET");
  must(androidScript.includes("release requests INTERNET only"), "Android overlay output must describe release networking accurately");
  must(androidScript.includes("documentfile"), "Android overlay must add DocumentFile dependency");
  const androidMain = await read("gen/android-overlay/app/src/main/java/ai/edu/reader/MainActivity.kt");
  must(androidMain.includes("WindowCompat.setDecorFitsSystemWindows"), "Android edge-to-edge inset handling missing");
  const androidPlugin = await read("gen/android-overlay/app/src/main/java/ai/edu/reader/mobile/ReaderMobilePlugin.kt");
  must(androidPlugin.includes("class PdfExportArgs"), "Android PDF argument bridge missing");
  must(androidPlugin.includes("PrintManager") && androidPlugin.includes("print("), "Android PDF export must open the system text print adapter");
  must(androidPlugin.includes("createPrintDocumentAdapter"), "Android PDF export must render searchable text through the WebView print adapter");
  must(androidPlugin.includes("pendingPdfWebView") && ((androidPlugin.match(/private var pendingPdfWebView/g) ?? []).length === 1), "Android PDF WebView state must have exactly one declaration");
  must(androidPlugin.includes("pendingPdfHtml") && androidPlugin.includes("pendingPdfRootName"), "Android PDF export state fields missing");
  must(androidPlugin.includes("launchSystemPrint"), "Android PDF text-print launcher missing");
  must(androidPlugin.includes("File(activity.dataDir, \"reader/exports\")"), "Android PDF staging must use the app data directory");
  must(androidMain.includes("clearStaleWebViewCache") && androidMain.includes("clearCache(true)") && androidMain.includes("cleared_version"), "Android packaged asset cache invalidation missing");
  const readerAppSource = await read("../src/App.tsx");
  must(readerAppSource.includes('className="aiedu-reader reader-dialog-backdrop"'), "Reader app dialogs must inherit the Reader theme scope");
  must(readerAppSource.includes('data-theme={readerSettings.theme}'), "Reader app dialog theme binding missing");
  const readerMarkdownSource = await read("../../../packages/reader-ui/src/markdown.ts");
  must(readerMarkdownSource.includes("projectLatexDelimiters") && readerMarkdownSource.includes("projectDisplayMath"), "Reader Markdown compatibility projection missing");
  const androidMainEntries = await readdir(path.join(root, "gen/android-overlay/app/src/main"));
  must(!androidMainEntries.includes("MainActivity.kt"), "Android overlay MainActivity must use the compiled Java source path");

  const plist = await read("gen/ios-overlay/Info.plist.additions.plist");
  must(plist.includes("NSAllowsArbitraryLoads"), "iOS ATS declaration missing");
  must(plist.includes("<false/>") && plist.includes("net.daringfireball.markdown"), "iOS Markdown import declaration missing");
  must(plist.includes("UILaunchStoryboardName") && plist.includes("LaunchScreen"), "iOS launch screen declaration missing");
  must(plist.includes("LSSupportsOpeningDocumentsInPlace") && plist.includes("<false/>"), "iOS in-place document opening must be disabled");
  const swift = await read("gen/ios-overlay/Sources/ReaderMobilePlugin.swift");
  must(swift.includes("UIDocumentPickerViewController"), "iOS UIDocumentPicker code missing");
  must(swift.includes(".markdown") && swift.includes(".folder"), "iOS Markdown/folder picker types missing");
  must(swift.includes("contentInsetAdjustmentBehavior = .never"), "iOS safe-area WebView configuration missing");
  const storyboard = await read("gen/ios-overlay/LaunchScreen.storyboard");
  must(storyboard.includes('useSafeAreas="YES"') && storyboard.includes("safeArea"), "iOS launch screen safe area missing");
  must(storyboard.includes('image="AIEduMark"') && !storyboard.includes("ReaderBrand"), "iOS launch screen must keep the legacy AI Edu mark");
  const splashAssets = JSON.parse(await read("gen/ios-overlay/Assets.xcassets/AIEduMark.imageset/Contents.json"));
  must(Array.isArray(splashAssets.images) && splashAssets.images.length === 3, "iOS legacy AI Edu splash imageset missing");

  const importSource = await read("src/import_service.rs");
  must(importSource.includes("validate_markdown_references"), "Markdown external image-reference guard missing");
  must(importSource.includes("http://") && importSource.includes("https://"), "remote image-reference rejection markers missing");
  must(importSource.includes("register_path") && importSource.includes("previous"), "import/previous transaction markers missing");
  must(importSource.includes("InvalidUtf8") || importSource.includes("std::str::from_utf8"), "UTF-8 validation marker missing");
  must(importSource.includes("Symlink"), "symlink rejection marker missing");
  const readerScreenSource = await read("../../../packages/reader-ui/src/components/ReaderScreen.tsx");
  const readerStyles = await read("../../../packages/reader-ui/src/styles.css");
  must(!readerScreenSource.includes("reader-mobile-toolbar"), "Reader screen must not render a bottom mobile toolbar");
  must(!readerStyles.includes(".reader-mobile-toolbar"), "Reader styles must not define a bottom mobile toolbar");
  must(readerScreenSource.includes('aria-label="搜索"'), "Reader top bar must expose search");
  must(readerScreenSource.includes("onBackLayerChange"), "Reader nested back layer bridge missing");
  const pathSource = await read("src/path_guard.rs");
  const readme = await read("README.md");
  must(readme.includes("Android arm64 Debug APK 已由 Gradle 组装"), "README must record the assembled Android arm64 Debug APK");
  must(readme.includes("未安装到真机"), "README must retain the real-device verification gap");
  const icons = await readdir(path.join(root, "icons"));
  for (const icon of ["32x32.png", "128x128.png", "128x128@2x.png", "icon.png", "icon.ico"]) {
    must(icons.includes(icon), `configured icon missing: ${icon}`);
  }
  must(pathSource.includes("is_windows_reserved") && pathSource.includes("CaseCollision"), "path guard collision/reserved-name checks missing");

  const badPaths = ["../x.md", "a/../../x.md", "/x.md", "C:/x.md", "a\\x.md", "CON.md", "x/\0bad.md", "x/./bad.md", "x//bad.md"];
  for (const value of badPaths) must(!validateRelativePath(value), `policy mirror accepted dangerous path ${JSON.stringify(value)}`);
  for (const value of ["book.md", "book/01.md", "book/assets/cover.png"]) must(validateRelativePath(value), `policy mirror rejected safe path ${value}`);

  if (failures.length) {
    console.error(`Reader static checks failed: ${failures.length}/${assertions}`);
    for (const failure of failures) console.error(`- ${failure}`);
    process.exitCode = 1;
    return;
  }
  console.log(`Reader static checks passed: ${assertions} assertions`);
}

await main();
