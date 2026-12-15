import os
from dynaconf import Dynaconf

settings = Dynaconf(
    envvar_prefix="CONF",
    settings_files=["settings.json", "/data/options.json", "settings.dev.json"],
)

# --------------------------------------------------------------------------------------------
# volvo2mqtt-flat: simple environment variables (take precedence over CONF_* / settings.json)
#
#   VOLVO_USERNAME   VOLVO_PASSWORD   VOLVO_VIN   VOLVO_VCC_API_KEY (bis 3, mit Komma getrennt)
#   MQTT_HOST        MQTT_PORT        MQTT_USER   MQTT_PASSWORD
#   UPDATE_INTERVAL  CAR_NAME         MQTT_PREFIX HA_DISCOVERY  LOCALE  DEBUG
# --------------------------------------------------------------------------------------------
def _env(*names):
    for n in names:
        v = os.environ.get(n)
        if v is not None and str(v).strip() != "":
            return str(v).strip()
    return None


def _apply_env():
    mqtt = dict(settings.get("mqtt") or {})
    for key, names in {"broker": ("MQTT_HOST", "MQTT_BROKER"), "username": ("MQTT_USER", "MQTT_USERNAME"),
                       "password": ("MQTT_PASSWORD", "MQTT_PASS")}.items():
        v = _env(*names)
        if v is not None:
            mqtt[key] = v
    port = _env("MQTT_PORT")
    if port:
        mqtt["port"] = int(port)
    mqtt.setdefault("username", "")
    mqtt.setdefault("password", "")
    settings.set("mqtt", mqtt)

    volvo = dict(settings.get("volvoData") or {})
    for key, names in {"username": ("VOLVO_USERNAME", "VOLVO_EMAIL", "VOLVO_USER"),
                       "password": ("VOLVO_PASSWORD",), "vin": ("VOLVO_VIN", "VIN")}.items():
        v = _env(*names)
        if v is not None:
            volvo[key] = [x.strip() for x in v.split(",")] if key == "vin" and "," in v else v
    keys = _env("VOLVO_VCC_API_KEY", "VOLVO_VCCAPIKEY", "VCC_API_KEY")
    if keys:
        volvo["vccapikey"] = [k.strip() for k in keys.split(",") if k.strip()][:3]
    settings.set("volvoData", volvo)

    simple = {"updateInterval": ("UPDATE_INTERVAL", int), "carName": ("CAR_NAME", str),
              "flatPrefix": ("MQTT_PREFIX", str), "haDiscovery": ("HA_DISCOVERY", str),
              "babelLocale": ("LOCALE", str), "debug": ("DEBUG", str)}
    for key, (name, typ) in simple.items():
        v = _env(name)
        if v is not None:
            if key == "debug":
                v = v.lower() in ("1", "true", "yes", "on")
            settings.set(key, typ(v) if typ is int else v)


_apply_env()
