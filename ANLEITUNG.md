# volvo2mqtt-flat

Eigene Version von [volvo2mqtt](https://github.com/Dielee/volvo2mqtt) (Dielee, MIT-Lizenz) für ioBroker:

- **Login-Fix:** enthält den Fix aus Pull Request #338 (neuer Volvo-Login, nötig seit 26.10.2026 –
  sonst „Unknown or invalid client_id“).
- **Kein Absturz-Kreislauf mehr:** Schlägt der Login fehl, wartet der Container, statt neu zu starten.
  Ein neuer Login (mit neuer E-Mail) startet nur auf Knopfdruck. Der Code darf 10 statt 2 Minuten brauchen.
- **Flache MQTT-Topics:** `volvo/XC40/battery_charge_level` → `77` statt
  `homeassistant/sensor/YV1…_battery_charge_level/state`. Zu jedem Wert gibt es den Zeitpunkt,
  zu dem **das Auto** ihn gemeldet hat (`…_timestamp`).
- **Web-GUI** auf Port 8099 (im Compose-File änderbar): Status, Login starten, OTP-Code eingeben, Token/VCC-API-Key einfügen,
  alle Werte als Tabelle, Verlaufsgrafiken (Ladestand, Reichweite, km, Verbrauch; 14 Tage), Protokoll.

## MQTT-Topics

| Topic | Inhalt |
|---|---|
| `volvo/status` | `running`, `waiting_for_otp`, `login_required`, `error`, `starting` |
| `volvo/error` | Fehlertext (leer, wenn alles läuft) |
| `volvo/online` | `true` / `false` |
| `volvo/token_expires` | ab wann ein neuer OTP-Login nötig ist (ISO, leer = unbekannt) |
| `volvo/token_expires_in_days` | ganze Tage bis dahin (negativ = überfällig) |
| `volvo/token_expires_source` | `volvo` (von Volvo gemeldet), `estimated` (Login + 90 Tage) oder `unknown` |
| `volvo/access_token_expires` | kurzlebiger Zugriffstoken (erneuert sich alle 30 min selbst, nur zur Info) |
| `volvo/XC40/<wert>` | z. B. `battery_charge_level`, `electric_range`, `odometer`, `charging_system_status`, `charging_connection_status`, `estimated_charging_time`, `average_energy_consumption`, `climate_status`, `lock_status`, Türen, Fenster, Reifen … |
| `volvo/XC40/<wert>_timestamp` | wann das Auto den Wert gemeldet hat (UTC, ISO) |
| `volvo/XC40/last_update`, `…/last_update_ts` | letzte Abfrage bei Volvo (ISO bzw. Millisekunden) |

**Befehle** (nicht „retained“ senden):

| Topic | Payload |
|---|---|
| `volvo/otp` | 6-stelliger Code aus der E-Mail |
| `volvo/login` | beliebig – neuen Login starten |
| `volvo/XC40/set/update_data` | beliebig – sofort aktualisieren |
| `volvo/XC40/set/climate_status` | `ON` / `OFF` |
| `volvo/XC40/set/lock_status` | `LOCK` / `UNLOCK` |
| `volvo/XC40/set/update_interval` | Sekunden (≥ 60), `-1` = aus |

In ioBroker erscheinen die Werte unter `mqtt.0.volvo.XC40.*`.

## Installation auf srv

1. **Alten Container stoppen und entfernen** (Portainer oder `docker rm -f volvo2mqtt`).
2. **Ordner kopieren:** den Inhalt dieses Pakets nach `/opt/docker/volvo2mqtt-flat`.
3. **Image bauen** (dauert 1–2 Minuten):
   ```bash
   docker build -t volvo2mqtt-flat:latest /opt/docker/volvo2mqtt-flat
   mkdir -p /opt/docker/volvo2mqtt/data
   ```
4. **Stack anlegen:** `docker-compose.yml` in Portainer als Stack einfügen und die Variablen ausfüllen
   (VCC-API-Key aus dem alten Container übernehmen).
   Alternativ: `cd /opt/docker/volvo2mqtt-flat && docker compose up -d`
