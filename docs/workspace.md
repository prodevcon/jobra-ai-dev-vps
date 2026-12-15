# Projekte und Werkzeuge im Workspace

[Jobra AI-Dev](../README.md) · [Projekte einbinden](#eigene-projekte-einbinden) · [GitHub CLI](#github-im-workspace) · [Skills und MCP](#skills-regeln-und-mcp) · [Eigene Regeln](#eigene-regeln-und-werkzeuge) · [Ponytail](#ponytail-und-hooks)

Alle Agenten dieser Installation können auf alle eingebundenen Projekte zugreifen. Lies vorab die [Hinweise zu Zugriffsrechten und Daten](betrieb.md#einordnung-und-grenzen).

## Neue Projekte in T3 und im Hub

Projekte legst du in T3 mit **New project** an. Der Hub zeigt sie nach einigen Sekunden an. Namen und Symbole änderst du in T3, Favoriten und Sortierung im Hub.

Archivierst oder entfernst du ein Projekt in T3, verschwindet es aus der Projektauswahl im Hub. Aufgaben und Dateien bleiben erhalten. Um es wieder zu verwenden, öffnest du das Projekt erneut in T3.

Den Ordner für neue Projekte wählst du beim ersten Setup. Mit der Vorgabe `projekte` liegt ein in T3 erstelltes „Mein Projekt“ hier.

| Ansicht | Pfad |
|---|---|
| Host, relativ zur Installation | `./data/projects/projekte/mein-projekt` |
| Workspace | `/data/projects/projekte/mein-projekt` |
| Hub | **Alle Projekte → Projekte** |

Der Dialog in T3 zeigt stattdessen `/data/work-state/t3/projects` an. Gemeint ist derselbe Ordner.

**Bestehende Installation.** Enthält dein T3-Profil nach einem Update schon Projekte, bleiben sie dort und **New project** legt weiter im Profil an. Das Setup weist darauf hin. Sichere vor einer Umstellung beide Ablagen und prüfe die Projekte auf Namenskonflikte und offene Worktrees. Ändere den gewählten Ordner später nicht einfach in `.env`, da T3 sonst auf andere Projekte zeigen könnte.

## Eigene Projekte einbinden

Jedes Projekt ist ein eigenes Git-Repository unter `./data/projects/<bereich>/<projekt>`. Du legst es dort ab und öffnest es anschließend in T3.

### 1. Repository ablegen

Führe die Befehle im Installationsverzeichnis aus, bei [Hostinger](hostinger.md) in `/srv/aidev/<instanz>`. Verwende den Benutzer, dem der Projektordner gehört, und eine Git-URL ohne eingebettete Zugangsdaten.

~~~sh
mkdir -p ./data/projects/client_03
git clone -c gc.worktreePruneExpire=never '<Git-URL>' ./data/projects/client_03/project_c
~~~

- **Namen.** Verwende kurze Namen aus Kleinbuchstaben, Ziffern und Unterstrichen, höchstens 64 Zeichen.
- **Rechte.** Die Ordner dürfen für Gruppe und andere nicht beschreibbar sein.
- **Windows.** Die Projekte liegen in der [gewählten WSL-Distribution](windows.md#wo-liegen-die-dateien). Projekte in einem Windows-Ordner werden nicht übernommen.
- **Kopierte Repositories.** Hast du ein Repository ohne den Befehl oben abgelegt, führe darin einmal `git config --local gc.worktreePruneExpire never` aus. Sonst kann Git die Worktrees der Agenten aufräumen. Aus demselben Grund solltest du dort kein `git worktree prune` ausführen.

### 2. In T3 öffnen

**Ein einzelnes Projekt** öffnest du in T3 mit **Add existing project** und dem Pfad im Workspace, etwa `/data/projects/client_03/project_c`.

**Mehrere Repositories** liest du in einem Schritt ein. Liegen sie schon bei der Erstinstallation unter `./data/projects`, bietet der Assistent den Import an und überspringt dann die Beispiele. Lehnst du ab, bricht die Einrichtung ab. Später startest du den Import selbst.

| System | Befehl im Installationsordner |
|---|---|
| Linux | `./setup.sh --import-projects` |
| Windows PowerShell | `.\setup.ps1 -Distribution Ubuntu -Action import` |

Der Import zeigt die gefundenen Repositories und fragt nach. Dateien und Git-Historie bleiben unverändert. Bereits bekannte Projekte überspringt er.

### Beispielprojekte

| Anzeige im Hub | Pfad im Workspace |
|---|---|
| Kunde 01 · Projekt A | `/data/projects/client_01/project_a` |
| Kunde 02 · Projekt B | `/data/projects/client_02/project_b` |

Ältere Beispiele unter `Kunde #1/Projekt A` und `Kunde #2/Projekt B` behalten beim Update ihre Pfade.

### GitHub im Workspace

Zum Klonen, Committen und Pushen genügt das mitgelieferte Git mit den passenden Repository-Rechten. Die [GitHub CLI](https://docs.github.com/en/github-cli/github-cli/about-github-cli) (`gh`) brauchst du erst, wenn Agenten auch Issues, Pull Requests oder GitHub Actions bearbeiten sollen. Der Skill `ponytail-task-to-pr` setzt sie voraus.

Das Standard-Image enthält kein `gh`. Ergänze es bei Bedarf im [Workspace-Image](../workspace/Dockerfile) nach der [Debian-Anleitung von GitHub](https://github.com/cli/cli/blob/trunk/docs/install_linux.md#debian).

Beschränke den GitHub-Zugang auf die benötigten Repositories und Aktionen. Alle Agenten der Installation teilen sich die Anmeldung, und [`gh auth login`](https://cli.github.com/manual/gh_auth_login) kann die Zugangsdaten im Klartext ablegen.

## Skills, Regeln und MCP

Die Vorlage enthält bewusst nur **acht Skills und einen MCP-Server**. Meine eigenen Workflows sind auf einzelne Projekte zugeschnitten und bleiben privat. Passe den Bestand an [deine Aufgaben](#eigene-regeln-und-werkzeuge) an. Was installiert ist, siehst du im Hub unter **Verbindungshilfe → T3-Modelle und Werkzeuge**.

### Mitgelieferte Skills

| Skill | Wofür du ihn verwenden kannst |
|---|---|
| [ponytail](../workspace/skills/ponytail/SKILL.md) | Für einen Auftrag die kleinste ausreichende Änderung finden. |
| [ponytail-help](../workspace/skills/ponytail-help/SKILL.md) | Modi und Befehle nachschlagen. |
| [ponytail-review](../workspace/skills/ponytail-review/SKILL.md) | Eine konkrete Änderung prüfen. Diesen Skill verwendet auch das [Agent-Review im Hub](../hub/README.md#agent-review). |
| [ponytail-audit](../workspace/skills/ponytail-audit/SKILL.md) | Ein ganzes Repository auf Fehler, Risiken und fehlende Tests prüfen. |
| [ponytail-debt](../workspace/skills/ponytail-debt/SKILL.md) | Zurückgestellte Arbeiten aus Kommentaren mit `shortcut:` oder `ponytail:` auflisten. |
| [ponytail-gain](../workspace/skills/ponytail-gain/SKILL.md) | Ergebnisse des Ponytail-Benchmarks anzeigen. |
| [ponytail-task-to-pr](../workspace/skills/ponytail-task-to-pr/SKILL.md) | Nur auf ausdrücklichen Aufruf Änderungen pushen, einen Pull Request öffnen und prüfen. Erfordert die [GitHub CLI](#github-im-workspace). |
| [t3-sol-loop](../workspace/skills/t3-sol-loop/SKILL.md) | Änderungen mit GPT Sol prüfen und nach Korrekturen erneut prüfen lassen. |

### MCP-Server

Über MCP-Server rufen Agenten externe Werkzeuge auf. Mitgeliefert ist nur **Context7** für aktuelle Bibliotheksdokumentation. Die Anfragen gehen an einen externen Dienst. Nenne dort nur öffentliche Bibliotheksnamen und allgemeine Fragen.

### Eigene Regeln und Werkzeuge

Die Dateien liegen im Benutzerprofil des Workspace. Eine Shell dort öffnest du vom Host mit `docker compose exec workspace sh`.

| Was du anpassen möchtest | Wo du es änderst |
|---|---|
| Regeln für alle Projekte | `~/.agents/AGENTS.md`, anfangs mit den [mitgelieferten Regeln](../workspace/global-instructions.md) |
| Eigene Skills | Ein Ordner mit einer `SKILL.md` je Skill unter `~/.agents/skills/` |
| MCP-Server | `~/.agents/mcp/servers.json`. Trage nur vertrauenswürdige Programme mit absolutem `command` oder HTTPS-URLs ein. |

Führe nach Änderungen `docker compose exec workspace sync-tools` aus, wenn kein Agent arbeitet, und öffne neue Sitzungen. Die Änderungen gelten dann für Codex, Claude Code und Antigravity. Weitere Anbieter richtest du direkt in T3 ein.

Nach einem Abbruch setzt der nächste Workspace-Start die MCP-Synchronisierung fort. Der Workspace erkennt bereits geschriebene Profile an ihrem Pfad und ihrer Prüfsumme. Bei einem Konflikt mit eigenen Änderungen bricht er ab und lässt die betroffenen Dateien unverändert.

Updates überschreiben deine Anpassungen nicht. Um eine mitgelieferte Skill-Fassung zu erneuern, verschiebe den Ordner aus `~/.agents/skills/` heraus und führe `sync-tools` erneut aus.

> [!IMPORTANT]
> Die mitgelieferten Regeln weisen Agenten an, vor dem Löschen ganzer Ordner, destruktiven Git-Aktionen und Installationen nachzufragen. Das ist eine Anweisung und keine technische Sperre. Den [Zugriff pro Aufgabe](../hub/README.md#eine-aufgabe-starten) wählst du im Hub. Voreingestellt ist Vollzugriff.

### Ponytail und Hooks

Mit [Ponytail](https://github.com/DietrichGebert/ponytail/tree/4b36f09c2754e7663f93afe1ee8b79b684e59356) suchen Agenten die kleinste ausreichende Änderung. Im Hub aktivierst du es pro Aufgabe mit der [Checkbox **Ponytail**](../hub/README.md#eine-aufgabe-starten). Dafür ist nichts einzurichten.

Für direkte T3-Chats schaltest du den Modus mit `ponytail lite`, `ponytail full`, `ponytail ultra` oder `ponytail off` um. Das setzt je Anbieter Folgendes voraus.

- **Codex.** Öffne Codex mit `docker compose exec workspace codex`, gib unter `/hooks` die drei Aufrufe von `ponytail-hook.mjs` frei und starte eine neue Sitzung.
- **Claude Code** lädt das Plugin in neuen Sitzungen von selbst.
- **Antigravity** erhält das Plugin, sobald die CLI installiert ist. Bei älteren Installationen aktualisierst du es einmalig im Workspace mit `agy plugin uninstall ponytail && sync-tools`.
