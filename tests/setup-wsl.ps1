# Simulate Windows command output. Never start WSL, Docker or an installer.
$ErrorActionPreference = 'Stop'
$entry = Join-Path $PSScriptRoot '../setup.ps1'

function wsl.exe {
    $global:LASTEXITCODE = 0
    switch ($args[0]) {
        '--list' {
            if ($case.Broken) { $global:LASTEXITCODE = 1; return }
            if ($args[1] -eq '--verbose') { "  NAME              STATE           VERSION" }
            foreach ($name in $case.Names) {
                if ($args[1] -eq '--quiet') { $line = $name }
                else {
                    $version = if ($name -eq 'Old') { 1 } else { 2 }
                    $marker = if ($name -eq 'docker-desktop') { '*' } else { ' ' }
                    $line = "$marker $name    Stopped         $version"
                }
                # Simulate WSL's null-padded text and blank lines on Windows.
                ($line.ToCharArray() -join [char]0)
                ''
            }
        }
        '--distribution' {
            if ($args[2] -eq '--exec' -and $args[3] -eq '/bin/sh') { return }
            if ($args[2] -ne '--cd' -or $args[6] -ne 'scripts/setup-wsl.sh') { throw 'wrong dispatch' }
            $case.Launch = "$($args[1])/$($args[7])"
        }
        '--install' {
            if ($case.Answer -ne 'j' -or $args[2] -ne 'Ubuntu') { throw 'unexpected installation' }
            $case.Names += 'Ubuntu'
            $case.Installs++
        }
        default { throw 'unexpected WSL command' }
    }
}
function winget.exe { throw 'unexpected WinGet call' }
function Read-Host($Prompt) {
    if (!$case.Answer) { throw "unexpected prompt ($Prompt)" }
    $case.Prompts++
    $case.Answer
}

function Test-JobraSelection($Names, $Expected, $Options = @{}, $Answer = '', $Failure = '', $Broken = $false) {
    $case = @{ Names = $Names; Answer = $Answer; Broken = $Broken; Prompts = 0; Installs = 0; Launch = '' }
    try {
        & $entry @Options
        if ($Failure) { throw 'expected rejection' }
    } catch {
        if (!$Failure -or $_.Exception.Message -notmatch $Failure) { throw }
    }
    if ($case.Launch -ne $Expected -or $case.Prompts -ne [int][bool]$Answer -or
        $case.Installs -ne [int]($Answer -eq 'j')) { throw "Wrong selection for $Names" }
}

Test-JobraSelection @('docker-desktop', 'Ubuntu') 'Ubuntu/setup'
Test-JobraSelection @('docker-desktop-data', 'docker-desktop', 'Ubuntu-24.04') 'Ubuntu-24.04/setup'
Test-JobraSelection @('Old', 'Debian') 'Debian/setup'
Test-JobraSelection @('Ubuntu', 'Debian') 'Debian/setup' -Answer '2'
Test-JobraSelection @('Ubuntu', 'Debian') 'Ubuntu/doctor' @{ Distribution = 'Ubuntu'; Action = 'doctor' }
Test-JobraSelection @('Debian') 'Debian/update' @{ Action = 'update' }
Test-JobraSelection @('Debian') '' @{ Distribution = 'Typo' } -Failure 'Keine nutzbare'
Test-JobraSelection @('docker-desktop') '' @{ Distribution = 'docker-desktop' } -Failure 'Keine nutzbare'
Test-JobraSelection @('Old') '' -Failure 'WSL 2'
Test-JobraSelection @('docker-desktop') '' @{ Action = 'doctor' } -Failure 'Keine pers'
Test-JobraSelection @('docker-desktop') '' -Answer 'n'
Test-JobraSelection @('docker-desktop') 'Ubuntu/setup' -Answer 'j'
Test-JobraSelection @() '' -Broken $true -Failure 'abgefragt'
Write-Host 'WSL selection tests passed'
# The final simulated failure leaves LASTEXITCODE at 1, which Actions would propagate.
exit 0
