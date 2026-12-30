# From a reviewed checkout, run .\install.ps1 -Repository "account/project" -VerifyOnly
# With a GitHub origin the repository argument is optional. No administrator rights needed.
[CmdletBinding()]
param(
    [string]$Repository = $env:STATSIDE_REPOSITORY,
    [string]$Tag = 'latest',
    [switch]$VerifyOnly
)

$ErrorActionPreference = 'Stop'
$zh = (Get-UICulture).Name -like 'zh*'
function Write-StatSideMessage($cn, $en) {
    if ($zh) { Write-Host $cn } else { Write-Host $en }
}

function Get-StatSideRelease {
    if ($env:STATSIDE_FROM) {
        $source = [Uri]$env:STATSIDE_FROM
        if (-not $source.IsAbsoluteUri -or $source.UserInfo -or $source.Query -or $source.Fragment -or
            ($source.Scheme -ne 'https' -and -not ($source.Scheme -eq 'http' -and $source.IsLoopback))) {
            throw 'Use HTTPS or a local test server.'
        }
        return $source.AbsoluteUri.TrimEnd('/')
    }
    $name = $Repository
    if (-not $name -and (Get-Command git -ErrorAction SilentlyContinue) -and (Test-Path -LiteralPath "$PSScriptRoot\.git")) {
        $remotes = git -C $PSScriptRoot remote
        if ($remotes -contains 'origin') {
            $remote = git -C $PSScriptRoot remote get-url origin
            if ($remote -match '^(?:https://github\.com/|git@github\.com:)([^/]+/[^/]+?)(?:\.git)?/?$') {
                $name = $Matches[1]
            }
        }
    }
    if ($name -notmatch '^[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_.-]+$' -or $name -match '/\.{1,2}$') {
        throw 'Specify -Repository with the GitHub account and project separated by a slash.'
    }
    if ($Tag -eq 'latest') { return "https://github.com/$name/releases/latest/download" }
    if ($Tag -notmatch '^[A-Za-z0-9][A-Za-z0-9_.-]*$') { throw 'Invalid release tag.' }
    return "https://github.com/$name/releases/download/$Tag"
}

$exe = Join-Path $env:TEMP ('statside-setup-' + [Guid]::NewGuid().ToString('N') + '.exe')
$client = New-Object Net.WebClient
$previous = [Net.ServicePointManager]::SecurityProtocol
$status = 0
try {
    $from = Get-StatSideRelease
    [Net.ServicePointManager]::SecurityProtocol = $previous -bor [Net.SecurityProtocolType]::Tls12
    Write-StatSideMessage "正在下载并校验 $from" "Downloading and verifying files from $from"
    $line = $client.DownloadString("$from/statside-setup.exe.sha256").Trim()
    if ($line -notmatch '^([a-fA-F0-9]{64})\s+\*?statside-setup\.exe$') { throw 'Invalid SHA-256 file.' }
    $want = $Matches[1]
    $client.DownloadFile("$from/statside-setup.exe", $exe)
    $algorithm = [Security.Cryptography.SHA256]::Create()
    try {
        $stream = [IO.File]::OpenRead($exe)
        try {
            $hash = [BitConverter]::ToString($algorithm.ComputeHash($stream)).Replace('-', '')
        } finally { $stream.Dispose() }
    } finally { $algorithm.Dispose() }
    if ($hash -ne $want) {
        throw $(if ($zh) { '校验失败，未运行安装程序。' } else { 'Checksum mismatch. Setup was not run.' })
    }
    Write-Host "SHA-256  $hash"
    if (-not $VerifyOnly) {
        $code = (Start-Process -FilePath $exe -ArgumentList '--from-spss' -WindowStyle Hidden -Wait -PassThru).ExitCode
        if ($code -eq 3) {
            Write-StatSideMessage '已安装。请重新打开 SPSS。' 'Installed. Restart SPSS.'
        } elseif ($code -eq 0) {
            Write-StatSideMessage '已安装。' 'Installed.'
        } else {
            throw "Setup exited with code $code. Close the assistant and retry."
        }
        Write-StatSideMessage '在 SPSS 语法窗口里运行 STATSIDE. 输入 1 留在语法编辑器，或输入 2 打开终端，按回车确认。' 'Run STATSIDE. in an SPSS syntax window. Enter 1 for the Syntax Editor or 2 for the terminal and press Enter.'
    }
} catch {
    $status = 1
    Write-StatSideMessage "未完成。$($_.Exception.Message)" "Could not finish. $($_.Exception.Message)"
} finally {
    $client.Dispose()
    [Net.ServicePointManager]::SecurityProtocol = $previous
    if (Test-Path -LiteralPath $exe) { Remove-Item -LiteralPath $exe -Force }
}
if (-not $env:STATSIDE_QUIET -and -not $VerifyOnly -and [Environment]::UserInteractive -and -not [Console]::IsInputRedirected) {
    Write-StatSideMessage '按回车关闭。' 'Press Enter to close.'
    [void][Console]::ReadLine()
}
exit $status
