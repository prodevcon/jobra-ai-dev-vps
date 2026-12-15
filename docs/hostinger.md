# Hostinger Docker Manager

[Jobra AI-Dev](../README.md) · [Probelauf](#1-lokal-ausprobieren) · [VPS vorbereiten](#3-vps-einmalig-vorbereiten) · [Updates](#spätere-updates) · [Fehler prüfen](#wenn-der-start-stockt)

Für eine Installation über Hostinger brauchst du einmalig Shell-Zugriff auf den VPS, eine private Container-Registry und ein Hostinger-API-Token. Der [Docker Manager](https://www.hostinger.com/support/hostinger-vps-how-to-manage-your-docker-projects/) erhält eine fertige Compose-Datei und lädt drei vorgebaute Images. Ein Link auf dieses GitHub-Repository allein genügt dafür [laut Hostinger](https://github.com/hostinger/api-cli/blob/main/docs/hostinger_vps_docker_create.md) nicht.

[build-images.sh](../scripts/build-images.sh) baut die Images für Hub, Workspace und Tailscale. Der Timer nutzt das Hub-Image. [deploy-hostinger.sh](../scripts/deploy-hostinger.sh) übermittelt die Konfiguration, wartet auf das Ergebnis und prüft die Container. Die Vorlage aktiviert die beiden Beispielprojekte, einen Hub-Login mit Gerätekopplung und 3 GiB Arbeitsspeicher für den Workspace.

## 1. Lokal ausprobieren

Im Projektverzeichnis auf dem Build-Rechner brauchst du Python 3.11 oder neuer mit PyYAML, etwa über das Paket `python3-yaml` unter Debian oder Ubuntu. Die beiden Probeläufe verwenden ausschließlich Beispieldaten. Sie benötigen weder Docker noch Zugangsdaten und stellen keine Netzwerkverbindung her.

~~~sh
scripts/build-images.sh --config .env.hostinger.example --push --dry-run
scripts/deploy-hostinger.sh --config .env.hostinger.example --create --dry-run
~~~

## 2. Ziel festlegen

Kopiere auf dem Build-Rechner die [Beispieldatei](../.env.hostinger.example) einmalig mit `cp -n .env.hostinger.example .env.hostinger`. Passe die Werte in der Kopie an. Pro Zeile gilt `NAME=Wert` ohne Anführungszeichen. Beide Skripte verwenden diese Datei unabhängig von der lokalen `.env`. Für weitere Installationen kannst du mit `--config` eine andere private Datei auswählen.

| Einstellung | Wert |
|---|---|
| `HOSTINGER_VPS_ID` | Numerische ID des Ziel-VPS. Die Beispiel-ID `0` sperrt den API-Zugriff. |
| `AIDEV_INSTANCE` | Freier Projekt- und Tailscale-Gerätename, z. B. `aidev-demo`. Nur Kleinbuchstaben, Ziffern und innere Bindestriche. |
| `AIDEV_FQDN`, `AIDEV_HUB_USERS` | Vollständiger MagicDNS-Name `<instanz>.<tailnet>.ts.net` und genau ein erlaubter Tailscale-Login als E-Mail-Adresse. |
| `AIDEV_REGISTRY`, `AIDEV_TAG` | Private Registry mit Namensraum, z. B. `ghcr.io/<organisation>`, und ein neuer, eindeutiger Tag pro Release. |
| `AIDEV_PLATFORM` | Auf dem VPS mit `uname -m` prüfen. Für `x86_64` wähle `linux/amd64`, für `aarch64` wähle `linux/arm64`. |
| `AIDEV_UID`, `AIDEV_GID` | Numerische Kennungen des Projektbesitzers auf dem **VPS**. Beide müssen größer als null sein und zum Image-Build passen. |

## 3. VPS einmalig vorbereiten

Stelle auf dem Zielserver Docker mit Compose v2 bereit. Prüfe [Kernel und AppArmor](installation.md#1-docker-und-benutzer-prüfen) und aktiviere [MagicDNS und HTTPS](installation.md#2-tailscale-einrichten). Verwende für die folgenden Befehle auf dem VPS das Verzeichnis der gleichen Release-Version mit `config/` und `scripts/`. Passe die drei Beispielwerte an. Das Anlegen bricht bei einem bereits vorhandenen Instanzverzeichnis ab.

~~~sh
(
  set -eu
  instance=aidev-demo
  uid=1000
  gid=1000
  base="/srv/aidev/$instance"
  sudo mkdir -p /srv/aidev
  sudo mkdir -m 0755 "$base"
  sudo install -d -m 0700 -o "$uid" -g "$gid" "$base/data/projects"
  sudo install -m 0644 config/sandbox/seccomp.json "$base/seccomp.json"
  sudo install -d -m 0700 "$base/secrets"
  sudoedit "$base/secrets/ts_authkey"
  sudo chmod 0600 "$base/secrets/ts_authkey"
)
~~~

Füge bei `sudoedit` ausschließlich einen einmal verwendbaren Tailscale-Schlüssel für ein dauerhaftes Gerät ein. Die Datei wird beim ersten Start nur in den Tailscale-Container und nur lesbar eingebunden. Der Projektordner auf dem VPS liegt unter `/srv/aidev/<instanz>/data/projects`, unabhängig vom Compose-Verzeichnis des Managers.

## 4. Zugänge trennen und Images hochladen

Verwende auf dem Build-Rechner eine lokale Docker Engine mit BuildKit für die Zielarchitektur. Melde dich mit `docker login <registry-host>` an. Richte für den VPS unter **Docker Manager → Credentials** einen eigenen [Lesezugang zur privaten Registry](https://www.hostinger.com/support/how-to-add-credentials-for-a-private-registry-in-docker-manager/) ein. Die drei Repositories heißen `aidev-hub`, `aidev-workspace` und `aidev-tailscale`.

Speichere dein [Hostinger-API-Token](https://developers.hostinger.com/) auf dem Build-Rechner als einzelne Zeile in `~/.config/jobra-ai-dev/hostinger-token` mit Dateirechten `0600`. Mit `--token-file` kannst du einen anderen privaten Pfad wählen. Halte alle Zugangsdaten aus Git, `.env.hostinger`, Shell-Verlauf und Build-Verzeichnissen fern.

~~~sh
scripts/build-images.sh --push --dry-run
scripts/deploy-hostinger.sh --create --dry-run
~~~

Vergleiche VPS-ID, Projektnamen und Image-Namen mit deiner Konfiguration. Wenn die Angaben stimmen, starte den Upload.

~~~sh
scripts/build-images.sh --push
~~~

Ohne `--push` baut das Skript nur lokal. Der Upload beginnt erst nach drei erfolgreichen Builds.

## 5. Erstinstallation und Anmeldung abschließen

Führe die Bereitstellung auf dem Build-Rechner aus. Hostinger kann ein gleichnamiges Projekt ersetzen. `--create` prüft vorher die Projektliste und bricht bei einem Treffer ab. Starte währenddessen keine parallele Bereitstellung für denselben Namen.

~~~sh
scripts/deploy-hostinger.sh --create
~~~

Prüfe im Tailnet den Gerätenamen und öffne `https://<instanz>.<tailnet>.ts.net/`. Sobald das Gerät angemeldet ist, entferne die Einbindung des Schlüssels mit derselben Konfiguration und demselben Image-Tag.

~~~sh
scripts/deploy-hostinger.sh --update
scripts/deploy-hostinger.sh --status
~~~

Lösche nach erfolgreicher Prüfung auf dem VPS die verbrauchte Datei `/srv/aidev/<instanz>/secrets/ts_authkey`. Die Geräteidentität bleibt im Volume `ts-state`. Öffne im Hub **Verbindungshilfe → Dieses Gerät mit T3 koppeln**, melde über **T3 öffnen** einen Anbieter an und prüfe die [erste Aufgabe](../hub/README.md#erster-test-mit-projekt-a).

Du kannst den Workspace jetzt auch [in deiner vorhandenen T3-Code-App unter Windows oder Linux hinzufügen](t3-client.md).

## Spätere Updates

Schließe laufende Aufgaben ab und [sichere die Daten](betrieb.md#sicherung-und-updates), einschließlich der Projekte unter `/srv/aidev/<instanz>/data/projects`. Behalte VPS, Instanzname, Gerätename, UID und GID bei. Gleiche bei einer neuen Version die Sicherheitsprofile auf dem VPS ab und setze in `.env.hostinger` einen neuen Tag.

~~~sh
scripts/build-images.sh --push
scripts/deploy-hostinger.sh --update
~~~

`--update` prüft die gespeicherte Projektzuordnung und übermittelt die neue Compose-Vorlage einschließlich der [Review-Regeln](../config/reviews.toml). Für reine Änderungen der Regeln genügt der zweite Befehl. Manuelle Änderungen an der vom Manager verwalteten Compose-Datei werden überschrieben.

## Wenn der Start stockt

Das Skript wartet bis zu zehn Minuten auf die [API-Aktion](https://github.com/hostinger/api-python-sdk/blob/main/docs/VPSDockerManagerApi.md) und die vier erwarteten Container mit den richtigen Image-Tags. Hub, Workspace und Tailscale müssen zusätzlich ihren Healthcheck bestehen. Das Skript wiederholt Schreibzugriffe nicht automatisch.

Frage nach einem Abbruch mit `scripts/deploy-hostinger.sh --status` den aktuellen Stand ab. Prüfe anschließend die Projektprotokolle im Docker Manager. Achte dabei auf Registry-Lesezugriff, Zielarchitektur, Projektbesitzer und Sicherheitsprofile.

## Andere Docker Manager

[render-managed.py](../scripts/render-managed.py) erzeugt mit Python und PyYAML eine allgemeine Compose-Vorlage von höchstens 8 KiB. Stelle dem Manager `./data/projects` mit passender UID und GID sowie den absoluten Pfad zum Seccomp-Profil als `WORKSPACE_SECCOMP` bereit. Setze `AIDEV_INSTANCE`, `AIDEV_FQDN`, `AIDEV_HUB_USERS` und die fertigen Images als `HUB_IMAGE`, `WORKSPACE_IMAGE` und `TAILSCALE_IMAGE`. Für die erste Geräteanmeldung unterstützt diese Vorlage `AIDEV_ENROLL_KEY` über die private Secret-Verwaltung des Managers. Stelle danach ohne Schlüssel neu bereit.
