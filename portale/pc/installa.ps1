# Mette "Portale Archivio360" sul desktop e fa partire il portale all'accesso a Windows. Per toglierli basta cancellare i due collegamenti.
$ErrorActionPreference = "Stop"
$cartella = Split-Path $PSScriptRoot
$s = New-Object -ComObject WScript.Shell
foreach ($x in @(@("Desktop", ""), @("Startup", "silenzioso"))) {
    $l = $s.CreateShortcut((Join-Path ([Environment]::GetFolderPath($x[0])) "Portale Archivio360.lnk"))
    $l.TargetPath = Join-Path $cartella "Avvia portale.cmd"
    $l.Arguments = $x[1]
    $l.WorkingDirectory = $cartella
    $l.WindowStyle = 7
    $l.IconLocation = (Join-Path $PSScriptRoot "portale-blu.ico") + ",0"
    $l.Save()
    Write-Output "Creato $($l.FullName)"
}
