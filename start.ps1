$ErrorActionPreference = "Stop"
Set-Location -Path $PSScriptRoot

# Libera a porta 8787 caso já exista uma instância anterior rodando em background
$existing = Get-NetTCPConnection -LocalPort 8787 -State Listen -ErrorAction SilentlyContinue
if ($existing) {
    foreach ($conn in $existing) {
        if ($conn.OwningProcess -gt 0) {
            Write-Host "Encerrando instância anterior na porta 8787 (PID $($conn.OwningProcess))..." -ForegroundColor DarkYellow
            Stop-Process -Id $conn.OwningProcess -Force -ErrorAction SilentlyContinue
        }
    }
    Start-Sleep -Milliseconds 600
}

Write-Host "----------------------------------------------------------" -ForegroundColor Gray
Write-Host " GCP Circuit Breaker" -ForegroundColor White
Write-Host "----------------------------------------------------------" -ForegroundColor Gray
Write-Host "Painel Web Local : http://127.0.0.1:8787" -ForegroundColor Cyan
Write-Host "Ollama Local     : http://127.0.0.1:11434 (gemma4:24b)" -ForegroundColor Green
Write-Host ""

Start-Job -ScriptBlock { Start-Sleep -Seconds 2; Start-Process "http://127.0.0.1:8787" } | Out-Null
python main.py
