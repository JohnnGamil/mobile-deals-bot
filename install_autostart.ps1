# Makes the price bot start hidden every time you log in to Windows, and starts it now.
# Undo: delete "PriceBot.vbs" from the Startup folder (Win+R -> shell:startup).
$botDir   = 'C:\Users\a\pricebot'
$pythonw  = 'C:\venvs\pricebot\Scripts\pythonw.exe'
$startup  = [Environment]::GetFolderPath('Startup')
$vbs      = Join-Path $startup 'PriceBot.vbs'

$line = 'CreateObject("WScript.Shell").Run """' + $pythonw + '"" ""' + $botDir + '\supervisor.pyw""", 0, False'
Set-Content -Path $vbs -Value $line -Encoding ASCII
Write-Host "Autostart installed: $vbs"

Start-Process -FilePath $pythonw -ArgumentList ('"' + $botDir + '\supervisor.pyw"') -WorkingDirectory $botDir -WindowStyle Hidden
Write-Host 'Bot started in the background. Log: C:\Users\a\pricebot\bot.log'
