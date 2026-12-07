$ErrorActionPreference = "Stop"

$readerRoot = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot ".."))
$generatedRoot = [System.IO.Path]::GetFullPath((Join-Path $readerRoot "gen/apple"))
$overlayRoot = [System.IO.Path]::GetFullPath((Join-Path $readerRoot "gen/ios-overlay"))
$generatedPrefix = $generatedRoot.TrimEnd([System.IO.Path]::DirectorySeparatorChar) + [System.IO.Path]::DirectorySeparatorChar

if (-not (Test-Path -LiteralPath $generatedRoot -PathType Container)) {
    throw "Run 'pnpm tauri ios init' on macOS first. Generated project not found at $generatedRoot"
}

$targets = @(
    @{ Source = "Sources/ReaderMobilePlugin.swift"; Destination = "Sources/ReaderMobilePlugin.swift" },
    @{ Source = "LaunchScreen.storyboard"; Destination = "LaunchScreen.storyboard" }
)
foreach ($item in $targets) {
    $source = Join-Path $overlayRoot $item.Source
    $destination = [System.IO.Path]::GetFullPath((Join-Path $generatedRoot $item.Destination))
    if (-not $destination.StartsWith($generatedPrefix, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "iOS overlay target escaped generated project: $destination"
    }
    $parent = Split-Path -LiteralPath $destination -Parent
    if ($parent) { New-Item -ItemType Directory -Path $parent -Force | Out-Null }
    Copy-Item -LiteralPath $source -Destination $destination -Force
}

$assetsSource = Join-Path $overlayRoot "Assets.xcassets"
$assetsDestination = [System.IO.Path]::GetFullPath((Join-Path $generatedRoot "Assets.xcassets"))
if (-not $assetsDestination.StartsWith($generatedPrefix, [System.StringComparison]::OrdinalIgnoreCase)) {
    throw "iOS asset catalog target escaped generated project: $assetsDestination"
}
if (Test-Path -LiteralPath $assetsSource -PathType Container) {
    New-Item -ItemType Directory -Path $assetsDestination -Force | Out-Null
    Get-ChildItem -LiteralPath $assetsSource -Force | Copy-Item -Destination $assetsDestination -Recurse -Force
}
Write-Output "iOS Swift picker and launch screen copied. Merge gen/ios-overlay/Info.plist.additions.plist into the generated Info.plist with Xcode or PlistBuddy."
Write-Output "Status remains code_ready until macOS/Xcode build and signing succeed."
