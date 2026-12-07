import Foundation
import Tauri
import UIKit
import UniformTypeIdentifiers
import WebKit

private struct PickFilesArgs: Decodable {
  let multiple: Bool
  let stagingRoot: String
  let maxFiles: Int?
  let maxFileBytes: Int64?
  let maxTotalBytes: Int64?
}

private struct PickFolderArgs: Decodable {
  let stagingRoot: String
  let maxFiles: Int?
  let maxFileBytes: Int64?
  let maxTotalBytes: Int64?
}

private struct ExportArgs: Decodable {
  let stagingRoot: String
  let rootName: String
}

private struct ScreenAwakeArgs: Decodable {
  let enabled: Bool
}

private struct ImportLimits {
  let maxFiles: Int
  let maxFileBytes: Int64
  let maxTotalBytes: Int64
}

private enum PendingAction {
  case files(PickFilesArgs)
  case folder(PickFolderArgs)
  case export(ExportArgs)
}

final class ReaderMobilePlugin: Plugin, UIDocumentPickerDelegate {
  private var pendingAction: PendingAction?
  private var pendingInvoke: Invoke?
  private var pendingStagingRoot: URL?
  private var keepScreenOn = false

  override init() {
    super.init()
  }

  @objc public override func load(webview: WKWebView) {
    super.load(webview: webview)
    webview.scrollView.contentInsetAdjustmentBehavior = .never
  }

  @objc public func pickMarkdownFiles(_ invoke: Invoke) throws {
    let args = try invoke.parseArgs(PickFilesArgs.self)
    do {
      let root = try prepareStagingRoot(args.stagingRoot)
      pendingAction = .files(args)
      pendingInvoke = invoke
      pendingStagingRoot = root
      let picker = UIDocumentPickerViewController(forOpeningContentTypes: [.markdown], asCopy: true)
      picker.allowsMultipleSelection = args.multiple
      picker.delegate = self
      present(picker)
    } catch {
      invoke.reject(error.localizedDescription)
    }
  }

  @objc public func pickLibraryFolder(_ invoke: Invoke) throws {
    let args = try invoke.parseArgs(PickFolderArgs.self)
    do {
      let root = try prepareStagingRoot(args.stagingRoot)
      pendingAction = .folder(args)
      pendingInvoke = invoke
      pendingStagingRoot = root
      let picker = UIDocumentPickerViewController(forOpeningContentTypes: [.folder], asCopy: false)
      picker.delegate = self
      present(picker)
    } catch {
      invoke.reject(error.localizedDescription)
    }
  }

  @objc public func writeMarkdownExport(_ invoke: Invoke) throws {
    let args = try invoke.parseArgs(ExportArgs.self)
    guard (try? safeSegment(args.rootName)) == args.rootName else {
      invoke.reject("Invalid export folder name")
      return
    }
    let source = URL(fileURLWithPath: args.stagingRoot).standardizedFileURL
    do {
      try ensureUnderReaderRoot(source, lane: "exports")
      pendingAction = .export(args)
      pendingInvoke = invoke
      pendingStagingRoot = source
      let picker = UIDocumentPickerViewController(forOpeningContentTypes: [.folder], asCopy: false)
      picker.delegate = self
      present(picker)
    } catch {
      invoke.reject(error.localizedDescription)
    }
  }

  @objc public func setScreenAwake(_ invoke: Invoke) throws {
    let args = try invoke.parseArgs(ScreenAwakeArgs.self)
    keepScreenOn = args.enabled
    UIApplication.shared.isIdleTimerDisabled = args.enabled
    invoke.resolve(["supported": true, "enabled": args.enabled])
  }

