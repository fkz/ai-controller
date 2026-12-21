# AI Controller

Ein kleiner Dienst für einen einzelnen vertrauenswürdigen Nutzer. Die Steuerung läuft auf einem dauerhaften Rechner. Jedes Projekt hat eine Codex-Unterhaltung und höchstens eine aktive Hetzner-VM. Der erste Prompt startet die VM. Weitere Prompts verwenden die gleiche ACP-Session. Nach einem erfolgreichen Stop liegen die Dateien auf einer Hetzner Storage Box, während SQLite den Chat auf dem Controller verfügbar hält.

## Lokal starten

Python 3.11+, OpenSSH mit SFTP und ein beschreibbares, dauerhaftes Arbeitsverzeichnis werden benötigt. Alle Befehle im Projektverzeichnis ausführen.

```sh
mkdir -p -m 700 .secrets
export CREDENTIALS_DIRECTORY="$PWD/.secrets"
export STORAGE_BOX=u12345@u12345.your-storagebox.de
python3 api.py
```

Der Controller lauscht auf 127.0.0.1:8765 und erzeugt beim ersten Start unter `.state/` einen Bearer-Token, einen SSH-Schlüssel für die Worker und eine SQLite-Datei. Bei der ersten VM registriert der Controller den öffentlichen Worker-Schlüssel im Hetzner-Projekt unter einem Namen mit dem Präfix `ai-controller-`. Der Schlüssel wird bei weiteren Starts geprüft und wiederverwendet. Bei Stilllegung des Controllers diesen Schlüssel im Projekt entfernen. Projektverwaltung und Historie funktionieren ohne Cloud-Zugang. Zum Starten von VMs braucht man folgende Konfiguration.

