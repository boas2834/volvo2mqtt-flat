import logging
import os
import time
import flat
import web
from volvo import authorize
from mqtt import update_loop, connect
from const import VERSION
from util import set_tz, setup_logging, set_mqtt_settings, validate_settings


if __name__ == '__main__':
    setup_logging()
    flat.install_log_handler()
    logging.info("Starting volvo2mqtt version " + VERSION)
    flat.apply_gui_settings()
    validate_settings()
    set_tz()
    set_mqtt_settings()
    flat.load_history()
    web.start(int(os.environ.get("WEB_PORT", "8099")))
    connect()
    flat.set_status("starting")

    # Never exit on errors: retry instead of crash-looping the container
    while True:
        try:
            authorize()
            break
        except Exception as e:
            logging.exception("Start failed, retrying in 5 minutes")
            flat.set_status("error", f"Start fehlgeschlagen: {e} – neuer Versuch in 5 min")
            time.sleep(300)

    flat.set_status("running")
    update_loop()
