# Select a user distribution without changing the Windows default.
[CmdletBinding()]
param(
    [string]$Distribution,
    [ValidateSet("setup", "doctor", "update", "import")]
    [string]$Action = "setup"
)
$ErrorActionPreference = "Stop"
if (-not (Get-Command wsl.exe -ErrorAction SilentlyContinue)) {
    throw "Bitte zuerst WSL 2 einrichten. Siehe docs/windows.md."
}

# WSL may emit UTF-16 even when the PowerShell pipeline expects single-byte text.
# Use exact names from the quiet list, independent of localized state labels.
function Get-JobraWslRows([string]$Format) {
    $lines = @(wsl.exe --list $Format)
    if ($LASTEXITCODE -ne 0) {
        throw "WSL konnte nicht abgefragt werden. Bitte wsl.exe --list --verbose prüfen."
    }
    foreach ($line in $lines) {
        $clean = ($line -replace '[\x00\uFEFF]', '').Trim()
        if ($clean) { $clean }
    }
}

$installed = @(Get-JobraWslRows '--quiet')
$desktop = ($installed -contains 'docker-desktop') -or (Get-Command docker.exe -ErrorAction SilentlyContinue)
if ($desktop) { Write-Host "Docker unter Windows erkannt. Die Verbindung wird im gewählten Linux geprüft." }
$users = @($installed | Where-Object { $_ -notmatch '^(docker-desktop|rancher-desktop)(-data)?$|^podman-machine-' })
if ($Distribution -and $users -notcontains $Distribution) {
    throw "Keine nutzbare WSL-Distribution mit dem Namen '$Distribution'. Bitte wsl.exe --list --verbose prüfen."
}
if (-not $users.Count) {
    if ($installed -contains 'docker-desktop') {
        Write-Host "docker-desktop gehört zu Docker Desktop. Dort werden keine Projekte installiert."
    }
    if ($Action -ne "setup") { throw "Keine persönliche WSL-Distribution gefunden." }
    Write-Host "Für den Projektordner brauchst du ein eigenes Linux mit WSL 2, zum Beispiel Ubuntu oder Debian."
    if ((Read-Host "Eine neue Distribution Ubuntu zusätzlich installieren? [j/N]") -notin 'j','ja') { exit 1 }
    Write-Host "In Ubuntu Benutzer und Passwort einrichten. Sobald die Linux-Eingabe erscheint, mit exit zurück zu PowerShell."
    wsl.exe --install --distribution Ubuntu
    if ($LASTEXITCODE -ne 0) { throw "WSL-Einrichtung prüfen. Siehe docs/windows.md." }
    if (@(Get-JobraWslRows '--quiet') -notcontains 'Ubuntu') {
        Write-Host "Nach dem Neustart .\setup.ps1 erneut starten."
        exit 0
    }
    $users = @('Ubuntu')
}

$details = @(Get-JobraWslRows '--verbose')
$eligible = @($users | Where-Object {
    $pattern = '^\*?\s*' + [regex]::Escape($_) + '\s+.+\s+2$'
    $details -match $pattern
})
if (-not $eligible.Count -or ($Distribution -and $eligible -notcontains $Distribution)) {
    throw "Die gewählte Distribution muss WSL 2 verwenden. Bitte wsl.exe --list --verbose prüfen."
}
if (-not $Distribution) {
    if ($eligible.Count -eq 1) {
        $Distribution = $eligible[0]
    } else {
        Write-Host "Welche WSL-Distribution soll Jobra AI-Dev verwenden?"
        for ($i = 0; $i -lt $eligible.Count; $i++) { Write-Host "$($i + 1)  $($eligible[$i])" }
        $number = 0
        $choice = Read-Host "Nummer eingeben oder mit Enter abbrechen"
        if (-not [int]::TryParse($choice, [ref]$number) -or $number -lt 1 -or $number -gt $eligible.Count) {
            throw "Keine Distribution ausgewählt."
        }
        $Distribution = $eligible[$number - 1]
    }
}
Write-Host "Verwende WSL 2 mit $Distribution."

# A working Docker CLI inside WSL needs no additional Windows installation.
if (-not $desktop -and $Action -eq "setup" -and (Get-Command winget.exe -ErrorAction SilentlyContinue)) {
    wsl.exe --distribution $Distribution --exec /bin/sh -c 'command -v docker >/dev/null || exit 42'
    if ($LASTEXITCODE -eq 42 -and (Read-Host "Kein Docker gefunden. Docker Desktop mit WinGet installieren? [j/N]") -in 'j','ja') {
        winget.exe install --exact --id Docker.DockerDesktop
        if ($LASTEXITCODE -ne 0) { throw "Docker Desktop konnte nicht installiert werden. Siehe docs/windows.md." }
        Write-Host "Docker Desktop starten, WSL Integration für $Distribution aktivieren und .\setup.ps1 erneut starten."
        exit 0
    }
}
wsl.exe --distribution $Distribution --cd "$PSScriptRoot" --exec /bin/bash scripts/setup-wsl.sh $Action
exit $LASTEXITCODE
