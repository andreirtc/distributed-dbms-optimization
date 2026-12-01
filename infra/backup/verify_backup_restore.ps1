<#
.SYNOPSIS
    Gate 0 local PostgreSQL 18 backup and restore verification drill for Windows 4 (Rei).

.DESCRIPTION
    Exercises both logical backup/restore workflows against disposable local databases:
      1. Custom archive format: pg_dump -Fc  -> pg_restore
      2. Plain SQL format:      pg_dump -Fp  -> psql

    Security & repository guardrails (AGENTS.md):
      - Targets localhost by default; refuses to modify non-practice databases.
      - Writes temporary backup dumps strictly OUTSIDE the Git repository ($env:TEMP).
      - Never accepts a plaintext password CLI argument or writes passwords to disk.

.EXAMPLE
    .\infra\backup\verify_backup_restore.ps1

.EXAMPLE
    .\infra\backup\verify_backup_restore.ps1 -Cleanup
#>
[CmdletBinding()]
param(
    [string]$PgBinDir        = "C:\Program Files\PostgreSQL\18\bin",
    [string]$HostName        = "localhost",
    [int]$Port               = 5432,
    [string]$UserName        = "postgres",
    [string]$SourceDb        = "rei_backup_practice_src",
    [string]$CustomRestoreDb = "rei_backup_practice_restore_custom",
    [string]$SqlRestoreDb    = "rei_backup_practice_restore_sql",
    [string]$OutputDir       = (Join-Path $env:TEMP "pg_backup_practice"),
    [switch]$Cleanup
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

# --- Guardrail 1: Restrict DB names to disposable practice prefix ---
foreach ($dbName in @($SourceDb, $CustomRestoreDb, $SqlRestoreDb)) {
    if ($dbName -notmatch '^rei_backup_practice_[a-z0-9_]+$') {
        throw "Safety guard: database name '$dbName' must start with 'rei_backup_practice_' and use lowercase letters, digits, or underscores only."
    }
}

# --- Guardrail 2: Keep Gate 0 exercise strictly local ---
if ($HostName -notin @("localhost", "127.0.0.1", "::1")) {
    throw "Safety guard: Gate 0 practice must target localhost only (got '$HostName'). Do not run against shared or primary nodes."
}

# --- Guardrail 3: Never write dump outputs inside the Git repository ---
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path.TrimEnd('\')
$resolvedOutputParent = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($OutputDir).TrimEnd('\')
if ($resolvedOutputParent.Equals($repoRoot, [System.StringComparison]::OrdinalIgnoreCase) -or
    $resolvedOutputParent.StartsWith("$repoRoot\", [System.StringComparison]::OrdinalIgnoreCase)) {
    throw "Safety guard: OutputDir ('$resolvedOutputParent') is inside the Git repository ('$repoRoot'). Store dumps outside Git (e.g., `$env:TEMP\pg_backup_practice)."
}

# --- Verify PostgreSQL 18 CLI binaries exist ---
$psql      = Join-Path $PgBinDir "psql.exe"
$pgDump    = Join-Path $PgBinDir "pg_dump.exe"
$pgRestore = Join-Path $PgBinDir "pg_restore.exe"
$seedFile  = Join-Path $PSScriptRoot "practice_seed.sql"

foreach ($requiredPath in @($psql, $pgDump, $pgRestore, $seedFile)) {
    if (-not (Test-Path $requiredPath)) {
        throw "Required file not found: $requiredPath"
    }
}

function Invoke-Checked {
    param(
        [string]$FilePath,
        [string[]]$Arguments,
        [string]$StepLabel
    )
    Write-Host "--> $StepLabel" -ForegroundColor Cyan
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $output = & $FilePath @Arguments 2>&1
        $exitCode = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $prevEap
    }
    if ($exitCode -ne 0) {
        $output | ForEach-Object { Write-Host $_ -ForegroundColor Red }
        throw "Step failed ($StepLabel) with exit code $exitCode."
    }
    return $output
}

function Get-VerificationSnapshot {
    param([string]$DatabaseName)
    $query = @"
SELECT
    (SELECT COUNT(*) FROM practice_menu_items) AS menu_count,
    (SELECT COUNT(*) FROM practice_orders) AS order_count,
    (SELECT COALESCE(SUM(total_php), 0.00) FROM practice_orders) AS order_total_php,
    (SELECT COUNT(*)
       FROM practice_orders o
       LEFT JOIN practice_menu_items m ON m.item_id = o.item_id
      WHERE m.item_id IS NULL) AS orphan_fk_count;
"@
    $raw = Invoke-Checked -FilePath $psql -Arguments @(
        "-U", $UserName, "-h", $HostName, "-p", $Port.ToString(),
        "-d", $DatabaseName, "-v", "ON_ERROR_STOP=1",
        "-t", "-A", "-F", "|", "-c", $query
    ) -StepLabel "Verify counts and FK integrity in '$DatabaseName'"

    $line = ($raw | Where-Object { $_ -is [string] -and $_.Trim() -ne "" } | Select-Object -Last 1).Trim()
    $parts = $line -split '\|'
    if ($parts.Count -ne 4) {
        throw "Unexpected verification output from '$DatabaseName': '$line'"
    }
    return [PSCustomObject]@{
        Database      = $DatabaseName
        MenuItems     = [int]$parts[0]
        Orders        = [int]$parts[1]
        OrderTotalPhp = [decimal]$parts[2]
        OrphanFkRows  = [int]$parts[3]
    }
}

function Get-RepresentativeRows {
    param([string]$DatabaseName)
    $query = @"
SELECT
    o.order_code,
    m.sku,
    m.item_name,
    o.quantity,
    o.total_php
FROM practice_orders o
JOIN practice_menu_items m ON m.item_id = o.item_id
ORDER BY o.order_code;
"@
    $raw = Invoke-Checked -FilePath $psql -Arguments @(
        "-U", $UserName, "-h", $HostName, "-p", $Port.ToString(),
        "-d", $DatabaseName, "-v", "ON_ERROR_STOP=1",
        "-t", "-A", "-F", "|", "-c", $query
    ) -StepLabel "Fetch representative joined rows from '$DatabaseName'"

    $rows = @()
    foreach ($entry in ($raw | Where-Object { $_ -is [string] -and $_.Trim() -ne "" })) {
        $p = $entry.Trim() -split '\|'
        if ($p.Count -eq 5) {
            $rows += [PSCustomObject]@{
                OrderCode = $p[0]
                Sku       = $p[1]
                ItemName  = $p[2]
                Quantity  = [int]$p[3]
                TotalPhp  = [decimal]$p[4]
                RawLine   = $entry.Trim()
            }
        }
    }
    return $rows
}

# --- Secure in-memory password prompt (cleared in finally block) ---
$passwordWasPreSet = [bool]$env:PGPASSWORD
if (-not $passwordWasPreSet) {
    $securePwd = Read-Host -AsSecureString "Enter local PostgreSQL password for '$UserName'@${HostName}:${Port}"
    $bstr = [System.Runtime.InteropServices.Marshal]::SecureStringToBSTR($securePwd)
    try {
        $env:PGPASSWORD = [System.Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr)
    } finally {
        [System.Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr)
    }
}

try {
    # Verify PostgreSQL server version
    $versionOut = Invoke-Checked -FilePath $psql -Arguments @(
        "-U", $UserName, "-h", $HostName, "-p", $Port.ToString(),
        "-d", "postgres", "-v", "ON_ERROR_STOP=1", "-t", "-A", "-c", "SELECT version();"
    ) -StepLabel "Check PostgreSQL server version"
    Write-Host ("Server: " + (($versionOut | Where-Object { $_ -is [string] -and $_.Trim() -ne "" } | Select-Object -First 1).Trim())) -ForegroundColor Green

    if ($Cleanup) {
        Write-Host "`nCleaning up disposable practice databases and temporary dumps..." -ForegroundColor Yellow
        foreach ($db in @($SourceDb, $CustomRestoreDb, $SqlRestoreDb)) {
            Invoke-Checked -FilePath $psql -Arguments @(
                "-U", $UserName, "-h", $HostName, "-p", $Port.ToString(),
                "-d", "postgres", "-v", "ON_ERROR_STOP=1",
                "-c", "DROP DATABASE IF EXISTS `"$db`" WITH (FORCE);"
            ) -StepLabel "Drop practice database '$db' (if exists)" | Out-Null
        }
        if (Test-Path $resolvedOutputParent) {
            Remove-Item -Path $resolvedOutputParent -Recurse -Force
            Write-Host "Removed temporary dump folder: $resolvedOutputParent" -ForegroundColor Green
        }
        Write-Host "Cleanup complete." -ForegroundColor Green
        return
    }

    # Prepare temp dump directory outside Git
    New-Item -ItemType Directory -Path $resolvedOutputParent -Force | Out-Null
    $customDumpFile = Join-Path $resolvedOutputParent "rei_practice.dump"
    $plainSqlFile   = Join-Path $resolvedOutputParent "rei_practice.sql"

    # 1. Reset disposable practice databases
    foreach ($db in @($SourceDb, $CustomRestoreDb, $SqlRestoreDb)) {
        Invoke-Checked -FilePath $psql -Arguments @(
            "-U", $UserName, "-h", $HostName, "-p", $Port.ToString(),
            "-d", "postgres", "-v", "ON_ERROR_STOP=1",
            "-c", "DROP DATABASE IF EXISTS `"$db`" WITH (FORCE);"
        ) -StepLabel "Drop existing '$db' (if any)" | Out-Null

        Invoke-Checked -FilePath $psql -Arguments @(
            "-U", $UserName, "-h", $HostName, "-p", $Port.ToString(),
            "-d", "postgres", "-v", "ON_ERROR_STOP=1",
            "-c", "CREATE DATABASE `"$db`";"
        ) -StepLabel "Create clean '$db'" | Out-Null
    }

    # 2. Load tiny synthetic practice fixture into source DB
    Invoke-Checked -FilePath $psql -Arguments @(
        "-U", $UserName, "-h", $HostName, "-p", $Port.ToString(),
        "-d", $SourceDb, "-v", "ON_ERROR_STOP=1", "-f", $seedFile
    ) -StepLabel "Seed '$SourceDb' with practice_seed.sql" | Out-Null

    # 3. Back up source DB in BOTH formats
    Invoke-Checked -FilePath $pgDump -Arguments @(
        "-U", $UserName, "-h", $HostName, "-p", $Port.ToString(),
        "-Fc", "--no-owner", "--no-privileges",
        "-f", $customDumpFile, $SourceDb
    ) -StepLabel "Backup (custom archive): pg_dump -Fc -> $customDumpFile" | Out-Null

    Invoke-Checked -FilePath $pgDump -Arguments @(
        "-U", $UserName, "-h", $HostName, "-p", $Port.ToString(),
        "-Fp", "--no-owner", "--no-privileges",
        "-f", $plainSqlFile, $SourceDb
    ) -StepLabel "Backup (plain SQL): pg_dump -Fp -> $plainSqlFile" | Out-Null

    # 4. Restore into two separate clean databases
    Invoke-Checked -FilePath $pgRestore -Arguments @(
        "-U", $UserName, "-h", $HostName, "-p", $Port.ToString(),
        "-d", $CustomRestoreDb, "--exit-on-error", "--single-transaction",
        "--no-owner", "--no-privileges", $customDumpFile
    ) -StepLabel "Restore custom archive with pg_restore -> '$CustomRestoreDb'" | Out-Null

    Invoke-Checked -FilePath $psql -Arguments @(
        "-U", $UserName, "-h", $HostName, "-p", $Port.ToString(),
        "-d", $SqlRestoreDb, "-v", "ON_ERROR_STOP=1", "-f", $plainSqlFile
    ) -StepLabel "Restore plain SQL with psql -> '$SqlRestoreDb'" | Out-Null

    # 5. Compare row counts, monetary sums, FK integrity, and representative row values
    $srcSnap    = Get-VerificationSnapshot -DatabaseName $SourceDb
    $customSnap = Get-VerificationSnapshot -DatabaseName $CustomRestoreDb
    $sqlSnap    = Get-VerificationSnapshot -DatabaseName $SqlRestoreDb

    $srcRows    = Get-RepresentativeRows -DatabaseName $SourceDb
    $customRows = Get-RepresentativeRows -DatabaseName $CustomRestoreDb
    $sqlRows    = Get-RepresentativeRows -DatabaseName $SqlRestoreDb

    $results = @($srcSnap, $customSnap, $sqlSnap)
    Write-Host "`n=== Row Count & Integrity Summary ===" -ForegroundColor Cyan
    $results | Format-Table -AutoSize

    Write-Host "=== Representative Matching Rows (Source vs. Restored) ===" -ForegroundColor Cyan
    $srcRows | Select-Object OrderCode, Sku, ItemName, Quantity, TotalPhp | Format-Table -AutoSize

    Write-Host "Temporary dump artifacts (outside Git repo):" -ForegroundColor Cyan
    Get-Item $customDumpFile, $plainSqlFile | Select-Object Name, Length, FullName | Format-Table -AutoSize

    $srcRowKey    = ($srcRows    | ForEach-Object { $_.RawLine }) -join "`n"
    $customRowKey = ($customRows | ForEach-Object { $_.RawLine }) -join "`n"
    $sqlRowKey    = ($sqlRows    | ForEach-Object { $_.RawLine }) -join "`n"
    $rowsExactMatch = (
        $srcRows.Count -gt 0 -and
        $srcRowKey -eq $customRowKey -and
        $srcRowKey -eq $sqlRowKey
    )

    $allMatch = (
        $srcSnap.MenuItems     -eq $customSnap.MenuItems     -and
        $srcSnap.Orders        -eq $customSnap.Orders        -and
        $srcSnap.OrderTotalPhp -eq $customSnap.OrderTotalPhp -and
        $srcSnap.MenuItems     -eq $sqlSnap.MenuItems        -and
        $srcSnap.Orders        -eq $sqlSnap.Orders           -and
        $srcSnap.OrderTotalPhp -eq $sqlSnap.OrderTotalPhp    -and
        $srcSnap.OrphanFkRows  -eq 0 -and
        $customSnap.OrphanFkRows -eq 0 -and
        $sqlSnap.OrphanFkRows  -eq 0 -and
        $srcSnap.MenuItems     -gt 0 -and
        $srcSnap.Orders        -gt 0 -and
        $rowsExactMatch
    )

    if (-not $allMatch) {
        throw "VERIFICATION FAILED: Restored database counts, totals, FK checks, or representative row values do not match source."
    }

    Write-Host "PASS: Both pg_restore (-Fc) and psql (-Fp) restores match source row counts, totals, FK integrity, and all representative row values." -ForegroundColor Green
    Write-Host "Reminder: Never copy backup dumps into the Git repository. Run with -Cleanup when finished." -ForegroundColor Yellow
} finally {
    if (-not $passwordWasPreSet) {
        Remove-Item Env:PGPASSWORD -ErrorAction SilentlyContinue
    }
}
