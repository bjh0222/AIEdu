# Reader Tauri 2 移动原生壳

状态：**code_ready / 未验证编译**。本目录只包含 Reader 的原生壳、导入导出桥、权限配置和移动工程覆盖模板；没有 APK、iOS 安装包或签名产物。Windows 上的模板修改不能替代 Android/iOS 真机构建。

## 产品标识

- 显示名：`Reader`
- Tauri identifier：`ai.edu.reader`
- Android applicationId：`ai.edu.reader`
- iOS Bundle ID：`ai.edu.reader`
- 正式签名前确认 identifier；修改时必须同步 `tauri.conf.json`、Android 生成工程的 `applicationId`、iOS `PRODUCT_BUNDLE_IDENTIFIER` 和 `Info.plist`，不要在签名后再改。

## 构建前提

- Node.js、pnpm（Reader 前端使用 Vite）。
- Rust stable 及 Tauri 2 前置工具链。
- Android：Android Studio、Android SDK、Platform-Tools、Build-Tools、NDK side-by-side、Rust Android targets、`ANDROID_HOME`/`NDK_HOME`、兼容的 JDK。
- iOS：macOS、完整 Xcode、Apple Developer 账号、证书和 Provisioning Profile。当前 Windows 环境只能做静态配置检查，不能声明 iOS 已编译或签名。
- Android SDK 36 是当前模板使用的稳定目标；`minSdk = 26`。如果构建时 Play 要求更高 targetSdk，按同一 Android overlay 流程更新并重新验收。

## 目录

```text
src-tauri/
  Cargo.toml, build.rs
  tauri.conf.json
  src/                         # Rust 命令、路径防护、staging、原子替换
  capabilities/                # 按功能拆分的最小权限
  gen/android-overlay/         # tauri android init 后覆盖的 Android 文件
  gen/ios-overlay/             # tauri ios init 后合并/复制到 Xcode 工程的文件
  tools/                       # 安全的 overlay 应用脚本
  static-check.mjs             # 无 Rust 工具链也可执行的静态安全检查
```

## 命令接口

所有命令都必须从 Reader 自己的前端入口调用；不提供任意路径写入、shell、process、HTTP 或远程 URL 命令。前端调用使用 `@tauri-apps/api/core` 的 `invoke`。

| 命令 | 输入 | 输出/用途 |
|---|---|---|
| `pick_markdown_files` | `multiple: boolean` | 系统文档选择器；单/多个 `.md` 复制到 staging，返回 `stagedImportId` 和导入树 |
| `pick_library_folder` | 无 | Android SAF `ACTION_OPEN_DOCUMENT_TREE` / iOS `UIDocumentPicker` 文件夹选择器，递归复制 Markdown 和相对图片 |
| `read_import_file_tree` | `stagedImportId` | 重新扫描并返回受限文件树、hash、数量、大小和限制 |
| `read_import_file` | `stagedImportId`, `relativePath` | 读取单个 staging Markdown/图片，Markdown 为 UTF-8、图片为 base64 |
| `commit_import` | `stagedImportId` | 将 staging 原子发布到私有 library，保留上一份 `previous` |
| `storage_root` | 无 | 返回私有数据根、library、previous、staging、export staging 路径 |
| `library_tree` | 无 | 扫描当前私有 library |
| `read_library_file` | `relativePath` | 从当前 library 读取 Markdown/图片 |
| `write_markdown_export` | `ExportBundle` | 将已校验的 Markdown/图片写入用户选择的文件夹；移动端最终仍走 SAF/UIDocumentPicker |
| `set_screen_awake` | `enabled: boolean` | 设置/清除屏幕常亮；桌面开发返回 unsupported |
| `reset_screen_awake` | 无 | 恢复屏幕常亮默认关闭 |
| `system_back_contract` | 无 | 返回 Android 系统返回契约，前端应使用 `onBackButtonPress` |

`ExportBundle` 的 schema 为 `aiedu.reader.markdown.export.v1`；Markdown entry 使用 `utf8`，图片 entry 使用 `base64`。路径必须是以 `/` 分隔的相对路径。

