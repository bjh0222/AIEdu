param(
    [Parameter(Mandatory=$true)][string]$ApplianceRoot
)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path -LiteralPath $ApplianceRoot).ProviderPath
$config = Get-Content -LiteralPath (Join-Path $root 'runtime.json') -Raw | ConvertFrom-Json
if ($config.accelerator -notin @('whpx,kernel-irqchip=off','tcg,thread=multi') -or
    $config.python_image -notmatch '^sha256:[0-9a-f]{64}$' -or
    $config.java_image -notmatch '^sha256:[0-9a-f]{64}$') {
    throw 'Invalid training appliance configuration'
}

$docker = Join-Path $root 'docker-cli\bin\docker.exe'
$tls = Join-Path $root 'client-tls'
$client = @('--config', (Join-Path $root 'client-config'), '--host', 'tcp://127.0.0.1:23761',
    '--tlsverify', '--tlscacert', (Join-Path $tls 'ca.pem'),
    '--tlscert', (Join-Path $tls 'cert.pem'), '--tlskey', (Join-Path $tls 'key.pem'))
if (-not (Get-NetTCPConnection -LocalPort 23761 -State Listen -ErrorAction SilentlyContinue)) {
    $files = @('judge.qcow2','qemu\qemu-portable\qemu-system-x86_64.exe','qemu\qemu-portable\SDL3.dll')
    foreach ($file in $files) {
        if (-not (Test-Path -LiteralPath (Join-Path $root $file) -PathType Leaf)) {
            throw "Training appliance asset missing: $file"
        }
    }
    $vm = @('-L','qemu/qemu-portable/share','-accel',$config.accelerator,'-m','2048','-smp','2',
        '-display','none','-monitor','none','-serial','file:judge-serial.log',
        '-drive','file=judge.qcow2,if=virtio,format=qcow2',
        '-nic','user,model=virtio-net-pci,restrict=on,hostfwd=tcp:127.0.0.1:23761-:2376',
        '-pidfile','judge.pid')
    $options = @{
        FilePath=(Join-Path $root $files[1]); ArgumentList=$vm; WorkingDirectory=$root
        WindowStyle='Hidden'; RedirectStandardError=(Join-Path $root 'judge.err.log')
        RedirectStandardOutput=(Join-Path $root 'judge.out.log'); PassThru=$true
    }
    $process = Start-Process @options
}

$deadline = [DateTime]::UtcNow.AddSeconds(50)
while ([DateTime]::UtcNow -lt $deadline) {
    if ($process -and $process.HasExited) { throw 'Training appliance exited during boot' }
    try {
        & $docker @client image inspect --format '{{.Id}}' $config.python_image $config.java_image 2>$null | Out-Null
        if ($LASTEXITCODE -eq 0) {
            $env:AIEDU_TRAINING_APPLIANCE = $root
            $env:AIEDU_TRAINING_PYTHON_IMAGE = $config.python_image
            $env:AIEDU_TRAINING_JAVA_IMAGE = $config.java_image
            return
        }
    } catch { }
    Start-Sleep -Milliseconds 750
}
throw 'Training appliance did not verify its two local images'
