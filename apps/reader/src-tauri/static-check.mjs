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
  must(config.identifier === "ai.edu.reader", "identifier must be ai.edu.reader");
  must(config.build?.devUrl === "http://127.0.0.1:1420", "devUrl must use port 1420");
  must(config.build?.frontendDist === "../dist", "frontendDist must be ../dist");
  must(config.app?.withGlobalTauri === false, "withGlobalTauri must be disabled");
  must(Array.isArray(config.app?.security?.capabilities) && config.app.security.capabilities.length === 5, "five split capabilities must be explicitly enabled");
  must(config.bundle?.android?.minSdkVersion === 26, "Android minSdkVersion must be 26");
  must(config.bundle?.iOS?.minimumSystemVersion === "15.0", "iOS minimumSystemVersion must be 15.0");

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

  const capabilityNames = ["reader-core", "reader-import", "reader-library", "reader-export", "reader-runtime"];
  const expectedByCapability = {
    "reader-core": ["core:app:default", "core:app:allow-exit"],
    "reader-import": ["allow-pick-markdown-files", "allow-pick-library-folder", "allow-read-import-file-tree", "allow-read-import-file", "allow-commit-import"],
    "reader-library": ["allow-storage-root", "allow-library-tree", "allow-read-library-file"],
    "reader-export": ["allow-write-markdown-export"],
    "reader-runtime": ["allow-set-screen-awake", "allow-reset-screen-awake", "allow-system-back-contract"],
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
    "allow-read-library-file", "allow-write-markdown-export", "allow-set-screen-awake",
    "allow-reset-screen-awake", "allow-system-back-contract",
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
  ];
  for (const command of commandNames) {
    must(buildRs.includes(`\"${command}\"`), `build.rs missing command ${command}`);
    must(libRs.includes(`commands::${command}`), `lib.rs handler missing command ${command}`);
  }

  const cargo = await read("Cargo.toml");
  for (const forbidden of ["tauri-plugin-shell", "tauri-plugin-process", "tauri-plugin-http", "reqwest"]) {
    must(!cargo.includes(forbidden), `Cargo.toml must not contain ${forbidden}`);
  }
  const rustSources = await Promise.all((await readdir(path.join(root, "src")))
    .filter((file) => file.endsWith(".rs"))
    .map((file) => read(`src/${file}`)));
  must(!rustSources.some((source) => source.includes("std::process") || source.includes("Command::new")), "Rust must not launch shell/process");

  const manifest = await read("gen/android-overlay/app/src/main/AndroidManifest.xml");
  must(!manifest.includes("android.permission.INTERNET"), "Android manifest must not mention or request INTERNET");
  must(!manifest.includes("READ_EXTERNAL_STORAGE") && !manifest.includes("WRITE_EXTERNAL_STORAGE"), "Android manifest must not request external storage");
  must(!/<uses-permission\b/.test(manifest), "Android manifest must contain no uses-permission declarations");
  must(manifest.includes('android:allowBackup="false"'), "Android backup must be disabled");
  must(manifest.includes('android:usesCleartextTraffic="false"'), "Android cleartext traffic must be disabled");
  must(manifest.includes('android:networkSecurityConfig="@xml/network_security_config"'), "Android network security config missing");
  must(manifest.includes('android:enableOnBackInvokedCallback="true"'), "Android back callback must be enabled");
  must(!/android\.intent\.action\.(VIEW|SEND)/.test(manifest), "Android must not declare file associations");
  must(!manifest.includes('<provider'), "Android manifest must not add a file provider");

  const androidScript = await read("tools/apply-android-overlay.ps1");
  must(androidScript.includes("minSdk = 26"), "Android overlay must enforce minSdk 26");
  must(androidScript.includes("targetSdk = 36"), "Android overlay must enforce targetSdk 36");
  must(androidScript.includes("compileSdk = 36"), "Android overlay must enforce compileSdk 36");
  must(androidScript.includes("documentfile"), "Android overlay must add DocumentFile dependency");
  const androidMain = await read("gen/android-overlay/app/src/main/java/ai/edu/reader/MainActivity.kt");
  must(androidMain.includes("WindowCompat.setDecorFitsSystemWindows"), "Android edge-to-edge inset handling missing");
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
  const pathSource = await read("src/path_guard.rs");
  must((await read("README.md")).includes("未验证编译"), "README must explicitly mark compilation as unverified");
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