5. **Web-GUI öffnen:** `http://<docker-host>:8099`.
   Der erste Login startet automatisch → E-Mail von Volvo → Code in der GUI eintragen → „Senden“.
   Status wechselt auf **läuft**, Werte und Grafiken füllen sich.
6. **Alte Topics aufräumen (optional):** Die alten `mqtt.0.homeassistant.*`-Objekte in ioBroker
   werden nicht mehr aktualisiert und können gelöscht werden. Falls im Broker noch ein alter
   OTP-Code als „retained“ liegt, löscht der Container ihn jetzt selbst.

## Einstellungen (Umgebungsvariablen)

| Variable | Bedeutung | Standard |
|---|---|---|
| `VOLVO_USERNAME` | E-Mail des Volvo-Kontos | – |
| `VOLVO_PASSWORD` | Passwort des Volvo-Kontos | – |
| `VOLVO_VIN` | Fahrgestellnummer (mehrere mit Komma) | alle Autos im Konto |
| `VOLVO_VCC_API_KEY` | VCC-API-Key von developer.volvocars.com (bis 3, mit Komma) | – |
| `MQTT_HOST` / `MQTT_PORT` | MQTT-Broker | – / 1883 |
| `MQTT_USER` / `MQTT_PASSWORD` | Zugang zum Broker | leer |
| `CAR_NAME` | Name im Topic (`volvo/<CAR_NAME>/…`) | VIN |
| `MQTT_PREFIX` | erster Teil der Topics | `volvo` |
| `UPDATE_INTERVAL` | Abfrage alle … Sekunden (≥ 60) | 300 |
| `HA_DISCOVERY` | `true` = zusätzlich die Home-Assistant-Topics | `false` |
| `WEB_PORT` / `WEB_PASSWORD` | Port und optionales Passwort der Web-GUI | 8099 / keins |
| `TOKEN_VALID_DAYS` | angenommene Gültigkeit des Logins in Tagen, falls Volvo kein Ablaufdatum meldet | 90 |
| `TOKEN_WARN_DAYS` | ab so vielen Resttagen Warnung im Log und in der GUI | 14 |
| `LOCALE`, `DEBUG`, `TZ` | Sprache für Datumsangaben, ausführliches Log, Zeitzone | de, false, – |

Die alten `CONF_…`-Variablen des Originals funktionieren weiterhin; die einfachen Variablen haben Vorrang.

## Ablauf des Logins

- Der **Zugriffstoken** gilt nur ca. 30 Minuten und wird automatisch erneuert. Er ist kein Grund zur Sorge.
- Der **Refresh-Token** lässt sich laut Volvo höchstens ca. 3 Monate ab dem OTP-Login erneuern. Danach ist ein
  neuer OTP-Login nötig. Volvo meldet dafür meist kein Datum. Der Container merkt sich deshalb den Login-Zeitpunkt
  und schätzt den Ablauf (Login + `TOKEN_VALID_DAYS`). Bei einer älteren Token-Datei ohne Login-Zeitpunkt steht
  „unbekannt“, bis einmal neu eingeloggt wurde.
- Ab `TOKEN_WARN_DAYS` Resttagen: Warnung im Log (einmal täglich) und orange Hinweis in der GUI.
- Ein neuer OTP-Login setzt die Frist zurück. Man kann ihn jederzeit vorziehen.
- Der **VCC-API-Key** hat laut Volvo kein Ablaufdatum, das sich abfragen ließe. Die GUI zeigt nur, ob er
  funktioniert oder das Tageskontingent aufgebraucht ist.

## Wenn der Login wieder ausfällt

Die GUI zeigt **Login nötig** (rot) und in ioBroker steht `mqtt.0.volvo.status = login_required`.
Dann in der GUI **Login starten** → Code aus der E-Mail eintragen. Ein Neustart ist nicht nötig.

Updates des Original-Projekts: Wird der Login-Fix dort übernommen, kann man auch wieder
`ghcr.io/dielee/volvo2mqtt:latest` nehmen (dann aber mit den tiefen `homeassistant/...`-Topics).