  public func documentPicker(_ controller: UIDocumentPickerViewController, didPickDocumentsAt urls: [URL]) {
    guard let invoke = pendingInvoke, let action = pendingAction else {
      controller.dismiss(animated: true)
      return
    }
    pendingInvoke = nil
    pendingAction = nil
    defer { pendingStagingRoot = nil }

    guard let pendingRoot = pendingStagingRoot else {
      invoke.reject("Staging is unavailable")
      return
    }
    do {
      switch action {
      case .files(let args):
        let result = try copySelectedFiles(urls, root: pendingRoot, limits: limits(
          maxFiles: args.maxFiles, maxFileBytes: args.maxFileBytes, maxTotalBytes: args.maxTotalBytes
        ))
        invoke.resolve([
          "cancelled": false,
          "ticketId": pendingRoot.lastPathComponent.replacingOccurrences(of: "import-", with: ""),
          "rootPath": pendingRoot.path,
          "displayName": result.displayName,
        ])
      case .folder(let args):
        guard let folder = urls.first else {
          throw NSError(domain: "Reader", code: 1, userInfo: [NSLocalizedDescriptionKey: "No folder selected"])
        }
        let result = try copyFolder(folder, root: pendingRoot, limits: limits(
          maxFiles: args.maxFiles, maxFileBytes: args.maxFileBytes, maxTotalBytes: args.maxTotalBytes
        ))
        invoke.resolve([
          "cancelled": false,
          "ticketId": pendingRoot.lastPathComponent.replacingOccurrences(of: "import-", with: ""),
          "rootPath": pendingRoot.path,
          "displayName": result.displayName,
        ])
      case .export(let args):
        guard let destination = urls.first else {
          throw NSError(domain: "Reader", code: 1, userInfo: [NSLocalizedDescriptionKey: "No export folder selected"])
        }
        try publishExport(args: args, destination: destination)
        invoke.resolve(["cancelled": false, "rootName": args.rootName])
      }
    } catch {
      try? FileManager.default.removeItem(at: pendingRoot)
      invoke.reject(error.localizedDescription)
    }
  }

  public func documentPickerWasCancelled(_ controller: UIDocumentPickerViewController) {
    if let invoke = pendingInvoke {
      invoke.resolve(["cancelled": true])
    }
    if let root = pendingStagingRoot {
      try? FileManager.default.removeItem(at: root)
    }
    pendingInvoke = nil
    pendingAction = nil
    pendingStagingRoot = nil
  }

  deinit {
    UIApplication.shared.isIdleTimerDisabled = false
  }

  private func present(_ picker: UIDocumentPickerViewController) {
    DispatchQueue.main.async {
      self.manager.viewController?.present(picker, animated: true)
    }
  }

  private func limits(maxFiles: Int?, maxFileBytes: Int64?, maxTotalBytes: Int64?) -> ImportLimits {
    ImportLimits(
      maxFiles: maxFiles ?? 10_000,
      maxFileBytes: maxFileBytes ?? 64 * 1024 * 1024,
      maxTotalBytes: maxTotalBytes ?? 512 * 1024 * 1024
    )
  }

  private func prepareStagingRoot(_ configured: String) throws -> URL {
    let support = try applicationSupportRoot()
    let configuredURL = URL(fileURLWithPath: configured).standardizedFileURL
    let parent = configuredURL.deletingLastPathComponent()
    guard configuredURL.lastPathComponent == "staging",
          parent.lastPathComponent == "reader",
          configuredURL.path.hasPrefix(support.path + "/") else {
      throw NSError(domain: "Reader", code: 1, userInfo: [NSLocalizedDescriptionKey: "Invalid import staging root"])
    }
    let root = configuredURL.appendingPathComponent("import-\(UUID().uuidString)", isDirectory: true)
    let source = root.appendingPathComponent("snapshot/source", isDirectory: true)
    try FileManager.default.createDirectory(at: source, withIntermediateDirectories: true)
    return root
  }

  private func applicationSupportRoot() throws -> URL {
    guard let base = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first else {
      throw NSError(domain: "Reader", code: 1, userInfo: [NSLocalizedDescriptionKey: "Application storage is unavailable"])
    }
    return base.standardizedFileURL
  }

  private func copySelectedFiles(_ urls: [URL], root: URL, limits: ImportLimits) throws -> CopyResult {
    let source = root.appendingPathComponent("snapshot/source", isDirectory: true)
    var seen: [String: (String, Bool)] = [:]
    var total: Int64 = 0
    var displayName = "Markdown"
    for (index, url) in urls.enumerated() {
      let access = url.startAccessingSecurityScopedResource()
      defer { if access { url.stopAccessingSecurityScopedResource() } }
      let rawName = url.lastPathComponent.isEmpty ? "document-\(index + 1).md" : url.lastPathComponent
      let name = try safeSegment(rawName)
      guard name.lowercased().hasSuffix(".md") else {
        throw ReaderPluginError.invalid("Only Markdown files can be selected")
      }
      try registerPath(&seen, path: name, isDirectory: false)
      if index == 0 { displayName = (name as NSString).deletingPathExtension }
      let destination = source.appendingPathComponent(name)
      let copied = try copyFile(url, to: destination, maxFileBytes: min(limits.maxFileBytes, 32 * 1024 * 1024), maxRemainingBytes: limits.maxTotalBytes - total)
      total += copied
    }
    return CopyResult(displayName: displayName, fileCount: Int64(urls.count), totalBytes: total)
  }