## 安全边界

- 不使用 `tauri-plugin-shell`、`tauri-plugin-process`、HTTP/WebSocket 插件或任意命令执行。
- Tauri CSP：`default-src 'self'`、`connect-src 'none'`；禁止远程脚本、字体、图片、iframe 和表单。
- Markdown 严格 UTF-8；图片只接受 PNG/JPEG/GIF/WebP/AVIF，并检查文件头。
- 相对路径拒绝 `..`、根路径、Windows drive、反斜杠、NUL/控制字符、保留名、尾随点/空格、大小写冲突和文件/目录类型冲突。
- 所有写入均限制在 `app_data_dir/reader` 或用户刚刚通过系统选择器选中的导出目录；不接收前端传来的任意绝对写入路径。
- 导入先进入 staging，所有扫描和引用检查完成后才允许 `commit_import`。commit 使用同卷 rename 事务，失败回滚，当前 library 不发布半成品；成功后旧 library 进入 `previous`。
- Android manifest 不声明任何 `uses-permission`，尤其没有 `INTERNET` 或外部存储权限；release 产物仍需用合并后的 manifest 复核，防止依赖合并引入新权限。
- Android 只保留 Launcher intent，不注册 Markdown 文件关联；导入统一从 Reader 内入口进入。
- 屏幕常亮使用 Android `FLAG_KEEP_SCREEN_ON` 和 iOS `isIdleTimerDisabled`，不申请存储权限。

## Android 生成流程

在 `github/apps/reader` 执行：

```powershell
pnpm --filter @aiedu/reader tauri android init
pwsh ./src-tauri/tools/apply-android-overlay.ps1
pnpm --filter @aiedu/reader tauri android build --debug
```

`apply-android-overlay.ps1` 会：

1. 只覆盖 `src-tauri/gen/android` 内的模板文件；
2. 安装 `MainActivity.kt`、SAF 原生桥 `ReaderMobilePlugin.kt`、Manifest、主题、网络配置和屏幕常亮/返回相关配置；
3. 将 `minSdk` 固定为 26，`targetSdk`/`compileSdk` 固定为 37；
4. 添加 `androidx.documentfile:documentfile` 依赖。

构建后检查合并 manifest：

```powershell
$manifest = Get-ChildItem -Path ./src-tauri/gen/android/app/build/intermediates/merged_manifests -Recurse -Filter AndroidManifest.xml | Select-Object -First 1
Select-String -LiteralPath $manifest.FullName -Pattern 'INTERNET|READ_EXTERNAL_STORAGE|WRITE_EXTERNAL_STORAGE'
```

期望：没有 `uses-permission`，没有 INTERNET/外部存储授权。飞行模式下完成启动、导入、Markdown 阅读、图片、搜索、书签和导出流程。

## iOS code_ready

必须在 macOS 上执行：

```bash
pnpm --filter @aiedu/reader tauri ios init
pwsh ./src-tauri/tools/apply-ios-overlay.ps1
```

脚本只复制 `ReaderMobilePlugin.swift` 和 `LaunchScreen.storyboard`。随后在 Xcode 中将 `gen/ios-overlay/Info.plist.additions.plist` 的键合并到生成的 `Info.plist`，重点包括：

- `CFBundleDisplayName=Reader`
- `NSAppTransportSecurity` 三项均为 false
- `CFBundleDocumentTypes` 声明 `net.daringfireball.markdown`，角色为 `Viewer`，不开启 in-place 打开
- `UILaunchStoryboardName=LaunchScreen`
- `UIApplicationSupportsIndirectInputEvents=true`

需要确认 `ReaderMobilePlugin.swift` 被加入 iOS application target，并按 Tauri iOS 工程方式链接 Tauri Swift API；生成的 `project.yml` 已把 `Sources` 纳入 target，重新运行 XcodeGen 或 Xcode 的工程生成流程后检查文件成员关系。

### iOS 未验证项