- `.secrets/hcloud` enthält ein [Hetzner Cloud API-Token](https://console.hetzner.cloud/) mit Lesen und Schreiben aus einem separaten Projekt. Ein Storage-Box-Verwaltungstoken eignet sich dafür nicht.
- `.secrets/openai` enthält den OpenAI-API-Key für Codex. Der Controller sendet ihn per SSH an den Worker. Nur für Projekte im API-Key-Modus erforderlich.
- Die Dateien `.secrets/storage-key` und `.secrets/known-hosts` enthalten den privaten Subaccount-Schlüssel und den geprüften Hosteintrag für Port 23. Der lokale SSH-Client muss die Storage Box per SFTP auf Port 23 mit geprüftem Hostschlüssel und ohne Passworteingabe erreichen. Möglichst einen dedizierten Subaccount verwenden. Das Zielverzeichnis ist relativ zum SFTP-Home und über `BOX_DIR` konfigurierbar (Standard `ai-projects`).
- Dateirechte auf 0600 beschränken. Keine Zugangsdaten ins Repo schreiben.

## Apps

### Desktop mit Nix

Auf x86_64-Linux im lokalen Checkout mit aktivierten Flakes installieren und starten.

```sh
nix profile add .#ai-controller
ai-controller
```

Zum einmaligen Ausprobieren genügt `nix run .`. Das Paket enthält einen Starter für das Anwendungsmenü. Die Installation aus dem privaten Repository ohne lokalen Checkout setzt GitHub-Zugriff über SSH voraus.

```sh
nix profile add 'git+ssh://git@github.com/fkz/ai-controller.git?ref=main#ai-controller'
```

In einer NixOS-Flake mit dem Input `ai-controller` kann das Paket über `environment.systemPackages = [ ai-controller.packages.x86_64-linux.ai-controller ];` eingebunden werden. Der separate Dienst ist über `nixosModules.default` verfügbar.

### GitHub Actions

[Build apps](https://github.com/fkz/ai-controller/actions/workflows/apps.yml) baut beide Clients bei Pushes auf `main`, bei Pull Requests und über **Run workflow**. Der Desktop-Job prüft die Flake und baut das Nix-Paket. Die Installation erfolgt direkt aus dem Quellcode. Die Android-APK liegt 14 Tage unter **Artifacts** des jeweiligen Laufs. Jeder CI-Lauf erzeugt einen eigenen Debug-Schlüssel. Für den Wechsel zwischen diesen Testversionen muss die vorherige App gegebenenfalls deinstalliert werden. Dabei bleiben Projekte und Chats auf dem Controller erhalten.

### Android lokal bauen

Für Android ab Version 9 mit aktuellem System-WebView, JDK 21, Android SDK Platform 35 und Build Tools 35.0.0 das Skript `clients/android/build.sh` ausführen. Optional `ANDROID_HOME` setzen. Das Ergebnis ist eine lokal signierte Testversion unter `dist/ai-controller-debug.apk`. Für Updates den lokalen Testschlüssel in `.secrets/android-debug.p12` behalten. Er gehört nicht in eine öffentliche Distribution.

Beide Apps erwarten die Basisadresse ohne Pfad und den Controller-Token aus `.state/api-token`. Der Token wird für die App-Sitzung im Speicher gehalten. Android benötigt HTTPS mit einem vertrauenswürdigen Zertifikat. Für Fernzugriff den Controller hinter einem privaten HTTPS-Reverse-Proxy betreiben, etwa im VPN. Lange Zeitlimits für Start, Chat und Sicherung vorsehen. Der Dienst bindet weiterhin nur an Loopback. Die Apps melden sich mit dem Controller-Token an und erhalten dadurch auch Zugriff auf kostenpflichtige VM-Aktionen.

**Neues Projekt → ChatGPT-Abo → Anlegen** erstellt zunächst nur das Projekt. Beim ersten Prompt auf einer neuen VM zeigt die App einen Gerätecode. In der App auf „OpenAI öffnen“ klicken und den selbst angeforderten Code bei OpenAI eingeben. Gegebenenfalls die Geräteanmeldung in den ChatGPT-Sicherheitseinstellungen erlauben. Die Anmeldung erfolgt über den Codex-Adapter auf der VM und folgt den [Bedingungen und Limits des ChatGPT-Plans](https://developers.openai.com/codex/auth/). Der Controller hält den Code nur im Arbeitsspeicher. Die Datei `.codex/auth.json` bleibt von der Sicherung ausgeschlossen. Nur vertrauenswürdige Projekte ausführen, da der Worker während der Sitzung Zugriff auf die Anmeldung hat. Nach einem VM-Wechsel erneut anmelden.

## Automatischer Stopp

Der Controller prüft jede Minute auf Inaktivität. Standard sind 30 Minuten ab Abschluss des letzten Starts oder Chat-Turns. Änderungen im Arbeitsverzeichnis einschließlich neuer, geänderter oder gelöschter Dateien verlängern die Frist. Die Prüfung verwendet Dateimetadaten auf der VM. Laufende Chat-Turns sind geschützt. Lesezugriffe der Apps auf den Verlauf verlängern die Frist nicht. Eine ACP-Verbindung ohne Meldungen wird nach 30 Minuten abgebrochen.

Nach Ablauf sichert der Controller das Projekt und löscht die VM nach erfolgreicher Prüfung. Bei Fehlern bleibt der Zustand sichtbar und der Controller versucht den Stopp erneut. Während Controller-Ausfällen, bei dauernden Dateiänderungen oder bei fehlgeschlagenen Backups können weiterhin Kosten anfallen. Die automatische Abschaltung erfordert einen laufenden Controller. Die Frist ist mit `IDLE_MINUTES` oder `services.ai-controller.idleMinutes` konfigurierbar.

## API

In einer zweiten Shell im gleichen Verzeichnis ausführen. Die ersten beiden Aufrufe sind kostenfrei. Das Shell-Beispiel nutzt den expliziten API-Key-Modus mit separater Abrechnung und startet eine kostenpflichtige VM. Ohne das Feld `auth` wählen neue Projekte ChatGPT. Bei diesem Modus während des ersten Chat-Aufrufs in einer zweiten Shell `GET /projects/{id}/login` abfragen und den Code bei https://auth.openai.com/codex/device eingeben. Bereits vorhandene Projekte ohne gespeichertes Auth-Feld bleiben im API-Key-Modus.

```sh
api() {
  curl --fail-with-body -sS -H "Authorization: Bearer $(cat .state/api-token)" \
    "http://127.0.0.1:8765/projects$1" "${@:2}"
}
id=$(api "" --json '{"name":"demo","auth":"api-key"}' | jq -r .id)
api ""
api "/$id/chat" --json '{"prompt":"Schreibe Hallo in hallo.txt"}'
api "/$id/stop" -X POST
api "/$id/history"
api "/$id/files"
api "/$id/download?path=hallo.txt" -o hallo.txt
# Erzeugt erneut eine kostenpflichtige VM und lädt die bisherige Session
api "/$id/chat" --json '{"prompt":"Ergänze die Datei um eine zweite Zeile"}'
api "/$id/stop" -X POST
```

Die Beispiele benötigen Bash, curl und jq. Mit `POST /projects/{id}/start` lässt sich die VM auch separat starten. Der Chat-Aufruf wartet auf das Ende des Turns und liefert den Abschlussgrund. Die Antwort steht als ACP-Events in `history`, auch während der Generierung. Dateipfade für Downloads URL-kodieren. Parallele Schreiboperationen auf dasselbe Projekt liefern HTTP 409.

**Kosten** laufen bis zum erfolgreichen Stop weiter. Ein Client-Abbruch stoppt die VM nicht. Standardmäßig wird Ubuntu 24.04 auf cx23 in fsn1 mit öffentlicher IPv4 angefordert. `SERVER_TYPE` und `LOCATION` überschreiben diese Werte. Der erste Start installiert npm, Node 22 und codex-acp 2.16.1 über cloud-init. Bei einem Fehler den Status mit GET /projects und die VM in der Cloud Console prüfen. Ein erneuter Start versucht die bereits angeforderte VM zu finden. Ein Stop im Zustand `starting` verwirft den unvollständigen Start und behält die vorherige Sicherung. Bei einem Fehler in `deleting` den Stop erneut anfordern.

## Sicherung und Wiederanlauf

Beim Stop beendet der Worker verbleibende Prozesse des Agenten und archiviert `/home/runner/workspace` sowie `.codex` ohne `.codex/auth.json`. Nur im Workspace abgelegte Dateien sind als separate Downloads verfügbar. Die API schreibt pro Stop ein neues Verzeichnis mit `state.tgz`, `manifest.json` (inklusive Historie, Session-ID und Dateizuordnung) und regulären Workspace-Dateien unter ihrem SHA-256-Wert. Git-Interna und Symlinks bleiben im Archiv. Über SFTP kann man Dateien direkt unter `BOX_DIR/Projekt-ID/Snapshot-ID/SHA256` abrufen. Der HTTP-Download liest die gewählte Datei über den Controller von der Box und prüft sie vor der Ausgabe.

Der Controller liest alle Uploads zur Prüfung zurück und speichert den letzten geprüften Stand in SQLite, bevor er die VM löscht. Bei einem Sicherungsfehler bleibt die VM bestehen. Der nächste Start prüft und entpackt das Archiv am selben Pfad. Der Client ruft ACP v1 `session/load` mit der bisherigen ID auf. Bei einem Ladefehler wird kein neuer Chat angelegt.

- Der Stand auf der Box entspricht dem letzten erfolgreichen Stop. Die SQLite-Daten und den Worker-Schlüssel separat sichern. Es gibt keinen automatischen Reimport bei Verlust der Controller-Datenbank.
- Für temporäre Kopien Platz für etwa das Doppelte aus Archivgröße plus entpackten Dateien vorhalten. Snapshots und unvollständige Uploads werden nicht automatisch bereinigt.
- SSH verschlüsselt den Transport. Dateien, Chatverläufe, Werkzeugausgaben und Projektgeheimnisse liegen ohne zusätzliche Anwendungsverschlüsselung auf der Box. Das erste SSH-Login zum Worker vertraut dem zuerst gesehenen Hostschlüssel. Nur eigene vertrauenswürdige Projekte ausführen. ACP-Berechtigungsanfragen werden abgelehnt. Keine laufenden Prozesse, Systempakete oder Dateien außerhalb der genannten Pfade werden wiederhergestellt.
- Die API ist für Loopback mit SSH-Tunnel ausgelegt. Kein öffentlicher HTTP-Endpunkt. Ein Token berechtigt zu allen Aktionen inklusive VM-Kosten.

## NixOS auf dem Hauptserver

Den privaten Flake per SSH als Input hinzufügen und in der bestehenden Modul-Liste verwenden. Der ausführende Nix-Benutzer braucht Lesezugriff auf GitHub. Die Revision wird in der Flake-Lockdatei des Hosts festgehalten.

```nix
inputs.ai-controller.url = "git+ssh://git@github.com/fkz/ai-controller.git";
# outputs um ai-controller ergänzen
# modules = [
#   ai-controller.nixosModules.default
#   { services.ai-controller = {
#       enable = true;
#       storageBox = "u12345@u12345.your-storagebox.de";
#     };
#   }
# ];
```

Vor der Aktivierung die benötigten Dateien auf dem Host bereitstellen. systemd lädt sie mit LoadCredential.

| Pfad | Inhalt |
|---|---|
| /var/secrets/ai-hcloud | Hetzner Cloud Projekt-Token |
| /var/secrets/ai-openai | Optional für API-Key-Projekte. Dafür `services.ai-controller.apiKeyFile` auf diesen Pfad setzen. |
| /var/secrets/storage-key | Privater Storage-Box-Schlüssel, über storageKey änderbar |
| /var/secrets/ai-known-hosts | Verifizierte known_hosts-Zeile für [hostname]:23 |

Der Dienst heißt `ai-controller.service`. Sein Arbeitsverzeichnis ist `/var/lib/ai-controller`. Der API-Token liegt dort in `.state/api-token`. Vom Laptop aus mit `ssh -N -L 8765:127.0.0.1:8765 user@hauptserver` verbinden.

## Tests

`python3 -m unittest -v` prüft die HTTP-API mit simulierten externen Diensten. `python3 test_box.py` schreibt echte Testdaten in ein zufälliges Testverzeichnis der konfigurierten Box, prüft die Rückübertragung und löscht die Testdateien nach Erfolg. `nix flake check` prüft den Modul-Export.