  private func copyFolder(_ folder: URL, root: URL, limits: ImportLimits) throws -> CopyResult {
    let access = folder.startAccessingSecurityScopedResource()
    defer { if access { folder.stopAccessingSecurityScopedResource() } }
    let source = root.appendingPathComponent("snapshot/source", isDirectory: true)
    var seen: [String: (String, Bool)] = [:]
    var total: Int64 = 0
    var files: Int64 = 0
    let displayName = (try? safeSegment(folder.lastPathComponent)) ?? "Markdown"
    try copyTree(folder, destinationRoot: source, relativePrefix: "", depth: 0, seen: &seen, limits: limits, files: &files, total: &total)
    return CopyResult(displayName: displayName, fileCount: files, totalBytes: total)
  }

  private func copyTree(
    _ directory: URL,
    destinationRoot: URL,
    relativePrefix: String,
    depth: Int,
    seen: inout [String: (String, Bool)],
    limits: ImportLimits,
    files: inout Int64,
    total: inout Int64
  ) throws {
    if depth > 32 { throw ReaderPluginError.invalid("Folder is nested too deeply") }
    let children = try FileManager.default.contentsOfDirectory(
      at: directory,
      includingPropertiesForKeys: [.isDirectoryKey, .isSymbolicLinkKey, .fileSizeKey],
      options: [.skipsHiddenFiles]
    ).sorted { $0.lastPathComponent < $1.lastPathComponent }

    for child in children {
      let name = try safeSegment(child.lastPathComponent)
      if isJunkFile(name) { continue }
      let values = try child.resourceValues(forKeys: [.isDirectoryKey, .isSymbolicLinkKey, .fileSizeKey])
      if values.isSymbolicLink == true { throw ReaderPluginError.invalid("Symbolic links are not allowed") }
      let relative = relativePrefix.isEmpty ? name : "\(relativePrefix)/\(name)"
      if values.isDirectory == true {
        if isSkippedDirectory(name) { continue }
        try registerPath(&seen, path: relative, isDirectory: true)
        let destination = destinationRoot.appendingPathComponent(relative, isDirectory: true)
        try FileManager.default.createDirectory(at: destination, withIntermediateDirectories: true)
        try copyTree(child, destinationRoot: destinationRoot, relativePrefix: relative, depth: depth + 1, seen: &seen, limits: limits, files: &files, total: &total)
      } else {
        guard isMarkdownFile(name) || isImageFile(name) else {
          throw ReaderPluginError.invalid("Unsupported file in import: \(relative)")
        }
        try registerPath(&seen, path: relative, isDirectory: false)
        files += 1
        if files > Int64(limits.maxFiles) { throw ReaderPluginError.invalid("Too many import files") }
        let destination = destinationRoot.appendingPathComponent(relative)
        try FileManager.default.createDirectory(at: destination.deletingLastPathComponent(), withIntermediateDirectories: true)
        let fileLimit = isMarkdownFile(name) ? min(limits.maxFileBytes, 32 * 1024 * 1024) : limits.maxFileBytes
        let copied = try copyFile(child, to: destination, maxFileBytes: fileLimit, maxRemainingBytes: limits.maxTotalBytes - total)
        total += copied
      }
    }
  }

  private func copyFile(_ source: URL, to destination: URL, maxFileBytes: Int64, maxRemainingBytes: Int64) throws -> Int64 {
    let values = try source.resourceValues(forKeys: [.isSymbolicLinkKey, .fileSizeKey])
    if values.isSymbolicLink == true { throw ReaderPluginError.invalid("Symbolic links are not allowed") }
    if let size = values.fileSize, Int64(size) > maxFileBytes {
      throw ReaderPluginError.limit("File exceeds the import limit")
    }
    if !FileManager.default.createFile(atPath: destination.path, contents: nil) {
      throw ReaderPluginError.invalid("Unable to create import file")
    }
    let input = try FileHandle(forReadingFrom: source)
    let output = try FileHandle(forWritingTo: destination)
    defer { try? input.close(); try? output.close() }
    var copied: Int64 = 0
    while let chunk = try input.read(upToCount: 64 * 1024), !chunk.isEmpty {
      copied += Int64(chunk.count)
      if copied > maxFileBytes || copied > maxRemainingBytes {
        throw ReaderPluginError.limit("File exceeds the import limit")
      }
      try output.write(contentsOf: chunk)
    }
    return copied
  }