- 未在 macOS/Xcode 编译。
- 未做 Swift 编译或符号链接验证。
- 未签名、未生成 IPA、未做 TestFlight/App Store。
- 未在 iOS 真机验收 `UIDocumentPicker`、安全区、边缘返回手势、Dynamic Type 或启动屏。

在 macOS 上完成 `tauri ios build --open`、签名和真机验收前，状态只能是 **code_ready**。

### iOS 签名验收清单

- [ ] Bundle ID、Team、Signing Certificate、Provisioning Profile 与实际 App Store Connect 记录一致。
- [ ] Xcode Archive 成功，Organizer 中 Validate App 通过。
- [ ] 启动屏、Info.plist 文档声明和 `ReaderMobilePlugin.swift` 确实进入 application target。
- [ ] iPhone/iPad 真机安装成功，系统文件选择器可选择 Markdown 和文件夹。
- [ ] 安全区（`env(safe-area-inset-*)`）、Dynamic Type、边缘返回手势和启动屏无裁切/双闪。
- [ ] 飞行模式下导入、阅读、搜索、书签和本地导出可用。
- [ ] 完成证书/描述文件过期策略、隐私说明和 TestFlight 内测记录。

## 桌面开发

桌面开发使用 `tauri-plugin-dialog` 的系统文件/文件夹选择器；移动端使用同一 Rust 命令，但通过本目录的 Android SAF / iOS `UIDocumentPicker` 原生桥完成选择，不把移动端 `content://` 当成普通文件路径。

```powershell
pnpm --filter @aiedu/reader dev
pnpm --filter @aiedu/reader tauri dev
```

## 验证

在没有 Rust/Android SDK/NDK 的 Windows 环境可执行：

```powershell
node --check ./src-tauri/static-check.mjs
node ./src-tauri/static-check.mjs
```

静态检查覆盖：配置 identifier/CSP、五个 capability 拆分、app 命令权限、Cargo 禁用插件、Android 无 INTERNET/存储授权、Android 无文件关联、路径穿越拒绝规则、iOS ATS/导入声明/选择器/启动屏标记。

有 Rust 工具链时再执行以下命令；当前结果必须标记为**未验证编译**：

```powershell
cargo test --manifest-path ./src-tauri/Cargo.toml
cargo check --manifest-path ./src-tauri/Cargo.toml
```

有 Android SDK/NDK 时还应执行 Gradle assemble、Android merged manifest 检查、真机旋转/安全区/返回/飞行模式验收。当前未构建 APK，不能以模板存在代替构建或真机结果。

## 数据目录

逻辑布局：

```text
app_data_dir/
  reader/
    library/
      source/        # 当前导入的 Markdown 与相对图片
      meta.json      # 当前事务元数据
    previous/        # 上一次完整 library
    staging/         # 导入临时区和 hash/路径扫描
    exports/         # 导出临时 staging
```

实际路径由 `storage_root` 返回：桌面为系统应用数据目录，Android 为应用私有 `filesDir`，iOS 为应用沙箱 Application Support；不会写入用户公共存储或系统 Temp。

## 系统返回契约

前端使用：

```ts
import { onBackButtonPress } from "@tauri-apps/api/app";

const listener = await onBackButtonPress(async ({ canGoBack }) => {
  // 按 overlay -> sheet -> reader -> library -> exit 的顺序处理
});
```

注册监听后，Tauri 的 app 插件会接管 Android 硬件/手势返回；不再依赖自定义 Activity 覆盖返回逻辑。应用退出需要 `core:app:allow-exit`，已在 `reader-core` capability 中显式授予。`system_back_contract` 返回同一份机器可读契约。

## 当前未验证清单

- 未安装 Rust，未执行 `cargo test`/`cargo check`。
- 未安装 Android SDK/NDK，未执行 `tauri android init`、Gradle 构建或 APK 安装。
- 未在 macOS/Xcode 编译 iOS。
- 未做 Android/iOS 真机、飞行模式、SAF/UIDocumentPicker、旋转、安全区、TalkBack/VoiceOver 验收。
- Android/iOS 原生桥的实际编译兼容性需要在目标工具链上验证。
