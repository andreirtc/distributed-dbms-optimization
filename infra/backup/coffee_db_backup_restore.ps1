<#
.SYNOPSIS
  Gate 3 step 6 / Gate 5 step 3 (Rei, Windows 4): back up the real coffee_db with pg_dump -Fc, restore it
  into a scratch database with pg_restore, and prove the copy is identical. Prints the timings for the video.

.DESCRIPTION
  Steps (each prints OK or stops with the reason):
    1. Pre-flight: tools are PostgreSQL 18, source is 18.x and reachable, scratch name is coffee_db_restore_*,
       scratch database is on THIS laptop, output folder is outside Git, enough free disk.
    2. Fingerprint the source (coffee_db_fingerprint.sql: rows, whole-table content hash, index and constraint
       definitions, sequences, alembic revision). Read-only.
    3. pg_dump -Fc of the source to the output folder (timed). pg_dump reads one consistent snapshot and
       does not block normal reads or writes.
    4. Fingerprint the source again. If it changed, someone wrote during the dump (expected on a live primary):
       the script says so and only checks integrity and schema, not exact rows.
    5. Create the scratch database (TEMPLATE template0) and pg_restore -j N into it (timed).
       --no-owner --no-privileges: Replica B has no coffee_app / replicator roles, so objects are owned by postgres.
       --no-publications --no-subscriptions: a restored copy must never publish or subscribe to anything.
    6. Fingerprint the scratch copy, compare line by line with the source, run schema/scripts/verify_integrity.sql.
    7. Print a summary (sizes, dump time, restore time, PASS/FAIL) and save it as a .txt next to the dump.

  The ONLY database this script ever drops or creates is the scratch database, whose name must match
  coffee_db_restore_[a-z0-9_]+ and which must be on localhost. It refuses to drop it unless -Reset is passed.
  Everything it does to the source (-SourceHost) is read-only.

  Passwords are asked for with hidden input, or read from COFFEE_BACKUP_SOURCE_PASSWORD /
  COFFEE_BACKUP_LOCAL_PASSWORD. They go through the PGPASSWORD environment variable of this process only.
  The dump contains password hashes and session tokens: keep it out of Git and off shared drives.

.EXAMPLE
  # Recommended for Gate 3 step 6: Michell runs this ON the primary (Windows 3), source = local coffee_db
  .\infra\backup\coffee_db_backup_restore.ps1 -Jobs 4

.EXAMPLE
  # Rei on Windows 4: dump the primary over the LAN (needs pg_hba to allow postgres from Rei's IP), restore locally
  .\infra\backup\coffee_db_backup_restore.ps1 -SourceHost <MICHELL_LAN_IP> -Jobs 4

.EXAMPLE
  # Rei on Windows 4: dump her own Replica B copy (6 replicated tables; user_sessions stays empty on a replica)
  .\infra\backup\coffee_db_backup_restore.ps1 -Jobs 4

.EXAMPLE
  # Restore an existing dump only (no pg_dump), e.g. the file Michell copied over on a USB stick
  .\infra\backup\coffee_db_backup_restore.ps1 -DumpFile D:\coffee_db_20261219.dump -Reset
#>
[CmdletBinding()]
param(
    [string]$SourceHost = '127.0.0.1',
    [int]$SourcePort = 5432,
    [string]$SourceDb = 'coffee_db',
    [string]$SourceUser = 'postgres',
    [int]$LocalPort = 5432,
    [string]$LocalUser = 'postgres',
    [string]$RestoreDb = 'coffee_db_restore_check',
    [string]$OutputDir = '',
    [string]$DumpFile = '',
    [int]$Jobs = 4,
    [string]$PgBin = 'C:\Program Files\PostgreSQL\18\bin',
    [switch]$Reset,
    [switch]$KeepRestore,
    [switch]$DryRun
)

$ErrorActionPreference = 'Stop'
$LocalHost = '127.0.0.1'
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '../..')).Path
$FingerprintSql = Join-Path $PSScriptRoot 'coffee_db_fingerprint.sql'
$IntegritySql = Join-Path $RepoRoot 'schema/scripts/verify_integrity.sql'
$exe = if ($IsWindows -or $env:OS -eq 'Windows_NT') { '.exe' } else { '' }
$Psql = Join-Path $PgBin "psql$exe"
$PgDump = Join-Path $PgBin "pg_dump$exe"
$PgRestore = Join-Path $PgBin "pg_restore$exe"

