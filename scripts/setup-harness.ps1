[CmdletBinding()]
param([switch]$CheckOnly)

$ErrorActionPreference = 'Stop'
$project = Split-Path -Parent $PSScriptRoot
$harness = Join-Path $project 'harness'
$runtime = Join-Path $harness 'runtime'
$nodeDir = Join-Path $runtime 'node'
$nodeExe = Join-Path $nodeDir 'node.exe'
$npmCli = Join-Path $nodeDir 'node_modules\npm\bin\npm-cli.js'
$nodeVersion = '24.22.1'
$nodeHash = 'D702DAA815EABBFF763C7D3808E235CF031CF2CA70211B56847BC72F51E240E5'
$zipHash = 'D2046D28C2C3DCD211AC5145C0BF30E2047EF9DFB306693C8C6E2ECCD8B95FA5'
$manifest = Get-Content -LiteralPath (Join-Path $harness 'package.json') -Raw | ConvertFrom-Json
$dshVersion = $manifest.dependencies.'@deepseek-ai/dsh'
$cli = Join-Path $harness 'node_modules\@deepseek-ai\dsh\lib\bin.js'

function Test-FileHash([string]$file, [string]$expected) {
    return (Test-Path -LiteralPath $file -PathType Leaf) -and ((Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash -eq $expected)
}

function Confirm-Harness {
    if (!(Test-FileHash $nodeExe $nodeHash) -or !(Test-Path -LiteralPath $cli -PathType Leaf)) {
        throw 'Harness is not installed. Run scripts\setup-harness.ps1 first.'
    }
    $installed = Get-Content -Raw -LiteralPath (Join-Path $harness 'node_modules\@deepseek-ai\dsh\package.json') | ConvertFrom-Json
    if ($installed.name -ne '@deepseek-ai/dsh' -or $installed.version -ne $dshVersion) {
        throw "Expected @deepseek-ai/dsh $dshVersion. Run the setup again."
    }
    $reportedVersion = & $nodeExe $cli --version
    if ($LASTEXITCODE -ne 0 -or ($reportedVersion -join ' ') -notmatch [regex]::Escape($dshVersion)) {
        throw 'Could not run the expected DSH CLI version.'
    }
    $kimiCli = Join-Path $harness 'node_modules\@moonshot-ai\kimi-code\dist\main.mjs'
    $kimiVersion = $manifest.dependencies.'@moonshot-ai/kimi-code'
    $reportedKimi = & $nodeExe $kimiCli --version
    if ($LASTEXITCODE -ne 0 -or ($reportedKimi -join ' ') -notmatch [regex]::Escape($kimiVersion)) {
        throw 'Could not run the expected Kimi Code CLI version.'
    }
    Write-Host "OK: Node $nodeVersion, DeepSeek Harness $dshVersion, Kimi Code $kimiVersion."
}

if ($CheckOnly) { Confirm-Harness; return }
if ([Runtime.InteropServices.RuntimeInformation]::OSArchitecture -ne 'X64') {
    throw 'This setup targets Windows x64.'
}
if (!(Test-FileHash $nodeExe $nodeHash) -or !(Test-Path -LiteralPath $npmCli -PathType Leaf)) {
    New-Item -ItemType Directory -Path $runtime -Force | Out-Null
    $archiveName = "node-v$nodeVersion-win-x64"
    $archive = Join-Path $runtime "$archiveName.zip"
    if (!(Test-FileHash $archive $zipHash)) {
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        Invoke-WebRequest -UseBasicParsing -Uri "https://nodejs.org/dist/v$nodeVersion/$archiveName.zip" -OutFile $archive
        if (!(Test-FileHash $archive $zipHash)) { throw 'The downloaded Node archive does not match its official SHA-256.' }
    }
    $stage = Join-Path $runtime ('install-' + [Guid]::NewGuid().ToString('N'))
    Expand-Archive -LiteralPath $archive -DestinationPath $stage
    $expanded = Join-Path $stage $archiveName
    if (!(Test-FileHash (Join-Path $expanded 'node.exe') $nodeHash)) { throw 'The extracted Node executable checksum failed.' }
    $base = [IO.Path]::GetFullPath($runtime) + [IO.Path]::DirectorySeparatorChar
    foreach ($path in @($nodeDir,$expanded)) {
        if (!([IO.Path]::GetFullPath($path)).StartsWith($base,[StringComparison]::OrdinalIgnoreCase)) {
            throw 'Unexpected runtime directory.'
        }
    }
    if (Test-Path -LiteralPath $nodeDir) {
        $backup = Join-Path $runtime ('previous-' + [Guid]::NewGuid().ToString('N'))
        if (!([IO.Path]::GetFullPath($backup)).StartsWith($base,[StringComparison]::OrdinalIgnoreCase)) { throw 'Unexpected backup directory.' }
        Move-Item -LiteralPath $nodeDir -Destination $backup
    }
    Move-Item -LiteralPath $expanded -Destination $nodeDir
}

# Only dependency files are installed here. No API credentials are needed.
Push-Location -LiteralPath $harness
try {
    & $nodeExe $npmCli ci --ignore-scripts --no-audit --no-fund
    if ($LASTEXITCODE -ne 0) { throw 'Could not install locked npm dependencies. Check network access to registry.npmjs.org and rerun.' }
} finally {
    Pop-Location
}
Confirm-Harness
