"""
Flat MQTT output, runtime status and value history (volvo2mqtt-flat).

Topics (prefix default "volvo", name default = VIN, or carName / carNames setting):
  <prefix>/online                       true / false (LWT)
  <prefix>/status                       running | waiting_for_otp | login_required | error | starting
  <prefix>/error                        last error text ("" when ok)
  <prefix>/<name>/<entity_id>           value, e.g. volvo/XC40/battery_charge_level -> 70
  <prefix>/<name>/<entity_id>_timestamp time the CAR reported this value (from Volvo API), ISO string
  <prefix>/<name>/last_update           time of the last successful poll, ISO string
  <prefix>/<name>/last_update_ts        same as epoch milliseconds
Commands (not retained):
  <prefix>/otp                          6-digit OTP code from the e-mail
  <prefix>/login                        any payload: start a new OTP login (sends a new e-mail)
  <prefix>/<name>/set/update_data       any payload: force update now
  <prefix>/<name>/set/climate_status    ON / OFF
  <prefix>/<name>/set/lock_status       LOCK / UNLOCK
  <prefix>/<name>/set/update_interval   seconds (>= 60) or -1
"""
import collections
import json
import logging
import os
import threading
import time
from datetime import datetime

from config import settings

DATA_DIR = os.environ.get("DATA_DIR", "/data")

# --------------------------------------------------------------------------- settings helpers
def _bool(v, default):
    if v is None:
        return default
    if isinstance(v, bool):
        return v
    return str(v).strip().lower() in ("1", "true", "yes", "on")


def prefix():
    return str(settings.get("flatPrefix", "volvo") or "volvo").strip("/")


def ha_discovery():
    return _bool(settings.get("haDiscovery", False), False)


def car_name(vin):
    names = settings.get("carNames")
    if isinstance(names, dict) and names.get(vin):
        return str(names[vin])
    single = settings.get("carName")
    if single:
        return str(single)
    return vin


def vin_for_name(name, vins):
    for vin in vins:
        if car_name(vin) == name or vin == name:
            return vin
    return None


def topic(vin, key):
    return f"{prefix()}/{car_name(vin)}/{key}"


# --------------------------------------------------------------------------- runtime state (shared with web GUI)
lock = threading.Lock()
state = {
    "status": "starting",
    "error": "",
    "since": time.time(),
    "token_expires_at": None,
    "last_update": None,
    "cars": {},          # vin -> {"name":..., "values": {id: {"value":..., "car_ts":..., "unit":..., "name":...}}}
    "scopes": [],        # vom Volvo-Login tatsächlich erteilte Rechte
    "last_command": "",  # Ergebnis des letzten Befehls (Klima, Sperren …)
}
COMMAND_SCOPES = {"conve:climatization_start_stop": "Klima", "conve:lock": "Sperren", "conve:unlock": "Entsperren",
                  "conve:commands": "Befehle allgemein"}
history = collections.defaultdict(lambda: collections.deque(maxlen=2000))   # "vin|id" -> [(epoch, value)]
HISTORY_IDS = {"battery_charge_level", "electric_range", "odometer", "estimated_charging_time",
               "average_energy_consumption", "distance_to_empty_battery", "fuel_level"}
HISTORY_FILE = os.path.join(DATA_DIR, "history.json")
HISTORY_DAYS = 14
log_lines = collections.deque(maxlen=300)

_client = None


def set_client(client):
    global _client
    _client = client


def _publish(t, payload, retain=True):
    if _client is None:
        return
    try:
        _client.publish(t, payload, retain=retain)
    except Exception as e:  # never break the data loop because of MQTT
        logging.debug(f"flat publish failed {t}: {e}")


def set_status(status, error=""):
    with lock:
        changed = state["status"] != status or state["error"] != error
        state["status"] = status
        state["error"] = error
        if changed:
            state["since"] = time.time()
    _publish(f"{prefix()}/status", status)
    _publish(f"{prefix()}/error", error)


def set_online(online):
    _publish(f"{prefix()}/online", "true" if online else "false")


def _payload(value):
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, bool):
        return "true" if value else "false"
    return value


def publish_value(vin, entity, value, car_ts=None):
    eid = entity["id"]
    _publish(topic(vin, eid), _payload(value))
    if car_ts:
        _publish(topic(vin, eid + "_timestamp"), str(car_ts))
    now = time.time()
    with lock:
        car = state["cars"].setdefault(vin, {"name": car_name(vin), "values": {}})
        car["values"][eid] = {"value": value, "car_ts": car_ts, "unit": entity.get("unit", ""),
                              "name": entity.get("name", eid), "updated": now}
        if eid in HISTORY_IDS:
            try:
                num = float(value)
                h = history[f"{vin}|{eid}"]
                if not h or h[-1][1] != num or now - h[-1][0] > 1800:
                    h.append((now, num))
            except (TypeError, ValueError):
                pass


def publish_poll_done(vin):
    now = datetime.now().astimezone()
    _publish(topic(vin, "last_update"), now.isoformat(timespec="seconds"))
    _publish(topic(vin, "last_update_ts"), str(int(now.timestamp() * 1000)))
    with lock:
        state["last_update"] = now.timestamp()


