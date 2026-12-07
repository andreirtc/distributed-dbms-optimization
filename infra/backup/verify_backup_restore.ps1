<#
.SYNOPSIS
    Gate 0 local PostgreSQL 18 backup and restore verification drill for Windows 4 (Rei).

.DESCRIPTION
    Exercises both logical backup/restore workflows against disposable local databases:
      1. Custom archive format: pg_dump -Fc  -> pg_restore --single-transaction --exit-on-error
      2. Plain SQL format:      pg_dump -Fp  -> psql --single-transaction -v ON_ERROR_STOP=1

    Security & repository guardrails (AGENTS.md):
      - Targets localhost only (also blocks PGHOSTADDR / PGSERVICE overrides).
      - Refuses to drop existing practice DBs unless -Reset is passed explicitly.
      - Refuses to run if pg_subscription has rows unless -AllowOnReplica is passed.
      - Enforces lowercase rei_backup_practice_* names and three distinct DB names.
      - Writes temporary backup dumps strictly OUTSIDE the Git repository ($env:TEMP).
      - -Cleanup removes only rei_practice.dump and rei_practice.sql, and removes the
        output directory only if it is empty.
      - Never accepts a plaintext password CLI argument or writes passwords to disk.

.EXAMPLE
    .\infra\backup\verify_backup_restore.ps1

.EXAMPLE
    .\infra\backup\verify_backup_restore.ps1 -Reset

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
    [switch]$Reset,
    [switch]$Cleanup,
    [switch]$AllowOnReplica
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

# --- Guardrail 1: Strict case-sensitive practice DB prefix + distinct names ---
$targetDbs = @($SourceDb, $CustomRestoreDb, $SqlRestoreDb)
foreach ($dbName in $targetDbs) {
    if ($dbName -cnotmatch '^rei_backup_practice_[a-z0-9_]+$') {
        throw "Safety guard: database name '$dbName' must start with 'rei_backup_practice_' and use lowercase letters, digits, or underscores only (case-sensitive)."
    }
}
if ((@($targetDbs | Select-Object -Unique)).Count -ne 3) {
    throw "Safety guard: SourceDb, CustomRestoreDb, and SqlRestoreDb must be three distinct database names."
}

# --- Guardrail 2: Keep Gate 0 exercise strictly local (block libpq overrides) ---
if ($HostName -notin @("localhost", "127.0.0.1", "::1")) {
    throw "Safety guard: Gate 0 practice must target localhost only (got '$HostName'). Do not run against shared or primary nodes."
}
if (-not [string]::IsNullOrWhiteSpace($env:PGHOSTADDR)) {
    throw "Safety guard: PGHOSTADDR is set ('$($env:PGHOSTADDR)'). Unset PGHOSTADDR so libpq cannot bypass the localhost-only guard."
}
if (-not [string]::IsNullOrWhiteSpace($env:PGSERVICE)) {
    throw "Safety guard: PGSERVICE is set ('$($env:PGSERVICE)'). Unset PGSERVICE so libpq cannot redirect to another server."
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
      WHERE m.item_id IS NULL) AS orphan_fk_count,
    (SELECT md5(string_agg(t::text, '|' ORDER BY item_id)) FROM practice_menu_items t) AS menu_items_md5,
    (SELECT md5(string_agg(t::text, '|' ORDER BY order_id)) FROM practice_orders t) AS orders_md5;
"@
    $raw = Invoke-Checked -FilePath $psql -Arguments @(
        "-U", $UserName, "-h", $HostName, "-p", $Port.ToString(),
        "-d", $DatabaseName, "-v", "ON_ERROR_STOP=1",
        "-t", "-A", "-F", "|", "-c", $query
    ) -StepLabel "Verify counts, FK orphans, and whole-table MD5 hashes in '$DatabaseName'"

    $line = ($raw | Where-Object { $_ -is [string] -and $_.Trim() -ne "" } | Select-Object -Last 1).Trim()
    $parts = $line -split '\|'
    if ($parts.Count -ne 6) {
        throw "Unexpected verification output from '$DatabaseName': '$line'"
    }
    return [PSCustomObject]@{
        Database      = $DatabaseName
        MenuItems     = [int]$parts[0]
        Orders        = [int]$parts[1]
        OrderTotalPhp = [decimal]$parts[2]
        OrphanFkRows  = [int]$parts[3]
        MenuItemsMd5  = $parts[4]
        OrdersMd5     = $parts[5]
    }
}

