# Installation auf Linux

[Jobra AI-Dev](../README.md) · [Windows mit WSL 2](windows.md) · [Hostinger Docker Manager](hostinger.md) · [Hub bedienen](../hub/README.md) · [Betrieb und Updates](betrieb.md)

## Schnellstart

Du brauchst Git, Python 3.9 oder neuer und eine laufende [Docker Engine](https://docs.docker.com/engine/install/) mit Compose ab v2. Für **Nur dieser PC** ist [Engine 28 oder neuer](https://docs.docker.com/engine/network/port-publishing/) erforderlich. Verwende einen normalen Benutzer mit Zugriff auf Docker. Rootless Docker und `userns-remap` eignen sich für diese Installation nicht.

Führe diese Befehle auf dem Rechner aus, auf dem Docker läuft. Das Repository ist derzeit privat; zum Klonen brauchst du einen berechtigten GitHub-Zugang.

~~~sh
git clone https://github.com/prodevcon/jobra-ai-dev-vps.git jobra-ai-dev
cd jobra-ai-dev
./setup.sh
~~~

Wenn bereits eigene Git-Repositories unter `./data/projects/<bereich>/<projekt>` liegen, bietet der Assistent den [einmaligen Import in T3](workspace.md#eigene-projekte-einbinden) an. Dabei überspringt er die Beispielprojekte.

1. **Namen und Beispiele wählen.** Mit Enter übernimmst du `aidev`, den [gemeinsamen Projektordner](workspace.md#neue-projekte-in-t3-und-im-hub) `projekte` und die beiden Beispiele. Für den Ordner unter `./data/projects` sind bis zu 64 Kleinbuchstaben, Ziffern, Bindestriche und Unterstriche erlaubt. Beginne mit einem Buchstaben oder einer Ziffer.
2. **Zugriff wählen.** Für **1 · Nur dieser PC** wählst du einen Benutzernamen (mit Enter `aidev`) und ein Hub-Passwort mit mindestens zwölf Zeichen. Für **2 · Tailscale** brauchst du die [Angaben für den Fernzugriff](#fernzugriff).
3. **Installation bestätigen.** Prüfe Ziel und Adresse. Der Assistent legt die Konfiguration an, baut die Images und prüft Dienste und Sandbox. Bei aktivem AppArmor fragt er gegebenenfalls nach Erlaubnis, das [Workspace-Profil](../config/sandbox/README.md) mit `sudo` zu installieren. Der erste Build kann einige Minuten dauern.
4. **Adresse öffnen.** Lokal meldest du dich mit diesem Benutzernamen und Passwort an. Im Tailnet verwendest du deinen Tailscale-Login. Folge im Hub den [ersten Schritten](../hub/README.md#erste-schritte). Für den ersten Modellaufruf brauchst du ein Konto beim gewünschten Anbieter.

Du brauchst keine Dateien vorzubereiten. Der Assistent legt die Einstellungen in `.env` und die Zugangsdaten unter `secrets/` ab. Lass das Verzeichnis am gewählten Ort.

## Lokale Anbieteranmeldung

Bei **Nur dieser PC** öffnest du den Hub über die ausgegebene Adresse, zum Beispiel `http://127.0.0.1:8170`. Wähle **Verbindungshilfe → Dieses Gerät mit T3 koppeln**. T3 öffnet sich unter `t3.localhost`. Nach dem Wechsel von einer älteren Installation ist diese Kopplung einmal pro Browser nötig.

Codex meldest du lokal per Gerätecode an. Gib den Code nur auf der von Codex angezeigten OpenAI-Seite ein. Falls nötig, aktiviere die [Gerätecode-Anmeldung](https://developers.openai.com/codex/auth/) in ChatGPT oder lasse sie für deinen Arbeitsbereich freigeben.

Falls du in T3 **Use a terminal** wählst, verwende für Codex `codex login --device-auth`. Alternativ kannst du im Installationsverzeichnis unter Linux `scripts/connect.sh codex` ausführen.

## Fernzugriff

Wähle **Tailscale**, wenn der Hub auf einem Server laufen oder auch vom Handy erreichbar sein soll. Aktiviere [MagicDNS und HTTPS](https://login.tailscale.com/admin/dns) und verbinde die Endgeräte mit deinem Tailnet. Halte die Domain wie `beispiel.ts.net`, deinen Tailscale-Login und einen [einmalig verwendbaren Schlüssel](https://login.tailscale.com/admin/settings/keys) für ein dauerhaftes Gerät bereit. Gib den Schlüssel nur in der verdeckten Abfrage ein. Begrenze den Zugriff auf die vorgesehenen Geräte und Personen.

Wenn du T3 Code bereits auf deinem Rechner nutzt, kannst du [die Serverumgebung mit deiner Desktop-App koppeln](t3-client.md).

Der Installationsname wird zum Gerätenamen im Tailnet. Vergibt Tailscale einen anderen Namen, etwa `aidev-1`, übernimmt der Assistent ihn. Verwende die am Ende angezeigten Adressen.

## Wenn es hakt

Unter Linux prüfst du mit `./doctor.sh` die Installation ohne Neustart. Meldet die Diagnose einen [abweichenden Tailscale-Gerätenamen](#fernzugriff), starte `./setup.sh` erneut. Unter Windows verwende die [PowerShell-Befehle](windows.md#installation-prüfen-und-erneut-starten). Ist der Build abgebrochen, führe `./setup.sh` im selben Ordner erneut aus. Der Assistent verwendet seine vorhandenen Einstellungen weiter. Für [Updates](betrieb.md#sicherung-und-updates) gibt es `./update.sh`.

<details>
<summary>Manuelle Einrichtung für bestehende Installationen und eigene Tailscale-Konfigurationen</summary>

Die folgenden Schritte sind eine Alternative zum Assistenten. Wenn du ihn bereits verwendet hast, bist du fertig. Manuell eingerichtete Installationen verwenden weiter `scripts/up.sh`.

## 1. Docker und Benutzer prüfen

Es gelten die Voraussetzungen aus dem [Schnellstart](#schnellstart). Der Build lädt Images und Pakete aus dem Internet. Der Workspace hat standardmäßig 4 GiB Arbeitsspeicher und bis zu 1 GiB temporären Speicher. Für Git, Builds und Datenbanken empfiehlt sich eine SSD.

Wähle pro Installation ein eigenes Verzeichnis und einen freien Compose-Projektnamen. Der Bind Mount setzt gleiche Benutzer- und Gruppenkennungen auf Host und in den Containern voraus. Prüfe mit den folgenden Befehlen das Docker-Ziel und bestehende Installationen.

~~~sh
id -u
id -g
docker context show
docker info --format '{{.ID}}'
docker compose version
docker compose ls
test -f .env || cp .env.example .env
~~~

**Codex und T3-Browser.** Der Workspace verwendet das [Seccomp-Profil](../config/sandbox/seccomp.json) für die Sandbox von Codex und Chrome. Prüfe und installiere auf einem Linux-Host mit aktivem AppArmor einmalig das zusätzliche [Workspace-Profil](../config/sandbox/aidev-workspace-v1). Der Installer lädt nur dieses Profil. Er ersetzt kein bestehendes Profil und ändert keine Kernelparameter. Auf Hosts ohne AppArmor entfällt die Installation.

~~~sh
docker info --format '{{json .SecurityOptions}}'
# Nur bei aktivem AppArmor
sudo ./scripts/install-workspace-profile.sh
~~~

Der Kernel muss unprivilegierte Benutzer-Namensräume unterstützen. Der Workspace behält `cap_drop: ALL`, `no-new-privileges` und ein schreibgeschütztes Basisdateisystem. Hub, Timer und Tailscale verwenden weiterhin die Standardprofile. Nach dem Start prüft `docker compose exec -T workspace sh < tests/sandbox.sh` ohne Modellaufruf die Schreibgrenzen von Codex. Prüfe bei Fehlern zuerst die Zuordnung der Profile und den Kernel. Die Browser-Sandbox bleibt eingeschaltet.

Setze in `.env` jede Variable genau einmal. Die [Beispieldatei](../.env.example) enthält die Voreinstellungen.

| Variable | Bedeutung |
|---|---|
| `AIDEV_INSTANCE` | Eindeutiger Compose-Projektname. Bei Updates beibehalten, damit die Volumes erhalten bleiben. |
| `AIDEV_UID` und `AIDEV_GID` | Ausgaben von `id -u` und `id -g` des Projektbesitzers. Beide Werte müssen größer als null sein. |
| `AIDEV_SEED_DEMO` | `1` legt zwei Beispiele an und registriert sie in T3. `0` lässt die Projektbasis leer. Vorhandene Ordner bleiben erhalten. |
| `AIDEV_WORKSPACE_HOSTNAME` | In T3 angezeigter Rechnername, standardmäßig `aidev`. |
| `AIDEV_WORKSPACE_MEM` und `AIDEV_WORKSPACE_TMP` | Speichergrenzen des Workspace. |
| `AIDEV_DISPATCHER` | `t3` für die Arbeit mit den verbundenen Anbietern. `simulated` ist für isolierte Tests vorgesehen. |
| `AIDEV_BRAND` | Optionaler Name in Titel und Kopfzeile des Hubs, höchstens 60 Zeichen. Ohne Angabe `Jobra AI-Dev`. |

## 2. Tailscale einrichten

Aktiviere MagicDNS und HTTPS im Tailnet. Begrenze den Zugriff auf beide Ports auf die vorgesehenen Personen und Geräte. Wer im Hub Aufträge starten darf, kann die verbundenen Anbieter und alle eingebundenen Projekte nutzen. Für gegenseitig nicht vertrauenswürdige Benutzer sind getrennte Installationen erforderlich.

Verwende einen eigenen Gerätenamen und einen Tailscale-Anmeldeschlüssel für diese Installation. Bereite das Verzeichnis mit den folgenden Befehlen vor und speichere den Schlüssel über einen privaten Weg in `secrets/ts_authkey`.

~~~sh
mkdir -p secrets
chmod 700 secrets
~~~

Lege dort nur die Secrets dieser Installation ab. Das Startskript macht die Dateien für die Containerbenutzer lesbar und schützt auf dem Host das Verzeichnis mit `0700`. Halte den Schlüssel aus Git, Images, Protokollen und `.env` heraus.

Setze für einen einzelnen Benutzer die folgenden Werte in `.env`. Ersetze die vorhandenen Zeilen für `AIDEV_HUB_HOSTS` und `AIDEV_TS_HOSTNAME`, damit jeder Schlüssel nur einmal aktiv ist. Passe die Platzhalter und den Beispiel-Login an.

~~~dotenv
COMPOSE_PROFILES=tailscale
AIDEV_TAILSCALE_PROXY=http://workspace-egress:1055
AIDEV_TS_HOSTNAME=<hostname>
AIDEV_HUB_HOSTS=hub,<hostname>.<tailnet>.ts.net
AIDEV_HUB_USERS=person@example.invalid
AIDEV_T3_URL=https://<hostname>.<tailnet>.ts.net:8443
AIDEV_PAIRING=1
~~~

Belasse `hub` für interne Abfragen in der Hostliste. Trenne mehrere zugelassene Tailscale-Logins mit Kommas und setze dann `AIDEV_PAIRING=0`. Die Loginliste gilt für den Hub. T3 prüft die eigene Gerätekopplung. Ohne Tailscale-Profil und ohne Loginliste ist die Oberfläche nur im Hub-Container über Loopback erreichbar. Compose veröffentlicht keine Hostports.

**Vom Workspace ins Tailnet.** `AIDEV_TAILSCALE_PROXY` setzt `http_proxy` und `https_proxy` im Workspace. Programme mit HTTP-Proxy-Unterstützung erreichen freigegebene Ziele über den vollständigen MagicDNS-Namen oder die Tailscale-IP. Es gelten die Zugriffsregeln des Tailscale-Geräts und des Agenten. Ohne Tailscale-Profil lässt du die Variable weg.

<details>
<summary>Welche Verbindungen laufen über den Proxy?</summary>

Der Proxy lauscht im Docker-Netz `egress`. Er löst Namen aus der Tailscale-Geräteliste auf, prüft die Zieladresse und leitet Tailnet-Anfragen über den lokalen Userspace-Proxy weiter. Öffentliche HTTP(S)-Ziele gehen über den regulären Internetzugang. Die TLS-Verbindung bleibt zwischen Client und Ziel bestehen.

Private Docker-Adressen, Link-Local und Loopback sind als Proxyziele gesperrt. Lokale Entwicklungsserver über `localhost` erreicht der Workspace direkt. Für Programme ohne Proxy-Unterstützung, direkte SSH-Verbindungen und UDP gibt es keine zusätzliche Route.

</details>

## 3. Starten und Geräte koppeln

~~~sh
scripts/up.sh
docker compose ps
scripts/connect.sh status
~~~

[Das Startskript](../scripts/up.sh) prüft die Compose-Konfiguration und die Besitzerrechte, legt `./data/projects` und den internen Hub-Token bei Bedarf an, baut die Images und startet die Dienste. Halte Statusausgaben und Kopplungslinks privat.

1. Prüfe den tatsächlichen Gerätenamen mit `docker compose exec tailscale tailscale --socket=/tmp/tailscaled.sock status --self --peers=false`. Passe bei Abweichungen Hostliste und T3-Adresse an und führe `scripts/up.sh` erneut aus.
2. Verbinde auf dem Endgerät Tailscale und öffne `https://<hostname>.<tailnet>.ts.net/`.
3. Wähle bei einem erlaubten Login und aktivierter Kopplung im Hub **Verbindungshilfe → Dieses Gerät mit T3 koppeln**. Die Freigabe gilt einmalig für zwei Minuten. Alternativ erzeugt `scripts/connect.sh pair tablet` einen zehn Minuten gültigen Link. Verwende für jedes Gerät einen eigenen Link.
4. Aktiviere in der [T3-Einrichtung](../hub/README.md#erste-schritte) einen Anbieter und melde dich an. Falls T3 direkt einen Entwurf öffnet, rufe `/welcome` an der T3-Adresse auf. Für die Anmeldung nach der Aktivierung stehen alternativ `scripts/connect.sh codex` und `scripts/connect.sh claude` bereit. Installiere Antigravity bei Bedarf in T3 und melde dich an. Führe danach bei ruhenden Agenten `docker compose exec workspace sync-tools` aus.
5. Prüfe unter **Verbindungshilfe → T3-Modelle und Werkzeuge**, ob ein Modell verfügbar ist. Mit den Beispieldaten kannst du jetzt [Projekt A testen](../hub/README.md#erster-test-mit-projekt-a). Für eigene Repositories bindest du zuerst [ein Projekt ein](workspace.md#eigene-projekte-einbinden).

Die Gerätekopplung erlaubt den Zugang zu T3. Die Anmeldung beim Modellanbieter erfolgt separat. Kopplungen und Sitzungen verwaltest du im Workspace mit `t3 auth pairing` und `t3 auth session`. Die Bridge nutzt eine eigene kurzlebige Sitzung.

</details>
