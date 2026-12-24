[CmdletBinding()]
param(
    [string]$RepoRoot,
    [string]$ConfigPath,
    [string]$OnlyKey,
    [switch]$NoPush
)

$ErrorActionPreference = 'Stop'
if (-not $RepoRoot) {
    $RepoRoot = Split-Path $PSScriptRoot -Parent
}
if (-not $ConfigPath) {
    $ConfigPath = Join-Path $RepoRoot 'config\providers.json'
}

$logDir = Join-Path $RepoRoot 'logs'
New-Item -ItemType Directory -Path $logDir -Force | Out-Null
$logFile = Join-Path $logDir ("update-{0}.log" -f (Get-Date -Format 'yyyyMMdd'))

function Write-Log {
    param([string]$Message)
    $safeMessage = $Message -replace '192\.168\.\d+\.\d+', 'NAS_IP'
    $line = "[{0}] {1}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $safeMessage
    Add-Content -LiteralPath $logFile -Value $line -Encoding UTF8
    Write-Host $line
}

function Get-FileSha256 {
    param([string]$Path)
    if (-not (Test-Path -LiteralPath $Path)) { return $null }
    return (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash
}

function Save-IfChanged {
    param(
        [string]$Path,
        [byte[]]$Bytes
    )

    $dir = Split-Path -Parent $Path
    New-Item -ItemType Directory -Path $dir -Force | Out-Null
    $temp = "$Path.tmp"
    [System.IO.File]::WriteAllBytes($temp, $Bytes)

    $oldHash = Get-FileSha256 -Path $Path
    $newHash = (Get-FileHash -LiteralPath $temp -Algorithm SHA256).Hash
    if ($oldHash -eq $newHash) {
        Remove-Item -LiteralPath $temp -Force
        return $false
    }

    Move-Item -LiteralPath $temp -Destination $Path -Force
    return $true
}

function Read-SharedFileBytes {
    param([string]$Path)

    $stream = $null
    try {
        $stream = [System.IO.File]::Open($Path, [System.IO.FileMode]::Open, [System.IO.FileAccess]::Read, [System.IO.FileShare]::ReadWrite)
        $memory = New-Object System.IO.MemoryStream
        $stream.CopyTo($memory)
        return $memory.ToArray()
    } finally {
        if ($stream) { $stream.Dispose() }
    }
}

function ConvertTo-IptvTxt {
    param([string]$M3uPath)

    $lines = [System.IO.File]::ReadAllLines($M3uPath, [System.Text.Encoding]::UTF8)
    $records = New-Object System.Collections.Generic.List[object]
    $seen = New-Object System.Collections.Generic.HashSet[string]

    $currentName = $null
    $currentGroup = '未分组'

    foreach ($rawLine in $lines) {
        $line = $rawLine.Trim()
        if ([string]::IsNullOrWhiteSpace($line)) { continue }

        if ($line.StartsWith('#EXTINF:', [System.StringComparison]::OrdinalIgnoreCase)) {
            $groupMatch = [regex]::Match($line, 'group-title="([^"]*)"')
            if ($groupMatch.Success) {
                $currentGroup = $groupMatch.Groups[1].Value.Trim()
                if ([string]::IsNullOrWhiteSpace($currentGroup)) { $currentGroup = '未分组' }
            } else {
                $currentGroup = '未分组'
            }

            $comma = $line.LastIndexOf(',')
            if ($comma -ge 0) {
                $currentName = $line.Substring($comma + 1).Trim()
            } else {
                $currentName = ''
            }

            # 去掉频道名末尾的画质/备源标记，例如 CCTV-1 [1080P]、CCTV-1 备1
            do {
                $before = $currentName
                $currentName = [regex]::Replace($currentName, '\s*\[[^\]\r\n]*\]\s*$', '')
            } while ($currentName -ne $before)
            $currentName = [regex]::Replace($currentName, '\s*备\s*\d+\s*$', '').Trim()
        } elseif (-not $line.StartsWith('#')) {
            $url = $line
            if (-not [string]::IsNullOrWhiteSpace($currentName) -and -not [string]::IsNullOrWhiteSpace($url)) {
                $dedupKey = "{0}`0{1}`0{2}" -f $currentGroup, $currentName, $url
                if ($seen.Add($dedupKey)) {
                    $records.Add([pscustomobject]@{
                        Group = $currentGroup
                        Name  = $currentName
                        Url   = $url
                    })
                }
            }
            $currentName = $null
        }
    }

    $builder = New-Object System.Text.StringBuilder
    $lastGroup = $null
    foreach ($record in $records) {
        if ($record.Group -ne $lastGroup) {
            [void]$builder.AppendLine(("{0},#genre#" -f $record.Group))
            $lastGroup = $record.Group
        }
        [void]$builder.AppendLine(("{0},{1}" -f $record.Name, $record.Url))
    }

    return $builder.ToString()
}

Write-Log "开始更新 IPTV 清单"
if (-not (Test-Path -LiteralPath $ConfigPath)) {
    throw "配置文件不存在：$ConfigPath"
}

$config = Get-Content -LiteralPath $ConfigPath -Raw -Encoding UTF8 | ConvertFrom-Json
$providers = @($config.providers)

# 本地私有配置（包含真实 NAS 地址/共享路径）不提交到仓库；存在时按 key 覆盖模板。
$localConfigPath = Join-Path $RepoRoot 'config\providers.local.json'
if (Test-Path -LiteralPath $localConfigPath) {
    $localConfig = Get-Content -LiteralPath $localConfigPath -Raw -Encoding UTF8 | ConvertFrom-Json
    $localByKey = @{}
    foreach ($localProvider in @($localConfig.providers)) {
        $localByKey[$localProvider.key] = $localProvider
    }

    $merged = @()
    foreach ($baseProvider in $providers) {
        if ($localByKey.ContainsKey($baseProvider.key)) {
            $merged += $localByKey[$baseProvider.key]
        } else {
            $merged += $baseProvider
        }
    }

    foreach ($localProvider in @($localConfig.providers)) {
        if (-not ($providers.key -contains $localProvider.key)) {
            $merged += $localProvider
        }
    }

    $providers = @($merged)
}

$providers = @($providers | Where-Object { $_.enabled -eq $true })
if ($OnlyKey) {
    $providers = @($providers | Where-Object { $_.key -eq $OnlyKey })
}

if ($providers.Count -eq 0) {
    Write-Log "没有启用的运营商/地区配置"
    exit 0
}

$changedFiles = New-Object System.Collections.Generic.List[string]
$failedKeys = New-Object System.Collections.Generic.List[string]

foreach ($provider in $providers) {
    try {
        Write-Log "处理 $($provider.displayName) ($($provider.key))"

        $baseUrl = $provider.nasBase.TrimEnd('/')
        $profileUrl = "{0}/profiles/{1}.m3u" -f $baseUrl, [Uri]::EscapeDataString($provider.profileName)
        $outputDir = Join-Path $RepoRoot ($provider.outputDir -replace '/', [System.IO.Path]::DirectorySeparatorChar)
        $m3uPath = Join-Path $outputDir $provider.m3uFileName
        $txtPath = Join-Path $outputDir $provider.txtFileName

        $sourcePath = $provider.sourcePath
        if ($sourcePath -and (Test-Path -LiteralPath $sourcePath)) {
            Write-Log "读取共享文件：$sourcePath"
            $m3uBytes = Read-SharedFileBytes -Path $sourcePath
        } else {
            Write-Log "共享文件不可用，改用 HTTP：$profileUrl"
            $m3uBytes = Invoke-WebRequest -Uri $profileUrl -UseBasicParsing -TimeoutSec 20 | Select-Object -ExpandProperty Content
            if ($m3uBytes -is [string]) {
                $m3uBytes = [System.Text.Encoding]::UTF8.GetBytes($m3uBytes)
            }
        }

        $m3uChanged = Save-IfChanged -Path $m3uPath -Bytes $m3uBytes
        if ($m3uChanged) {
            Write-Log "M3U 已更新：$m3uPath"
            $changedFiles.Add($m3uPath) | Out-Null
        } else {
            Write-Log "M3U 无变化：$m3uPath"
        }

        $txtContent = ConvertTo-IptvTxt -M3uPath $m3uPath
        $txtBytes = (New-Object System.Text.UTF8Encoding($true)).GetBytes($txtContent)
        $txtChanged = Save-IfChanged -Path $txtPath -Bytes $txtBytes
        if ($txtChanged) {
            Write-Log "TXT 已更新：$txtPath"
            $changedFiles.Add($txtPath) | Out-Null
        } else {
            Write-Log "TXT 无变化：$txtPath"
        }
    } catch {
        Write-Log ("ERROR {0}: {1}" -f $provider.key, $_.Exception.Message)
        $failedKeys.Add($provider.key) | Out-Null
    }
}

if ($failedKeys.Count -gt 0) {
    throw ("以下清单更新失败：{0}" -f ($failedKeys -join ', '))
}

if ($changedFiles.Count -eq 0) {
    Write-Log "所有清单均无变化，不创建提交"
    exit 0
}

$gitExe = $env:IPTV_GIT_EXE
if (-not $gitExe -or -not (Test-Path -LiteralPath $gitExe)) {
    $defaultGit = 'C:\Users\风暴烈酒\AppData\Local\Programs\PortableGit\cmd\git.exe'
    if (Test-Path -LiteralPath $defaultGit) { $gitExe = $defaultGit } else { $gitExe = 'git' }
}

Write-Log "使用 Git：$gitExe"
& $gitExe -C $RepoRoot config user.name 'yinhelieren'
& $gitExe -C $RepoRoot config user.email 'yinhelieren@users.noreply.github.com'
& $gitExe -C $RepoRoot config http.sslBackend schannel
& $gitExe -C $RepoRoot config http.schannelCheckRevoke false
& $gitExe -C $RepoRoot config http.schannelCheckRevocation false

$status = & $gitExe -C $RepoRoot status --porcelain --untracked-files=all
if ($LASTEXITCODE -ne 0) {
    throw 'git status 失败'
}

if (-not $status) {
    Write-Log '文件写入后 Git 状态仍为空，跳过提交'
    exit 0
}

& $gitExe -C $RepoRoot add -A
if ($LASTEXITCODE -ne 0) { throw 'git add 失败' }

$date = Get-Date -Format 'yyyy-MM-dd'
$commitMessage = "update: $date IPTV lists"
& $gitExe -C $RepoRoot commit -m $commitMessage
if ($LASTEXITCODE -ne 0) { throw 'git commit 失败' }

if (-not $NoPush) {
    & $gitExe -C $RepoRoot push origin main
    if ($LASTEXITCODE -ne 0) { throw 'git push 失败' }
}

Write-Log "完成：提交 $commitMessage"
