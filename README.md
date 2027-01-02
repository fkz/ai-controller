# Controller

Ein kleiner Dienst für einen einzelnen vertrauenswürdigen Nutzer. Die Steuerung läuft auf einem dauerhaften Rechner. Jedes Projekt unterstützt mehrere Chats mit Codex, Antigravity und Mistral Vibe und höchstens eine aktive Hetzner-VM. Der erste Prompt startet die VM. In der Seitenleiste ein Projekt aufklappen und einen Chat auswählen oder über **＋ Neuer Chat** anlegen. Chats eines Projekts laufen parallel auf derselben VM. Jeder Chat hat seine eigene ACP-Session, Modellauswahl, Rückfragen, Fortschrittsanzeige und Historie. Nach einem erfolgreichen Stop liegen die Dateien auf einer Hetzner Storage Box, während SQLite den Chat auf dem Controller verfügbar hält.

## Lokal starten

Python 3.11+, Codex CLI mit app-server für ChatGPT, Antigravity CLI 1.6.1 (agy) für die Google-Anmeldung, Mistral Vibe (`vibe-acp`) für Mistral-Chats, OpenSSH mit SFTP und ein beschreibbares, dauerhaftes Arbeitsverzeichnis werden benötigt. Alle Befehle im Projektverzeichnis ausführen.

```sh
mkdir -p -m 700 .secrets
export CREDENTIALS_DIRECTORY="$PWD/.secrets"
export STORAGE_BOX=u12345@u12345.your-storagebox.de
python3 api.py
```

Der Controller lauscht auf 127.0.0.1:8765 und erzeugt beim ersten Start unter `.state/` einen Bearer-Token, einen SSH-Schlüssel für die Worker und eine SQLite-Datei. Bei der ersten VM registriert der Controller den öffentlichen Worker-Schlüssel im Hetzner-Projekt unter einem Namen mit dem Präfix `ai-controller-`. Der Schlüssel wird bei weiteren Starts geprüft und wiederverwendet. Bei Stilllegung des Controllers diesen Schlüssel im Projekt entfernen. Projektverwaltung und Historie funktionieren ohne Cloud-Zugang. Zum Starten von VMs braucht man folgende Konfiguration.