  private func publishExport(args: ExportArgs, destination: URL) throws {
    let source = URL(fileURLWithPath: args.stagingRoot).standardizedFileURL
    try ensureUnderReaderRoot(source, lane: "exports")
    let access = destination.startAccessingSecurityScopedResource()
    defer { if access { destination.stopAccessingSecurityScopedResource() } }
    let values = try destination.resourceValues(forKeys: [.isDirectoryKey, .isSymbolicLinkKey])
    guard values.isDirectory == true, values.isSymbolicLink != true else {
      throw ReaderPluginError.invalid("The selected export folder is not writable")
    }
    let final = destination.appendingPathComponent(args.rootName, isDirectory: true)
    if FileManager.default.fileExists(atPath: final.path) {
      throw ReaderPluginError.invalid("The export folder already exists")
    }
    let temp = destination.appendingPathComponent(".reader-export-\(UUID().uuidString)", isDirectory: true)
    try FileManager.default.createDirectory(at: temp, withIntermediateDirectories: false)
    var seen: [String: (String, Bool)] = [:]
    var files: Int64 = 0
    var total: Int64 = 0
    do {
      try copyTree(
        source,
        destinationRoot: temp,
        relativePrefix: "",
        depth: 0,
        seen: &seen,
        limits: ImportLimits(maxFiles: 10_000, maxFileBytes: 64 * 1024 * 1024, maxTotalBytes: 512 * 1024 * 1024),
        files: &files,
        total: &total
      )
      try FileManager.default.moveItem(at: temp, to: final)
    } catch {
      try? FileManager.default.removeItem(at: temp)
      throw error
    }
  }
  private func ensureUnderReaderRoot(_ url: URL, lane: String) throws {
    let support = try applicationSupportRoot()
    let candidate = url.standardizedFileURL
    guard candidate.path.hasPrefix(support.path + "/"),
          candidate.path.contains("/reader/\(lane)/") else {
      throw NSError(domain: "Reader", code: 1, userInfo: [NSLocalizedDescriptionKey: "Path is outside Reader storage"])
    }
  }
}



private struct CopyResult {
  let displayName: String
  let fileCount: Int64
  let totalBytes: Int64
}

private enum ReaderPluginError: LocalizedError {
  case invalid(String)
  case limit(String)

  var errorDescription: String? {
    switch self {
    case .invalid(let message), .limit(let message):
      return message
    }
  }
}

private func safeSegment(_ raw: String) throws -> String {
  let name = raw.trimmingCharacters(in: .whitespacesAndNewlines).precomposedStringWithCanonicalMapping
  if name.isEmpty || name == "." || name == ".." || name.hasSuffix(".") || name.hasSuffix(" ") ||
    name.unicodeScalars.contains(where: { CharacterSet.controlCharacters.contains($0) }) ||
    name.contains(where: { "<>:\"/\\|?*".contains($0) }) ||
    name.utf8.count > 255 || isReservedName(name) {
    throw ReaderPluginError.invalid("Invalid file or folder name")
  }
  return name
}

private func isReservedName(_ value: String) -> Bool {
  let stem = value.split(separator: ".", maxSplits: 1).first.map(String.init)?.uppercased() ?? value.uppercased()
  if ["CON", "PRN", "AUX", "NUL"].contains(stem) { return true }
  return stem.range(of: #"^(COM|LPT)[1-9]$"#, options: .regularExpression) != nil
}

private func registerPath(_ seen: inout [String: (String, Bool)], path: String, isDirectory: Bool) throws {
  let components = path.split(separator: "/", omittingEmptySubsequences: false)
  if components.isEmpty || components.contains(where: { $0.isEmpty || $0 == "." || $0 == ".." }) {
    throw ReaderPluginError.invalid("Invalid relative import path")
  }
  for index in components.indices {
    let current = components[0...index].joined(separator: "/")
    let currentIsDirectory = index != components.count - 1 || isDirectory
    let key = current.lowercased()
    if let existing = seen[key], existing.0 != current || existing.1 != currentIsDirectory {
      throw ReaderPluginError.invalid("Case-insensitive path collision")
    }
    seen[key] = (current, currentIsDirectory)
  }
}

private func isMarkdownFile(_ name: String) -> Bool {
  name.lowercased().hasSuffix(".md")
}

private func isImageFile(_ name: String) -> Bool {
  ["png", "jpg", "jpeg", "gif", "webp", "avif"].contains((name as NSString).pathExtension.lowercased())
}

private func isJunkFile(_ name: String) -> Bool {
  [".ds_store", "thumbs.db", "desktop.ini", ".picasa.ini"].contains(name.lowercased())
}

private func isSkippedDirectory(_ name: String) -> Bool {
  [".git", ".svn", ".hg", ".idea", "__macosx", "node_modules"].contains(name.lowercased())
}

@_cdecl("init_plugin_reader_mobile")
public func initPluginReaderMobile() -> Plugin {
  ReaderMobilePlugin()
}
