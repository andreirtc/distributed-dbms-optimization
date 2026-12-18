<#
.SYNOPSIS
  Gate 4 - Replica B (Windows 4, Rei): migrate this node and subscribe it to the primary's coffee_pub.

.DESCRIPTION
  Run from anywhere; the script finds the repo root itself. Needs Windows PowerShell 5.1 or PowerShell 7.
  Steps (each prints OK or stops with the reason):
    1. Check PostgreSQL 18 and that the local coffee_db has no rows yet in the 6 replicated tables.
    2. alembic upgrade head on THIS node (logical replication does not copy tables or indexes).
    3. setup_roles.sql -v node=replica, then verify_roles.sql (only coffee_readonly + jc_monitor exist here).
    4. Check this laptop can log in to the primary as `replicator` and that publication coffee_pub exists.
    5. CREATE SUBSCRIPTION sub_replica_b ... copy_data = true (the initial copy of all rows).
    6. Wait until all 6 tables are ready, then run verify_replica_b.sql.

  Passwords are never put on a command line or in a file: the script asks for them (hidden input), or
  reads REPLICA_B_POSTGRES_PASSWORD / REPLICA_B_REPLICATOR_PASSWORD from the environment for unattended runs.
  The replicator password does go into the CREATE SUBSCRIPTION statement (PostgreSQL requires it there);
  it is sent over stdin, not argv. Only superusers can read it back from pg_subscription.

  If the subscription already exists the script skips steps 1-5 and only waits and verifies, so it is safe to re-run.

.PARAMETER PrimaryHost
  LAN IP or name of Michell's primary (Windows 3). Required.

.PARAMETER DryRun
  Print what would run and change nothing.

.EXAMPLE
  .\infra\replication\replica-b\setup_replica_b.ps1 -PrimaryHost <MICHELL_LAN_IP>
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$PrimaryHost,
    [int]$PrimaryPort = 5432,
    [string]$Database = 'coffee_db',
    [string]$LocalHost = '127.0.0.1',
    [int]$LocalPort = 5432,
    [string]$LocalUser = 'postgres',
    [string]$ReplicatorUser = 'replicator',
    [string]$SubscriptionName = 'sub_replica_b',
    [string]$Publication = 'coffee_pub',
    [string]$PsqlPath = 'C:\Program Files\PostgreSQL\18\bin\psql.exe',
    [string]$AlembicPath = '',
    [int]$SyncTimeoutSeconds = 1800,
    [switch]$DryRun
)

$ErrorActionPreference = 'Stop'
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '../../..')).Path
if (-not $AlembicPath) { $AlembicPath = Join-Path $RepoRoot 'schema/.venv/Scripts/alembic.exe' }
$VerifySql = Join-Path $PSScriptRoot 'verify_replica_b.sql'
$SetupRoles = Join-Path $RepoRoot 'schema/scripts/setup_roles.sql'
$VerifyRoles = Join-Path $RepoRoot 'schema/scripts/verify_roles.sql'

function Step($n, $text) { Write-Host ""; Write-Host "== Step ${n}: $text" -ForegroundColor Cyan }
function Ok($text) { Write-Host "OK  $text" -ForegroundColor Green }
function Fail($text) { throw "STOP: $text" }

# Run a native tool and capture stdout+stderr as text. ErrorActionPreference is relaxed inside this function only:
# Windows PowerShell 5.1 turns any stderr line (alembic INFO, psql NOTICE) into a terminating error under 'Stop'.
function Invoke-Native([string]$Exe, [string[]]$ToolArgs, [string]$StdinText = $null) {
    $ErrorActionPreference = 'Continue'
    if ($null -ne $StdinText) { $out = $StdinText | & $Exe @ToolArgs 2>&1 | ForEach-Object { "$_" } }
    else { $out = & $Exe @ToolArgs 2>&1 | ForEach-Object { "$_" } }
    return [pscustomobject]@{ Out = @($out); Code = $LASTEXITCODE }
}

function Get-PlainSecret([string]$EnvName, [string]$Prompt) {
    $fromEnv = [Environment]::GetEnvironmentVariable($EnvName)
    if ($fromEnv) { return $fromEnv }
    $secure = Read-Host -Prompt $Prompt -AsSecureString
    return [System.Net.NetworkCredential]::new('', $secure).Password
}

# Run psql against THIS node as the local superuser. Password goes through PGPASSWORD (environment, not argv).
function Invoke-LocalPsql([string[]]$PsqlArgs, [string]$StdinSql = $null) {
    $base = @('-h', $LocalHost, '-p', "$LocalPort", '-U', $LocalUser, '-d', $Database, '-X', '-v', 'ON_ERROR_STOP=1')
    $r = Invoke-Native $PsqlPath (@($base) + @($PsqlArgs)) $StdinSql
    if ($r.Code -ne 0) { Fail ("psql failed:`n" + ($r.Out -join "`n")) }
    return $r.Out
}