- `.secrets/hcloud` enthält ein [Hetzner Cloud API-Token](https://console.hetzner.cloud/) mit Lesen und Schreiben aus einem separaten Projekt. Ein Storage-Box-Verwaltungstoken eignet sich dafür nicht.
- Für **Antigravity · Gemini-API-Key** den Gemini-API-Key in `.secrets/gemini` hinterlegen (NixOS: `services.ai-controller.geminiKeyFile`).
- Für **Mistral Vibe · Mistral-API-Key** den Mistral-API-Key in `.secrets/mistral` hinterlegen (NixOS: `services.ai-controller.mistralKeyFile`).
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

[Build apps](https://github.com/fkz/ai-controller/actions/workflows/apps.yml) baut beide Clients bei Pushes auf `main`, bei Pull Requests und über **Run workflow**. Der Desktop-Job prüft die Flake und baut das Nix-Paket. Die Installation erfolgt direkt aus dem Quellcode. Auf `main` steht die signierte `ai-controller.apk` 14 Tage unter **Artifacts** des jeweiligen Laufs bereit. Pull Requests und manuelle Builds anderer Branches prüfen das Android-Paket ohne Signierschlüssel.

### Android-Updates und Signatur

Unter **Einstellungen → Versionen** (Android **Versionen & Updates**) zeigen beide Apps die App-Version und nach erfolgreicher Verbindung die Serverversion. Die gemeinsame Versionsnummer steht in `VERSION` und wird manuell erhöht. Android zeigt zusätzlich den beim Build berechneten `versionCode` aus `git rev-list --count HEAD`. Ein erneuter Build desselben Commits behält die Nummer. Da alle erreichbaren Commits gezählt werden, steigt die Nummer auch nach Merges unabhängig von der Eltern-Reihenfolge streng monoton.

Ab 0.1.4 prüft Android beim App-Start und unter **Nach Updates suchen** die [öffentliche Versionsdatei](https://github.com/fkz/ai-controller/releases/latest/download/android.json). Dabei erhält GitHub die IP-Adresse, aber keine Controller-Zugangsdaten. Bei höherem Build erscheint ein Hinweis. **Jetzt aktualisieren** lädt die APK, prüft SHA-256, Paketnamen, Build und Signatur und startet die Installation. Beim ersten Mal ggf. Installationen aus dieser Quelle erlauben. Ab App-Version 0.1.14 fordert die App auf Android 12 und neuer das Update ohne weitere Rückfrage an. Falls Android eine Bestätigung verlangt, öffnet sich der Systemdialog. Unter Android 9 bis 11 ist die Bestätigung weiterhin nötig. Für ältere Apps einmal die [aktuelle APK](https://github.com/fkz/ai-controller/releases/latest/download/ai-controller.apk) manuell installieren. Ein GitHub-Konto ist nicht erforderlich.

Der signierte Workflow veröffentlicht pro neuem Build von `main` ein öffentliches GitHub Release `android-<versionCode>` mit APK und Versionsdatei. Das jeweils neueste Release muss beide Dateien enthalten.

Ab Version 0.1.2 verwenden die APKs von `main` und die signierten lokalen Builds dasselbe Zertifikat. Frühere GitHub-Builds verwendeten jeweils einen flüchtigen Schlüssel. Für den Umstieg von einer solchen Installation muss die App einmalig deinstalliert werden. Projekte und Chats bleiben auf dem Controller. Die Serveradresse und den Controller-Token für die erneute Verbindung bereithalten.

GitHub Actions liest `ANDROID_KEYSTORE_BASE64` und `ANDROID_KEYSTORE_PASSWORD` aus der auf `main` eingeschränkten Umgebung `android-signing`. Vor dem Upload prüft das Buildskript die APK-Signatur und den SHA-256-Fingerabdruck des Zertifikats. Bei fehlendem oder falschem Schlüssel bricht der Build ab. Der Android-Versionscode steigt mit der Gesamtzahl der erreichbaren Commits auf `main`. Dafür ist ein vollständiger Checkout erforderlich.

### Android lokal bauen

Für Android ab Version 9 mit aktuellem System-WebView, JDK 21, Android SDK Platform 35 und Build Tools 35.0.0 das Skript `clients/android/build.sh` ausführen. Optional `ANDROID_HOME` setzen. Das Ergebnis liegt unter `dist/ai-controller.apk`. Ohne Schlüssel kann man mit `clients/android/build.sh --check` Kompilierung und Ausrichtung prüfen.

Die Dateien `.secrets/android-signing.p12` und `.secrets/android-signing.pass` separat und geschützt sichern. GitHub zeigt gespeicherte Secrets später nicht mehr an. Zum Wiederherstellen der Secrets aus der Sicherung im Repository ausführen:

```sh
base64 -w0 .secrets/android-signing.p12 | gh secret set ANDROID_KEYSTORE_BASE64 --env android-signing
gh secret set ANDROID_KEYSTORE_PASSWORD --env android-signing < .secrets/android-signing.pass
```

Der frühere lokale Keystore `.secrets/android-debug.p12` enthält dieselbe private Schlüsselidentität und muss ebenfalls geschützt bleiben.

Beide Apps erwarten die Basisadresse ohne Pfad und den Controller-Token aus `.state/api-token`. Nach erfolgreicher Verbindung speichern beide Apps Adresse und Token lokal verschlüsselt und verbinden sich beim Start automatisch. Android nutzt den Android Keystore, der Desktop Electron safeStorage mit dem Systemschlüsselbund. Ohne sicheren Speicher gilt die Verbindung nur für die Sitzung. Unter **Einstellungen → Verbindung** löscht „Gespeicherte Verbindung löschen“ die lokale Anmeldung und startet die Oberfläche neu. Android benötigt HTTPS mit einem vertrauenswürdigen Zertifikat. Für Fernzugriff den Controller hinter einem privaten HTTPS-Reverse-Proxy betreiben, etwa im VPN. Lange Zeitlimits für Start, Chat und Sicherung vorsehen. Der Dienst bindet weiterhin nur an Loopback. Die Apps melden sich mit dem Controller-Token an und erhalten dadurch auch Zugriff auf kostenpflichtige VM-Aktionen.

### Antigravity-Freigaben

Auf Ubuntu-Workern mit eingeschränkten User-Namespaces lädt der Controller beim ersten Antigravity-Auftrag pro VM-Start das AppArmor-Profil `/etc/apparmor.d/ai-controller-agy`. Es erlaubt dem unter `/usr/local/bin/agy` installierten Programm, User-Namespaces für die Terminal-Sandbox anzulegen. Die systemweite Einschränkung bleibt aktiv. Das gilt auch für bereits laufende VMs nach einem Controller-Update.

Vor jedem Antigravity-Start ergänzt der Controller in `$HOME/.gemini/antigravity-cli/settings.json` unter `permissions.allow` automatisch die benötigten Sandbox- und Projekt-Regeln: auf NixOS-Workern die vorhandenen schreibgeschützten Pfade (`/nix/store`, `/run/current-system`, `/nix/var/nix/profiles`), in Chat-Worktrees die gemeinsamen `.git`-Verzeichnisse des Worktree-Basisrepos unter `/home/runner/workspace` (`write_file(...)`), den eigenen Controller-MCP-Server (`mcp(ai_controller/*)`, da Secrets und Skripte bereits eigene Controller-Freigaben haben) sowie für das Projekt gespeicherte Freigaberegeln (`agyAllowRules`), damit diese über alle Chats eines Projekts hinweg gelten. Bestehende Einstellungen bleiben erhalten.

Unter dem Eingabefeld wählst du pro Chat den Modus. Die Auswahl gilt ab dem nächsten Auftrag:
- **Auto (mit Prüfung)** (Standard): Erlaubt Änderungen und Sandbox-Befehle direkt. Eskaliert Antigravity dennoch eine Anfrage (`session/request_permission`), prüft der Controller sie zunächst in einer schnellen, werkzeuglosen Sitzung anhand deines Prompts und Chatverlaufs (analog zu Codex Guardian). Risikoarme, durch den Auftrag gedeckte Aktionen werden automatisch freigegeben und kurz im Verlauf protokolliert; destruktive, externe oder unklare Aktionen erscheinen mit Begründung als übersichtliche Freigabe-Karte im Chat. Fehlt Auto in der CLI, fällt der Controller auf **Änderungen erlauben** bzw. **Nachfragen** zurück.
- **Alles erlauben (VM)** (`bypass`): Startet `agy acp --dangerously-skip-permissions` und gibt Antigravity-Werkzeugaufrufe in der isolierten Worker-VM ohne Rückfrage frei. Controller-Secrets (`request_secret`) und isolierte Skripte (`run_script`) bleiben weiterhin durch ihre eigenen Freigaben geschützt.
- **Änderungen erlauben** (`accept-edits`) und **Nachfragen** (`default`): Fragen ohne automatische KI-Vorprüfung direkt im Chat nach.

Bei interaktiven Freigaben zeigt die App eine strukturierte Karte (Befehl als Codeblock, Pfade, Sandbox-Hinweis, optional aufklappbare Rohdaten) und erlaubt neben **Einmal erlauben** und **Für diesen Auftrag** bei sicheren Befehlspräfixen (ohne Shell-Verkettung) sowie MCP-Werkzeugen auch **Für dieses Projekt erlauben** (`GET/POST /projects/{id}/permissions`).

### Interaktive Rückfragen

Wenn Codex eine Rückfrage als Formular sendet, erscheint diese im jeweiligen Chat anstelle des Eingabefelds. Wähle eine Option oder gib eine eigene Antwort ein und drücke **Antwort senden**. **Überspringen** schließt die Rückfrage. Antworten werden im Chatverlauf gespeichert. Gib keine Zugangsdaten ein.

Controller und Client müssen die Funktion unterstützen. Der Client setzt beim Senden `supportsQuestions: true`. Der Controller wartet höchstens 25 Minuten auf die Antwort, bei kürzeren Codex-Fristen entsprechend weniger. Die VM bleibt währenddessen kostenpflichtig aktiv. Endet der ursprüngliche Zug vor einer asynchronen Antwort, sendet der Controller sie als Folgeauftrag in derselben Session. Prüfe den Werkzeugaufruf, wähle die Reichweite und bestätige die Freigabe oder wähle **Ablehnen**. Bei Befehlen kannst du identische Aufrufe bis zum Ende des laufenden Auftrags zulassen. Dauerfreigaben erscheinen nur, wenn Antigravity sie anbietet. Die CLI bestimmt deren Geltungsbereich. Ohne Bestätigung läuft die Anfrage nach 25 Minuten ab. Codex-Berechtigungsanfragen und als geheim markierte Formulare werden abgelehnt.

### Hilfsmodell (Convenience-LLM)

Unter **Einstellungen → Neue Chats → Hilfsmodell** wählst du Zugang und Modell für die Projekt- und Modellauswahl, automatische und manuell neu generierte Chattitel sowie Vorschläge für die nächste Nachricht. Titel und Vorschlag entstehen zusammen in einem Aufruf. Das Modell für deine eigentliche Unterhaltung bleibt davon unabhängig.

- **Automatisch** nutzt für Titel und Vorschläge den Zugang des Chats. Für die Projektauswahl wählt der Controller einen verbundenen Zugang. Codex verwendet `gpt-5.4-mini` mit niedriger Denkstufe. Antigravity sucht nach Hydrogen oder Flash, Mistral Vibe nach Small, Mini, Nano oder Flash. Der Controller wählt die niedrigste bekannte unterstützte Denkstufe.
- **Fester Zugang** übernimmt die bisherige Router-Auswahl (`newChat.routerAuth` und `routerModel`). Wenn du auch für Chats anderer Zugänge dasselbe Hilfsmodell verwenden möchtest, aktiviere die Freigabe für Chat-Auszüge (`shareChatContext`). Damit erhält der gewählte Zugang Auszüge aus Frage und Antwort bzw. beim manuellen Umbenennen aus dem Verlauf. Ohne Freigabe entfallen diese Funktionen für andere Zugänge.
- **Bei Ausfall** bleiben fertige Antworten erhalten. Der Controller überspringt automatische Titel und Vorschläge und greift bei der Projektwahl auf das zuletzt aktive Projekt zurück. Ein manuell angeforderter Titel meldet einen Fehler. Es gibt keinen zweiten Versuch mit dem Standardmodell.

### Vorschläge für die nächste Nachricht

Nach dem Abschluss eines Turns leitet der Controller in einer separaten, werkzeuglosen Sitzung optional einen kurzen Vorschlag für die nächste Nachricht ab (sofern sich aus der Antwort ein konkreter nächster Schritt ergibt) und liefert ihn in `GET /projects` unter `chats[].suggestion` aus. Ist das Eingabefeld im Chat leer, erscheint der Vorschlag ausgegraut im Textfeld, und anstelle des Senden-Buttons wird ein Übernehmen-Button (`↵`) angezeigt. Ein Klick (oder `Enter` im leeren Feld) übernimmt den Text zur weiteren Bearbeitung ins Eingabefeld und wechselt den Button in den Senden-Button (`↑`).

### Chats forken

Unter jeder abgeschlossenen Agenten-Antwort steht ein **Fork**-Button. Ein Klick ruft `POST /projects/{id}/fork` (`{"chatId": "...", "afterSeq": ...}`) auf und legt sofort (ohne eine gestoppte VM zu starten) einen neuen Chat mit dem bisherigen Verlauf bis einschließlich dieser Antwort sowie einem Verweis auf den Ursprungs-Chat an, sodass direkt eine alternative Nutzereingabe gesendet werden kann. Beim ersten Prompt im geforkten Chat zweigt der Worker das Git-Arbeitsverzeichnis (inklusive lokaler Änderungen) vom Ursprungs-Chat ab und verzweigt die Agenten-Sitzung per ACP `session/fork` (für Codex und Antigravity) genau hinter der gewählten Antwort. Kopierte Verlaufseinträge werden in der Verbrauchsstatistik nicht doppelt gezählt.

### Agent pro Chat, schnelle neue Chats, automatische Projektauswahl und Google-Anmeldung

Über **＋ Neuer Chat** auf dem Startbildschirm oder **＋** in der Seitenleiste (sowie das **Mikrofon-Symbol** direkt daneben für einen sofortigen Sprach-Chat auf Desktop & Android) öffnet sich ein schneller Entwurf für einen neuen Chat – auch wenn Projekte deklarativ über Nix verwaltet werden (in nicht-deklarativen Setups bleibt „＋ Neues Projekt anlegen“ dort ebenfalls erreichbar). Steht die Projektauswahl auf **Automatisch auswählen**, ermittelt der Controller über `POST /projects/route` mithilfe einer schnellen, werkzeuglosen LLM-Abfrage anhand von Projektname, `description`, Repositories, Skripten und bisherigen Chat-Titeln das passende Projekt (und bei Start-Zugang **Automatisch** optional auch Zugang und Modell) – ohne vorher eine VM zu starten. Unter **Einstellungen → Neue Chats** (`GET/POST /projects/settings`) lassen sich sowohl das Standard-Startmodell für neue Chats als auch das gemeinsame Hilfsmodell serverseitig konfigurieren.

Hat die automatische Auswahl das falsche Projekt gewählt, tippe auf **Projekt ändern**. Solange der erste Auftrag in dieser App läuft, kannst du **Verschieben und neu starten** wählen. Das funktioniert schon während des Bilduploads oder VM-Starts. Die App stoppt den Auftrag im ursprünglichen Projekt und sendet die Nachricht mit Bildern und denselben Modelleinstellungen im Zielprojekt erneut. Bereits ausgeführte Änderungen bleiben im ursprünglichen Projekt. Nachrichten in der Warteschlange müssen vor dem Wechsel entfernt oder abgearbeitet werden.

Zwischen Aufträgen kannst du jeden Chat außer dem Hauptchat über das Verschieben-Symbol im Chat-Header verschieben (`POST /projects/{id}/move`). Verlauf, angehängte Bilder, Verbrauchs- und Suchdaten wandern mit. Beim nächsten Auftrag im Zielprojekt startet der Agent im dortigen Worktree mit einer kompakten Kontext-Übergabe. Auf Wunsch lässt sich die letzte Nachricht direkt im Zielprojekt erneut ausführen.

Beim Erstellen des Projekts wählst du den Zugang für den Hauptchat. Ein Klick auf **＋ Neuer Chat** öffnet sofort einen neuen leeren Chat ohne Vorab-Dialog; es werden nur auf dem Server verfügbare Zugänge angezeigt. Der Agent und Zugang lässt sich sowohl im leeren Chat als auch nach Beginn jederzeit zwischen zwei Aufträgen im Composer umschalten. Beide CLIs arbeiten im selben Worktree derselben VM. Beim Wechsel auf einen anderen Agenten startet dieser eine eigene ACP-Sitzung und erhält automatisch eine kompakte Kontext-Übergabe des bisherigen Gesprächsverlaufs; beim Zurückschalten wird die vorherige Sitzung des ursprünglichen Agenten per `session/load` fortgesetzt und bekommt nur die zwischenzeitlichen Nachrichten als Delta-Übergabe. Im Verlauf trennt ein Hinweis den Wechsel und jede Antwort sowie die Verbrauchsstatistik werden dem jeweiligen Agenten zugeordnet. Für die API akzeptieren `POST /projects`, `POST /projects/<id>/chats` (auch zum Ändern via `chatId` + `auth`) sowie `POST /projects/<id>/chat` das Feld `auth` mit `chatgpt`, `api-key`, `google`, `gemini-api-key`, `mistral` oder `mistral-api-key`. Ohne Angabe übernimmt ein neuer Chat den Zugang des Hauptchats. `GET /projects/account` meldet unter `authMethods` die auf dem Server verfügbaren Zugänge sowie `managedProjects` und `newChatSettings`.

Für **Mistral Vibe** lässt sich unter **Einstellungen → Konten → Mistral anmelden** (`GET/POST /projects/mistral`) ein Mistral-Konto per Browser-Anmeldung (`browser-auth-delegated` über `vibe-acp` unter `.state/vibe-login` mit `VIBE_TOKEN_STORE=file`) verbinden; alternativ steht bei hinterlegtem `.secrets/mistral` (`services.ai-controller.mistralKeyFile`) **Mistral Vibe · Mistral-API-Key** bereit. Jeder Mistral-Vibe-Chat nutzt ein eigenes `VIBE_HOME` unter `/home/runner/.vibe-chats/<Chat-ID>` und unterstützt Modell- und Denkstufenwahl (`thinking`), Freigabemodi (`auto` → Vibes eingebautes `smart-approve` via `VIBE_DEFAULT_APPROVAL_POLICY=smart-approve` ohne doppelte Controller-Vorprüfung, `bypass` → `auto-approve`, `accept-edits`, `default` → `ask`), Session-Forks, Agenten-Wechsel mit Kontext-Übergabe sowie Kontingent-Abfragen (`GET /projects/limits`). Zugangsdaten (`.env`, `oidc_tokens.json`, `auth_mechanism.json`) werden wie bei Codex und Antigravity pro Auftrag über SSH-stdin übertragen, nach Prozessende entfernt und beim Backup ausgeschlossen.

Für das Google-Abo unter **Einstellungen → Konten → Google anmelden** den Browser öffnen, mit dem berechtigten Konto anmelden und den Code oder die vollständige Rückgabe-URL innerhalb von zehn Minuten einfügen. Nutze dafür eine geschützte Verbindung zum Controller. Die Anmeldung gilt für alle Google-Abo-Chats. Das NixOS-Modul liefert die CLI für x86_64-Linux mit.

Der Controller startet `agy login --no-browser` mit privatem Profil unter `.state/agy-login`. Für Google-Abo-Aufträge kopiert er die OAuth-Dateien (potenziell inklusive Refresh-Token) per SSH-Standardeingabe in das jeweilige Chatprofil. Alle Prozesse unter demselben Worker-Benutzer können darauf zugreifen. Verwende nur vertrauenswürdige Projekte. Beim regulären Prozessende entfernt der Worker die Dateien. Nach einem abrupten Abbruch können sie bis zum nächsten Start des Chats oder zur VM-Löschung verbleiben. Die Abmeldung löscht das lokale Controller-Profil. Bei Bedarf entziehe den Zugriff zusätzlich im Google-Konto.

### Gemeinsame ChatGPT-Anmeldung

Unter **Einstellungen → Konten** auf **ChatGPT anmelden** klicken, die OpenAI-Seite über den Button öffnen und dort den selbst angeforderten Gerätecode eingeben. Gegebenenfalls die Geräteanmeldung in den ChatGPT-Sicherheitseinstellungen erlauben. Die Anmeldung erfolgt auf dem Controller und folgt den [Bedingungen und Limits des ChatGPT-Plans](https://developers.openai.com/codex/auth/). Sie erfordert keine VM. Nach einem Login **Neues Projekt → ChatGPT-Abo → Anlegen** wählen. Falls die Anmeldung vom ersten Prompt aus gestartet wurde, den erhaltenen Entwurf anschließend erneut senden.

Alle ChatGPT-Chats verwenden dieselbe Anmeldung. Codex verwaltet sie im privaten Verzeichnis `.state/codex-login` auf dem Controller. Der Controller übergibt je Auftrag den aktuellen Zugriffstoken und die Konto-ID per SSH über stdin. Der Worker schreibt sie im Modus `chatgptAuthTokens` in eine temporäre Codex-Anmeldedatei. Er kann auf dem Worker während des Auftrags verwendet werden. Nur eigene vertrauenswürdige Projekte ausführen. Die dauerhafte Anmeldung und der Refresh-Token bleiben auf dem Controller. Die Worker-Anmeldedatei wird nach dem Prozessende entfernt und bei der Sicherung ausgeschlossen. Ein VM-Wechsel allein erfordert keine erneute Anmeldung. Wenn OpenAI die Anmeldung nicht verlängern kann, unter **Einstellungen → Konten** neu anmelden. Abmelden betrifft alle Abo-Projekte. Nur dem Besitzer des Kontos Zugriff auf den Controller geben.

`POST /projects/account` mit `{"action":"login"}` startet die Geräteanmeldung. `GET /projects/account` liefert den Zustand und während der Anmeldung den Code. Den Code nicht weitergeben oder protokollieren. `POST /projects/account` mit `{"action":"logout"}` meldet das Konto ab.

### Bilder im Chat und Teilen (Android & Desktop)

Beide Apps verwalten Bilder zunächst lokal im privaten App-Bereich, ohne breite Galerie-Berechtigungen anzufordern. Unter Android können ein oder mehrere Bilder aus anderen Apps über das Teilen-Menü direkt an **Controller** gesendet werden. Die App speichert die Bilder im App-Bereich und öffnet eine Chat-Auswahl (inklusive **＋ Neuer Chat**), um die Bilder sofort anzuhängen.

Im Chat öffnet **＋** neben dem Eingabefeld die Bilder im App-Bereich zur Mehrfachauswahl (sowie zum Löschen oder Hinzufügen weiterer Bilder über die System-Dateiauswahl; am Desktop zusätzlich per Einfügen oder Drag-and-Drop). Beim Senden überträgt der Client angehängte Bilder per `POST /projects/{id}/images` an den Controller (PNG, JPEG, WebP oder GIF bis 10 MB) und referenziert sie im Feld `images` von `POST /projects/{id}/chat` (sowie `steer` und `queue`). Der Controller übergibt sie als ACP-Bildinhalt an Codex und Antigravity und liefert gespeicherte Bilder über `GET /projects/{id}/images/{imageId}` für den Chatverlauf aus.

Ein Tipp auf ein Bild im App-Bereich oder im Entwurf öffnet die Großansicht. Mit den Pfeilen oder den Pfeiltasten wechselst du zwischen den Bildern. In der Ansicht bei einfacher Vergrößerung kannst du auch seitlich wischen. Mit zwei Fingern zoomst du, anschließend verschiebst du das Bild mit einem Finger.

**Übernehmen** fügt das angezeigte Bild zusammen mit der bisherigen Auswahl direkt in den Entwurf ein. Nach dem Zuschneiden oder Zeichnen speichert **Kopie übernehmen** die bearbeitete Fassung und verwendet sie im Entwurf. Das Original bleibt im App-Bereich erhalten.

### Chatübersicht

Ein Klick auf den Chattitel öffnet die Übersicht mit dem Kontextfenster und den Bereichen **Dateien**, **Secrets** und **Skripte**. Die Dateizahl bezieht sich auf den Arbeitsbereich des Chats. Die Secret-Zahl enthält projektweite und zusätzliche Chat-Freigaben.

**Skriptläufe im Chat** zeigt die letzten drei Einträge. **Verlauf** umfasst bis zu 30 Aufrufe. Direkt aufeinanderfolgende Aufrufe desselben Skripts mit identischen Parametern, gleichem Ausführungsort und gleicher Quelle (Agent oder manuell) erscheinen als ein Eintrag mit Anzahl, Zeitraum der Starts und Ergebnissen. **Neueste Ausgabe** zeigt die Ausgabe des letzten Laufs. Ein Klick auf die Gruppe öffnet alle Einzelläufe mit separat aufklappbaren Ausgaben. Ein Klick auf einen Lauf zeigt alle Parameter, Status, Zeiten, Ausführungsort, Exit-Code und die verfügbare Ausgabe. Zurück führt an dieselbe Stelle der vorherigen Ansicht. Aufgeklappte Ausgaben bleiben erhalten.

Die Übersicht fragt `GET /projects/{id}/scripts?chatId={chatId}&runScope=chat` ab. Der Controller filtert vor dem Begrenzen der Treffer. Cron-Jobs und Läufe aus anderen Chats bleiben auch dann außen vor, wenn sie den aktuellen Chat als Ziel haben. Bei älteren Controllern filtert die App die letzten 30 Projektläufe lokal. Der projektweite Verlauf bleibt unter **Skripte** verfügbar.

Ein Klick auf die Kostenschätzung, die Tokenzeile oder die Kontextanzeige im Chat öffnet **Token & Kosten**. Unter der Gesamtsumme steht für jede Modellversion eine Tabelle mit Token, angenommenen USD-Preisen pro Million Token und Kosten für Eingabe, Cache-Lesen, Cache-Schreiben und Ausgabe. Die Preise stammen aus der Kostenberechnung des Controllers. Ersatztarife sind gekennzeichnet. Die Gesamtverteilung lässt sich zwischen Token und geschätzten Kosten umschalten. Am Ende folgen die Summen nach Benutzungsart und die einzelnen Anfragen, beginnend mit den 50 neuesten.

### Einstellungen

Das Zahnrad öffnet die Einstellungen im gesamten App-Fenster. Ab 760 Pixeln Breite bleibt links die Navigation sichtbar. Auf schmaleren Bildschirmen öffnet jeder Bereich eine eigene Seite. Der Zurück-Pfeil und die Android-Zurück-Taste führen zur Liste. Mit **×** schließt du die Einstellungen direkt. Auf der Tastatur funktionieren auch **Esc** und **Alt + Pfeil links** zum Zurückgehen.

### Antwortzeiten und Fehlerprotokoll

Beim Öffnen eines Projekts oder Bereichs zeigt die App den Ladevorgang und die verstrichene Zeit. Der Chatverlauf wird unabhängig von Projektliste und Kontostatus abgefragt. Unter **Einstellungen → Antwortzeiten** stehen laufende Anfragen sowie die letzten 100 Vorgänge ab einer Sekunde (einschließlich fehlgeschlagener Anfragen und langsamer Darstellung). Unter **Einstellungen → Fehler** protokolliert die App die letzten 100 Fehler mit Zeitpunkt, Meldung und Details wie HTTP-Methode, Zieladresse, HTTP-Status, Projekt-/Chat-Kontext und Dauer (wiederholte identische Fehler innerhalb einer Minute werden gebündelt). Beide Protokolle verbleiben im lokalen App-Speicher und können dort gelöscht werden. Der Controller schreibt zusätzlich langsame HTTP-Anfragen ab einer Sekunde mit HTTP-Methode, Endpunktname, Status und Dauer in sein Dienstprotokoll. Zugangsdaten und Nachrichten werden nicht erfasst.

### Verbrauch und Kontingente

Unten auf dem Startbildschirm zeigt **Abo-Verbrauch** pro Kontingent den höheren Verbrauch aus dem 5-Stunden- und Wochenfenster. Bei mehr als vier Kontingenten erscheinen die vier mit dem höchsten Verbrauch. Die Werte gelten für das ganze Konto, auch bei aktivem Projektfilter. Die App zeigt beim Laden die zuletzt auf diesem Gerät gespeicherte Übersicht des Controllers. Nach fünf Minuten erscheint das Datenalter. Unter jedem Balken steht die Restzeit bis zum Reset des angezeigten Zeitfensters, sofern der Anbieter den Zeitpunkt liefert. Über **Details** oder im Chat unter **Token & Kosten → Abo-Kontingente** findest du alle Zeitfenster und Reset-Zeiten für Codex, Antigravity und Mistral Vibe. Die App lädt die Daten beim Öffnen des Startbildschirms und bei der Rückkehr zur App über `GET /projects/limits`. Der Controller lädt die Kontingente beim Start und anschließend alle 15 Minuten im Hintergrund. Währenddessen liefert er den letzten Stand. Bei Teilausfällen gilt die älteste Messzeit der verbundenen Konten. Der Client speichert die Antwort 60 Sekunden zwischen. **Aktualisieren** ruft die Daten direkt neu ab (`?refresh=1`).

**Automatisch fortsetzen** erscheint nur, wenn der Agent für die letzte Anfrage in diesem Abo-Chat einen Limitfehler gemeldet hat. Ein ausgeschöpftes Kontingent allein löst in anderen Chats keinen Hinweis aus. Die Vormerkung gilt einmalig für diesen Chat. Unter **Wartet auf Kontingent** steht der voraussichtliche Zeitpunkt, sofern der Anbieter ihn liefert. Bei mehreren blockierten Fenstern zählt der späteste ausstehende Reset. Du kannst die Vormerkung abbrechen. Auch eine neue Nachricht oder das Archivieren des Chats hebt sie auf.

Der Controller startet den Chat bei der ersten erfolgreichen Abfrage, die für jedes blockierte Fenster höchstens 50 % Verbrauch bestätigt. Andere Fenster dürfen stärker ausgelastet sein, solange sie noch freie Kapazität haben. Ein früherer Reset zählt sofort bei der nächsten Abfrage. Ist das betroffene Fenster unbekannt, wartet der Controller auf eine Messung mit höchstens 50 % in allen Fenstern oder auf einen Rückgang von über 50 % auf höchstens 50 % in einem Fenster. Die App darf geschlossen sein. Bei Bedarf startet der Controller dafür eine kostenpflichtige VM.

Für die **Diagnose von Nutzungslimits** im Dienstprotokoll nach `quota_resume` suchen, zum Beispiel mit `journalctl -u ai-controller.service --since today --grep=quota_resume`. Die Zeitstempel im Journal und die kurze pseudonyme Chatkennung `chat` helfen, zusammengehörige Ereignisse zu finden.

- `diagnosis` erfasst bei Abo-Chats Fehler während der Anfrage und ungewöhnliche Abbruchgründe. `source` nennt die Herkunft, `fields` die erkannten Feldpfade und `codes` ausgewählte Fehlercodes. `matched` zeigt, ob die Erkennung angeschlagen hat. `matches` nennt die zutreffenden Regeln. So lässt sich auch ein HTTP-Status 429 ohne erkannten Kontingentfehler prüfen. `reply_hint` kennzeichnet mögliche Limithinweise in kurzen Antworten und dient nur der Diagnose.
- `exhausted` meldet neu gemessene 100 % für ein Zeitfenster des Anbieters. `queued` dokumentiert die Vormerkung. `check` enthält den Verbrauch der einzelnen Fenster und die Entscheidung `ready`. `blocked` markiert die Fenster, für die die 50-Prozent-Schwelle gilt. `deferred`, `starting`, `cancelled` und `failed` dokumentieren Aufschub, Start, Aufhebung und Fehler beim Fortsetzen.
- Die Diagnose enthält keine Nachrichtentexte, vollständigen Fehlermeldungen, Zugangsdaten oder direkten Projekt- und Chat-IDs. Für die Aufbewahrung gelten die Einstellungen des Systemjournals.

Unter **Details → Verlauf** oder **Token & Kosten → Abo-Kontingente → Verlauf anzeigen** zeigt die App den prozentualen Verbrauch für das Wochen- oder 5-Stunden-Limit. Wähle 24 Stunden, 7, 30, 90 oder 180 Tage. Tippen oder Ziehen wählt den nächsten Messpunkt. Die Pfeile wechseln zum benachbarten Messpunkt. Gestrichelte Linien markieren bekannte Resets. Ein Strich neben einem Kontingent bedeutet, dass zu diesem Zeitpunkt kein Messwert vorliegt.

Der Controller speichert gültige Messungen bis zu 180 Tage in SQLite. Vorhandene Wochenwerte werden einmalig übernommen, ältere 5-Stunden-Werte stehen nicht zur Verfügung. Beim Wechsel der Anmeldung werden die Messwerte des betroffenen Anbieters entfernt. Die App liest die Historie über `GET /projects/limits/history?window=10080&days=7` (Fenster in Minuten, Zeitstempel in Unix-Sekunden).

Die Ansicht **Token & Kosten** lässt sich zwischen **Aktueller Chat** (`GET /projects/{id}/usage?chatId={chatId}`) und **Ganzes Projekt** (`GET /projects/{id}/usage`, inklusive Aufschlüsselung **Pro Chat**) umschalten. Neben den gemessenen Token (jeweils aus der abschließenden ACP-Messung bzw. gleichwertigen Quota-Angabe; Kontextfenster-Updates werden nicht summiert) zeigt jede Einzelzeile die **Tokenaufteilung** (Cache gelesen, Eingabe ohne Cache, ggf. Cache geschrieben, Ausgabe, Reasoning) sowie den **Grund des Aufrufs** (z. B. Antwort auf Nutzereingabe, inkl. Tool-Aufrufen/Compaction, Umleitung/Warteschlange, Vorschlag für die nächste Chateingabe oder Titelgenerierung). Direkt im Chat zeigt eine kompakte Anzeige unter dem Eingabefeld (sowie als Karte unter **Token & Kosten**) die aktuelle **Kontextfenster-Auslastung** aus ACP-`usage_update`-Ereignissen (oder als Schätzung bei Einzel-Schritt-Antworten ohne `usage_update`). Zusätzlich berechnet der Controller das geschätzte **API-Preisäquivalent** (in USD anhand der Modell-Listenpreise für Eingabe, Cache-Reads/-Writes und Ausgabe/Reasoning) sowie für Abo-Chats eine heuristische Schätzung des **Wochenbudget-Anteils (%)**. Die Wochenbudget-Heuristik nutzt Plan-Richtwerte (z. B. ChatGPT Plus/Pro, Google AI Pro/Ultra), speichert periodische Kontingent-Messungen in SQLite (`usage_limit_samples`) und kalibriert sich über aktuelle sowie frühere Wochenfenster (zeitlich gewichtet, mit Schutz gegen Fremdnutzung außerhalb des Controllers) – bei Antigravity getrennt nach den jeweiligen Modell-Wochenpools (z. B. Gemini vs. Claude & GPT). Fehlende Messungen bleiben als solche kenntlich. API-Preise und Wochenbudget-Prozente sind Schätzungen und keine offizielle Rechnung. VM-Laufzeit und je VM aufgerundete Stunden basieren auf den erfassten Start- und Löschereignissen. Für ältere VMs ohne erfasste Ereignisse gibt es keine rückwirkende Messung.

### Benachrichtigungen

Beide Apps benachrichtigen unter **Einstellungen → Benachrichtigungen**, sobald ein nicht archivierter Chat in den Bereich **Aufmerksamkeit** wechselt – also fertig und ungelesen ist oder auf eine Rückfrage bzw. Freigabe wartet. Benachrichtigungen zeigen den Anfang der ungelesenen Antwort bzw. der offenen Rückfrage oder Freigabe; bei Rückfragen mit bis zu drei Auswahlmöglichkeiten sowie bei Freigaben, vorhandenen Secrets und „Als gelesen“ lassen sich die Aktionen direkt aus der Benachrichtigung heraus auslösen. Ein Klick bzw. Tippen auf die Benachrichtigung öffnet direkt den jeweiligen Chat.

- **Desktop**: Solange die Desktop-App läuft (auch minimiert oder im Hintergrund), zeigt sie native Systembenachrichtigungen (unter Linux inklusive Aktions-Buttons über `libnotify`). Ist genau der betroffene Chat im fokussierten Fenster bereits geöffnet, wird die Meldung unterdrückt.
- **Android (UnifiedPush)**: Die App nutzt einen installierten UnifiedPush-Distributor (z. B. ntfy, NextPush oder Sunup) und registriert den HTTPS-Endpunkt über `POST /projects/push` auf dem Controller. Die App registriert pro Gerät einen öffentlichen P-256-Schlüssel und ein Authentifizierungsgeheimnis über HTTPS. Der private Schlüssel bleibt auf dem Gerät, geschützt durch den Android Keystore. Der Controller verschlüsselt Chat-Ziel, Namen, Antwortvorschau und ggf. Rückfrage nach RFC 8291 für jedes Gerät einzeln. Der Distributor sieht Zeitpunkt und Größe. Android zeigt die Meldung direkt an und lädt anschließend fehlende Verlaufseinträge in den lokalen Cache. Sehr große Rückfragen öffnen den Chat ohne direkte Auswahl. Bestehende Geräte registrieren sich beim nächsten Abgleich automatisch neu. Bis dahin erhalten sie nur das bisherige Wecksignal. Abgelaufene Endpunkte (HTTP 404/410) entfernt der Controller automatisch.

### Dateien und Dateivorschau

Der Bereich **Dateien** zeigt eine durchsuchbare Ordneransicht mit integrierter Dateivorschau für Text, Code (mit Zeilennummern und Kopierfunktion), Markdown (gerendert oder als Quelltext) sowie Rasterbilder (PNG, JPEG, GIF, WebP). Bei laufender VM liest der Controller den aktuellen Stand direkt über SSH (`GET /projects/{id}/files?live=1`, `GET /projects/{id}/file`, `GET /projects/{id}/download?source=live`); bei gestoppter VM zeigt er die letzte Sicherung von der Storage Box.

### Chat- & Projekt-Secrets und Agent-Anfragen

Secrets müssen nicht in den Chat geschrieben werden. Unter **Einstellungen → Secrets** sowie im Bereich **Secrets** lassen sich Secrets als Text oder Datei (bis 512 KB) direkt auf dem Controller unter `.state/secrets/` (Dateirechte `0600`) speichern und gezielt **nur für einzelne Chats** oder **für ganze Projekte** freigeben. Optional bietet `PROJECT_SECRETS_DIRECTORY` (NixOS: `services.ai-controller.projectSecretsDir`) schreibgeschützte Server-Secrets zur Freigabe an.

#### Wer darf ein Secret anfragen?

Unter **Einstellungen → Secrets → Anfragen** änderst du die Sichtbarkeit eines Secrets, auch bei schreibgeschützten Server-Secrets. Diese Einstellung bestimmt, welche Agenten das Secret in `list_secrets` sehen und mit `request_secret` anfragen können. Der Wert braucht weiterhin eine eigene Chat- oder Projektfreigabe.

| Auswahl | Sichtbarkeit und direkte Anfrage |
| --- | --- |
| **Alle Projekte** | Alle gegenwärtigen und zukünftigen Projekte |
| **Ausgewählte Projekte** | Nur die markierten Projekte |
| **Nur Skripte** | Kein Projekt. Nur explizit gebundene Skripte können das Secret verwenden. |

Bestehende Secrets ohne Auswahl bleiben für alle Projekte anfragbar. Beim Anlegen in der App wählst du die Sichtbarkeit ausdrücklich. Wenn du das Secret direkt im Chat oder Projekt anlegst und freigibst, gehört das aktuelle Projekt immer zur Auswahl. **Nur Skripte** wählst du in den globalen Einstellungen.

Schließt du ein Projekt aus, beendet der Controller offene Anfragen für dieses Secret, entzieht die zugehörigen Chat- und Projektfreigaben und entfernt die synchronisierten Dateien von laufenden VMs. Bereits gelesene Werte lassen sich nicht zurückholen. Das Secret bleibt gespeichert. Nimmst du das Projekt wieder auf, musst du den Zugriff erneut freigeben.

**Gebundene Skripte** zeigt Skriptname und Ausführungsort unabhängig von aktiven Freigaben. Die Bindungen gelten bei allen drei Optionen und werden in Nix verwaltet. Ob ein Projekt ein Skript ausführen darf, regelst du separat.

#### Freigabe und Laufzeit

- **Freigabedauer** Wähle die Dauer direkt am Secret oder in der Chat-Anfrage. Für Chat und Projekt stehen 15 Minuten, 1 Stunde (Vorauswahl), 4 Stunden, 24 Stunden oder „Unbefristet“ zur Wahl. Die Schnellaktion „Chat · 1 Std.“ erlaubt eine Stunde Zugriff im anfragenden Chat. Unter **Dauer ändern** setzt du die Frist für diese einzelne Freigabe ab dem Klick auf **Übernehmen** neu. Die Frist läuft ab Freigabe und bleibt über Neustarts erhalten. Der Controller prüft alle zwei Sekunden auf abgelaufene Freigaben und wiederholt fehlgeschlagene VM-Bereinigungen. Bereits gelesene Werte bleiben verwendbar. Das Secret selbst bleibt auf dem Server gespeichert.
- **Chat-Secrets (Standard bei Agent-Anfragen)**: Nur für einen bestimmten Chat freigegebene Secrets werden erst unmittelbar beim Start eines Auftrags dieses Chats (bzw. direkt bei Freigabe im laufenden Auftrag) über SSH-Standardeingabe nach `/home/runner/.chat-secrets/<chatId>/<name>` (`0600`) übertragen und **nach Abschluss des Auftrags sofort wieder von der VM entfernt**. Andere Chats desselben Projekts sehen diese Secrets in `list_secrets` nicht als freigegeben; beim Forken oder Verschieben eines Chats werden Chat-Secrets nicht übernommen. *Hinweis*: Laufen zwei Chats desselben Projekts zeitgleich parallel, teilen sie sich weiterhin denselben VM-Benutzer `runner`.
- **Projekt-Secrets**: Projektweit freigegebene Secrets werden beim VM-Start sowie bei laufender VM sofort über SSH-Standardeingabe nach `/home/runner/.secrets/<name>` (`0600`, außerhalb von `workspace/` und `worktrees/`) synchronisiert und stehen allen Chats des Projekts zur Verfügung. Weder Chat- noch Projekt-Secrets werden im Chatverlauf oder in der Storage Box gesichert.
- Während eines Chat-Auftrags stellt der Controller dem Agenten über einen pro Turn authentifizierten SSH-Reverse-Tunnel einen lokalen HTTP-MCP-Server (`ai_controller`) mit den Werkzeugen `list_scripts`, `run_script`, `list_secrets` (Namen, Beschreibungen, Reichweite und Dateipfade, niemals Werte) und `request_secret` bereit.
- Ruft der Agent `request_secret` auf, erscheint im Chat eine interaktive Rückfrage, in der du direkt wählst, ob das Secret **nur für diesen Chat** (Standard, auch bei Benachrichtigungs-Aktionen) oder **für das ganze Projekt** freigegeben werden soll (vorhandenes Secret freigeben oder direkt sicher neu anlegen). Erst nach deiner Bestätigung überträgt der Controller das Secret auf die VM und gibt dem Agenten ausschließlich Reichweite und Dateipfad zurück. Im Chatverlauf werden nur Secret-Name, Reichweite, Zielpfad und Entscheidung protokolliert.

### Freigaben projektübergreifend verwalten

Öffne **Einstellungen → Secrets** oder **Einstellungen → Skripte**. Jede Freigabe zeigt das Projekt, gegebenenfalls den Chat und die verbleibende Zeit. Bei Skripten steht dabei, ob die Regel für alle Aufrufe, ein Präfix oder exakt angegebene Argumente gilt.

- **Dauer ändern → Übernehmen** setzt die Frist der gewählten Regel ab jetzt neu.
- **Entziehen** entfernt nur diese Freigabe. Andere passende Regeln können weiterhin Zugriff erlauben. Das Skript bleibt aktiviert, das Secret bleibt auf dem Controller gespeichert. Bindungen von Secrets an Skripte verwaltest du in Nix.

### Isolierte Skripte (z. B. Deploy-Skripte)

Wenn ein Projekt Aktionen wie ein Deployment ausführen soll, **ohne** dass der Agent oder `/home/runner/.secrets` Zugriff auf die dafür benötigten Tokens erhält, werden Skripte ausschließlich deklarativ im NixOS-Modul über `services.ai-controller.scripts` (optional mit `services.ai-controller.scriptPackages` und pro Projekt `services.ai-controller.projects.<id>.scripts`) bzw. über die Umgebungsvariable `AI_SCRIPTS` definiert. Das Anlegen, Bearbeiten und Löschen von Skripten über UI oder API ist aus Sicherheitsgründen gesperrt (HTTP 403); im Bereich **Skripte** sowie unter **Einstellungen → Skripte** lassen sich die deklarierten Skripte einsehen, für Projekte aktivieren/deaktivieren und manuell ausführen.

- **Isolierte Secrets**: Jedes Skript kann beliebige Controller-Secrets binden, ohne diese für das Projekt oder den Agenten freizugeben. Keine Geheimnisse direkt im Nix-Skriptinhalt ablegen, da dieser im Nix-Store liegt. Zur Laufzeit stehen gebundene Secrets ausschließlich dem Skriptprozess als Dateien unter `$AI_SECRETS_DIR/<name>` (`0600`) sowie für Text-Secrets als Umgebungsvariablen `$AI_SECRET_<NAME>` (z. B. `deploy-token` → `$AI_SECRET_DEPLOY_TOKEN`) zur Verfügung.
- **Zwei Ausführungsziele**:
  - **Controller** (Standard, höchste Isolation): Das Skript läuft direkt auf dem Controller in einer bereinigten Umgebung (ohne Controller-Zugangsdaten wie `CREDENTIALS_DIRECTORY`); die Tokens verlassen den Controller nie. Standardmäßig (`sandbox = true`) startet der Controller das Skript in einer additiven **Bubblewrap-Closure-Sandbox** (`--tmpfs /` mit minimalem `/dev`, `/proc`, synthetischem `/etc/passwd` sowie ausschließlich den per `pkgs.closureInfo` berechneten `/nix/store`-Abhängigkeiten aus `content`, `scriptPackages` und `packages` + eigenem temporären `$AI_SECRETS_DIR`/`work`/`tmp`). Controller-State (`.state/` inkl. fremder Secrets, SQLite-DB, SSH-Key, OAuth-Tokens) und `/run/credentials` sind in der Sandbox nicht sichtbar.
    - **Opt-ins pro Skript**: `packages` (zusätzliche Pakete in `PATH` & Closure), `network = false` (Offline-Lauf mit `--unshare-net`; `ai-chat` bleibt über einen gemounteten Unix-Socket erreichbar), `nixDaemon = true` (setzt `NIX_REMOTE=daemon`, bindet `/nix/store` read-only, `/etc/nix` samt `/etc/static/nix` und `/nix/var/nix/daemon-socket` in ein eigenes, anschließend per `--remount-ro` schreibgeschütztes `/nix`-tmpfs für Skripte wie `nix flake update`), `readPaths` / `writePaths` (explizit freigegebene Host-Pfade; `.state` und `/run/credentials` bleiben immer blockiert bzw. überblendet), sowie `sandbox = false` (komplett deaktivieren).
  - **Worker-VM (isoliert)**: Das Skript läuft per SSH-Standardeingabe getrennt vom Benutzer `runner` in einem privaten `0700`-Verzeichnis unter `/run/ai-scripts/` (RAM-basiert, für `runner` unlesbar, nach Laufende sofort gelöscht) mit Zugriff auf den jeweiligen Projekt-Workspace bzw. Chat-Worktree und die VM-Tools. *Hinweis*: Führt ein Worker-Skript Dateien aus dem Workspace aus (z. B. `Makefile` oder `package.json`), könnte der Agent diese zuvor verändert haben.
- **Ressourcenlimits (cgroups v2)**: Pro Skript lassen sich optional `memoryMax` (z. B. `"512M"`, `"2G"`), `cpuQuota` (z. B. `"50%"`, `"200%"`) und `tasksMax` (z. B. `64`) setzen. Auf dem Controller nutzt `ai-controller.service` delegierte cgroups v2 (`Delegate = "cpu memory pids"`, `DelegateSubgroup = "controller"`) und legt pro Lauf eine eigene Sub-cgroup an (OOM trifft nur das Skript, nicht den Controller); auf der Worker-VM greift `systemd-run --scope`.
- **Freigabe, MCP & Redigierung**: Über denselben MCP-Tunnel stehen dem Agenten `list_scripts` (nur aktivierte Skripte ohne Quellcode oder Secret-Namen/-Werte) und `run_script` bereit. Standardmäßig fragt der Controller vor jeder Ausführung interaktiv im Chat (und per Benachrichtigung) nach – ob künftig **Ohne Rückfrage** oder **Mit Rückfrage** gilt, lässt sich sowohl projektweit als auch gezielt **pro Chat** umschalten (direkt in der Rückfrage über **Einmalig / Für diesen Chat / Ganzes Projekt**, in Benachrichtigungen über **Chat · exakt · 1 Std.** sowie im Reiter **Skripte**). Skripte lassen sich außerdem jederzeit manuell im Reiter **Skripte** starten. Alle gebundenen Secret-Werte (inkl. Base64-, URL-kodierter und `.env`-Teilwerte) werden vor der Rückgabe aus `stdout` und `stderr` automatisch durch `[REDACTED]` ersetzt.
- **Präfixfreigaben**: Wähle im Chatdialog „Für diesen Chat“ oder „Ganzes Projekt“ und klicke auf das letzte Argument, das fest vorgegeben sein soll. Standardmäßig ist „Nur dieser Aufruf“ ausgewählt. Damit müssen Anzahl, Reihenfolge und Werte aller Argumente genau übereinstimmen. Bei einem Aufruf ohne Argumente gilt die Freigabe nur für Aufrufe ohne Argumente. Klickst du stattdessen auf ein Argument, erlaubst du ein Präfix mit beliebigen weiteren Argumenten. Das Präfix `["issues", "list"]` erlaubt auch `issues list --limit 10`, aber weder `issues` noch `issues list-all`. „Alle Argumente“ gibt das gesamte Skript frei. Die Schnellaktion „Chat · exakt · 1 Std.“ erlaubt nur identische Aufrufe im anfragenden Chat. Im Reiter „Skripte“ kannst du einzelne Präfixe und exakte Freigaben entfernen. Eine neue unbefristete Freigabe für alle Aufrufe ersetzt die Argumentregeln des gewählten Bereichs.
- **Freigabedauer für Skripte** ist im Chat nach der Wahl von „Für diesen Chat“ oder „Ganzes Projekt“ und im Reiter „Skripte“ einstellbar. „Einmalig“ bleibt die Vorauswahl für Skriptanfragen. Für wiederholte Aufrufe gelten dieselben Zeitoptionen wie für Secrets. Die Restzeit und **Dauer ändern** stehen an jeder Regel. Der Controller prüft bei jedem Agentenaufruf die gespeicherte Frist. Andere Regeln gelten unabhängig weiter, auch wenn eine befristete Freigabe für alle Argumente endet. Laufende Skripte, manuelle Starts, Cron-Jobs und das Laufzeitlimit `timeout` bleiben unberührt. Bei deklarativ aktivierten Skripten setzt der Controller beim Start den Projektstandard aus `autoApprove` erneut. Für dauerhaft rückfragepflichtige Skripte mit zeitweisen Freigaben verwende `autoApprove = false` in Nix.
- **Integriertes `journalctl`-Skript per Datei-IPC (`services.ai-controller.journalScript`)**: Mit `services.ai-controller.journalScript.enable = true;` (optional `allowedUnits`, `name`, `defaultLines`, `maxLines`, `maxOutputBytes`, `timeout`) registriert das NixOS-Modul automatisch ein offline gesandboxtes Controller-Skript (`journalctl <unit> [lines] [--since <ts>] [--until <ts>] [--priority <level>]`), das Anfragen atomar über `/run/ai-controller-journal` an einen eigenen gehärteten Systemd-Hilfsdienst (`ai-controller-journal.path` + `ai-controller-journal.service` mit Gruppe `systemd-journal`) übergibt. `ai-controller.service` selbst erhält dadurch keinerlei direkte Journal-Leserechte.

### Cron-Jobs, Ausführungsverlauf und KI-Trigger (`ai-chat`)

Wiederkehrende Aufgaben werden deklarativ über `services.ai-controller.cronJobs` (bzw. `AI_CRON_JOBS`) konfiguriert und verweisen immer auf ein deklariertes Skript aus `services.ai-controller.scripts`. Dadurch laufen Prüfungen zunächst deterministisch und ohne VM- oder KI-Kosten auf dem Controller.

```nix
services.ai-controller = {
  scripts.check-issues = {
    description = "Prüft neue Meldungen und triggert bei Bedarf einen KI-Chat";
    target = "controller";
    secrets = [ "github-token" ];
    content = ''
      #!/bin/sh
      set -eu
      # Deterministische Prüfung (ohne KI) ...
      if [ -n "''${FOUND:-}" ]; then
        printf '%s\n' "$FOUND" | ai-chat \
          --project werkstatt \
          --new-chat \
          --title "Neue Meldungen" \
          --stdin
      fi
    '';
  };
  cronJobs.check-issues = {
    description = "Alle 15 Minuten nach neuen Meldungen suchen";
    schedule = "*/15 * * * *"; # 5-Feld-Cron oder @hourly/@daily/@weekly/@monthly
    timezone = "Europe/Berlin";
    script = "check-issues";
    project = "werkstatt"; # optionales Standardprojekt ($AI_PROJECT_ID)
  };
};
```

- **KI-Chats aus Skripten triggern (`ai-chat`)**: Bei jedem Controller-Skriptlauf stellt der Controller das Hilfsprogramm `ai-chat` im `PATH` bereit, abgesichert über einen kurzlebigen, auf diesen einzelnen Skriptlauf begrenzten Loopback-Token (`AI_TRIGGER_TOKEN`, maximal 10 Trigger pro Lauf, automatisch aus Ausgaben redigiert und nach Laufende sofort ungültig). Optionen: `--project <id>` (Standard `$AI_PROJECT_ID`), `--new-chat` (Standard) oder `--chat <id>` (z. B. `main`), `--title`, `--auth`, `--model`, `--effort`, `--permission-mode`, `--prompt <text>` sowie `--stdin` (oder direkt per Pipe). Standardmäßig startet der KI-Turn asynchron im Hintergrund; nach Abschluss erscheint der Chat wie gewohnt unter **Aufmerksamkeit** inklusive Benachrichtigung. Mit `ai-chat --list-projects` lassen sich die verfügbaren Projekte als JSON abfragen.
- **Worker-Skripte in Cron-Jobs**: Zielt ein referenziertes Skript auf `target = "worker"`, wird ein zugeordnetes `project` benötigt. Standardmäßig bleibt `startVm = false`, sodass eine gestoppte VM nicht unerwartet kostenpflichtig gestartet wird; mit `startVm = true` startet der Controller die VM bei Bedarf automatisch.
- **Einstellungen → Cron-Jobs** zeigt Zeitpläne und erlaubt Pausieren, Aktivieren und manuelles Ausführen. Ein manuell gestarteter Cron-Job erscheint als „Manuell“ mit dem Namen des Jobs.

### Skriptverlauf

Unter **Einstellungen → Skriptverlauf** kannst du die letzten 500 Aufrufe des Controllers nach Skript, Projekt und Herkunft filtern. Der Filter **Ohne Projekt** erfasst auch systemweite Aufrufe. Ein aufgeklappter Lauf zeigt Ausgabe, Fehler und Links zu ausgelösten Chats. Der Controller speichert die redigierte Ausgabe einmal in SQLite. Die Projektansicht enthält alle dem Projekt zugeordneten Läufe. Der Chatverlauf enthält nur die direkten Aufrufe des Agenten und der manuellen Skriptverwaltung in diesem Chat. Ein durch ein Skript ausgelöster Chat ist ein Ziel und bleibt getrennt von der Herkunft.

Unter **Letzte Ausführungen** zeigt jede Kachel die jüngsten Aufrufe ihrer Skripte aus allen Projekten und Chats, einschließlich automatischer und fehlgeschlagener Läufe. Bei mehreren Eingaben kannst du nach Skript filtern. **Im Skriptverlauf öffnen** übernimmt diese Auswahl.

`GET /projects/script-runs?summary=1&limit=500` liefert die Übersicht ohne Ausgabe, Argumente und ausgelöste Chats. Die Parameter `project`, `source`, `job` und `script` filtern vor dem Limit. Mehrere `script`-Parameter wählen mehrere Skripte aus. `GET /projects/script-runs?id=123` lädt den einzelnen Lauf mit seiner Ausgabe, solange er noch gespeichert ist.

### Widgets aus Controller-Skripten

Über das Kachelsymbol **Widgets** neben den Einstellungen öffnest du die gemeinsame Ansicht von Desktop und Android. **Anpassen** zeigt Griffe zum Ziehen, Pfeile für die Reihenfolge und Schaltflächen für Breite und Sichtbarkeit. Ausgeblendete Widgets kannst du dort wieder hinzufügen. Die Anordnung gilt pro Gerät und Controller-Adresse. Neue Quellen erscheinen automatisch.

#### Daten veröffentlichen

Ein Controller-Skript kann pro Lauf ein JSON-Objekt an `ai-chat --data` übergeben. Seine normale Textausgabe bleibt im Laufprotokoll. Die Datenübertragung startet keinen Chat. Der folgende Ausschnitt zeigt eine Meldung mit Testdaten. Die Umgebungsvariable ermöglicht den Betrieb mit älteren Controllern.

```sh
if [ "${AI_DATA_SUPPORTED:-}" = 1 ]; then
  printf '%s\n' '{"revision":"abc123","changed":true}' | ai-chat --data
fi
```

Der Controller prüft die Struktur und maskiert wie bei den Laufprotokollen bekannte Secret-Werte und den Trigger-Token. Veröffentliche nur für die Anzeige geeignete Daten. Für die JSON-Ausgabe gelten maximal 64 KiB und 32 Verschachtelungsebenen. SQLite speichert die letzte erfolgreiche Ausgabe je Skript, Cron-Job, Projekt und Quellchat unabhängig vom Laufverlauf.

#### Widgets konfigurieren

Ein Widget hat einen stabilen Namen, einen Titel, benannte Eingaben und einen Renderer. Mehrere Widgets dürfen dasselbe Skript verwenden. Jede Eingabe erhält die jüngste erfolgreiche JSON-Ausgabe des angegebenen Skripts über alle sichtbaren Projekte, Chats und Cron-Jobs hinweg. Verwende daher Skripte, deren Läufe dieselbe Sache beschreiben.

```nix
services.ai-controller.widgets.deployment = {
  title = "Deployment";
  inputs = {
    client = "client-update";
    server = "server-update";
    deployment = "server-deploy-status";
  };
  render = "exec ${pkgs.python3}/bin/python3 ${./deployment-widget.py}";
};
```

Der Renderer liest ein JSON-Objekt von stdin. Die Schlüssel sind die frei gewählten Namen aus `inputs`. Die Zeit ist in Unix-Sekunden angegeben. Fehlende Daten sind `null`. Wenn ein späterer Lauf fehlschlägt oder keine Daten liefert, bleibt die bisherige Ausgabe mit `stale = true` erhalten. Der Renderer kann dann einen Hinweis ausgeben und auf einen Vergleich verzichten.

```json
{
  "client": {"data":null, "updatedAt":null, "stale":false, "status":"missing"},
  "server": {"data":{"revision":"abc123","changed":true}, "updatedAt":1760000000, "stale":false, "status":"completed"},
  "deployment": {"data":{"controllerRevision":"def456","phase":"building"}, "updatedAt":1760000060, "stale":false, "status":"completed"}
}
```

Ein einfacher Renderer in `deployment-widget.py` kann die Eingaben direkt vergleichen und das Ergebnis als statisches HTML auf stdout ausgeben.

```python
import json, sys

inputs = json.load(sys.stdin)
server, active = inputs["server"], inputs["deployment"]
published = (server["data"] or {}).get("revision")
running = (active["data"] or {}).get("controllerRevision")
if server["stale"] or active["stale"] or not published or not running:
    print("<p>Kein aktueller Vergleich möglich.</p>")
elif published == running:
    print("<p>Die veröffentlichte Revision ist aktiv.</p>")
else:
    print("<p><mark>Die Revisionen weichen ab.</mark></p>")
```

Das Nix-Modul erzeugt das Manifest `AI_WIDGETS` mit einer separaten Nix-Closure je Renderer. Der Controller startet die Renderer beim Start und nach Abschluss eines ihrer Quellskripte. Die Sandbox hat keinen Netzwerkzugang, keine eingebundenen Hostdaten, keine Skript-Secrets und keinen Chat-Zugriff. Pro Aufruf gelten 5 Sekunden, 128 MiB Speicher, ein CPU-Kern und 16 Tasks. Bei einem Renderer-Fehler bleibt der letzte gültige Stand mit einem Fehlerhinweis sichtbar, solange die Quellen zugänglich bleiben.

Die App lädt `GET /projects/widgets` beim Öffnen, manuell und außerhalb der Bearbeitung jede Minute. Sie erhält die geprüfte Darstellung, Zeitstempel und Chat-Links. Die Rohdaten bleiben beim Controller. Abrufe führen weder Quellskripte noch Renderer aus.

#### Chat-Links und HTML

Der Controller verlinkt automatisch die Chats, die ein Quellskript im selben Lauf gestartet hat. Für einen bestehenden Chat kannst du `ai-chat --data --project server --chat "$chat_id"` verwenden. Die ID steht im Feld `chatId` der JSON-Antwort eines früheren `ai-chat`-Aufrufs. Dadurch kann ein täglicher Check bei unveränderten Updates denselben Chat verlinken. Der Link öffnet den Chat ohne eine Nachricht zu senden. Sobald alles aktuell ist, veröffentliche die Daten ohne Chat-ID und ohne neuen Chat.

Alternativ kann ein Skript ein einzelnes Widget direkt ausgeben, etwa mit `echo '<p>Aktuell</p>' | ai-chat --widget "Nextcloud"` bei `AI_WIDGET_SUPPORTED=1`. Pro Lauf ist genau eine Daten- oder Widget-Ausgabe möglich. Für Renderer und direkte Ausgabe gelten dieselben Grenzen.

- Zulässig sind `p br strong b em i code pre mark ul ol li table thead tbody tr th td details summary` ohne Attribute. Tags außer `br` müssen geschlossen sein. Dynamische Texte vorher z. B. mit Pythons `html.escape` maskieren. Die App erzeugt nur die erlaubten Elemente und Textknoten.
- Der Titel darf bis zu 100 Zeichen enthalten, das Fragment bis zu 32.768 Zeichen, 1.024 Elemente und 12 Ebenen. Die strukturierte Ausgabe ist auf 64 KiB begrenzt.

#### Skript aus einem Widget starten

Optional kann ein Widget einzelne Eingaben als manuelle Aktionen anbieten. Der Name unter `actions` muss einem Schlüssel unter `inputs` entsprechen. Für das obige Beispiel lässt sich der Server-Button so konfigurieren.

```nix
services.ai-controller.widgets.deployment.actions.server = {
  label = "Server-Repo aktualisieren";
  confirmation = "Die aktuelle Controller-Revision auf stable2 veröffentlichen? Die Änderung kann ein automatisches Deployment auslösen.";
};
```

Der Renderer platziert den Button mit `<h3>Server</h3><widget-action>server</widget-action>` auf oberster Ebene. Die Konfiguration legt Skript, Beschriftung und Bestätigungstext fest. Aus dem HTML sind keine Argumente oder URLs zulässig. Mit `<widget-action-disabled>server</widget-action-disabled>` kann der Renderer denselben Button ausgegraut anzeigen, etwa wenn die gewünschte Revision bereits im Repo steht. Das betrifft nur die Widget-Ansicht und ändert keine Projektberechtigungen.

Die App zeigt vor dem Start das Skript und das Projekt an. Sind mehrere sichtbare Projekte für das Skript freigeschaltet, lässt sich eines auswählen. Ohne Freigabe bleibt der Button deaktiviert. **Ausführen** sendet die Widget-ID, den Aktionsalias und das gewählte Projekt an `POST /projects/widgets/run`. Der Controller bestimmt das Skript über die Nix-Konfiguration und prüft die Projektfreigabe beim Start erneut. Er akzeptiert keine Argumente oder Chat-ID. Der Lauf erhält die Herkunft **Widget** und den Titel der Kachel, zum Beispiel „Widget · Deployment“. Das Skript erhält `AI_RUN_SOURCE=widget` und eine leere `AI_CHAT_ID`. Bestehende Einträge behalten ihre bisherige Zuordnung. Anschließend lädt die App den gespeicherten Stand neu.

Nur für bewusst projektunabhängige Controller-Aktionen lässt sich `projectless = true;` in der jeweiligen Aktion setzen. Damit darf jeder angemeldete Nutzer diese Aktion nach Bestätigung ohne Projektfreigabe ausführen. Die App zeigt „Ohne Projekt“. Die Voreinstellung ist `false`. Keine der beiden Varianten erteilt Freigaben an Chat-Agenten.

#### Commit des geöffneten Clients

Desktop und Android geben beim Laden des Dashboards die beim Build hinterlegte Git-Revision als `clientRevision` mit. Der Controller akzeptiert dafür eine vollständige 40-stellige Commit-ID. Dieser Wert dient nur der Anzeige. Die Identität oder Berechtigungen eines Clients lassen sich daraus nicht ableiten.

Renderer können dafür zusätzliche Platzhalter ausgeben. Der Controller setzt sie erst beim Abruf als Text ein. Dadurch funktioniert eine gespeicherte Kachel für Geräte mit unterschiedlichen Versionen.

- `<client-revision></client-revision>` zeigt zehn Zeichen. `<client-revision>full</client-revision>` zeigt die ganze Commit-ID.
- `<client-behind>history</client-behind>` verwendet den Eingabenamen `history`. Bei `inputs.history = "controller-history";` liefert dieses Skript ein JSON-Objekt mit dem Feld `behind`, das vollständige Commit-IDs auf die jeweilige Anzahl fehlender Commits abbildet. Der Client erhält nur seinen eigenen Wert. Fehlt die Revision, ist der Stand veraltet oder gehört die Historie zu einem anderen Lauf als die gerenderte Kachel, erscheint ein Gedankenstrich.
- `<client-build>history</client-build>` ergibt die Buildnummer des geöffneten Clients aus dem Zähler `build` am Kopf der Historie abzüglich des Rückstands. Auf Android nutzt `<client-version><client-build>history</client-build></client-version>` die direkt beim APK-Build eingetragene Version und Buildnummer. Auf dem Desktop kombiniert die App ihre eigene Version mit dieser berechneten Nummer.

Für Vergleiche können Renderer `widget-pair` mit zwei Absätzen, `widget-distance` mit einer Anzahl fehlender Commits, `widget-ref` für den Referenzstand und `widget-status` für die Kopfzeile verwenden. Sie dürfen dazu auch `h3`, `small` und `span` ausgeben. Die App zeigt Gruppen in `widget-android` oder `widget-desktop` je nach Plattform an. Beide Gruppen werden übertragen, die Auswahl dient nur der Darstellung. Für alle Elemente gilt weiterhin das Attributverbot.

#### Status bei Dateiänderungen aktualisieren

```nix
services.ai-controller.cronJobs.deployment-status = {
  schedule = "* * * * *";
  script = "server-deploy-status";
  watchPaths = [
    "/var/lib/ai-controller/server-deploy.request"
    "/run/ai-controller-deploy/status"
  ];
};
```

Bei gesetzten `watchPaths` prüft der Controller zu den geplanten Terminen die Dateimetadaten. Der erste Termin nach einem Neustart, ein geänderter Pfad oder eine neu angelegte bzw. gelöschte Datei löst die Prüfung aus. Bei einem Fehler bleibt die Änderung für den nächsten Termin vorgemerkt. Manuelle Starts sind jederzeit möglich. Die Dateibeobachtung erteilt dem Skript keine Leserechte. Dafür bleiben dessen `readPaths` zuständig.

Im Beispiel aktualisiert nur der lesende Statuscheck die Anzeige automatisch. Die Update-Skripte laufen weiterhin ausschließlich bei regulärer Ausführung. Das Öffnen und Aktualisieren der Ansicht fragt nur gespeicherte Ergebnisse ab.

## Automatischer Stopp

Der Controller prüft jede Minute auf Inaktivität. Standard sind 30 Minuten ab Abschluss des letzten Starts oder Chat-Turns. Änderungen im Arbeitsverzeichnis einschließlich neuer, geänderter oder gelöschter Dateien verlängern die Frist. Die Prüfung verwendet Dateimetadaten auf der VM. Laufende Chat-Turns sind geschützt. Lesezugriffe der Apps auf den Verlauf verlängern die Frist nicht. Eine ACP-Verbindung ohne Meldungen wird nach 30 Minuten abgebrochen.

Nach Ablauf sichert der Controller das Projekt und löscht die VM nach erfolgreicher Prüfung. Bei Fehlern bleibt der Zustand sichtbar und der Controller versucht den Stopp erneut. Während Controller-Ausfällen, bei dauernden Dateiänderungen oder bei fehlgeschlagenen Backups können weiterhin Kosten anfallen. Die automatische Abschaltung erfordert einen laufenden Controller. Die Frist ist mit `IDLE_MINUTES` oder `services.ai-controller.idleMinutes` konfigurierbar.

## API

In einer zweiten Shell im gleichen Verzeichnis ausführen. Die ersten beiden Aufrufe sind kostenfrei. Das Shell-Beispiel nutzt den expliziten API-Key-Modus mit separater Abrechnung und startet eine kostenpflichtige VM. Ohne das Feld `auth` wählen neue Projekte ChatGPT. Bei diesem Modus vor dem ersten Auftrag die gemeinsame Anmeldung abschließen. Bereits vorhandene Projekte ohne gespeichertes Auth-Feld bleiben im API-Key-Modus.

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

Die Beispiele benötigen Bash, curl und jq. Mit `POST /projects/{id}/start` lässt sich die VM auch separat starten. Der Chat-Aufruf wartet auf das Ende des Turns und liefert den Abschlussgrund. Die Antwort steht als ACP-Events in `history`, auch während der Generierung. Dateipfade für Downloads URL-kodieren. Ein zweiter Auftrag im selben Chat und konkurrierende VM-Aktionen liefern HTTP 409.

**Kosten** laufen bis zum erfolgreichen Stop weiter. Ein Client-Abbruch stoppt die VM nicht. Standardmäßig wird Ubuntu 24.04 auf cx23 in hel1 mit öffentlicher IPv4 angefordert. `SERVER_TYPE` und `LOCATION` überschreiben diese Werte. Der erste Start installiert npm, Node 22 und codex-acp 2.16.1 über cloud-init. Bei einem Fehler den Status mit GET /projects und die VM in der Cloud Console prüfen. Ein erneuter Start versucht die bereits angeforderte VM zu finden. Ein Stop im Zustand `starting` verwirft den unvollständigen Start und behält die vorherige Sicherung. Bei einem Fehler in `deleting` den Stop erneut anfordern.

## Arbeitsverzeichnisse

Der Hauptchat behält das bisherige Arbeitsverzeichnis. Beim ersten Auftrag eines weiteren Chats erzeugt der Worker unter `/home/runner/worktrees/<Chat-ID>` einen Git-Worktree mit Branch `chat/<Chat-ID>`. Hat der aktuelle Branch des Hauptverzeichnisses einen konfigurierten Upstream-Branch (z. B. `origin/main`), ruft der Worker diesen bestmöglich per `git fetch` ab und zweigt vom Upstream ab, sofern der lokale `HEAD` darin enthalten ist; andernfalls zweigt er vom aktuellen `HEAD` ab. Das gilt auch für direkt darunter geklonte Repositories. Fehlt im Hauptverzeichnis eine Git-Historie, legt der Worker einen leeren Startcommit an. Eigene Dateien vor dem Abzweigen committen. Ungesicherte Änderungen älterer Chats bleiben im Hauptverzeichnis. Die Worktrees bleiben über Aufträge hinweg erhalten. Änderungen bei Bedarf per Git zusammenführen.

Die Verzeichnisse trennen Dateiänderungen. Alle Chats verwenden denselben Unix-Benutzer, dieselbe VM und gemeinsame Git-Referenzen. Sie können auf die anderen Verzeichnisse zugreifen. Stoppen und Sichern ist erst nach Abschluss aller Aufträge möglich.

## Sicherung und Wiederanlauf

Beim Stop beendet der Worker verbleibende Prozesse des Agenten und archiviert `/home/runner/workspace`, `/home/runner/worktrees` sowie `.codex`, `.gemini`, `.agy-chats` und `.vibe-chats` ohne `.codex/auth.json`, `antigravity-oauth-token*`, `.vibe-chats/*/.env*`, `oidc_tokens*`, `mcp_oauth_tokens*` und `auth_mechanism.json`. Dateien aus zusätzlichen Chats erscheinen unter `worktrees/<Chat-ID>/` in den Downloads. Die API schreibt pro Stop ein neues Verzeichnis mit `state.tgz`, `manifest.json` (inklusive Historie, Session-ID und Dateizuordnung) und regulären Workspace-Dateien unter ihrem SHA-256-Wert. Git-Interna und Symlinks bleiben im Archiv. Über SFTP kann man Dateien direkt unter `BOX_DIR/Projekt-ID/Snapshot-ID/SHA256` abrufen. Der HTTP-Download liest die gewählte Datei über den Controller von der Box und prüft sie vor der Ausgabe.

Der Controller leitet das Archiv und die Einzeldateien per SFTP weiter, ohne sie lokal zwischenzuspeichern. Beim Start streamt er das Archiv nach der Bootprüfung zum Worker und gibt ihn erst nach erfolgreicher SHA-256-Prüfung und Entpacken frei. Für das Streaming wird Paramiko benötigt (im NixOS-Modul enthalten). Der Controller liest alle Uploads zur Prüfung zurück und speichert den letzten geprüften Stand in SQLite, bevor er die VM löscht. Bei einem Sicherungsfehler bleibt die VM bestehen. Der nächste Start prüft und entpackt das Archiv am selben Pfad. Der Client ruft ACP v1 `session/load` mit der bisherigen ID auf. Bei einem Ladefehler wird kein neuer Chat angelegt. Bei einem Codex-Ladefehler bietet die App an, die Nachricht mit einer neuen Sitzung im selben Chat erneut zu senden. Erst nach Bestätigung sendet sie den Sitzungsfingerabdruck als `recoverSession`. Der Controller übergibt einen begrenzten Textauszug aus der Verlaufsdatenbank. Dateien, Bildinhalte und interner Modellzustand werden dabei nicht rekonstruiert. Die bisherige Sitzungs-ID bleibt bis zur erfolgreichen Antwort aktiv und wird danach intern aufbewahrt.

### Aufbewahrung auf der Storage Box

Der Controller merkt sich je Projekt die aktuelle Sicherung und die Pfade der beiden vorherigen erfolgreichen Sicherungen in SQLite. Nach dem Speichern des dritten bestätigten Stands beginnt die automatische Bereinigung. Der Hintergrunddienst prüft minütlich auf neue Sicherungen und sonst stündlich. Sobald eine vierte Sicherung bestätigt ist, entfernt er die älteste der vier. Für weitere nicht referenzierte Sicherungsverzeichnisse gilt eine Schonfrist von 24 Stunden. Maßgeblich ist die Änderungszeit des Verzeichnisses auf der Storage Box. Dabei werden auch Altbestände aus früheren Versionen berücksichtigt. Bei der Umstellung zählt der bisher in SQLite hinterlegte Stand als erste bestätigte Sicherung.

Bei einem fehlgeschlagenen Upload oder einer fehlerhaften Verifikation versucht der Controller sofort, nur das gerade angelegte Verzeichnis zu entfernen. Nach einem Verbindungsabbruch kann die spätere Bereinigung übernehmen. Verzeichnisse mit unbekannten Dateinamen, Unterverzeichnissen oder symbolischen Links werden übersprungen. Für jedes Projekt muss das Verzeichnis unter `BOX_DIR` exklusiv diesem Controller gehören.

Vor dem Archivieren fordert der Worker die Prozesse von runner mit SIGTERM zum Beenden auf. Nach einer kurzen Wartezeit beendet er verbliebene Prozesse mit SIGKILL. Kann er das Prozessende nicht bestätigen, schlägt die Sicherung fehl und die VM bleibt bestehen.

#### Codex-Sitzung nach einem Ladefehler prüfen

Bei `session/load` zeigt die API die ersten zwölf Hexzeichen des SHA-256-Hashes der angeforderten Sitzungs-ID und, wenn erkennbar, eine Fehlerkategorie. Freitext aus dem Adapter bleibt vertraulich. Der Fingerabdruck gehört zur Agentensitzung, die Chat-ID bezeichnet den Verlauf im Controller.

1. Vor Änderungen den Verlauf über `GET /projects/{id}/history?chatId=…` sichern und den vorhandenen Snapshot separat aufbewahren. Einen erneuten VM-Stopp vermeiden, bis die bisherige Sicherung geschützt ist.
2. Auf dem Worker als runner die Kennung aus der Meldung mit dem lokalen Codex-Index und den Sitzungsdateien vergleichen. Der folgende Aufruf liest nur und gilt für das Schema mit `state_5.sqlite`.

```sh
python3 - 0123456789ab <<'PYCODE'
import hashlib, json, sqlite3, sys
from pathlib import Path
root = Path.home() / ".codex"
def matches(sid):
    return hashlib.sha256(sid.encode()).hexdigest()[:12] == sys.argv[1]
db = sqlite3.connect((root / "state_5.sqlite").as_uri() + "?mode=ro", uri=True)
for sid, path, cwd in db.execute("SELECT id, rollout_path, cwd FROM threads"):
    if matches(sid):
        print("Index", path, "Arbeitsverzeichnis", cwd)
for path in (root / "sessions").rglob("rollout-*.jsonl"):
    if matches(path.stem[-36:]):
        print("Datei", path)
        with path.open() as f:
            if not matches(json.loads(next(f))["payload"]["id"]):
                raise ValueError("Abweichende Sitzungs-ID")
            for line in f:
                json.loads(line)
        print("JSONL lesbar")
PYCODE
```

3. Bei fehlenden oder beschädigten Daten eine Kopie des gesicherten Worker-Archivs isoliert unter denselben Pfaden prüfen. Index, Sitzungsdatei und Arbeitsverzeichnis zusammen prüfen und die vollständige ID mit dem Controller abgleichen. Zuerst dort `session/load` testen. Keine laufende SQLite-Datenbank überschreiben und die gespeicherte ID nicht löschen.
4. Falls die Originaldaten fehlen, kann ein anderer verfügbarer Agent im selben Chat mit einer kompakten Übergabe weiterarbeiten. Der sichtbare Verlauf bleibt erhalten. Die Übergabe rekonstruiert den internen Codex-Zustand nur teilweise.


- Der Stand auf der Box entspricht dem letzten erfolgreichen Stop. Die SQLite-Daten und den Worker-Schlüssel separat sichern. Es gibt keinen automatischen Reimport bei Verlust der Controller-Datenbank.
- Für temporäre Kopien Platz für etwa das Doppelte aus Archivgröße plus entpackten Dateien vorhalten. Snapshots und unvollständige Uploads werden nicht automatisch bereinigt.
- SSH verschlüsselt den Transport. Dateien, Chatverläufe, Werkzeugausgaben und Projektgeheimnisse liegen ohne zusätzliche Anwendungsverschlüsselung auf der Box. Das erste SSH-Login zum Worker vertraut dem zuerst gesehenen Hostschlüssel. Nur eigene vertrauenswürdige Projekte ausführen. Prüfe Freigaben vor dem Bestätigen. Keine laufenden Prozesse, Systempakete oder Dateien außerhalb der genannten Pfade werden wiederhergestellt.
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

### Mistral Vibe aktualisieren

Controller und NixOS-Worker verwenden dasselbe Paket für `vibe` und `vibe-acp`. Die Datei `vibe/wheels.json` enthält die Version und die SHA-256-Prüfsummen aller Python-Wheels. Auch die Erstinstallation auf Ubuntu-Workern verwendet diese Vibe-Version. Laufende VMs behalten ihre bisherige Installation.

Für ein Update unter Linux x86_64 mit Python 3.14 und pip `python3.14 vibe/update.py <Version>` ausführen und die Änderungen an `vibe/wheels.json` prüfen. `nix build .#mistral-vibe` baut das Paket und prüft beide Befehle.

## Tests

`python3 -m unittest -v` prüft die HTTP-API mit simulierten externen Diensten. `python3 test_box.py` schreibt echte Testdaten in ein zufälliges Testverzeichnis der konfigurierten Box, prüft die Rückübertragung und löscht die Testdateien nach Erfolg. `nix flake check` prüft den Modul-Export.

### Modell und Fortschritt

Nach der Modellwahl lässt sich unter dem Eingabefeld die Denkstufe einstellen. „Denken: Sitzung“ übernimmt die aktuelle Stufe der Codex-Sitzung. In Klammern steht die zuletzt für diesen Chat und dieses Modell bestätigte Stufe, etwa „Denken: Sitzung (Niedrig)“. Die Apps laden die verfügbaren Stufen über `GET /projects/model-options`. Beim Senden setzt `effort` die Stufe für den Chat, `null` übernimmt die Sitzungseinstellung. Bei einem Modellwechsel die Stufe neu wählen.

Die Auswahl unter dem Eingabefeld gilt ab dem nächsten Auftrag für den jeweiligen Chat. Vor dem ersten Chat liefert `GET /projects/models` den Modellkatalog des Controllers, ohne eine VM zu starten. Danach zeigt die App die von der Projektsitzung gemeldeten Modelle. Der Worker prüft die Auswahl vor dem Prompt. Bei einer nicht verfügbaren Version gibt die API HTTP 409 zurück.

`POST /projects/{id}/chat` akzeptiert zusätzlich zu `prompt` die optionale Modell-ID `model` und eine optionale `requestId` zum Zuordnen der sofort angezeigten Nachricht. Ohne Modellfeld wird die Chatauswahl wiederverwendet, bei `null` die aktuelle Einstellung der Codex-Sitzung. Während des Auftrags liefert `GET /projects` unter `chats[].progress` den Schritt und die Startzeit in Unix-Sekunden. Die angezeigte Zeit ist die bisherige Laufzeit.

## Projekte deklarativ verwalten

Im NixOS-Modul des Servers kann die Projektliste direkt konfiguriert werden.

```nix
services.ai-controller.projects = {
  werkstatt = {
    name = "Werkstatt";
    description = "Controller-Entwicklung, Python-API und Clients";
    newChat = "worktree";
    repositories.controller = {
      url = "https://github.com/fkz/ai-controller.git";
      branch = "main";
    };
    serverType = "cx23";
    fallbackServerTypes = [ "cpx22" ];
    location = "hel1";
    packages = [ "ripgrep" "jq" ];
  };
};
```

Der Schlüssel ist die permanente Projekt-ID (1–63 Kleinbuchstaben, Ziffern oder Bindestriche, kein Bindestrich am Anfang). Für die Übernahme bestehender Projekte die ID aus GET /projects verwenden. Bestehende Chats behalten ihre Anmeldung. Der automatisch erstellte Hauptchat neuer Projekte verwendet ChatGPT. Beim Anlegen weiterer Chats ist die Anmeldung frei wählbar (`chatgpt`, `api-key`, `google` oder `gemini-api-key`).

Nach dem Deployment liest der Dienst die Liste beim Start ein. Mit einer Liste ist POST /projects gesperrt. Entfernte Projekte bleiben bis zum Abschalten ihrer VM sichtbar. Chats und Backups bleiben erhalten und erscheinen bei erneuter Konfiguration derselben ID wieder. Der Standard `projects = null` aktiviert die bisherige API und zeigt alle gespeicherten Projekte.

Beim ersten Agentenstart klont der Runner fehlende Repositories in Unterordner des Hauptarbeitsbereichs. Für Ordnernamen gelten dieselben Regeln wie für IDs. Ohne branch gilt der Standardbranch des Remotes. Bestehende Checkouts werden weder aktualisiert noch zurückgesetzt. Nur öffentlich erreichbare HTTPS-URLs ohne Zugangsdaten eintragen, da die Konfiguration im Nix-Store liegt.

Neue Chats erhalten standardmäßig Git-Worktrees vom aktuellen Upstream bei möglichem Fast-Forward, sonst vom lokalen HEAD ohne uncommittete Änderungen. Mit `newChat = "empty"` beginnen sie in einem leeren Git-Repository. Der Modus wird beim Anlegen gespeichert. VM-Typ, Standort und zusätzliche Ubuntu-Pakete gelten ab der nächsten VM-Erstellung.

### NixOS-Worker mit öffentlicher IPv4

```nix
services.ai-controller = {
  worker = {
    enable = true;
    configuration = { pkgs, ... }: {
      environment.systemPackages = [ pkgs.ripgrep ];
    };
  };
  projects.werkstatt = {
    serverType = "cx23";
    fallbackServerTypes = [ "cpx22" ];
    location = "hel1";
    vm.configuration = { pkgs, ... }: {
      environment.systemPackages = [ pkgs.nodejs ];
    };
  };
};
```

Der Schalter gilt für alle deklarierten Projekte. Ohne ihn bleibt Ubuntu aktiv. Bei NixOS die Ubuntu-Liste `packages` weglassen. Für den Build empfiehlt sich ein x86_64-Linux-Builder mit KVM. Nixpkgs fordert das Builder-Feature `kvm` an. Im Test funktionierte auch QEMU mit Software-Emulation auf einem entsprechend konfigurierten Test-Builder. Er erzeugt komprimierte Disk-Images aus dem gemeinsamen und dem projektspezifischen Modul. Keine Geheimnisse einbetten. Auch die erzeugten Images liegen im Nix-Store.

#### Netzwerk

Controller und Worker können in getrennten Hetzner-Projekten laufen. Der Controller ermittelt die lokale Quelladresse der IPv4-Standardroute, ohne Daten zu senden. Bei NAT oder abweichender SSH-Route die öffentliche Ausgangsadresse als `network.controllerAddress` setzen. Private Adressen werden abgelehnt. Für das Worker-Projekt benötigt der Controller einen API-Token mit Schreibzugriff.

Beim ersten Start erzeugt der Controller im Worker-Projekt eine Firewall namens `ai-worker-<IP mit Bindestrichen>`. Sie erlaubt eingehend nur TCP 22 und 2222 von der Controller-Adresse. Vor jedem weiteren Start prüft er die Regeln. Bei Abweichungen bricht er ab. Die Firewall bleibt zur Wiederverwendung bestehen. Installer und NixOS-Worker filtern zusätzlich lokal über nftables. Bei Änderungen der Controller-IP laufende Worker vorher stoppen.

#### Ablauf

Pro Start wird eine x86_64-VM mit kostenpflichtiger öffentlicher IPv4 und ohne öffentliche IPv6 angefordert. Das anfängliche Ubuntu erhält den öffentlichen SSH-Schlüssel und eine Instanzkennung per Cloud-Init. Der Controller überträgt einen eigenen NixOS-Installer einschließlich kexec per SSH. Er startet aus dem RAM auf Port 2222. Nach Prüfung der Instanzkennung und der ungemounteten Festplatte schreibt der Controller das komprimierte Image auf `/dev/sda`, hinterlegt den öffentlichen Schlüssel und startet die VM neu. Anschließend wird das Projekt-Backup von der Storage Box wiederhergestellt.

Jeder neue Worker benötigt Zeit für die Übertragung und ausreichend RAM für den Installer. Es entstehen keine neuen Hetzner-Snapshots. Bestehende Snapshots bleiben unberührt. Bei fehlgeschlagener Erstinstallation versucht der Controller, die neue VM zu löschen. Nach einem unterbrochenen Start mit Status `starting` gegebenenfalls das Projekt stoppen und neu starten. Bestehende VMs werden nicht neu beschrieben.

#### Direktinstallation mit Cachix (ohne Disk-Image)

```nix
services.ai-controller.worker.cachix = {
  name = "my-cache";
  publicKey = "my-cache.cachix.org-1:REPLACE_WITH_PUBLIC_KEY";
};
```

Der Cache muss öffentlich lesbar sein. Den vollständigen öffentlichen Schlüssel aus Cachix eintragen. Der Controller und der RAM-Installer vertrauen diesem Schlüssel für Nix-Store-Pfade. Das Schreib-Token bleibt ausschließlich in der CI. Keine vertraulichen Dateien in Worker-Konfigurationen einbetten.

Im Cache-Modus baut die CI `config.system.build.aiWorkerArtifacts` mit dem RAM-Installer und den projektspezifischen NixOS-Systemen (`projects.<id>.vm.configuration`) – **ohne** `worker.img.gz`-Disk-Image und ohne QEMU/KVM-Image-Build. Den gesamten Ergebnisbaum mit `cachix push` veröffentlichen. Der Controller speichert lokal nur noch den RAM-Installer und referenziert pro Projekt den Zielpfad (`targetSystem`) als Text. Der RAM-Installer partitioniert `/dev/sda`, installiert das signierte Zielsystem per `nix-store --store /mnt --realise` und `nixos-install --system` direkt aus Cachix und `cache.nixos.org` und bootet direkt ins fertige Projektsystem.

Mit der standardmäßig aktiven Option `services.ai-controller.worker.snapshots = true` erstellt der Controller beim ersten Start eines neuen `targetSystem` nach der sauberen Installation (vor dem ersten Boot und ohne Nutzerdaten, Secrets oder SSH-Hostschlüssel) automatisch einen gelabelten Hetzner-Basis-Snapshot (ca. 1–2 Cent/Monat). Alle weiteren Starts desselben Systems booten dann direkt in ca. 20–35 Sekunden aus diesem Snapshot – ohne Ubuntu-Bootstrap, kexec-Installer oder erneuten Cachix-Download –. Veraltete Snapshots eines Projekts werden bei einem Systemwechsel automatisch gelöscht. Erst nach Prüfung des gebooteten Systempfads beginnt die Wiederherstellung. Bei fehlenden Cache-Einträgen bricht der Start ab.

Ohne `worker.cachix` bleibt der bisherige Modus mit projektspezifischen Disk-Images (`worker.img.gz`) aktiv.