function Get-ConstraintDefinitions {
    param([string]$DatabaseName)
    $query = @"
SELECT conname, pg_get_constraintdef(oid)
FROM pg_constraint
WHERE conrelid IN ('practice_orders'::regclass, 'practice_menu_items'::regclass)
ORDER BY 1;
"@
    $raw = Invoke-Checked -FilePath $psql -Arguments @(
        "-U", $UserName, "-h", $HostName, "-p", $Port.ToString(),
        "-d", $DatabaseName, "-v", "ON_ERROR_STOP=1",
        "-t", "-A", "-F", "|", "-c", $query
    ) -StepLabel "Inspect pg_constraint definitions in '$DatabaseName'"

    $constraints = @()
    foreach ($entry in ($raw | Where-Object { $_ -is [string] -and $_.Trim() -ne "" })) {
        $p = $entry.Trim() -split '\|', 2
        if ($p.Count -eq 2) {
            $constraints += [PSCustomObject]@{
                ConstraintName = $p[0]
                Definition     = $p[1]
                RawLine        = $entry.Trim()
            }
        }
    }
    return $constraints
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

    # --- Guardrail 4: Refuse to run on an active logical replica unless -AllowOnReplica is passed ---
    $subOut = Invoke-Checked -FilePath $psql -Arguments @(
        "-U", $UserName, "-h", $HostName, "-p", $Port.ToString(),
        "-d", "postgres", "-v", "ON_ERROR_STOP=1", "-t", "-A",
        "-c", "SELECT COUNT(*) FROM pg_subscription;"
    ) -StepLabel "Check pg_subscription (active replica guard)"
    $subCount = [int](($subOut | Where-Object { $_ -is [string] -and $_.Trim() -ne "" } | Select-Object -Last 1).Trim())
    if ($subCount -gt 0 -and -not $AllowOnReplica) {
        throw "Safety guard: Found $subCount row(s) in pg_subscription. Refusing to run on an active logical replica unless -AllowOnReplica is passed."
    }

    if ($Cleanup) {
        Write-Host "`nCleaning up disposable practice databases and temporary dump files..." -ForegroundColor Yellow
        foreach ($db in $targetDbs) {
            Invoke-Checked -FilePath $psql -Arguments @(
                "-U", $UserName, "-h", $HostName, "-p", $Port.ToString(),
                "-d", "postgres", "-v", "ON_ERROR_STOP=1",
                "-c", "DROP DATABASE IF EXISTS `"$db`" WITH (FORCE);"
            ) -StepLabel "Drop practice database '$db' (if exists)" | Out-Null
        }

        foreach ($dumpName in @("rei_practice.dump", "rei_practice.sql")) {
            $dumpPath = Join-Path $resolvedOutputParent $dumpName
            if (Test-Path -LiteralPath $dumpPath -PathType Leaf) {
                Remove-Item -LiteralPath $dumpPath -Force
                Write-Host "Removed dump file: $dumpPath" -ForegroundColor Green
            }
        }
        if (Test-Path -LiteralPath $resolvedOutputParent -PathType Container) {
            $remainingItems = @(Get-ChildItem -LiteralPath $resolvedOutputParent -Force)
            if ($remainingItems.Count -eq 0) {
                Remove-Item -LiteralPath $resolvedOutputParent
                Write-Host "Removed empty dump folder: $resolvedOutputParent" -ForegroundColor Green
            } else {
                Write-Host "Kept folder '$resolvedOutputParent' because it still contains $($remainingItems.Count) other item(s)." -ForegroundColor Yellow
            }
        }
        Write-Host "Cleanup complete." -ForegroundColor Green
        return
    }

    # --- Guardrail 5: Refuse to drop existing rei_backup_practice_* DBs without -Reset ---
    $existingOut = Invoke-Checked -FilePath $psql -Arguments @(
        "-U", $UserName, "-h", $HostName, "-p", $Port.ToString(),
        "-d", "postgres", "-v", "ON_ERROR_STOP=1", "-t", "-A",
        "-c", "SELECT datname FROM pg_database WHERE datname LIKE 'rei\_backup\_practice\_%' ESCAPE '\' ORDER BY datname;"
    ) -StepLabel "Check for existing rei_backup_practice_* databases"
    $existingDbs = @($existingOut | Where-Object { $_ -is [string] -and $_.Trim() -ne "" } | ForEach-Object { $_.Trim() })

    if ($existingDbs.Count -gt 0 -and -not $Reset) {
        $existingList = $existingDbs -join ", "
        throw "Safety guard: Practice database(s) already exist ($existingList). Stopped without dropping anything. Re-run with -Reset to drop and recreate them, or run with -Cleanup first."
    }

    # Prepare temp dump directory outside Git
    New-Item -ItemType Directory -Path $resolvedOutputParent -Force | Out-Null
    $customDumpFile = Join-Path $resolvedOutputParent "rei_practice.dump"
    $plainSqlFile   = Join-Path $resolvedOutputParent "rei_practice.sql"

    # 1. Create (or reset, if -Reset passed) disposable practice databases
    foreach ($db in $targetDbs) {
        if ($Reset) {
            Invoke-Checked -FilePath $psql -Arguments @(
                "-U", $UserName, "-h", $HostName, "-p", $Port.ToString(),
                "-d", "postgres", "-v", "ON_ERROR_STOP=1",
                "-c", "DROP DATABASE IF EXISTS `"$db`" WITH (FORCE);"
            ) -StepLabel "Drop existing '$db' (-Reset)" | Out-Null
        }

        $createSql = if ($db -eq $SourceDb) {
            "CREATE DATABASE `"$db`";"
        } else {
            "CREATE DATABASE `"$db`" TEMPLATE template0;"
        }
        $createLabel = if ($db -eq $SourceDb) {
            "Create clean '$db'"
        } else {
            "Create clean restore DB '$db' (TEMPLATE template0)"
        }

        Invoke-Checked -FilePath $psql -Arguments @(
            "-U", $UserName, "-h", $HostName, "-p", $Port.ToString(),
            "-d", "postgres", "-v", "ON_ERROR_STOP=1",
            "-c", $createSql
        ) -StepLabel $createLabel | Out-Null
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

    # 4. Restore atomically into two separate clean databases
    Invoke-Checked -FilePath $pgRestore -Arguments @(
        "-U", $UserName, "-h", $HostName, "-p", $Port.ToString(),
        "-d", $CustomRestoreDb, "--exit-on-error", "--single-transaction",
        "--no-owner", "--no-privileges", $customDumpFile
    ) -StepLabel "Restore custom archive atomically with pg_restore -> '$CustomRestoreDb'" | Out-Null

    Invoke-Checked -FilePath $psql -Arguments @(
        "-U", $UserName, "-h", $HostName, "-p", $Port.ToString(),
        "-d", $SqlRestoreDb, "-v", "ON_ERROR_STOP=1", "--single-transaction",
        "-f", $plainSqlFile
    ) -StepLabel "Restore plain SQL atomically with psql --single-transaction -> '$SqlRestoreDb'" | Out-Null

    # 5. Compare row counts, monetary sums, FK orphans, whole-table MD5 hashes, pg_constraint definitions, and representative rows
    $srcSnap    = Get-VerificationSnapshot -DatabaseName $SourceDb
    $customSnap = Get-VerificationSnapshot -DatabaseName $CustomRestoreDb
    $sqlSnap    = Get-VerificationSnapshot -DatabaseName $SqlRestoreDb

    $srcConstraints    = Get-ConstraintDefinitions -DatabaseName $SourceDb
    $customConstraints = Get-ConstraintDefinitions -DatabaseName $CustomRestoreDb
    $sqlConstraints    = Get-ConstraintDefinitions -DatabaseName $SqlRestoreDb

    $srcRows    = Get-RepresentativeRows -DatabaseName $SourceDb
    $customRows = Get-RepresentativeRows -DatabaseName $CustomRestoreDb
    $sqlRows    = Get-RepresentativeRows -DatabaseName $SqlRestoreDb

    $results = @($srcSnap, $customSnap, $sqlSnap)
    Write-Host "`n=== Row Count & Integrity Summary ===" -ForegroundColor Cyan
    $results | Select-Object Database, MenuItems, Orders, OrderTotalPhp, OrphanFkRows | Format-Table -AutoSize

    Write-Host "=== Whole-Table MD5 Hashes (All Columns) ===" -ForegroundColor Cyan
    $results | Select-Object Database, MenuItemsMd5, OrdersMd5 | Format-Table -AutoSize

    Write-Host "=== Verified Table Constraints (pg_constraint, $($srcConstraints.Count) total) ===" -ForegroundColor Cyan
    $srcConstraints | Select-Object ConstraintName, Definition | Format-Table -AutoSize -Wrap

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

    $srcConKey    = ($srcConstraints    | ForEach-Object { $_.RawLine }) -join "`n"
    $customConKey = ($customConstraints | ForEach-Object { $_.RawLine }) -join "`n"
    $sqlConKey    = ($sqlConstraints    | ForEach-Object { $_.RawLine }) -join "`n"
    $constraintsExactMatch = (
        $srcConstraints.Count -gt 0 -and
        $srcConKey -eq $customConKey -and
        $srcConKey -eq $sqlConKey
    )

    $hashesExactMatch = (
        -not [string]::IsNullOrWhiteSpace($srcSnap.MenuItemsMd5) -and
        -not [string]::IsNullOrWhiteSpace($srcSnap.OrdersMd5) -and
        $srcSnap.MenuItemsMd5 -eq $customSnap.MenuItemsMd5 -and
        $srcSnap.OrdersMd5    -eq $customSnap.OrdersMd5 -and
        $srcSnap.MenuItemsMd5 -eq $sqlSnap.MenuItemsMd5 -and
        $srcSnap.OrdersMd5    -eq $sqlSnap.OrdersMd5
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
        $rowsExactMatch -and
        $constraintsExactMatch -and
        $hashesExactMatch
    )

    if (-not $allMatch) {
        throw "VERIFICATION FAILED: Restored database counts, totals, FK checks, pg_constraint definitions, whole-table MD5 hashes, or representative rows do not match source."
    }

    Write-Host "PASS: Both pg_restore (-Fc) and psql (-Fp) restores match source counts, totals, pg_constraint definitions ($($srcConstraints.Count)), whole-table MD5 hashes, and representative rows." -ForegroundColor Green
    Write-Host "Reminder: Never copy backup dumps into the Git repository. Run with -Cleanup when finished." -ForegroundColor Yellow
} finally {
    if (-not $passwordWasPreSet) {
        Remove-Item Env:PGPASSWORD -ErrorAction SilentlyContinue
    }
}