if (-not (Test-Path $PsqlPath)) { Fail "psql not found at $PsqlPath (use -PsqlPath)" }
if (-not (Test-Path $AlembicPath)) { Fail "alembic not found at $AlembicPath (create schema\.venv first, see schema\README.md)" }
foreach ($f in @($VerifySql, $SetupRoles, $VerifyRoles)) { if (-not (Test-Path $f)) { Fail "missing file $f" } }
foreach ($v in 'PGHOSTADDR', 'PGSERVICE', 'PGSERVICEFILE') {
    if ([Environment]::GetEnvironmentVariable($v)) { Fail "environment variable $v is set; it can silently redirect psql/alembic to another server. Remove it first." }
}

Write-Host "Replica B setup: node $LocalHost`:$LocalPort/$Database -> primary $PrimaryHost`:$PrimaryPort (publication $Publication)"
if ($DryRun) {
    Write-Host "DRY RUN. Would: check PG18 + empty tables, alembic upgrade head, setup_roles(node=replica) + verify_roles, test login to primary as $ReplicatorUser, CREATE SUBSCRIPTION $SubscriptionName (copy_data = true), wait for 6/6 tables ready, run verify_replica_b.sql."
    return
}

$localPassword = Get-PlainSecret 'REPLICA_B_POSTGRES_PASSWORD' "Password of local '$LocalUser' on this laptop"
$env:PGPASSWORD = $localPassword
$savedUrls = @{}
Push-Location $RepoRoot
try {
    $exists = (Invoke-LocalPsql @('-Atc', "SELECT count(*) FROM pg_subscription WHERE subname = '$SubscriptionName'")) -join ''
    if ($exists.Trim() -eq '1') {
        Write-Host "Subscription $SubscriptionName already exists: skipping steps 1-5." -ForegroundColor Yellow
    }
    else {
        Step 1 'PostgreSQL version and empty target tables'
        $ver = ((Invoke-LocalPsql @('-Atc', 'SHOW server_version_num')) -join '').Trim()
        if ([int]$ver -lt 180000) { Fail "PostgreSQL $ver is not 18.x" }
        $tables = (Invoke-LocalPsql @('-Atc', "SELECT string_agg(relname, ',') FROM pg_class WHERE relkind = 'r' AND relnamespace = 'public'::regnamespace AND relname IN ('users','branches','products','branch_stock','pickup_orders','order_items')")) -join ''
        if ($tables.Trim()) {
            $rows = (Invoke-LocalPsql @('-Atc', "SELECT (SELECT count(*) FROM users) + (SELECT count(*) FROM branches) + (SELECT count(*) FROM products) + (SELECT count(*) FROM branch_stock) + (SELECT count(*) FROM pickup_orders) + (SELECT count(*) FROM order_items)")) -join ''
            if ([int64]$rows.Trim() -gt 0) { Fail "$Database on this laptop already has $($rows.Trim()) rows. The initial copy needs empty tables: recreate the database (DROP DATABASE $Database WITH (FORCE); CREATE DATABASE $Database;) and re-run." }
        }
        Ok "PostgreSQL $ver, replicated tables empty"

        Step 2 'alembic upgrade head on this node (Migration #2 included)'
        # schema/migrations/env.py prefers MIGRATION_DATABASE_URL, then DATABASE_URL, then PG* variables.
        # Clear the two URLs for this process so alembic can only reach THIS node (restored in finally).
        foreach ($v in 'MIGRATION_DATABASE_URL', 'DATABASE_URL') {
            $val = [Environment]::GetEnvironmentVariable($v)
            if ($val) { $savedUrls[$v] = $val; Remove-Item "Env:$v"; Write-Host "   ($v was set; ignored for this run so alembic targets $LocalHost`:$LocalPort/$Database)" -ForegroundColor Yellow }
        }
        $env:PGHOST = $LocalHost; $env:PGPORT = "$LocalPort"; $env:PGUSER = $LocalUser; $env:PGDATABASE = $Database
        $alembicIni = Join-Path $RepoRoot 'schema/alembic.ini'
        $r = Invoke-Native $AlembicPath @('-c', $alembicIni, 'upgrade', 'head')
        if ($r.Code -ne 0) { Fail ("alembic upgrade failed:`n" + ($r.Out -join "`n")) }
        $current = (Invoke-Native $AlembicPath @('-c', $alembicIni, 'current')).Out -join ' '
        if ($current -notmatch '20261218_0002') { Fail "alembic current is '$current', expected 20261218_0002 (head)" }
        Ok 'alembic at 20261218_0002 (head)'

        Step 3 'Replica roles (coffee_readonly + jc_monitor only)'
        Invoke-LocalPsql @('-q', '-v', 'node=replica', '-f', $SetupRoles) | Out-Null
        $rolesOut = Invoke-LocalPsql @('-v', 'node=replica', '-f', $VerifyRoles)
        if (-not (($rolesOut -join "`n") -match 'PASSED')) { Fail "verify_roles.sql did not report PASSED:`n$($rolesOut -join "`n")" }
        Ok 'roles created and verified. Set their passwords next (see README step 5), never in Git.'

        Step 4 "Reach the primary as $ReplicatorUser"
        $replPassword = Get-PlainSecret 'REPLICA_B_REPLICATOR_PASSWORD' "Password of '$ReplicatorUser' on the primary (ask Michell)"
        $env:PGPASSWORD = $replPassword
        $probe = Invoke-Native $PsqlPath @('-h', $PrimaryHost, '-p', "$PrimaryPort", '-U', $ReplicatorUser, '-d', $Database, '-X', '-Atc', "SELECT current_setting('wal_level') || ',' || (SELECT count(*) FROM pg_publication WHERE pubname = '$Publication')")
        $env:PGPASSWORD = $localPassword
        if ($probe.Code -ne 0) { Fail ("cannot log in to the primary (check IP, port, firewall, pg_hba.conf and the password):`n" + ($probe.Out -join "`n")) }
        $parts = ($probe.Out -join '').Trim().Split(',')
        if ($parts[0] -ne 'logical') { Fail "primary wal_level is '$($parts[0])', Michell must set wal_level = logical and restart" }
        if ($parts[1] -ne '1') { Fail "publication $Publication does not exist on the primary yet (Michell creates it)" }
        Ok "primary reachable, wal_level=logical, publication $Publication exists"

        Step 5 "CREATE SUBSCRIPTION $SubscriptionName (initial copy starts now)"
        $q = { param($v) "'" + (($v -replace '\\', '\\') -replace "'", "\'") + "'" }
        $conninfo = "host=$PrimaryHost port=$PrimaryPort dbname=$Database user=$ReplicatorUser password=" + (& $q $replPassword)
        $conninfoSql = $conninfo -replace "'", "''"
        $create = "CREATE SUBSCRIPTION $SubscriptionName CONNECTION '$conninfoSql' PUBLICATION $Publication WITH (copy_data = true, create_slot = true, slot_name = '$SubscriptionName');"
        Invoke-LocalPsql @('-q', '-f', '-') $create | Out-Null
        $replPassword = $null; $conninfo = $null; $conninfoSql = $null; $create = $null
        Ok "subscription $SubscriptionName created"
    }

    Step 6 'Wait for the initial copy (6/6 tables ready), then verify'
    $deadline = (Get-Date).AddSeconds($SyncTimeoutSeconds)
    do {
        $state = ((Invoke-LocalPsql @('-Atc', "SELECT count(*) FILTER (WHERE srsubstate = 'r') || '/' || count(*) FROM pg_subscription_rel r JOIN pg_subscription s ON s.oid = r.srsubid WHERE s.subname = '$SubscriptionName'")) -join '').Trim()
        Write-Host ("   tables ready: {0}   ({1})" -f $state, (Get-Date).ToString('HH:mm:ss'))
        if ($state -eq '6/6') { break }
        Start-Sleep -Seconds 10
    } while ((Get-Date) -lt $deadline)
    if ($state -ne '6/6') { Fail "initial copy not finished after $SyncTimeoutSeconds s (state $state). Check the PostgreSQL log and pg_stat_subscription; re-run to keep waiting." }
    Start-Sleep -Seconds 3
    $r = Invoke-Native $PsqlPath @('-h', $LocalHost, '-p', "$LocalPort", '-U', $LocalUser, '-d', $Database, '-X', '-v', 'ON_ERROR_STOP=1', '-f', $VerifySql)
    $r.Out | ForEach-Object { Write-Host $_ }
    if ($r.Code -ne 0) { Fail 'verify_replica_b.sql reported a failure (see above)' }
    Write-Host ""
    Write-Host "Replica B is ready. Next: ask Michell to run verify_primary_side.sql and compare row counts." -ForegroundColor Green
}
finally {
    Pop-Location
    foreach ($v in 'PGPASSWORD', 'PGHOST', 'PGPORT', 'PGUSER', 'PGDATABASE') { Remove-Item "Env:$v" -ErrorAction SilentlyContinue }
    foreach ($k in $savedUrls.Keys) { Set-Item "Env:$k" $savedUrls[$k] }
}