function Step($n, $text) { Write-Host ""; Write-Host "== Step ${n}: $text" -ForegroundColor Cyan }
function Ok($text) { Write-Host "OK  $text" -ForegroundColor Green }
function Warn($text) { Write-Host "WARN $text" -ForegroundColor Yellow }
function Fail($text) { throw "STOP: $text" }
function Get-PlainSecret([string]$EnvName, [string]$Prompt) {
    $fromEnv = [Environment]::GetEnvironmentVariable($EnvName)
    if ($fromEnv) { return $fromEnv }
    $secure = Read-Host -Prompt $Prompt -AsSecureString
    return [System.Net.NetworkCredential]::new('', $secure).Password
}
function Format-Size([double]$bytes) {
    if ($bytes -ge 1GB) { return '{0:N2} GB' -f ($bytes / 1GB) }
    return '{0:N1} MB' -f ($bytes / 1MB)
}
function Format-Time([TimeSpan]$t) { return '{0:N1} s ({1:mm\:ss})' -f $t.TotalSeconds, $t }

# Run a native tool and capture stdout+stderr. ErrorActionPreference is relaxed inside this function only:
# Windows PowerShell 5.1 turns any stderr line (even a NOTICE) into a terminating error under 'Stop'.
function Invoke-Native([string]$Exe, [string[]]$ToolArgs) {
    $ErrorActionPreference = 'Continue'
    $out = & $Exe @ToolArgs 2>&1 | ForEach-Object { "$_" }
    return [pscustomobject]@{ Out = @($out); Code = $LASTEXITCODE }
}

# --- connection helpers: 'source' = database being backed up, 'local' = this laptop (scratch restore) ---
$script:Secrets = @{}
function Use-Conn([string]$which) {
    $env:PGPASSWORD = $script:Secrets[$which]
    if ($which -eq 'source') { return @('-h', $SourceHost, '-p', "$SourcePort", '-U', $SourceUser) }
    return @('-h', $LocalHost, '-p', "$LocalPort", '-U', $LocalUser)
}
function Invoke-Psql([string]$which, [string]$db, [string[]]$PsqlArgs) {
    $conn = Use-Conn $which
    $r = Invoke-Native $Psql (@($conn) + @('-d', $db, '-X', '-q', '-v', 'ON_ERROR_STOP=1') + @($PsqlArgs))
    if ($r.Code -ne 0) { Fail ("psql ($which/$db) failed:`n" + ($r.Out -join "`n")) }
    return $r.Out
}
function Get-Scalar([string]$which, [string]$db, [string]$sql) {
    return ((Invoke-Psql $which $db @('-Atc', $sql)) -join '').Trim()
}
function Get-Fingerprint([string]$which, [string]$db) {
    $lines = @(Invoke-Psql $which $db @('-At', '-F', '|', '-f', $FingerprintSql))
    return , @($lines | Where-Object { $_ -match '^[a-z]+\|' })
}

# ------------------------------------------------------------------------------------------------
foreach ($f in @($Psql, $PgDump, $PgRestore, $FingerprintSql, $IntegritySql)) {
    if (-not (Test-Path $f)) { Fail "missing $f (use -PgBin for the PostgreSQL bin folder)" }
}
foreach ($v in 'PGHOSTADDR', 'PGSERVICE', 'PGSERVICEFILE') {
    if ([Environment]::GetEnvironmentVariable($v)) { Fail "environment variable $v is set; it can silently redirect connections. Remove it first." }
}
if ($RestoreDb -cnotmatch '^coffee_db_restore_[a-z0-9_]+$') { Fail "-RestoreDb '$RestoreDb' must match coffee_db_restore_[a-z0-9_]+ (lowercase). This guard stops the script from ever dropping a real database." }
if ($RestoreDb -ceq $SourceDb) { Fail '-RestoreDb must differ from -SourceDb' }
if ($Jobs -lt 1 -or $Jobs -gt 16) { Fail '-Jobs must be between 1 and 16' }

