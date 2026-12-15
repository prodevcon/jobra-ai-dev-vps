# Vorhandene T3-Code-App mit Jobra AI-Dev verbinden

[Jobra AI-Dev](../README.md) · [Tailscale einrichten](installation.md#fernzugriff) · [T3-Sitzungen im Hub](../hub/README.md#direkte-t3-sitzungen)

Du kannst deine T3-Code-Desktop-App unter Windows oder Linux weiterverwenden. Füge den Workspace von Jobra AI-Dev als **weitere Umgebung** hinzu. Deine lokalen Projekte bleiben erhalten. In der neuen Umgebung arbeitest du mit den Projekten, Threads und Anbieteranmeldungen auf dem Server. Auf dem PC brauchst du dafür weder eine zweite Installation von Jobra AI-Dev noch einen lokalen Klon der Projekte.

Sollen auch Agenten auf einem anderen Rechner Aufgaben an Jobra AI-Dev übergeben können? Dafür gibt es in T3 eine eigene Funktion namens [Linked environments](#zwei-t3-umgebungen-verknüpfen).

> [!IMPORTANT]
> Die Desktop-App und andere Rechner verbindest du über **Tailscale** (empfohlen). Tailscale stellt T3 per HTTPS bereit, ein eigenes Zertifikat brauchst du nicht. Mit **Nur dieser PC** arbeitest du mit T3 im Browser dieses PCs. Ein HTTPS-Zertifikat für den lokalen Zugang ist nicht vorgesehen.

## 1. Kopplungslink im Browser erstellen

Verbinde deinen PC mit dem Tailnet.

1. Öffne den Hub unter `https://<hostname>.<tailnet>.ts.net/` und wähle **T3 öffnen**. Falls der Browser noch keinen Zugang hat, verwende zuerst **Verbindungshilfe → Dieses Gerät mit T3 koppeln**.
2. Prüfe im T3-Tab die Adresse. Sie muss zu deiner Installation gehören und auf Port `8443` zeigen. Öffne dort **Settings → Sharing & access → Authorized clients**.
3. Wähle **Create link**, gib der Verbindung einen Namen wie „Mein Laptop“ und bestätige mit **Create link**. Kopiere den Link über **Share → Copy link**. Ist der Link bereits sichtbar, genügt **Copy link**.

Der Link gilt einmalig. Füge ihn direkt in der App ein. Wenn du ihn im Browser öffnest, kann der Browser die Freigabe verbrauchen. Halte den Link und den Kopplungscode aus Chats, Screenshots und Protokollen heraus.

## 2. Umgebung in der vorhandenen Desktop-App hinzufügen

1. Öffne auf dem PC **Settings → Environments → Add environment**.
2. Wähle **Remote link** und füge den vollständigen Kopplungslink in **Host** ein. T3 füllt **Host** und **Pairing code** automatisch aus. Falls dir T3 nur einen Code anzeigt, trage unter **Host** die T3-Adresse `https://<hostname>.<tailnet>.ts.net:8443` und unter **Pairing code** den Code ein.
3. Klicke auf **Add environment**. Wähle in der App die hinzugefügte Umgebung und öffne ein bekanntes Projekt. Mit den Beispieldaten findest du dort **Projekt A** mit der Datei `wrap.py`.

Zum Prüfen kannst du einen bereits über den Hub gestarteten Arbeits-Thread in der App öffnen und den Verlauf vergleichen. Für eine neue Aufgabe mit Kanban-Karte startest du im Hub. Ein direkt in der App gestarteter Chat erscheint während der Arbeit als [schreibgeschützte Karte unter **In Arbeit**](../hub/README.md#direkte-t3-sitzungen) und wird nicht gespeichert.

## Zwei T3-Umgebungen verknüpfen

Bei [Linked environments](https://github.com/pingdotgg/t3code/blob/v0.1.16/docs/user/remote-access.md#link-another-environment) baut der Rechner, auf dem der Agent läuft, die Verbindung selbst auf. Er muss den Zielserver über das Tailnet erreichen können. Eine Tailscale-Verbindung nur auf dem PC mit der Desktop-App genügt dafür nicht.

1. Öffne auf dem Quellrechner in T3 **Settings → Environments → Linked environments → Link**. Prüfe im Dialogtitel, von welcher Umgebung die Verbindung ausgeht.
2. Trage unter **Address** die T3-Adresse des Ziels ein, etwa `https://<hostname>.<tailnet>.ts.net:8443`. Bei Jobra AI-Dev findest du sie im Browser nach **T3 öffnen**. Übernimm nur die Adresse bis einschließlich Port, ohne Seitenpfad oder Kopplungscode.
3. Falls **Pairing code** erscheint, erzeuge auf dem Ziel eine neue Freigabe unter **Settings → Sharing & access → Authorized clients → Create link**. Wähle **Copy code only** und füge den Code ausschließlich im Kopplungsdialog ein. Wähle für den ersten Test **Supervised** und bestätige mit **Link**. Die Verknüpfung gilt zunächst in einer Richtung.

**Fehler „is plain http“** – T3 verbindet sich [unverschlüsselt nur mit dem eigenen Rechner oder einer Tailscale-Adresse](https://github.com/pingdotgg/t3code/blob/v0.1.16/apps/server/src/peer/PeerLinks.ts#L174-L201). Das lässt sich in Version 0.1.16 nicht abschalten. Verwende die HTTPS-Adresse aus dem Tailnet. Bei **Nur dieser PC** gibt es keine solche Adresse, wähle bei der Installation [**2 · Tailscale**](installation.md#fernzugriff).

## Wenn es hakt

- **Link abgelaufen oder bereits verwendet** – Erstelle im T3-Tab des Servers einen neuen Link. Jede App und jeder Browser braucht eine eigene Kopplung.
- **Verbindung fehlgeschlagen** – Prüfe auf dem PC, ob sich die T3-Adresse mit `:8443` im Browser öffnen lässt. Der Hub auf Port `443` und T3 auf Port `8443` müssen im Tailnet separat erreichbar sein.
- **Nur lokale Projekte sichtbar** – Prüfe unter **Settings → Environments**, ob die Serverumgebung verbunden ist. Wähle beim Öffnen des Projekts diese Umgebung aus. **Linked environments** dient der Zusammenarbeit zwischen Agenten auf verschiedenen Rechnern und ist für den Zugriff über die App nicht erforderlich.
- **Zugriff entziehen** – Öffne auf der Serverseite **Settings → Sharing & access → Authorized clients** und wähle bei der betreffenden Sitzung **Revoke**.

Die Menünamen beziehen sich auf [T3 Code 0.1.16](https://github.com/pingdotgg/t3code/blob/v0.1.16/docs/user/remote-access.md) und den [Dialog zum Hinzufügen einer Umgebung](https://github.com/pingdotgg/t3code/blob/v0.1.16/apps/web/src/components/settings/AddEnvironmentDialog.tsx).
