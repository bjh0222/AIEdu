# Reader Tauri 2 移动原生壳

状态：**code_ready / Rust host cargo test+cargo check 通过 / Android arm64 Debug APK 已由 Gradle 组装（0.1.1 / 1001，仓库不托管二进制）**。Reader 支持本地离线阅读，并允许用户显式同步当前用户的教程与资料；同步失败不影响本地阅读。本目录只包含 Reader 的原生壳、导入导出桥、同步命令、权限配置和移动工程覆盖模板；Debug APK 证据见[运行记录](../../../../评测/运行记录/2026-12-07-reader-next)，当前 r3 包 SHA-256 为 `1AEC5ABD619D79D7DBA1B6940CD3E329A57A1F1EA399C2CFB78A696275B8BF27`，并留有签名、zipalign、manifest、ABI 与原生库 hash 核验输出。Windows 上的模板修改不能替代 Android/iOS 真机构建。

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

所有命令都必须从 Reader 自己的前端入口调用；不提供任意路径写入、shell、process、通用 HTTP/WebSocket 或任意远程 URL 命令。同步只通过下列受控原生命令访问已保存的 HTTPS 服务。前端调用使用 `@tauri-apps/api/core` 的 `invoke`。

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
| `write_markdown_export` | `ExportBundle` | 与当前 Web 单文件文字导出同步：移动端通过 `ACTION_CREATE_DOCUMENT` 写出单个 `.md`，不附加图片目录或包装元数据 |
| `print_pdf_export` | `html`, `title` | 将 Reader 打印 HTML 交给 Android 系统文字打印并选择“另存为 PDF”；不截图、不伪造 PDF 字节 |
| `set_screen_awake` | `enabled: boolean` | 设置/清除屏幕常亮；桌面开发返回 unsupported |
| `reset_screen_awake` | 无 | 恢复屏幕常亮默认关闭 |
| `system_back_contract` | 无 | 返回 Android 系统返回契约，前端应使用 `onBackButtonPress` |
| `reader_sync_status` | 无 | 返回当前设备的配对/同步状态；不发起网络请求 |
| `reader_sync_login` | `serverUrl`, `code`, `deviceName` | 使用后端配对码换取设备令牌；release 只接受 HTTPS，debug 额外接受 loopback、私有局域网地址和 `.local` 的 HTTP |
| `reader_sync_snapshot` | `etag?` | 获取当前用户的教程/资料快照，支持 ETag；不写入本地资料库 |
| `reader_sync_material_text` | `materialId` | 获取当前用户资料的文字内容 |
| `reader_sync_material_content` | `materialId` | 获取当前用户资料内容并校验响应 hash |
| `reader_sync_asset` | `blobHash` | 获取教程/资料引用的资源并校验响应 hash |
| `reader_sync_logout` | 无 | 在线撤销当前设备并清理本机配对 |
| `reader_sync_forget` | 无 | 仅清理本机配对；不声称服务端已撤销 |

`ExportBundle` 的 schema 仍为 `aiedu.reader.markdown.export.v1`，但当前单书导出只生成一个文字型 Markdown 文件。路径必须是以 `/` 分隔的相对路径；PDF 使用独立打印命令，不把 HTML 文本长度冒充 PDF 文件大小。

## 安全边界

- 不使用 `tauri-plugin-shell`、`tauri-plugin-process`、HTTP/WebSocket 插件或任意命令执行。原生同步仅使用受控的 Rust `reqwest` blocking + rustls 客户端；不暴露任意 URL 请求命令。
- Tauri CSP：`default-src 'self'`、`connect-src 'none'`；前端不直接访问网络，远程脚本、字体、图片、iframe 和表单仍禁止。
- Markdown 严格 UTF-8；图片只接受 PNG/JPEG/GIF/WebP/AVIF，并检查文件头。
- 相对路径拒绝 `..`、根路径、Windows drive、反斜杠、NUL/控制字符、保留名、尾随点/空格、大小写冲突和文件/目录类型冲突。
- 所有写入均限制在 `app_data_dir/reader` 或用户刚刚通过系统选择器选中的导出目录；不接收前端传来的任意绝对写入路径。
- 导入先进入 staging，所有扫描和引用检查完成后才允许 `commit_import`。commit 使用同卷 rename 事务，失败回滚，当前 library 不发布半成品；成功后旧 library 进入 `previous`。
- Android 应用 manifest 自身请求 `INTERNET`，不申请外部存储权限；targetSdk 36 的平台/依赖合并还会带入 `ACCESS_LOCAL_NETWORK` 和动态接收器权限。release 必须强制 HTTPS，debug 额外允许 loopback、私有局域网地址和 `.local` 的 HTTP。最终 APK 必须以合并后的 manifest 复核实际权限。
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
3. 将 `minSdk` 固定为 26，`targetSdk`/`compileSdk` 固定为 36，并在写入后再次校验三项声明；
4. 安装 debug 专用 network security config，并添加 `androidx.documentfile:documentfile` 依赖。

构建后检查合并 manifest：

```powershell
$manifest = Get-ChildItem -Path ./src-tauri/gen/android/app/build/intermediates/merged_manifests -Recurse -Filter AndroidManifest.xml | Select-Object -First 1
Select-String -LiteralPath $manifest.FullName -Pattern 'INTERNET|READ_EXTERNAL_STORAGE|WRITE_EXTERNAL_STORAGE'
```

期望：没有外部存储授权；release 的 base cleartext 为 `false`，debug 额外允许 loopback、私有局域网地址和 `.local` 的 HTTP；平台/依赖合并项按实际 APK 记录。飞行模式下应完成启动、导入、Markdown 阅读、图片、搜索、书签和导出流程；同步不可用是预期状态。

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

静态检查覆盖：配置 identifier/CSP、六个 capability 拆分、同步命令权限、Cargo 禁用危险插件、Android 不申请存储授权、release 禁止 cleartext、debug 本地/私有局域网 HTTP、Android 无文件关联、路径穿越拒绝规则、iOS ATS/导入声明/选择器/启动屏标记。

Host `cargo test`（11 passed）与 `cargo check`、Android `aarch64-linux-android` 构建均已通过；以下命令仍可复跑。Release/universal APK 与真机结果不能由这些检查替代：

```powershell
cargo test --manifest-path ./src-tauri/Cargo.toml
cargo check --manifest-path ./src-tauri/Cargo.toml
```

已使用 Android SDK/NDK 执行 Gradle `assembleArm64Debug` 并从实际 r3 APK 完成 merged manifest、签名、zipalign、ABI 与原生库 hash 核验；真机旋转/安全区/返回/文件选择器/打印 PDF/同步离线验收仍未完成。不能以模板或 Debug APK 代替 Release 与真机结果。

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

- Host GNU `cargo test` 11 passed、`cargo check` 与 Android `aarch64-linux-android` 构建已通过；未运行 Release/universal 或 iOS 构建。
- Android arm64 Debug APK `0.1.1 / 1001` 已由 Gradle 组装并通过签名/zipalign/ABI/原生库 hash 核验；未安装到真机。
- Release APK、AAB、universal ABI 包和正式签名未验证。
- 未在 macOS/Xcode 编译 iOS。
- 未做 Android/iOS 真机、飞行模式、SAF/UIDocumentPicker、返回手势、系统打印 PDF、旋转、安全区、TalkBack/VoiceOver 验收。
- Android arm64 原生桥已通过编译；其它 ABI 与 iOS 原生桥仍需在目标工具链验证。
