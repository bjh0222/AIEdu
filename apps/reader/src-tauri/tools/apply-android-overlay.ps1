$ErrorActionPreference = "Stop"

$readerRoot = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot ".."))
$generatedRoot = [System.IO.Path]::GetFullPath((Join-Path $readerRoot "gen/android"))
$overlayRoot = [System.IO.Path]::GetFullPath((Join-Path $readerRoot "gen/android-overlay"))
$generatedPrefix = $generatedRoot.TrimEnd([System.IO.Path]::DirectorySeparatorChar) + [System.IO.Path]::DirectorySeparatorChar

if (-not (Test-Path -LiteralPath $generatedRoot -PathType Container)) {
    throw "Run 'pnpm tauri android init' first. Generated project not found at $generatedRoot"
}
if (-not (Test-Path -LiteralPath $overlayRoot -PathType Container)) {
    throw "Android overlay not found at $overlayRoot"
}

Get-ChildItem -LiteralPath $overlayRoot -Recurse -File | ForEach-Object {
    $baseUri = [System.Uri]::new(($overlayRoot.TrimEnd([System.IO.Path]::DirectorySeparatorChar) + [System.IO.Path]::DirectorySeparatorChar))
    $relativeUri = $baseUri.MakeRelativeUri([System.Uri]::new($_.FullName))
    $relative = [System.Uri]::UnescapeDataString($relativeUri.ToString()).Replace("/", [System.IO.Path]::DirectorySeparatorChar)
    $target = [System.IO.Path]::GetFullPath((Join-Path $generatedRoot $relative))
    if (-not ($target.StartsWith($generatedPrefix, [System.StringComparison]::OrdinalIgnoreCase))) {
        throw "Overlay target escaped generated project: $target"
    }
    $parent = [System.IO.Path]::GetDirectoryName($target)
    if ($parent) { New-Item -ItemType Directory -Path $parent -Force | Out-Null }
    Copy-Item -LiteralPath $_.FullName -Destination $target -Force
}

$gradlePath = Join-Path $generatedRoot "app/build.gradle.kts"
if (-not (Test-Path -LiteralPath $gradlePath -PathType Leaf)) {
    throw "Generated Android app Gradle file not found: $gradlePath"
}
$gradle = Get-Content -LiteralPath $gradlePath -Raw
if ($gradle -notmatch 'compileSdk\s*=' -or $gradle -notmatch 'targetSdk\s*=' -or $gradle -notmatch 'minSdk\s*=') {
    throw "Generated Gradle file does not expose the expected SDK declarations"
}
$gradle = $gradle -replace 'compileSdk\s*=\s*\d+', 'compileSdk = 36'
$gradle = $gradle -replace 'targetSdk\s*=\s*\d+', 'targetSdk = 36'
$gradle = $gradle -replace 'minSdk\s*=\s*\d+', 'minSdk = 26'
if ($gradle -notmatch 'androidx\.documentfile:documentfile') {
    $replacement = '$1    implementation("androidx.documentfile:documentfile:1.0.1")' + "`r`n"
    $gradle = $gradle -replace '(?m)(^dependencies \{\r?\n)', $replacement
}
$proguardPath = Join-Path $generatedRoot "app/proguard-rules.pro"
if (Test-Path -LiteralPath $proguardPath -PathType Leaf) {
    $proguard = Get-Content -LiteralPath $proguardPath -Raw
    if ($proguard -notmatch 'ai\.edu\.reader\.mobile') {
        $proguard += "`r`n-keep class ai.edu.reader.mobile.** { *; }`r`n"
        [System.IO.File]::WriteAllText($proguardPath, $proguard, (New-Object System.Text.UTF8Encoding($false)))
    }
}
[System.IO.File]::WriteAllText($gradlePath, $gradle, (New-Object System.Text.UTF8Encoding($false)))
if ($gradle -notmatch 'compileSdk\s*=\s*36' -or $gradle -notmatch 'targetSdk\s*=\s*36' -or $gradle -notmatch 'minSdk\s*=\s*26') {
    throw "Generated Gradle SDK declarations were not normalized to compileSdk=36, targetSdk=36, minSdk=26"
}

$debugNetworkConfig = Join-Path $generatedRoot "app/src/debug/res/xml/network_security_config_debug.xml"
if (-not (Test-Path -LiteralPath $debugNetworkConfig -PathType Leaf)) {
    throw "Debug network security config was not installed: $debugNetworkConfig"
}

Write-Output "Android overlay applied. minSdk=26 targetSdk=36 compileSdk=36; release requests INTERNET only; debug cleartext is limited to localhost/127.0.0.1."
Write-Output "Next: pnpm --filter @aiedu/reader tauri android build --debug"
