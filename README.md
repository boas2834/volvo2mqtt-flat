# volvo2mqtt-flat

Bridge zwischen der Volvo Connected Vehicle API und einem MQTT-Broker. Die Werte des Autos landen als
flache Topics (`volvo/<Auto>/<wert>`) im Broker, z. B. für ioBroker. Befehle wie Vorklimatisierung oder
Sperren gehen über eigene Befehlstopics. Eine Web-GUI zeigt Status, Login und Werte.

Basis ist [Dielee/volvo2mqtt](https://github.com/Dielee/volvo2mqtt) v1.13.7 (MIT) mit dem Login-Fix aus
[PR #338](https://github.com/Dielee/volvo2mqtt/pull/338). Dieser ist seit dem neuen Volvo-Login vom
26.10.2026 nötig. Doku zum Originalprojekt (Home-Assistant-Add-on, `CONF_…`-Variablen, Fahrzeugliste)
steht dort.

## Unterschiede zum Original

- Flache MQTT-Topics mit dem Zeitpunkt, zu dem das Auto den Wert gemeldet hat.
- Web-GUI auf Port 8099.
- Konfiguration über einfache Umgebungsvariablen.
- Kein Absturz bei ungültigem Token. Der Container wartet mit Status `login_required` auf einen neuen Login.
- MQTT-Wiederverbindung alle 30 s. Abgelehnte Anmeldung (rc=5) wird im Log gemeldet.
- Befehle senden einen JSON-Body (behebt HTTP 415 bei der Klimatisierung).
- Klima-Stopp funktioniert auch ohne vorherigen Start.
- Home-Assistant-Discovery ist abschaltbar und standardmäßig aus.

## MQTT-Topics

`volvo` ist der Standard-Präfix (`MQTT_PREFIX`), `XC40` steht für `CAR_NAME`.

| Topic | Inhalt |
|---|---|
| `volvo/online` | `true` / `false` (Last Will) |
| `volvo/status` | `starting`, `waiting_for_otp`, `login_required`, `running`, `error` |
| `volvo/error` | Fehlertext, leer wenn alles läuft |
| `volvo/command_scopes` | JSON: welche Befehlsrechte das Token hat |
| `volvo/XC40/<wert>` | z. B. `battery_charge_level`, `electric_range`, `odometer`, `charging_system_status`, `charging_connection_status`, `estimated_charging_time`, `average_energy_consumption`, `climate_status`, `lock_status`, Türen, Fenster, Reifen |
| `volvo/XC40/<wert>_timestamp` | Zeitpunkt, zu dem das Auto den Wert gemeldet hat (ISO, UTC) |
| `volvo/XC40/last_update` | letzte Abfrage bei Volvo (ISO) |
| `volvo/XC40/last_update_ts` | dasselbe in Millisekunden |
| `volvo/XC40/last_command` | Ergebnis des letzten Befehls, z. B. `climatization-start: HTTP 200, COMPLETED` |

`average_energy_consumption` ist der Langzeitschnitt von Volvo, nicht die letzte Fahrt.

## Befehle

Befehle nicht „retained“ senden. Retained-Nachrichten auf diesen Topics werden ignoriert und gelöscht.

| Topic | Payload |
|---|---|
| `volvo/otp` | 6-stelliger Code aus der Volvo-E-Mail |
| `volvo/login` | beliebig: neuen Login starten |
| `volvo/XC40/set/update_data` | beliebig: sofort abfragen |
| `volvo/XC40/set/climate_status` | `ON` / `OFF` |
| `volvo/XC40/set/lock_status` | `LOCK` / `UNLOCK` |
| `volvo/XC40/set/update_interval` | Sekunden (≥ 60), `-1` = aus |

Die Vorklimatisierung endet bei Volvo nach etwa 30 Minuten von selbst. Für Befehle braucht das Token die
Rechte `conve:climatization_start_stop`, `conve:lock`, `conve:unlock` und `conve:commands`. Die Web-GUI zeigt,
ob sie vorhanden sind.

## Umgebungsvariablen

| Variable | Bedeutung | Standard |
|---|---|---|
| `VOLVO_USERNAME` | E-Mail des Volvo-Kontos | – |
| `VOLVO_PASSWORD` | Passwort des Volvo-Kontos | – |
| `VOLVO_VIN` | Fahrgestellnummer, mehrere mit Komma | alle Autos im Konto |
| `VOLVO_VCC_API_KEY` | VCC-API-Key von [developer.volvocars.com](https://developer.volvocars.com/account/), bis zu 3 mit Komma | – |
| `MQTT_HOST` / `MQTT_PORT` | MQTT-Broker | – / `1883` |
| `MQTT_USER` / `MQTT_PASSWORD` | Zugang zum Broker | leer |
| `MQTT_CLIENT_ID` | eigene MQTT-Client-ID | `volvo2mqtt-flat_<user>` |
| `CAR_NAME` | Name im Topic | VIN |
| `MQTT_PREFIX` | erster Teil der Topics | `volvo` |
| `UPDATE_INTERVAL` | Abfrageintervall in Sekunden (≥ 60) | `300` |
| `HA_DISCOVERY` | `true` = zusätzlich die `homeassistant/…`-Topics des Originals | `false` |
| `WEB_PORT` | Port der Web-GUI im Container | `8099` |
| `WEB_PASSWORD` | Passwort für die Web-GUI (HTTP Basic Auth) | keins |
| `LOCALE` | Sprache für Datumsangaben | `de` |
| `DEBUG` | ausführliches Log | `false` |
| `TZ` | Zeitzone, z. B. `Europe/Berlin` | – |
| `DATA_DIR` | Datenordner für Token, Verlauf und GUI-Einstellungen | `/data` |

Die `CONF_…`-Variablen des Originals werden weiterhin gelesen. Die Variablen oben haben Vorrang.

## Web-GUI

Erreichbar unter `http://<docker-host>:<port>`. Inhalt:

- Status und Fehlertext
- Login starten, OTP-Code eingeben
- Token oder VCC-API-Key einfügen
- Rechte für Befehle und Ergebnis des letzten Befehls
- alle Werte als Tabelle
- Verlaufsgrafiken über 14 Tage (Ladestand, Reichweite, Kilometerstand, Verbrauch)
- Protokoll (letzte 300 Zeilen)

Der Verlauf liegt in `/data/history.json`, die GUI-Einstellungen in `/data/gui.json`.

## Installation

1. Repo auf den Docker-Host holen, z. B. nach `/pfad/zu/volvo2mqtt-flat`.
2. Image bauen:
   ```bash
   docker build -t volvo2mqtt-flat:latest /pfad/zu/volvo2mqtt-flat
   ```
3. [`docker-compose.yml`](docker-compose.yml) anpassen und starten. Als Stack in Portainer oder Dockhand
   `pull_policy: never` setzen, weil das Image nur lokal existiert. Alternativ `docker compose up -d`.
4. Web-GUI öffnen. Der erste Login startet automatisch. Code aus der Volvo-E-Mail eintragen.
   Der Status wechselt auf `running`.

Ist der Login später ungültig, zeigt die GUI „Login nötig“ und `volvo/status` steht auf `login_required`.
Dann in der GUI „Login starten“ und den neuen Code eintragen. Ein Neustart ist nicht nötig.

## Update

1. Neuen Stand holen (`git pull`). Im Build-Ordner muss das `Dockerfile` direkt liegen.
2. Ohne Cache neu bauen:
   ```bash
   docker build --no-cache -t volvo2mqtt-flat:latest /pfad/zu/volvo2mqtt-flat
   ```
3. Stack neu deployen. Ein Neustart allein nutzt weiter das alte Image.
4. Im Log prüfen: `Starting volvo2mqtt version v1.13.7-flat.X`.

Den Container nicht mit `docker rm` an der Stack-Verwaltung vorbei löschen. Sonst kann das Netzwerk des
Stacks fehlen („Network is unreachable“).

## Tests

```bash
python3 -m pytest -q tests
```

## Versionen

| Version | Änderung |
|---|---|
| flat.1 | flache Topics, Web-GUI, Login-Fix (PR #338), kein Absturz bei ungültigem Token |
| flat.2–5 | einfache Umgebungsvariablen, MQTT-Wiederverbindung, Rechte für Befehle, letzter Befehl, eindeutige Client-ID, rc-Prüfung |
| flat.6 | Befehle mit JSON-Body, HTTP 415 behoben |
| flat.7 | Klima-Stopp ohne vorherigen Start |

Änderungen des Originalprojekts bis v1.13.7: [src/CHANGELOG.md](src/CHANGELOG.md).

## Lizenz

MIT, siehe [LICENSE](LICENSE). © 2023 Linus Dietz (Originalprojekt), © 2026 boas2834 (Erweiterungen).
