# Corre el resumen diario de gastos y lo manda por Telegram.
#
# Es idempotente por dia: si ya hubo una corrida exitosa hoy, sale sin hacer nada.
# Eso permite colgarlo de varios disparadores (9am + cambio de fuente de energia)
# sin mandar mensajes duplicados.

$ErrorActionPreference = 'Continue'

$root     = Split-Path -Parent $MyInvocation.MyCommand.Definition
$log      = Join-Path $root 'daily.log'
$marker   = Join-Path $root '.last_success'
$notified = Join-Path $root '.last_failure_notice'
$today    = Get-Date -Format 'yyyy-MM-dd'
$stamp    = Get-Date -Format 'yyyy-MM-dd HH:mm:ss'

if (Test-Path $marker) {
    $last = (Get-Content $marker -Raw).Trim()
    if ($last -eq $today) {
        Add-Content -Path $log -Value "==== $stamp ==== ya hubo corrida exitosa hoy ($today); no hago nada." -Encoding utf8
        exit 0
    }
}

Add-Content -Path $log -Value "==== $stamp ====" -Encoding utf8
Set-Location $root

& (Join-Path $root '.venv\Scripts\gastos-daily-run.exe') --no-headless --channel telegram 2>&1 |
    ForEach-Object { $_.ToString() } |
    Add-Content -Path $log -Encoding utf8

$code = $LASTEXITCODE
Add-Content -Path $log -Value "---- exit code: $code ----" -Encoding utf8

# Solo marcamos el dia como hecho si el envio salio bien; si fallo, el proximo
# disparador (enchufar la maquina, por ejemplo) vuelve a intentar.
if ($code -eq 0) {
    Set-Content -Path $marker -Value $today -Encoding ascii
    exit 0
}

# Fallo: avisamos por Telegram una sola vez al dia. Sin esto una corrida rota pasa
# desapercibida hasta que uno nota que no llego el resumen.
$alreadyNotified = $false
if (Test-Path $notified) {
    if ((Get-Content $notified -Raw).Trim() -eq $today) { $alreadyNotified = $true }
}

if (-not $alreadyNotified) {
    # El motivo real esta en las ultimas lineas utiles del log. Descartamos el ruido
    # de trackers que el scraper igual loguea y las lineas de bookkeeping del propio
    # script (==== stamp ====, ---- exit code ----), que si no se comen los 3 slots.
    $noise  = 'we-stats\.com|googlesyndication|^\s*payload:|^>>> |^<<< |^==== |^---- '
    $reason = (Get-Content $log -Tail 400 -Encoding utf8 |
        Where-Object { $_ -notmatch $noise -and $_.Trim() -ne '' } |
        Select-Object -Last 3) -join ' / '

    $text = "GastosApp: la corrida de $stamp fallo (exit $code) y no se envio el resumen.`n`n$reason`n`nReintenta en el proximo inicio de sesion. Log: daily.log"

    # Via archivo y no --text: PowerShell parte un argumento con saltos de linea en
    # varios args y el envio muere con "unrecognized arguments".
    $textFile = Join-Path $env:TEMP 'gastos_app_failure_notice.txt'
    Set-Content -Path $textFile -Value $text -Encoding utf8

    & (Join-Path $root '.venv\Scripts\gastos-notify-send.exe') --channel telegram --text-file $textFile 2>&1 |
        ForEach-Object { $_.ToString() } |
        Add-Content -Path $log -Encoding utf8
    $sendCode = $LASTEXITCODE
    Remove-Item $textFile -Force -ErrorAction SilentlyContinue

    if ($sendCode -eq 0) {
        Set-Content -Path $notified -Value $today -Encoding ascii
        Add-Content -Path $log -Value "---- aviso de falla enviado ----" -Encoding utf8
    } else {
        Add-Content -Path $log -Value "---- no pude enviar el aviso de falla ----" -Encoding utf8
    }
}

exit $code
