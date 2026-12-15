# Jobra AI-Dev

Jobra AI-Dev ist eine eigenständig installierbare Entwicklungsumgebung für die Arbeit mit KI-Agenten. Sie ist aus meiner privaten Entwicklungsumgebung entstanden. Weil sich viele Menschen aus meiner Community eine solche Umgebung gewünscht haben, stelle ich diese Fassung zur Verfügung. Sie ist eine eigenständige Version und bildet nicht meine vollständige private Umgebung ab.

Mit Jobra AI-Dev vergibst du Aufgaben für deine Projekte auf einem Kanban-Board im Browser. Über [T3 Code](https://github.com/pingdotgg/t3code) bearbeiten Codex, Claude Code oder Antigravity deine Aufträge. Auf Wunsch prüft ein zweiter Agent die Änderungen, bevor du sie abnimmst oder Nacharbeit anforderst.

[Linux](docs/installation.md) · [Windows mit WSL 2](docs/windows.md) · [Hostinger Docker Manager](docs/hostinger.md) · [Erste Aufgabe ausprobieren](hub/README.md#erster-test-mit-projekt-a)

![Aufgabenboard mit Entwürfen, laufender Arbeit, Agent-Reviews, offenen Befunden und erledigten Aufgaben](docs/screenshots/aufgabenboard.png)

*Die Vorschau zeigt erfundene Projekte und Aufgaben. Agentenmeldungen und Reviews sind simuliert.*

<details>
<summary>▶ Vom Direktstart bis zur Abnahme · GIF, 32 Sekunden</summary>

Ein Agent baut einen Tourenfilter, ein zweiter prüft die Änderung. Unter **Zum Prüfen** öffnest du beide Berichte und kannst Nacharbeit anfordern oder die Aufgabe abschließen.

![Aufgabe 29 startet direkt. Der Verlauf zeigt die Arbeit am Filter und die Prüfung der Zeitgrenze. Nach drei bestandenen Tests und positivem Review wird die Aufgabe manuell abgeschlossen.](docs/screenshots/aufgabenablauf.gif)

</details>

**Weitere Ansichten** · [Projekte](hub/README.md#projekte-und-modelle) · [Neue Aufgabe](hub/README.md#eine-aufgabe-starten) · [Ergebnis und Review](hub/README.md#berichte-lesen) · [Auf dem Smartphone](hub/README.md#auf-dem-smartphone)

## Schnellstart

> [!WARNING]
> **Community-Alpha.** Starte mit den Beispielprojekten und wähle **Mit Freigaben**. Reguläre Aufgaben haben standardmäßig **Vollzugriff**. Alle Agenten teilen sich Projekte und Anmeldungen. Verwende zum Ausprobieren eine getrennte Umgebung ohne vertrauliche Daten. Lies vor dem Einbinden eigener Repositories die [Zugriffsrechte und Grenzen](docs/betrieb.md#einordnung-und-grenzen).

Öffne ein Terminal oder unter Windows PowerShell. Zum Klonen über HTTPS brauchst du kein GitHub-Konto.

~~~sh
git clone https://github.com/prodevcon/jobra-ai-dev-vps.git jobra-ai-dev
cd jobra-ai-dev
~~~

| System | Einrichtung starten |
|---|---|
| [Linux mit Docker und Python 3](docs/installation.md) | `./setup.sh` |
| [Windows mit WSL 2 und Docker Desktop](docs/windows.md) | `.\setup.ps1` |

Wähle für den ersten Test die **Beispielprojekte** und **Nur dieser PC**. Öffne die angezeigte Adresse und melde dich mit deinem gewählten Benutzernamen (Vorgabe `aidev`) und Passwort an. Der Hub führt dich bis zur ersten Aufgabe. Für den Zugriff von anderen Geräten wählst du **Tailscale**. Für den [Hostinger Docker Manager](docs/hostinger.md) gibt es einen eigenen Ablauf.

Jobra AI-Dev ist kostenlos. Für Aufgaben und Reviews brauchst du ein Konto mit verfügbarem Kontingent oder Guthaben beim jeweiligen Modellanbieter.

Wenn etwas hakt, [öffne ein Issue](https://github.com/prodevcon/jobra-ai-dev-vps/issues/new) mit Betriebssystem, Installationsweg und den Schritten zum Nachstellen. Entferne Zugangsdaten und private Projektinformationen aus Screenshots und Protokollen.

## Dokumentation

| Anleitung | Inhalt |
|---|---|
| [Hub bedienen](hub/README.md) | Aufgaben mit Anhängen starten, Reviews lesen und [Wartezeiten klären](hub/README.md#wenn-eine-aufgabe-wartet) |
| [Vorhandene T3-Code-App verbinden](docs/t3-client.md) | Jobra AI-Dev über Tailscale als weitere Umgebung unter Windows oder Linux hinzufügen |
| [Workspace einrichten](docs/workspace.md) | Git-Projekte einbinden und die [mitgelieferten Skills und MCP-Server](docs/workspace.md#skills-regeln-und-mcp) anpassen |
| [Betrieb und Updates](docs/betrieb.md) | Architektur verstehen, Daten sichern und die Installation aktualisieren |
| [Mitentwickeln](AGENTS.md) | Arbeitsregeln, [lokale Entwicklung und Tests](docs/betrieb.md#lokale-entwicklung) |

## Lizenz und Herkunft

**Jonat Brander (prodevcon)** · [MIT-Lizenz](LICENSE) · [Herkunft und Lizenzen der Komponenten](docs/lizenzen.md)