# Volvo API returns per value a timestamp of when the car reported it
TS_KEYS = {
    "battery_charge_level": "batteryChargeLevel",
    "electric_range": "electricRange",
    "charging_system_status": "chargingStatus",
    "charging_connection_status": "chargerConnectionStatus",
    "estimated_charging_time": "estimatedChargingTime",
    "estimated_charging_finish_time": "targetBatteryChargeLevel",
    "odometer": "odometer",
    "average_energy_consumption": "averageEnergyConsumption",
    "distance_to_empty_battery": "distanceToEmptyBattery",
}


def car_timestamp(entity_id, raw):
    key = TS_KEYS.get(entity_id)
    if not key or not isinstance(raw, dict):
        return None
    node = raw.get(key) or (raw.get("data") or {}).get(key)
    if isinstance(node, dict):
        return node.get("updatedAt") or node.get("timestamp")
    return None


# --------------------------------------------------------------------------- history persistence
def load_history():
    try:
        with open(HISTORY_FILE) as f:
            data = json.load(f)
        cutoff = time.time() - HISTORY_DAYS * 86400
        for k, pts in data.items():
            history[k].extend([tuple(p) for p in pts if p[0] >= cutoff])
    except FileNotFoundError:
        pass
    except Exception as e:
        logging.warning(f"Could not load history: {e}")


def save_history():
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        cutoff = time.time() - HISTORY_DAYS * 86400
        with lock:
            data = {k: [p for p in v if p[0] >= cutoff] for k, v in history.items()}
        tmp = HISTORY_FILE + ".tmp"
        with open(tmp, "w") as f:
            json.dump(data, f)
        os.replace(tmp, HISTORY_FILE)
    except Exception as e:
        logging.warning(f"Could not save history: {e}")


# --------------------------------------------------------------------------- log capture for the web GUI
class GuiLogHandler(logging.Handler):
    def emit(self, record):
        try:
            log_lines.append(self.format(record))
        except Exception:
            pass


def install_log_handler():
    h = GuiLogHandler()
    h.setFormatter(logging.Formatter('%(asctime)s %(levelname)s: %(message)s', '%d.%m. %H:%M:%S'))
    logging.getLogger().addHandler(h)


# --------------------------------------------------------------------------- GUI-managed settings (/data/gui.json)
GUI_FILE = os.path.join(DATA_DIR, "gui.json")


def load_gui_settings():
    try:
        with open(GUI_FILE) as f:
            return json.load(f)
    except Exception:
        return {}


def save_gui_settings(data):
    os.makedirs(DATA_DIR, exist_ok=True)
    cur = load_gui_settings()
    cur.update(data)
    with open(GUI_FILE, "w") as f:
        json.dump(cur, f, indent=2)
    return cur


def apply_gui_settings():
    """VCC API keys entered in the GUI are added to the configured ones."""
    gui = load_gui_settings()
    keys = gui.get("vccapikeys") or []
    if keys:
        conf = settings.volvoData.get("vccapikey") or []
        if isinstance(conf, str):
            conf = [conf] if conf else []
        merged = list(dict.fromkeys(list(keys) + list(conf)))[:3]
        settings.volvoData["vccapikey"] = merged


# --------------------------------------------------------------------------- Rechte des Tokens / Befehlsergebnisse
def note_token(data):
    """Merkt sich die erteilten Rechte (scope) aus der Token-Antwort oder dem JWT und warnt bei fehlenden Befehlsrechten."""
    scope = data.get("scope") if isinstance(data, dict) else None
    if not scope and isinstance(data, dict) and data.get("access_token", "").count(".") == 2:
        try:
            import base64
            part = data["access_token"].split(".")[1]
            payload = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
            scope = payload.get("scope") or payload.get("scp")
        except Exception:
            scope = None
    if isinstance(scope, list):
        scope = " ".join(scope)
    if not scope:
        logging.info("Token enthält keine Angabe zu den Rechten (scope)")
        return
    scopes = scope.split()
    with lock:
        state["scopes"] = scopes
    fehlend = [n for s, n in COMMAND_SCOPES.items() if s not in scopes]
    if fehlend:
        logging.warning("Volvo hat diese Befehlsrechte NICHT erteilt: " + ", ".join(fehlend))
    else:
        logging.info("Volvo-Befehlsrechte vorhanden: " + ", ".join(COMMAND_SCOPES.values()))
    _publish(f"{prefix()}/command_scopes", json.dumps({n: (s in scopes) for s, n in COMMAND_SCOPES.items()}))


def note_command(vin, url, status_code, data):
    """Ergebnis eines Befehls sichtbar machen (Log INFO, MQTT, Web-GUI)."""
    name = url.rstrip("/").split("/")[-1]
    inner = data.get("data") if isinstance(data, dict) and isinstance(data.get("data"), dict) else (data if isinstance(data, dict) else {})
    status = inner.get("invokeStatus") or inner.get("status") or ""
    msg = inner.get("message") or ""
    if not msg and isinstance(data, dict):
        err = data.get("error")
        msg = (err.get("message", "") if isinstance(err, dict) else str(err or "")) or data.get("message", "")
    text = f"{datetime.now().strftime('%d.%m. %H:%M')} {name}: HTTP {status_code}" + (f", {status}" if status else "") + (f" – {msg}" if msg else "")
    ok = status_code == 200 and (not status or str(status).upper() in ("COMPLETED", "SUCCESS", "DELIVERED", "RUNNING", "WAITING", "SENT"))
    (logging.info if ok else logging.warning)("Befehl " + text)
    with lock:
        state["last_command"] = text
    publish_value(vin, {"id": "last_command", "name": "Letzter Befehl"}, text)
    return ok
