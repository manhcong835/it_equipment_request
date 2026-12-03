param([switch]$SkipTests)
$ErrorActionPreference = 'Stop'
$workspace = (Resolve-Path (Join-Path $PSScriptRoot '..\..\..')).Path
Push-Location -LiteralPath $workspace
try {
    $existing = docker exec odoo19-db psql -U odoo -d postgres -Atc "SELECT datname FROM pg_database WHERE datname='equipment_demo'"
    if ($LASTEXITCODE -ne 0) { throw 'Cannot access PostgreSQL. Start Docker Compose first.' }
    $operation = '-u'
    if (-not $existing) {
        docker exec odoo19-db createdb -U odoo equipment_demo
        if ($LASTEXITCODE -ne 0) { throw 'Cannot create equipment_demo.' }
        $operation = '-i'
    }
    $odooArgs = @('exec', 'odoo19', 'odoo', '-d', 'equipment_demo', '--db_host=db', '--db_user=odoo', '--db_password=odoo',
        '--addons-path=/usr/lib/python3/dist-packages/odoo/addons,/mnt/extra-addons', $operation, 'it_equipment_request',
        '--without-demo=all', '--stop-after-init', '--max-cron-threads=0', '--http-port=8071', '--gevent-port=8074', '--http-interface=127.0.0.1')
    if (-not $SkipTests) { $odooArgs += @('--test-enable', '--test-tags', '/it_equipment_request') }
    else { $odooArgs += '--no-http' }
    & docker @odooArgs
    if ($LASTEXITCODE -ne 0) { throw 'Addon installation or tests failed; demo seed was not run.' }
    "exec(open('/mnt/extra-addons/it_equipment_request/tools/seed_demo.py', encoding='utf-8').read())" |
        docker exec -i odoo19 odoo shell -d equipment_demo --db_host=db --db_user=odoo --db_password=odoo --no-http --max-cron-threads=0
    if ($LASTEXITCODE -ne 0) { throw 'Demo seed failed.' }
    docker restart odoo19
    if ($LASTEXITCODE -ne 0) { throw 'Could not restart Odoo.' }
    Write-Host 'Demo ready: http://localhost:8069/web/login?db=equipment_demo'
    Write-Host 'Local accounts: addons/it_equipment_request/tools/demo-access.local.json'
} finally {
    Pop-Location
}
