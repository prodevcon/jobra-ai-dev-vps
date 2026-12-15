# Arbeitsregeln

Die [README](README.md) verlinkt [Installation](docs/installation.md) und [Betrieb](docs/betrieb.md). Der [Hub-Leitfaden](hub/README.md) erklärt die Bedienung. Bei Abweichungen haben der aktuelle Auftrag und die hier dokumentierten Betriebsgrenzen Vorrang. Dokumentation auf Deutsch, Code-Kommentare und JSDoc auf Englisch.

## Unabhängige Installation

- Gearbeitet und lokal getestet wird auf dem Branch `dev` oder in Worktrees davon. `main` enthält nur den geprüften Stand, der veröffentlicht werden darf, und erhält Änderungen ausschließlich per Fast-Forward von `dev`. Nicht direkt auf `main` committen.
- Die Entwicklung erfolgt lokal in diesem Projekt. Der lokale Docker-Stand darf einer entfernten Installation voraus sein. Auf entfernte Installationen nur bei einem ausdrücklich vom Benutzer beauftragten Deployment zugreifen. Das gilt auch für Statusabfragen und Vergleiche. Beim Deployment den geprüften Stand auf dem für das Ziel vorgesehenen Weg übertragen und dort prüfen, bei verwalteten Servern über die [Docker-Manager-API](docs/hostinger.md). Projekte, Anmeldungen und Gerätekopplungen bleiben je Installation getrennt.
- Alle Anwendungsdienste und ihre Abhängigkeiten in einer eigenständigen Compose-Installation betreiben. Eine Arbeitskopie ist keine Freigabe, den Stack auf dem Entwicklungsrechner zu starten.
- Keine bestehenden Dienste, Netze, Volumes, Jobs, Sitzungen, Anmeldungen, Agentenprofile, Projektbestände oder Systemkonfigurationen übernehmen, verändern oder im Test verwenden. Keine Weiterleitung an eine andere Installation, auch nicht bei Fehlern.
- Für Laufzeittests eine separate Testumgebung mit eigener Docker Engine und synthetischen Daten nutzen. Bei fehlendem oder unklarem Ziel sicher abbrechen. Keine privilegierten Container, kein Host-Netz und kein Zugriff auf den Docker-Socket des Hosts für die Anwendung.
- In einer Installation teilen sich die Projektordner eine gemeinsame Arbeitsbasis. Je Projekt ein eigenes Git-Repository. Die Ordner sind für die Agenten projektübergreifend zugänglich. Der Auftrag bestimmt, welche Repositories geändert werden.
- Fernzugriff nur über Tailscale. Zugangsdaten ausschließlich über private lokale Mechanismen oder den Secret-Dialog bereitstellen. Keine Geheimnisse in Git, Images, Browserdaten, Diagnoseausgaben oder Beispielen.

## Übernahme und Verbesserung von Code

- Code aus anderen Quellen darf nach Prüfung von Herkunft, Nutzungsrechten, Abhängigkeiten und Sicherheit übernommen werden. Nur die Fassung in diesem Repository bearbeiten. Herkunft und Lizenz unter [Lizenz und Herkunft](docs/lizenzen.md) nachtragen und den Lizenztext beilegen. Keine Laufzeitabhängigkeit von der Quelle einführen.
- Lokale Namen, Kunden- und Projektdaten, Pfade, Hosts, Netzkennungen, Ports der Quelle, Konten, Screenshots, Bilder und Markenzeichen entfernen. Das gilt ebenso für Tests, Kommentare, Beispieldaten, Dateinamen und Bildmetadaten. Eigene neutrale Platzhalter für Logo und Icons vorsehen.
- Zielwerte konfigurierbar machen. Kein stiller Rückgriff auf Hostverzeichnisse oder echte Endpunkte. Vor dem ersten Commit einer Übernahme auch unversionierte Dateien und erzeugte Paketbestandteile prüfen.
- Sicherheits- und Qualitätsverbesserungen im übernommenen Code eigenständig umsetzen, testen und knapp dokumentieren. Bei Fehlern an Berechtigungsgrenzen standardmäßig verweigern. Keine ungeprüfte Übernahme von Vollzugriff oder automatischen Anbieterwechseln.
- Nur eigene Änderungen thematisch committen. Keine zweite Aufgabenliste pflegen. Veröffentlichungen, Änderungen an bestehenden Installationen und produktive Rollouts gehören nicht zur lokalen Entwicklung und brauchen einen ausdrücklichen Auftrag.

## Inline-Dokumentation

- Code-Kommentare und Docstrings auf Englisch schreiben. Bei komplexen Modulen und Klassen die Verantwortung und die Grenzen zu anderen Komponenten beschreiben.
- Bei öffentlichen Schnittstellen und erklärungsbedürftigen Funktionen Zweck, Eingaben, optionale Werte, Einheiten, Rückgaben, Fehler und Seiteneffekte dokumentieren, soweit sie für Aufrufer relevant sind. Typen und offensichtliche Abläufe nicht wiederholen.
- Direkt an der betreffenden Stelle erklären, warum eine Bedingung, ein Grenzwert oder eine Reihenfolge nötig ist. Besonders auf Berechtigungen, parallele Zugriffe, Wiederholungen und Datenverlust achten. In Tests den Sonderfall erklären, falls der Testname ihn offenlässt.
- JavaScript einschließlich MJS und CJS mit JSDoc dokumentieren. Bei Bedarf `@param`, `@returns`, `@throws` und `@typedef` verwenden. Für Python PEP 257 mit Google-Style-Abschnitten verwenden, für Go die Go-Doc-Konventionen. Bei Shell-Funktionen relevante Argumente, Ausgabe und Exit-Status angeben.
- In YAML, HTML und CSS nur erklärungsbedürftige Konfigurationen, Abschnitte und Abhängigkeiten kommentieren. Generierte Dateien und fremde Bibliotheken auslassen.
- Kommentare bei Änderungen mit dem tatsächlichen Verhalten abgleichen. Veraltete Aussagen korrigieren und unbelegte Zusicherungen vermeiden. Bei reinen Dokumentationsänderungen prüfen, dass die Programmlogik unverändert bleibt.
