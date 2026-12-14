$ErrorActionPreference = "SilentlyContinue"

$connections = Get-NetTCPConnection -LocalPort 8787 -State Listen
if (-not $connections) {
    Write-Host "Nenhuma instância do GCP Circuit Breaker está ativa na porta 8787." -ForegroundColor Gray
    exit 0
}

$pids = $connections | Select-Object -ExpandProperty OwningProcess -Unique | Where-Object { $_ -gt 0 }
foreach ($procId in $pids) {
    Write-Host "Encerrando GCP Circuit Breaker (PID $procId, porta 8787)..." -ForegroundColor Yellow
    Stop-Process -Id $procId -Force
}

Write-Host "Serviço parado com sucesso." -ForegroundColor Green
