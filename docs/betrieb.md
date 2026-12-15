# Betrieb und Updates

[Jobra AI-Dev](../README.md) · [Zugriffsrechte](#einordnung-und-grenzen) · [Architektur](#architektur) · [Sicherung und Updates](#sicherung-und-updates) · [Tests](#tests)

## Einordnung und Grenzen

Die Vorlage ist in kurzer Zeit überwiegend mit KI-Agenten entstanden („vibe coded“). Meine private Umgebung unterscheidet sich vor allem bei der Absicherung und der Trennung von Kundenprojekten. Diese Fassung wurde nicht unabhängig auf Sicherheit geprüft. Für den Betrieb sind drei Grenzen besonders wichtig.

- **Projektzugriff.** Alle Agenten und alle Personen mit Hub-Zugang erreichen sämtliche Projekte. Rollen und Rechte pro Projekt fehlen. Plane für getrennte Kundenumgebungen jeweils eine eigene Installation ein.
- **Agentenrechte.** Vollzugriff ist voreingestellt. Agenten können in die Projektordner auf dem Host schreiben, haben Internetzugriff und teilen sich ein Benutzerprofil mit allen Anmeldungen. Die [gemeinsamen Regeln](workspace.md#eigene-regeln-und-werkzeuge) geben den Agenten Anweisungen. Sie erzwingen keine Zugriffsgrenzen.
- **Daten.** Aufträge und Code können an die gewählten Modellanbieter gehen. Für Datensicherung und Verschlüsselung der gespeicherten Inhalte bist du selbst verantwortlich.

Der Hub organisiert die Arbeit bis zur Abnahme. Merge, Deployment und Betrieb deiner Anwendungen bleiben getrennt. Eigene Modelle und eine Docker-Verwaltung wie [Portainer](https://www.portainer.io/) sind nicht enthalten. Für verwaltete Server gibt es eine [Anleitung zur Bereitstellung über eine Docker-Manager-API](hostinger.md). Die Nutzung erfolgt ohne Gewähr gemäß [Lizenz](../LICENSE).

## Architektur

Hub und T3 laufen in Linux-Containern. Die Git-Repositories liegen auf dem Linux-Host oder unter [Windows im Dateisystem von WSL 2](windows.md#wo-liegen-die-dateien). Beim Einrichten wählst du eine der beiden Zugriffsarten.

- **Nur dieser PC** bindet zwei freie Ports ab `8170` an `127.0.0.1`. Der Hub fragt nach deinem Benutzernamen (Vorgabe `aidev`) und Passwort, T3 nach einer einmaligen Gerätekopplung. Die [lokale Compose-Erweiterung](../compose.local.yaml) leitet die Adresse aus `AIDEV_LOCAL_T3_PORT` ab und überschreibt dabei ältere lokale Angaben in `AIDEV_T3_URL`. Richte keine Portweiterleitung ein. Erforderlich ist [Docker Engine 28 oder neuer](https://docs.docker.com/engine/network/port-publishing/).
- **Tailscale** stellt den Hub auf HTTPS-Port `443` und T3 auf `8443` im eigenen Tailnet bereit. Compose veröffentlicht dabei keine Hostports.

~~~mermaid
flowchart LR
  PC["Browser auf diesem PC"] -->|"127.0.0.1"| L["Lokaler Zugang"]
  L --> H
  L --> W
  B["Browser im Tailnet"] -->|"HTTPS 443 und 8443"| TS["Tailscale Serve"]
  TS --> H["Hub: Projekte und Aufgaben"]
  TS --> W["Workspace: T3 Code"]
  H <-->|"Unix-Socket"| W
  W --> A["Codex, Claude Code, Antigravity"]
  A --> P[("Git-Repositories auf dem Host")]
  H -.->|"liest"| P
~~~

Die Container laufen ohne Docker-Socket, ohne Linux-Capabilities und mit schreibgeschütztem Basissystem.

| Dienst | Aufgabe und Daten |
|---|---|
| `hub` | Projektkatalog, Aufgaben und Verlauf in SQLite im Volume `board`. [Prompt-Anhänge](../hub/README.md#dateien-an-den-prompt-anhängen) liegen im Volume `task-files`, das der Workspace unter `/data/task-files` schreibgeschützt einbindet. |
| `workspace` | T3, Agenten, Anmeldungen und Worktrees im Volume `profiles`. Die Git-Repositories liegen im [Projektordner auf dem Host](workspace.md#eigene-projekte-einbinden). |
| `timer` | Prüft einmal pro Minute ausstehende Übergaben über die interne Hub-API. |
| `local-access` | Lokaler Zugang mit Passwortprüfung für den Hub und Weiterleitung zu T3. |
| `tailscale` | Privater HTTPS-Zugang über [Serve](../config/tailscale-serve.json). Die Geräteidentität liegt im Volume `ts-state`. |

Hub und Workspace verwenden getrennte Netze und kommunizieren über Unix-Sockets im Volume `sockets`. Der Workspace hat ausgehenden Internetzugriff. T3-Telemetrie und automatische CLI-Updates sind im [Workspace-Image](../workspace/Dockerfile) deaktiviert. Modellaufrufe, Git-Zugriffe und externe Werkzeuge können Daten an die jeweiligen Dienste senden.

### Der Hub im Detail

Für die Bedienung genügt der [Hub-Leitfaden](../hub/README.md). Die folgenden Angaben helfen bei der Fehlersuche und beim Mitentwickeln.

- **Abgleich mit T3.** Der Hub fragt T3 auch bei geschlossenem Browser mit etwa vier Sekunden Pause ab. Das sichtbare Board aktualisiert sich alle sechs Sekunden, die Modellliste etwa alle 15 Sekunden. Kurze Zwischenmeldungen zwischen zwei Abfragen können im Verlauf fehlen. Noch nicht übernommene Übergaben prüft der Timer zunächst nach drei, danach nach 15 Minuten. Eine bereits übernommene Übergabe wiederholt der Hub nicht automatisch.
- **Board und Archiv.** Das Board lädt aktive Karten, die Anzahl archivierter Aufgaben und die zuletzt genutzten Projekte. Archivierte Karten lädt der Hub beim Öffnen des Archivs. Die letzten 50 Verlaufseinträge holt er für die geöffnete Karte. Für laufende Aufgaben zeigt die Übersicht weiterhin die letzte Zwischenmeldung und die Laufzeit.
- **Zugriff bei Folgemeldungen.** Für Nachrichten, Nacharbeit und Fortsetzungen gilt die strengere Einstellung von Karte und Arbeits-Thread. Die T3-Zwischenstufe für automatische Dateibearbeitungen wird auf **Mit Freigaben** begrenzt. Hat T3 weniger Rechte, übernimmt die Karte diese nach der Übergabe. Hat der Thread mehr Rechte, begrenzt der Hub den ruhenden Thread vor dem Senden und prüft die Änderung. Ist T3 noch beschäftigt oder bestätigt die Änderung nicht, speichert der Hub die Nachricht für einen weiteren Versuch. Andere Threads bleiben unverändert. Direkte T3-Chats beginnen mit Vollzugriff, sofern keine eigenen T3- oder Projektvorgaben gelten.
- **Anhänge.** Der Hub ergänzt den Prompt um lokale `file://`-URLs. Er speichert jede Datei unter einem bereinigten Namen mit den ersten zwölf Zeichen des SHA-256-Hashes. Gleicher Name und gleicher Inhalt ergeben dieselbe Datei. Das Review erhält alle noch vorhandenen Anhänge. Wird die letzte Verknüpfung entfernt, löscht der Hub die Datei.
- **Review.** Der Hub fordert für die Abschlussantwort des Arbeitsagenten eine eigene erste Zeile an, `HUB_READY` oder `HUB_BLOCKED`. Ohne eindeutige Kennzeichnung landet der Bericht unter **Zum Prüfen**. Der prüfende Agent erhält den Auftrag, die letzten fünf bestätigten Nutzernachrichten und Nacharbeitswünsche, die vorhandenen Anhänge, den Basis-Commit und die Anweisungen von [Ponytail Review](../workspace/skills/ponytail-review/SKILL.md). Der Hub wählt nach Möglichkeit die Denkstärke `high`.
- **Berichte und Dateien.** Der Hub stellt Markdown lokal mit `markdown-it` dar. Eingebettetes HTML bleibt Text und externe Bilder werden nicht nachgeladen. Der Workspace prüft bei jedem Dateiabruf die Zuordnung zum T3-Arbeits-Thread und dessen Projekt oder Worktree. Unterstützt werden JPG, PNG, GIF, WebP, HTML, Markdown, Text und ausgewählte Quellcodedateien bis 5 MiB, bei Antigravity auch Bilder aus der zugehörigen Sitzung. Versteckte Dateien, symbolische Links und mehrfach verlinkte Dateien sind ausgeschlossen. Eine Karte enthält bis zu 32 verschiedene Dateiverweise aus der Karte und den letzten 50 Verlaufseinträgen.
- **Projektdarstellung.** Ohne Farbauswahl in T3 verwendet der Hub die Hintergrundfarbe des von T3 erzeugten Kürzels oder die Bereichsfarbe. Aus dem von T3 erzeugten `assets/icon.svg` liest er nur Hintergrundfarbe und Initialen. Eigene Bilddateien werden nicht als Projektlogo geladen.
- **Projektablage.** T3 0.1.16 zeigt im Dialog `/data/work-state/t3/projects` an. Der Workspace verknüpft diesen Pfad beim Start mit dem gewählten Bereich unter `/data/projects`. Die Diagnose prüft, ob beide Pfade im Container dasselbe Verzeichnis bezeichnen. Nach einem unterbrochenen Erststart setzt der Workspace die ausstehende T3-Registrierung der Beispiele beim nächsten Start fort.
- **Regeln und Ponytail.** Die Anbieterprofile verweisen über `~/.codex/AGENTS.md`, `~/.claude/CLAUDE.md` und `~/.gemini/GEMINI.md` auf `~/.agents/AGENTS.md`. `ls -liL` zeigt für alle vier Pfade dieselbe Inode-Nummer. Der Build prüft die sieben Ponytail-Skills und Lizenzen gegen den festgelegten Commit. Der [Hook-Adapter](../workspace/ponytail-hook.mjs) startet die Originalskripte ohne Webhook.

## Sicherung und Updates

- **Sichern.** Sichere `board` und `task-files` gemeinsam, damit Aufgaben und Anhänge zusammenpassen. Sichere die Git-Repositories separat. Sie liegen lokal unter `./data/projects`, bei Hostinger unter `/srv/aidev/<instanz>/data/projects`. Schütze Sicherungen von `profiles` und `ts-state` wie Zugangsdaten.
- **Prüfen.** Unter Linux verwendest du `./doctor.sh`, in [Windows PowerShell](windows.md#installation-prüfen-und-erneut-starten) `.\setup.ps1 -Action doctor`. Die Diagnose kontrolliert Konfiguration, Docker-Ziel und laufende Dienste. Bei lokaler Einrichtung prüft sie die Passwortabfrage, bei Tailscale die Verbindung und den Gerätenamen.
- **Aktualisieren.** Schließe laufende Aufgaben ab und sichere die Daten. Bei einer geführten Installation starte `./update.sh` oder unter Windows `.\setup.ps1 -Action update`. Das Skript prüft das Ziel und eine saubere Arbeitskopie. Bestätige den angezeigten Git-Branch für `git pull --ff-only` und anschließend den Neubau. Instanzname, Konfiguration und Volumes bleiben erhalten.
- **Codex und Claude Code.** Aktualisiere die Programme bei ruhenden Agenten in T3 unter **Settings → Providers → Update now**. Der Workspace kopiert die mitgelieferten Versionen einmalig nach `~/.aidev-cli` im Volume `profiles`. Spätere Image-Neubauten behalten die dort installierten Versionen und deine Anbieterauswahl bei. Aktualisiere bei einem älteren Image mit npm-Fehler 226 zuerst die Installation und wiederhole dann das Anbieter-Update.
- **Andere Installationswege.** Bei manueller Einrichtung prüfe mit `git status --short --branch` den Stand. Aktualisiere den gewünschten Branch mit `git pull --ff-only`, starte `scripts/up.sh` und prüfe `docker compose ps`. Für [Hostinger](hostinger.md#spätere-updates) gilt der eigene Ablauf.
- **Pausieren und fortsetzen.** Verwende `docker compose stop` und `docker compose start`. **`docker compose down -v` löscht die Volumes** mit Aufgaben, Anhängen, Profilen und Kopplungen.

## Lokale Entwicklung

Führe die Befehle im Verzeichnis der [Compose-Datei](../compose.yaml) aus. Die [Arbeitsregeln](../AGENTS.md) beschreiben die Trennung zwischen Entwicklung, Laufzeittests und Veröffentlichung.

Führe für Änderungen an der Oberfläche bei laufender lokaler Installation `scripts/ui-dev.sh` aus und lade den Hub einmal neu. [compose.dev.yaml](../compose.dev.yaml) bindet `hub/static` schreibgeschützt ein. CSS wird direkt aktualisiert. HTML und JavaScript laden nach Abschluss offener Eingaben und Dialoge neu. Nach Änderungen am Python-Code des Hubs führst du das Skript erneut aus.

Beim Zugang **Nur dieser PC** verwende für die Entwicklung `scripts/ui-dev.sh` und lasse die vorhandene Einstellung `COMPOSE_FILE` unverändert. Starte für den regulären Betrieb erneut `./setup.sh`.

Bei Tailscale kannst du die UI-Entwicklung dauerhaft aktivieren. Damit auch `docker compose up` und `scripts/up.sh` die lokale UI-Entwicklung beibehalten, trägst du in der lokalen `.env` die Zeile `COMPOSE_FILE=compose.yaml:compose.dev.yaml` ein. Für den regulären Betrieb entfernst du die Zeile und führst `scripts/up.sh` aus.

### JavaScript im Hub

Der Browser lädt die Oberfläche ab [app.js](../hub/static/app.js) als ES-Module ohne Build-Schritt. [projects.js](../hub/static/projects.js) bündelt Projektnamen, Farben, Suche und Sortierung. [board.js](../hub/static/board.js) aktualisiert das Board und die Aufgabendetails. Die Regeln für Spalten, Status und verfügbare Aktionen stehen in [tasks.js](../hub/static/tasks.js).

Das [Aufgabenformular](../hub/static/task-form.js) und die Aufgabendetails teilen sich die Funktionen für [Diktat und Anhänge](../hub/static/task-inputs.js), [Modellauswahl und Werkzeuge](../hub/static/models.js) sowie [Bedienelemente](../hub/static/ui.js). [reports.js](../hub/static/reports.js) zeigt Berichte und Dateiverweise an.

Trage neue Module in `STATIC` in [hub/app.py](../hub/app.py) ein. Diese Liste bestimmt, welche Dateien der Hub ausliefert und welche Änderungen das automatische Neuladen auslösen.

## Tests

Die Tests laufen ohne gestartete Installation und ohne Modellaufrufe. Der [GitHub-Workflow](../.github/workflows/tests.yml) verwendet Python 3.12, Node.js 22, Git, Go 1.26 und Docker Compose. Bei jedem Push und Pull Request prüft er auch die Beispielkonfiguration mit und ohne Tailscale. Dafür verwendet er Platzhalter und benötigt keine Zugangsdaten. Die Hostinger-Tests simulieren die API und die Image-Builds. Mit installiertem Compose prüfen sie auch beide Vorlagen ohne Docker Engine. Ohne PyYAML entfallen die Tests für verwaltete Installationen. Die Go-Tests des Proxys laufen auch beim Bau des Images aus `config`.

~~~sh
python3 -m unittest discover -s tests
node --test tests/*.test.cjs
go test config/egress.go config/egress_test.go
go test config/local/main.go config/local/main_test.go
~~~

Zwei Prüfungen laufen im gestarteten Workspace, ohne Modellaufruf und nur mit temporären Daten. Die erste prüft die Schreibgrenzen der Sandbox, die zweite die Ponytail-Hooks.

~~~sh
docker compose exec -T workspace sh < tests/sandbox.sh
docker compose exec -T workspace node - < tests/ponytail-hooks.cjs
~~~

Die Abnahmen für [Projektzugriff](../tests/acceptance-projects.sh) und [T3-Zugang](../tests/acceptance-t3.sh) prüfen eine gestartete Installation und verändern deren Daten. Sie gehören auf eine eigene Docker Engine mit synthetischen Projekten. `AIDEV_TEST_ENGINE_ID` und `AIDEV_TEST_INSTANCE` müssen das Ziel ausdrücklich benennen, sonst brechen die Skripte ab.