$stamp = Get-Date -Format 'yyyyMMdd_HHmmss'
if ($DumpFile) {
    if (-not (Test-Path $DumpFile -PathType Leaf)) { Fail "-DumpFile $DumpFile not found" }
    $DumpFile = (Resolve-Path $DumpFile).Path
    $OutputDir = Split-Path $DumpFile -Parent
}
else {
    if (-not $OutputDir) { $OutputDir = Join-Path ([System.IO.Path]::GetTempPath()) 'coffee_db_backups' }
    $OutputDir = [System.IO.Path]::GetFullPath($OutputDir)
    $DumpFile = Join-Path $OutputDir "${SourceDb}_$stamp.dump"
}
$repoFull = [System.IO.Path]::GetFullPath($RepoRoot).TrimEnd('\', '/')
$outFull = [System.IO.Path]::GetFullPath($OutputDir).TrimEnd('\', '/')
if ($outFull -eq $repoFull -or $outFull.StartsWith($repoFull + [System.IO.Path]::DirectorySeparatorChar, [StringComparison]::OrdinalIgnoreCase) -or $outFull.StartsWith($repoFull + '/', [StringComparison]::OrdinalIgnoreCase)) {
    Fail "output folder $OutputDir is inside the Git repository. Dumps hold password hashes: use a folder outside the repo."
}
$ReportFile = Join-Path $OutputDir "coffee_db_backup_report_$stamp.txt"
$doDump = -not $PSBoundParameters.ContainsKey('DumpFile')

Write-Host "coffee_db backup/restore check"
Write-Host ("  source : {0}:{1}/{2} as {3}{4}" -f $SourceHost, $SourcePort, $SourceDb, $SourceUser, $(if ($doDump) { '' } else { ' (not dumped: -DumpFile given)' }))
Write-Host ("  dump   : {0}" -f $DumpFile)
Write-Host ("  restore: {0}:{1}/{2} with pg_restore -j {3}" -f $LocalHost, $LocalPort, $RestoreDb, $Jobs)
if ($DryRun) {
    Write-Host "DRY RUN. Would: check versions/disk/names, fingerprint source, pg_dump -Fc, fingerprint source again, CREATE DATABASE $RestoreDb TEMPLATE template0, pg_restore -j $Jobs --exit-on-error --no-owner --no-privileges --no-publications --no-subscriptions, compare fingerprints, run verify_integrity.sql, write $ReportFile."
    return
}

$sameServer = ($SourcePort -eq $LocalPort) -and ($SourceHost -in @('127.0.0.1', 'localhost', '::1'))
$script:Secrets['local'] = Get-PlainSecret 'COFFEE_BACKUP_LOCAL_PASSWORD' "Password of '$LocalUser' on THIS laptop"
if (-not $doDump -or ($sameServer -and $SourceUser -eq $LocalUser)) { $script:Secrets['source'] = $script:Secrets['local'] }
else { $script:Secrets['source'] = Get-PlainSecret 'COFFEE_BACKUP_SOURCE_PASSWORD' "Password of '$SourceUser' on $SourceHost" }

$result = 'FAIL'
$report = [System.Collections.Generic.List[string]]::new()
try {
    # ---------------------------------------------------------------------------------------------
    Step 1 'Pre-flight checks'
    $toolVer = ((Invoke-Native $PgRestore @('--version')).Out -join '')
    if ($toolVer -notmatch '\b18\.') { Fail "pg_restore is '$toolVer'; use the PostgreSQL 18 tools (-PgBin)" }
    $localVer = [int](Get-Scalar 'local' 'postgres' 'SHOW server_version_num')
    if ($localVer -lt 180000) { Fail "local server is $localVer, not PostgreSQL 18" }
    $restoreExists = Get-Scalar 'local' 'postgres' "SELECT count(*) FROM pg_database WHERE datname = '$RestoreDb'"
    if ($restoreExists -eq '1' -and -not $Reset) { Fail "scratch database $RestoreDb already exists. Re-run with -Reset to drop and recreate it (nothing else is ever dropped)." }
    $srcBytes = 0
    if ($doDump) {
        $srcVer = [int](Get-Scalar 'source' $SourceDb 'SHOW server_version_num')
        if ($srcVer -lt 180000) { Fail "source server is $srcVer, not PostgreSQL 18" }
        $srcBytes = [double](Get-Scalar 'source' $SourceDb 'SELECT pg_database_size(current_database())')
        $srcRole = Get-Scalar 'source' $SourceDb "SELECT CASE WHEN pg_is_in_recovery() THEN 'physical standby' WHEN EXISTS (SELECT 1 FROM pg_subscription s JOIN pg_database d ON d.oid = s.subdbid WHERE d.datname = current_database()) THEN 'logical replica' ELSE 'primary/standalone' END"
        Ok ("source is PostgreSQL {0}, {1}, database size {2}" -f $srcVer, $srcRole, (Format-Size $srcBytes))
        if ($srcRole -eq 'logical replica') { Warn 'source is a logical replica: user_sessions is not replicated, so this dump is a convenience copy. The authoritative backup is a dump of the primary.' }
        $null = New-Item -ItemType Directory -Force -Path $OutputDir
        $free = ([System.IO.DriveInfo]::new([System.IO.Path]::GetPathRoot($OutputDir))).AvailableFreeSpace
        if ($free -lt $srcBytes) { Fail ("only {0} free on the dump drive; need at least {1} (the database size) to be safe" -f (Format-Size $free), (Format-Size $srcBytes)) }
        Ok ("{0} free for the dump" -f (Format-Size $free))
    }
    Ok "local server PostgreSQL $localVer; scratch name $RestoreDb accepted; output folder outside Git"

    # ---------------------------------------------------------------------------------------------
    $fpBefore = $null; $sourceChanged = $false
    if ($doDump) {
        Step 2 'Fingerprint the source (read-only)'
        $fpBefore = Get-Fingerprint 'source' $SourceDb
        Ok ("{0} facts recorded" -f $fpBefore.Count)

        Step 3 "pg_dump -Fc $SourceDb -> $DumpFile"
        $conn = Use-Conn 'source'
        $sw = [Diagnostics.Stopwatch]::StartNew()
        $r = Invoke-Native $PgDump (@($conn) + @('-d', $SourceDb, '-Fc', '-f', $DumpFile))
        $sw.Stop()
        if ($r.Code -ne 0) { Remove-Item $DumpFile -ErrorAction SilentlyContinue; Fail ("pg_dump failed:`n" + ($r.Out -join "`n")) }
        $dumpTime = $sw.Elapsed
        Ok ("dump finished in {0}, file {1}" -f (Format-Time $dumpTime), (Format-Size (Get-Item $DumpFile).Length))

        Step 4 'Fingerprint the source again (did anyone write during the dump?)'
        $fpAfter = Get-Fingerprint 'source' $SourceDb
        $drift = @(Compare-Object $fpBefore $fpAfter)
        if ($drift.Count -gt 0) {
            $sourceChanged = $true
            Warn 'the source changed while the dump ran (live writes). The dump is still consistent (one snapshot), but exact row comparison is skipped; only schema and integrity are checked.'
        }
        else { Ok 'source unchanged during the dump: exact comparison possible' }
    }
    else {
        Step '2-4' 'Skipped (restoring an existing -DumpFile, nothing to compare against except integrity)'
        $dumpTime = $null
    }

    # ---------------------------------------------------------------------------------------------
    Step 5 "Restore into scratch database $RestoreDb (pg_restore -j $Jobs)"
    $r = Invoke-Native $PgRestore @('-l', $DumpFile)
    if ($r.Code -ne 0) { Fail ("dump file is not a readable custom-format archive:`n" + ($r.Out -join "`n")) }
    if ($restoreExists -eq '1') {
        Invoke-Psql 'local' 'postgres' @('-c', "DROP DATABASE $RestoreDb WITH (FORCE)") | Out-Null
        Ok "dropped old $RestoreDb (-Reset)"
    }
    Invoke-Psql 'local' 'postgres' @('-c', "CREATE DATABASE $RestoreDb TEMPLATE template0") | Out-Null
    $conn = Use-Conn 'local'
    $sw = [Diagnostics.Stopwatch]::StartNew()
    $r = Invoke-Native $PgRestore (@($conn) + @('-d', $RestoreDb, '-j', "$Jobs", '--exit-on-error', '--no-owner', '--no-privileges', '--no-publications', '--no-subscriptions', $DumpFile))
    $sw.Stop()
    if ($r.Code -ne 0) { Fail ("pg_restore failed (scratch database $RestoreDb left for inspection):`n" + ($r.Out -join "`n")) }
    $restoreTime = $sw.Elapsed
    Ok ("restore finished in {0}" -f (Format-Time $restoreTime))

    # ---------------------------------------------------------------------------------------------
    Step 6 'Compare the restored copy with the source and check integrity'
    $fpRestore = Get-Fingerprint 'local' $RestoreDb
    $checks = [System.Collections.Generic.List[object]]::new()
    if ($fpBefore) {
        $kinds = if ($sourceChanged) { @('alembic', 'constraints', 'indexes') } else { @('alembic', 'constraints', 'content', 'indexes', 'rows', 'sequence') }
        foreach ($k in $kinds) {
            $a = @($fpBefore | Where-Object { $_.StartsWith("$k|") })
            $b = @($fpRestore | Where-Object { $_.StartsWith("$k|") })
            if ($a.Count -eq 0 -and $b.Count -eq 0) { continue }
            $diff = @(Compare-Object $a $b)
            $checks.Add([pscustomobject]@{ Check = "same $k"; Result = $(if ($diff.Count -eq 0) { 'PASS' } else { 'FAIL' }); Detail = $(if ($diff.Count -eq 0) { "$($a.Count) line(s) match" } else { ($diff | ForEach-Object { "$($_.SideIndicator) $($_.InputObject)" }) -join '; ' }) })
        }
    }
    $integrity = @(Invoke-Psql 'local' $RestoreDb @('-At', '-F', '|', '-f', $IntegritySql))
    $integrityRows = @($integrity | Where-Object { $_ -match '\|' })
    $bad = @($integrityRows | Where-Object { ($_ -split '\|')[1].Trim() -ne '0' })
    if ($integrityRows.Count -ne 6) { $bad += "expected 6 check rows, got $($integrityRows.Count)" }
    $checks.Add([pscustomobject]@{ Check = 'verify_integrity.sql'; Result = $(if ($bad.Count -eq 0) { 'PASS' } else { 'FAIL' }); Detail = $(if ($bad.Count -eq 0) { 'all 6 checks 0 violations' } else { $bad -join '; ' }) })
    $noPubSub = Get-Scalar 'local' $RestoreDb "SELECT (SELECT count(*) FROM pg_publication) + (SELECT count(*) FROM pg_subscription s JOIN pg_database d ON d.oid = s.subdbid WHERE d.datname = current_database())"
    $checks.Add([pscustomobject]@{ Check = 'no publication/subscription in copy'; Result = $(if ($noPubSub -eq '0') { 'PASS' } else { 'FAIL' }); Detail = "$noPubSub found" })
    $checks | Format-Table -AutoSize -Wrap | Out-String -Width 200 | Write-Host

    $rows = @($fpRestore | Where-Object { $_.StartsWith('rows|') -and -not $_.StartsWith('rows|alembic_version|') } | ForEach-Object { $p = $_ -split '\|'; '{0,-16} {1,12:N0}' -f $p[1], [int64]$p[2] })
    $total = ($fpRestore | Where-Object { $_.StartsWith('rows|') -and -not $_.StartsWith('rows|alembic_version|') } | ForEach-Object { [int64](($_ -split '\|')[2]) } | Measure-Object -Sum).Sum
    $result = if (@($checks | Where-Object { $_.Result -ne 'PASS' }).Count -eq 0) { 'PASS' } else { 'FAIL' }

    # ---------------------------------------------------------------------------------------------
    Step 7 'Summary'
    $restoredBytes = [double](Get-Scalar 'local' 'postgres' "SELECT pg_database_size('$RestoreDb')")
    $report.Add("coffee_db backup/restore check  $((Get-Date).ToString('yyyy-MM-dd HH:mm:ss zzz'))  RESULT: $result")
    $report.Add("source           : ${SourceHost}:$SourcePort/$SourceDb$(if ($doDump) { " ($(Format-Size $srcBytes))" } else { ' (not dumped)' })")
    $report.Add("dump file        : $DumpFile ($(Format-Size (Get-Item $DumpFile).Length))")
    if ($dumpTime) { $report.Add("pg_dump -Fc time : $(Format-Time $dumpTime)") }
    $report.Add("pg_restore -j $Jobs  : $(Format-Time $restoreTime)")
    $report.Add("restored database: ${LocalHost}:$LocalPort/$RestoreDb ($(Format-Size $restoredBytes))")
    $report.Add("source changed during dump: $sourceChanged")
    $report.Add("row counts in the restored copy (total $('{0:N0}' -f $total)):")
    foreach ($r in $rows) { $report.Add("  $r") }
    $report.Add('checks:')
    foreach ($c in $checks) { $report.Add(("  {0,-4} {1} ({2})" -f $c.Result, $c.Check, $c.Detail)) }
    $report | ForEach-Object { Write-Host $_ }
    Set-Content -Path $ReportFile -Value $report -Encoding utf8
    Write-Host ""
    Write-Host "Report saved: $ReportFile" -ForegroundColor Green
    if ($result -ne 'PASS') { Fail 'one or more checks failed (see above). The scratch database is kept for inspection.' }

    if (-not $KeepRestore) {
        Invoke-Psql 'local' 'postgres' @('-c', "DROP DATABASE $RestoreDb WITH (FORCE)") | Out-Null
        Ok "scratch database $RestoreDb dropped (use -KeepRestore to keep it for a demo)"
    }
    if (-not $fpBefore) { $msg = 'PASS: the dump restores cleanly and the restored coffee_db passes every integrity check (no source to compare rows with).' }
    elseif ($sourceChanged) { $msg = 'PASS: the dump restores to a consistent coffee_db with the same schema, indexes and constraints (rows not compared: the source was being written to).' }
    else { $msg = 'PASS: the dump restores to an identical, consistent coffee_db (same rows, same content, same schema).' }
    Write-Host $msg -ForegroundColor Green
}
finally {
    foreach ($v in 'PGPASSWORD') { Remove-Item "Env:$v" -ErrorAction SilentlyContinue }
    $script:Secrets = @{}
}
