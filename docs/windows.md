# Installation unter Windows

[Jobra AI-Dev](../README.md) · [Linux](installation.md) · [Hostinger](hostinger.md) · [Erste Schritte im Hub](../hub/README.md#erste-schritte)

Läuft der Hub schon auf einem Server, reichen [Tailscale für Windows](https://tailscale.com/docs/install/windows) und ein Browser. Für den Betrieb **auf deinem Windows-PC** brauchst du [Git für Windows](https://git-scm.com/downloads/win), eine eigene WSL-2-Distribution wie Ubuntu oder Debian und Docker mit Linux-Containern.

Du hast T3 Code bereits auf dem PC? [Verbinde die vorhandene App mit dem Server](t3-client.md). Für diesen Zugriff kannst du die lokale Installation überspringen.

> [!NOTE]
> Der vollständige Start auf einem Windows-PC mit Docker Desktop ist noch nicht praktisch verifiziert.

## In PowerShell starten

Öffne PowerShell in deinem Benutzerordner. Das Repository ist derzeit privat; zum Klonen und für Updates brauchst du einen berechtigten GitHub-Zugang, auch in der gewählten WSL-Distribution.

~~~powershell
git clone https://github.com/prodevcon/jobra-ai-dev-vps.git jobra-ai-dev
cd jobra-ai-dev
.\setup.ps1
~~~

1. **Linux wählen.** Das Skript erkennt vorhandene WSL-2-Distributionen. Bei mehreren wählst du eine per Nummer. Der WSL-Standard bleibt erhalten. Gibt es noch keine eigene Distribution, bietet der Assistent Ubuntu an. Nach dem Anlegen von Benutzer und Passwort verlässt du die Linux-Shell mit `exit`. Dann geht es in PowerShell weiter.
2. **Docker verbinden.** Starte Docker Desktop und aktiviere deine Distribution unter **Settings → Resources → WSL Integration**. Übernimm die Änderung und starte bei Bedarf `.\setup.ps1` erneut. Läuft in der gewählten Distribution bereits eine eigene lokale Docker Engine mit Compose, kannst du sie direkt verwenden.
3. **Projektordner, Beispiele und Zugriff wählen.** Übernimm `projekte` mit Enter oder wähle einen anderen gemeinsamen Bereich für Hub und T3. Für **1 · Nur dieser PC** brauchst du Docker Engine ab Version 28 und legst Benutzernamen (Vorgabe `aidev`) und Hub-Passwort fest. Für **2 · [Tailscale](installation.md#fernzugriff)** gibst du die Tailnet-Domain, deinen Tailscale-Login und nach der Bestätigung einen einmaligen Anmeldeschlüssel ein.
4. **Im Windows-Browser öffnen.** Verwende die ausgegebene Hub-Adresse. Lokal meldest du dich mit diesem Benutzernamen und Passwort an. Bei Tailscale verbindest du Windows mit dem Tailnet. Wähle im Hub **Gerät koppeln**. Die T3-Einrichtung öffnet sich lokal unter `t3.localhost` oder im Tailnet über HTTPS auf Port `8443`. Wähle dort deinen Anbieter und folge der Anmeldung.

Der PC muss während der Arbeit wach bleiben und Docker Desktop weiterlaufen.

**Warum fragt der Assistent trotz Docker Desktop nach einem Linux?** Die Distribution [`docker-desktop`](https://docs.docker.com/desktop/features/wsl/) ist die interne Umgebung von Docker. Der Assistent legt die Projekte in deiner eigenen Distribution ab. Zeigt `wsl.exe --list --verbose` nur `docker-desktop` und `Ubuntu`, verwendet er automatisch `Ubuntu`. Aktiviere in Docker Desktop ausdrücklich **Ubuntu**, wenn der Stern bei `docker-desktop` steht.

## Wo liegen die Dateien?

Der Starthelfer übernimmt beim ersten Start den ausgewählten Git-Branch nach `~/src/jobra-ai-dev` im [Linux-Dateisystem der gewählten Distribution](https://docs.docker.com/desktop/features/wsl/best-practices/). Nur dort liegen Einstellungen, Zugangsdateien und Projekte. Bei der Installation über HTTPS holt die Distribution Updates direkt von GitHub.

[Neue Projekte in T3 und im Hub](workspace.md#neue-projekte-in-t3-und-im-hub) liegen standardmäßig in `~/src/jobra-ai-dev/data/projects/projekte`. Im Windows-Explorer erreichst du die gesamte Ablage über `\\wsl.localhost\Ubuntu\home\<Linux-Benutzer>\src\jobra-ai-dev\data\projects`. Passe Distribution und Benutzernamen an.

Bei einem privaten Git-Server kannst du in PowerShell auch per SSH klonen, etwa mit `git clone server:/pfad/zum/repo.git jobra-ai-dev`. Dann übernimmt WSL den Stand aus dem Windows-Ordner. Deine SSH-Schlüssel bleiben unter Windows. Behalte den Ordner am selben Ort und führe dort vor einem Update `git pull --ff-only` aus.

## Installation prüfen und erneut starten

Öffne PowerShell im Windows-Ordner mit `setup.ps1`. Der Starthelfer führt die Linux-Skripte in deiner Distribution aus. Ersetze `Ubuntu` bei Bedarf durch den Namen aus `wsl.exe --list --verbose`.

| Aktion | Windows PowerShell | Linux-Terminal im Installationsordner |
|---|---|---|
| [Vorhandene Git-Projekte in T3 einlesen](workspace.md#eigene-projekte-einbinden) | `.\setup.ps1 -Distribution Ubuntu -Action import` | `./setup.sh --import-projects` |
| Diagnose ohne Änderungen | `.\setup.ps1 -Distribution Ubuntu -Action doctor` | `./doctor.sh` |
| Mit vorhandenen Einstellungen neu starten | `.\setup.ps1 -Distribution Ubuntu` | `./setup.sh` |
| [Update](betrieb.md#sicherung-und-updates) | `.\setup.ps1 -Distribution Ubuntu -Action update` | `./update.sh` |

**Tailscale meldet einen anderen Gerätenamen.** Die Diagnose zeigt die Abweichung nur an. Starte das Setup erneut und bestätige den Neustart. Es übernimmt den [tatsächlich vergebenen Namen](installation.md#fernzugriff), etwa `aidev-1`, für beide HTTPS-Adressen. Ein Reset ist dafür unnötig. Weicht die Tailnet-Domain ab, prüfe die gewählte Domain und das Konto, zu dem der Anmeldeschlüssel gehört.

## Wenn es hakt

- **Der Zielordner in Ubuntu gehört zu einer anderen Git-Quelle oder ist bereits belegt.** Der Starthelfer übernimmt ihn nicht. Öffne Ubuntu mit `wsl.exe -d Ubuntu` (ersetze `Ubuntu` bei Bedarf durch deine Distribution) und klone das Repository in einen anderen, noch freien Ordner. Starte dort die Einrichtung:

  ~~~bash
  mkdir -p ~/src
  git clone https://github.com/prodevcon/jobra-ai-dev-vps.git ~/src/jobra-ai-dev-vps
  cd ~/src/jobra-ai-dev-vps && ./setup.sh
  ~~~

  Dafür braucht Git in Ubuntu Zugriff auf das private GitHub-Repository. Ist auch dieser Ordner belegt, wähle einen anderen Namen. Eine vorhandene Installation bleibt unverändert; verwende für die neue einen eigenen Installationsnamen.
- **Nach dem Update fragt T3 nach einer Kopplung.** Schließe alte T3-Tabs und lade den Hub neu. Wähle **Verbindungshilfe → Dieses Gerät mit T3 koppeln**. Der Browser braucht für den neuen Namen `t3.localhost` eine eigene Kopplung. Aktualisiere gespeicherte T3-Lesezeichen. Die bisherigen Projekte und Anbieterprofile bleiben erhalten.
- **Codex öffnet eine unerreichbare Adresse auf Port 1455.** Brich den Versuch ab und starte die [Anbieteranmeldung im Hub](installation.md#lokale-anbieteranmeldung) erneut. Bei der Terminal-Option verwende `codex login --device-auth`.
- Mit [`wsl.exe --list --verbose`](https://learn.microsoft.com/de-de/windows/wsl/basic-commands) prüfst du Name und Version. Mit `.\setup.ps1 -Distribution Ubuntu-24.04` kannst du eine vorhandene Distribution direkt wählen.
- Falls WinGet fehlt oder Docker nicht erreichbar ist, prüfe die [Systemvoraussetzungen](https://docs.docker.com/desktop/setup/install/windows-install/) und die [WSL-Integration](https://docs.docker.com/desktop/features/wsl/).
- Falls PowerShell lokale Skripte sperrt oder du eine andere Git-Quelle nutzt, öffne deine WSL-Distribution und folge dort dem [Linux-Schnellstart](installation.md#schnellstart) unter `~/src`. Verwende bei einer bestehenden Installation direkt den vorhandenen Ordner.
- Meldet die Engine AppArmor, muss das [Workspace-Profil](../config/sandbox/README.md) auf dem [Host der Docker Engine](https://docs.docker.com/engine/security/apparmor/) geladen sein. Unter Docker Desktop ist das eine eigene Umgebung. Wenn du das Profil dort nicht bereitstellen kannst, verwende einen Linux-Rechner mit eigener Docker Engine.
