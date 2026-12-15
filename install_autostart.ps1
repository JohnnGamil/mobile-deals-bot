# Makes the price bot start hidden every time you log in to Windows, and starts it now.
# Works from wherever this folder is (the venv is expected in .\venv).
# Undo: delete "PriceBot.vbs" from the Startup folder (Win+R -> shell:startup).
$botDir   = $PSScriptRoot
$pythonw  = Join-Path $botDir 'venv\Scripts\pythonw.exe'
if (-not (Test-Path $pythonw)) { throw "No venv in $botDir\venv: run start.bat once first" }
$startup  = [Environment]::GetFolderPath('Startup')
$vbs      = Join-Path $startup 'PriceBot.vbs'

$line = 'CreateObject("WScript.Shell").Run """' + $pythonw + '"" ""' + $botDir + '\supervisor.pyw""", 0, False'
Set-Content -Path $vbs -Value $line -Encoding ASCII
Write-Host "Autostart installed: $vbs"

Start-Process -FilePath $pythonw -ArgumentList ('"' + $botDir + '\supervisor.pyw"') -WorkingDirectory $botDir -WindowStyle Hidden
Write-Host "Bot started in the background. Log: $botDir\bot.log"
