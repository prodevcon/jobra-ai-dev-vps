# Jobra AI-Dev · Den Hub verwenden

[Jobra AI-Dev](../README.md) · [Linux](../docs/installation.md) · [Windows](../docs/windows.md) · [Hostinger](../docs/hostinger.md)

[Erster Test](#erster-test-mit-projekt-a) · [Aufgaben](#eine-aufgabe-starten) · [Anhänge](#dateien-an-den-prompt-anhängen) · [Agent-Review](#agent-review) · [T3-Sitzungen](#direkte-t3-sitzungen) · [Archiv](#archiv-und-wiederherstellung) · [Wartezeiten und Fehler](#wenn-eine-aufgabe-wartet)

## Erste Schritte

Beim ersten Besuch öffnet sich die Einführung. Du findest sie jederzeit unter **Verbindungshilfe → Erste Schritte**.

1. **Gerät koppeln.** Die T3-Einrichtung öffnet sich in einem neuen Tab.
2. **Anbieter anmelden.** Wähle in T3 **Codex**, **Claude Code**, **Antigravity** oder einen Eintrag unter **Add more agents**. Zeigt T3 **Turn on**, schalte den Anbieter zuerst ein. Folge dann **Set up** oder **Sign in** und kehre zum Hub zurück.
3. **Projekt wählen.** Wähle **Projekt A** oder lege über **Projekte in T3 verwalten** ein [eigenes Projekt](../docs/workspace.md#eigene-projekte-einbinden) an.
4. **Erste Aufgabe vorbereiten.** Der Hub öffnet einen Vorschlag mit **Mit Freigaben** und ohne Agent-Review, den du bearbeiten kannst. Erst mit dem Start wird ein Modell aufgerufen.

## Erster Test mit Projekt A

Mit den Beispielprojekten kannst du den Ablauf ohne eigenes Repository ausprobieren. Ist der Vorschlag für Projekt A bereits geöffnet, gehe direkt zu Schritt 4.

1. Suche unter **Alle Projekte** nach **Projekt A** von **Kunde 01** und wähle auf der Projektkarte **+ Aufgabe**.
2. Kopiere diesen Auftrag ins Textfeld.

   > Lies nur die Datei `wrap.py`. Wie bricht `wrap` den Text „Grüne Äpfel am See“ bei einer Breite von 12 Zeichen um? Gib die beiden Zeilen aus. Ändere keine Dateien.

3. Wähle ein verfügbares Modell, **Worktree**, **Mit Freigaben** und **Kein Agent-Review**.
4. Wähle **Direkt starten**. Mit **Nur ablegen** kannst du die Karte vorher ohne Modellaufruf ansehen und danach auf der Karte **Starten** wählen. Der Start kann Kosten auslösen.
5. Öffne die Karte unter **Zum Prüfen** und klappe **Ergebnis des Agenten** auf. Die erste Zeile sollte `Grüne Äpfel` enthalten, die zweite `am See`. Stimmt die Ausgabe, wähle **Als erledigt markieren**.

## Projekte und Modelle

![Neun Beispielprojekte in den Bereichen Nordwind, Atelier und Stadtgarten mit Favoriten und direktem Aufgabenstart](../docs/screenshots/projekte.png)

*Alle Screenshots verwenden erfundene Daten und simulierte Agentenläufe. Die Installation mit Beispieldaten enthält Projekt A und Projekt B.*

Unter **Arbeitsplatz** findest du alle Projekte, die zuletzt bearbeiteten, deine Favoriten und die Bereiche. Favoriten und Reihenfolge gelten für alle Geräte.

Projekte legst du in T3 an und verwaltest sie dort. Name, Farbe und Symbol übernimmt der Hub. Archivierst du ein Projekt in T3, verschwindet es aus der Auswahl. Seine Aufgaben bleiben im Hub.

Unter **Verbindungshilfe → T3-Modelle und Werkzeuge** siehst du, welche Anbieter, Modelle, [Skills und MCP-Server](../docs/workspace.md#skills-regeln-und-mcp) verfügbar sind. **Verbunden** heißt nur, dass T3 erreichbar ist. Modelle erscheinen erst, wenn ein Anbieter angemeldet ist. Welche Modelle du siehst und in welcher Reihenfolge, stellst du in T3 ein.

## Eine Aufgabe starten

1. Wähle auf der Projektkarte **+ Aufgabe** oder **Alle Aufgaben → + Neue Aufgabe** und beschreibe den Auftrag.
2. Wähle **Modell** und Denkstärke. Mit der Checkbox **Ponytail** sucht der Agent die [kleinste ausreichende Änderung](../docs/workspace.md#ponytail-und-hooks).
3. Lege den **Arbeitsplatz** fest. **Im Projekt** arbeitet direkt in deinem Checkout, einschließlich uncommitteter Änderungen. **Worktree** legt eine eigene Arbeitskopie an.
4. Prüfe den **Zugriff**. Voreingestellt ist **Voll**. Der Agent arbeitet dann ohne Rückfragen in allen eingebundenen Projekten und im Benutzerprofil. **Auto** lässt den Anbieter über Routineaktionen entscheiden. **Mit Freigaben** fragt häufiger nach.
5. Wähle unter **Review durch** die [automatische Zuordnung](#automatische-review-zuordnung), ein bestimmtes Modell oder **Kein Agent-Review**.
6. **Nur ablegen** speichert einen Entwurf. **Direkt starten** übergibt den Auftrag an den Agenten und kann Kosten auslösen.

**Speichern & starten** übernimmt Änderungen und startet den Entwurf in einem Schritt. Hat ein anderer Tab den Entwurf inzwischen geändert, lehnt der Hub die Aktion ab. Sichere deinen Text, öffne die Karte erneut und prüfe den aktuellen Stand.

Der Browser merkt sich deine letzte Auswahl, auch den Zugriff. Nur das Projekt wählst du jedes Mal neu.

![Neue Aufgabe im Tourenplaner mit Markdown-Anhang, Worktree, Freigaben und automatischem Review](../docs/screenshots/aufgabe.png)

Über das Mikrofon am Textfeld kannst du Aufträge und Nachrichten diktieren.

> [!NOTE]
> Das Diktat nutzt die Spracherkennung des Browsers in dessen Spracheinstellung, nicht in Firefox. Bessere Ergebnisse liefert ein Diktierprogramm wie Wispr Flow.

### Karten verschieben und Nacharbeit anfordern

| Spalte | Mögliche Aktionen |
|---|---|
| **Aufgaben** | Auftrag bearbeiten, starten oder archivieren. |
| **In Arbeit** | Thread öffnen, Nachricht senden oder mit **Ohne Review zur Prüfung** zur eigenen Abnahme wechseln. |
| **Agent-Review** | Den Prüfauftrag verfolgen oder mit **Review überspringen** selbst prüfen. |
| **Zum Prüfen** | Rückfragen klären, Ergebnis und Befunde lesen, Nacharbeit anfordern oder die Aufgabe abschließen. |
| **Erledigt** | Die Karte erneut nach **Zum Prüfen** ziehen oder archivieren. Merge und Deployment erfolgen separat. |

Soll der Agent etwas ändern, wähle unter **Zum Prüfen** **Nacharbeit** und beschreibe deinen Wunsch. Er arbeitet im selben Thread weiter. Ein gewähltes Review läuft danach erneut.

Wechselst du selbst zur eigenen Prüfung, läuft ein noch arbeitender Agent weiter.

### Nachrichten und Verlauf

Eine Nachricht aus dem Hub unterbricht den Agenten nicht. Er liest sie nach dem aktuellen Lauf. Für Nachrichten und Nacharbeit gilt die strengere Zugriffseinstellung von Karte und T3-Thread.

Solange eine Nachricht auf Zustellung wartet, nimmt der Hub keine weitere für diese Karte an. Bei einer abgelehnten Übergabe kannst du **Erneut senden** oder **Nachricht verwerfen** wählen.

Fehlt die Empfangsbestätigung für eine Nachricht oder Fortsetzung, prüft der Hub den Lauf in T3, ohne die Nachricht erneut zu senden. Erkennt er die Zustellung erst bei diesem Abgleich, setzt er die Karte für weitere Übergaben und Reviews auf **Mit Freigaben**. Der ursprüngliche Zugriff lässt sich dann nicht mehr sicher feststellen.

Der **Verlauf** zeigt die jüngsten Zwischenmeldungen. Den vollständigen Chat mit allen Freigaben öffnest du über **T3-Thread ↗** und **Review ↗** in der Kopfzeile.

### Dateien an den Prompt anhängen

Beim Auftrag, bei Nachrichten und bei Nacharbeit kannst du Dateien ablegen, auswählen oder Bilder aus der Zwischenablage einfügen. Mit **×** entfernst du eine Datei wieder.

- Möglich sind JPG, PNG, GIF, WebP, PDF, Markdown und TXT.
- Pro Eingabe passen bis zu acht Dateien mit je höchstens 10 MiB und zusammen 20 MiB. Eine Karte fasst insgesamt 32 Anhänge.
- Ob der Agent Bilder oder PDFs auswerten kann, hängt vom gewählten Modell ab.

> [!WARNING]
> Eine entfernte Datei steht auch laufenden Agenten nicht mehr zur Verfügung. Alle Agenten der Installation können die Anhänge lesen. Hänge keine Zugangsdaten an.

### Berichte lesen

Öffne eine Karte, um das Ergebnis zu prüfen.

| Bereich | Inhalt |
|---|---|
| **Ergebnis des Agenten** | Die aktuelle Antwort auf den Auftrag. |
| **Review bestanden** | Der Bericht des prüfenden Agenten. |
| **Verlauf** | Frühere Berichte, Nachrichten und Statusänderungen. |
| **Dateien** | Dateien, die der Agent im Bericht verlinkt hat. |

![Geöffneter Ergebnisbericht mit einer Tabelle zum Farbkontrast und bestandenem Review. Die Aufgabe kann zur Nacharbeit zurückgehen oder abgeschlossen werden.](../docs/screenshots/abnahme.png)

Bilder öffnest du mit **Vorschau**, Textdateien mit **Lesen**. HTML-Dateien gibt es nur als **Download**, ohne verknüpfte Stylesheets, Skripte und Bilder.

## Agent-Review

Mit einem Review prüft ein zweiter Agent die Änderung, bevor sie bei dir landet. Er arbeitet in einem eigenen Thread im selben Arbeitsplatz und prüft Code, Tests und Diff nach den Anweisungen von [Ponytail Review](../workspace/skills/ponytail-review/SKILL.md).

- **OK** übergibt das Ergebnis an dich.
- **CHANGES** schickt die Befunde zur Korrektur an den ersten Agenten. Danach prüft das Review-Modell erneut. Nach spätestens zwei Runden entscheidest du selbst.
- **UNKLAR** oder ein abgebrochenes Review übergibt ebenfalls an dich. Den Verlauf zeigt der verknüpfte Review-Thread.

Meldet der arbeitende Agent eine Blockade oder stellt er eine Rückfrage, entfällt das Review. Die Karte landet dann direkt unter **Zum Prüfen**.

> [!NOTE]
> Ein bestandenes Review ist die Einschätzung eines Modells und keine Garantie. Der prüfende Agent soll nur lesen. Technisch gesperrt ist das Schreiben nicht.

### Automatische Review-Zuordnung

Wer bei **Automatisch** prüft, legst du in [config/reviews.toml](../config/reviews.toml) fest. Eine Regel für ein konkretes Modell hat Vorrang vor der Regel für den Anbieter.

~~~toml
codex = "claudeAgent/Claude Opus 5.5"
"codex/GPT-6.3-Astra" = "claudeAgent/Claude Fable 5.2"
~~~

Hier prüft Claude Fable 5.2 die Arbeit von GPT-6.3-Astra und Claude Opus 5.5 die aller anderen Codex-Modelle. Links steht der Anbieter, optional mit `/Modellname`, rechts immer Anbieter und Modell. Die Anbieter heißen `codex`, `claudeAgent` und `antigravity`. Modellnamen schreibst du genau so, wie T3 sie anzeigt. Die mitgelieferte Datei enthält eine vollständige Vorlage für alle drei Anbieter.

Ohne passende Regel wählt der Hub ein Standardmodell eines anderen Anbieters. Ist das Ziel einer Regel nicht verfügbar oder die Datei ungültig, wählst du das Review-Modell von Hand. Bereits angelegte Karten behalten ihren Reviewer. Greifen geänderte Regeln nicht, erstelle den Hub mit `docker compose up -d --force-recreate hub` neu.

## Auf dem Smartphone

Öffne im Menü **In Arbeit**, um laufende Aufgaben und Reviews zu sehen. Tippe auf eine Karte, um die letzte Zwischenmeldung zu lesen oder eine Nachricht zu senden. Unter **Zum Prüfen** entscheidest du nach dem Review über Nacharbeit oder Abschluss.

| Laufende Aufgaben | Verlauf und Nachricht | Abnahme |
|---|---|---|
| ![Mobile Liste mit zwei Arbeitsaufträgen und zwei Reviews](../docs/screenshots/aktiv-mobil.png) | ![Geöffneter Verlauf mit der Zwischenmeldung zum Monatsfilter und einem Nachrichtenfeld](../docs/screenshots/verlauf-mobil.png) | ![Bestandenes Review mit den Aktionen für Nacharbeit und Abschluss](../docs/screenshots/review-mobil.png) |

## Direkte T3-Sitzungen

Du nutzt bereits T3 Code unter Windows oder Linux? [Füge Jobra AI-Dev als weitere Umgebung in deiner App hinzu](../docs/t3-client.md). So öffnest du die Arbeits-Threads vom Server direkt in deiner App.

Chats, die du direkt in T3 gestartet hast, erscheinen während der Arbeit als gestrichelte Karten unter **In Arbeit**, auf dem Board und in der Liste **In Arbeit**. Sie zählen dort mit, sind aber nur zur Übersicht da: Sie haben keine Board-Aktionen und werden nicht gespeichert.

Schreibst du im T3-Thread einer Karte weiter, wechselt die Karte zurück nach **In Arbeit** und danach wieder nach **Zum Prüfen**. Ein Review startet dabei nicht.

## Archiv und Wiederherstellung

Ungestartete und erledigte Karten kannst du archivieren. Die Sammelaktion der Spalte **Erledigt** archiviert alle erledigten Karten im aktuellen Filter, auch wenn die Spalte nur 30 davon anzeigt. Der T3-Thread einer Karte wird mit archiviert und mit wiederhergestellt.

**Wiederherstellen** bringt die Karte in ihre vorherige Spalte zurück. Sobald T3 die Archivierung bestätigt hat, kannst du die Karte mit **Endgültig löschen** samt Verlauf und Anhängen aus dem Hub entfernen. Karten ohne T3-Thread kannst du sofort aus dem Archiv löschen. Git-Dateien und T3-Threads bleiben erhalten.

## Wenn eine Aufgabe wartet

Der Hub verfolgt laufende Aufgaben auch bei geschlossenem Browser.

- **Kein Modell verfügbar** → Wähle in der Anbieterübersicht **Anbieter in T3 einrichten** und melde einen Anbieter an. Sind alle Modelle ausgeblendet, blende in T3 mindestens eines wieder ein.
- **Ausgewähltes Modell nicht verfügbar** → Der Hub wartet, bis das Modell wieder verfügbar ist. Solange noch kein Agent den Start übernommen hat, kannst du mit **Zurück in Eingang** ein anderes Modell wählen.
- **Review oder Fortsetzung abgelehnt** → Wähle **Erneut senden** oder wechsle mit **Review überspringen** beziehungsweise **Zur Prüfung** zur eigenen Abnahme.
- **Rückfrage mit Antwortfeld** → Öffne die Karte unter **Zum Prüfen** und antworte direkt im Hub.
- **Freigabe oder Rückfrage in T3** → Öffne unter **Zum Prüfen** den verknüpften Thread und beantworte sie dort. Die Karte läuft danach von selbst weiter.
- **Anbieter-Limit oder Überlastung** → Wähle später **Modell wählen & fortsetzen**. Verlauf und Arbeitsordner bleiben erhalten.
- **Übergabe unklar** → Prüfe vor einem Klick auf **Erneut senden**, ob die Nachricht bereits im Thread steht.
- **T3-Abgleich ausstehend** → Warte, bis der Arbeits-Thread ruht, und prüfe die Verbindung zu T3.
- **Codex meldet `bwrap: No permissions to create a new namespace`** → Die Sandbox des Workspace ist nicht eingerichtet. [Kontrolliere das Workspace-Profil](../docs/installation.md#1-docker-und-benutzer-prüfen). Stelle den Zugriff deshalb nicht auf **Voll**.

Wie der Hub im Hintergrund mit T3 arbeitet, steht unter [Der Hub im Detail](../docs/betrieb.md#der-hub-im-detail).
