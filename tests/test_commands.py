"""Tests für Fahrzeugbefehle: POST-Aufrufe, Klima-Stopp, flache Befehlstopics, last_command.

HTTP (requests) und MQTT (paho) sind vollständig gemockt.
"""
import os
import sys
import unittest
from datetime import datetime, timedelta
from unittest.mock import Mock, patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import conftest  # noqa: F401  (Einstellungen laden, falls ohne pytest gestartet)
import flat
import mqtt
import util
import volvo
from config import settings
from const import CAR_LOCK_URL, CLIMATE_START_URL, CLIMATE_STOP_URL

VIN = "YV1XZ00000A000001"


def response(status, body):
    r = Mock(status_code=status, text=str(body))
    r.json.return_value = body
    return r


class InlineThread:
    """Ersatz für threading.Thread: führt das Ziel sofort im Test-Thread aus."""

    def __init__(self, target=None, args=(), kwargs=None, name=None, **_):
        self._target, self._args, self._kwargs = target, args, kwargs or {}

    def start(self):
        self._target(*self._args, **self._kwargs)

    def is_alive(self):
        return False


class CommandTestBase(unittest.TestCase):
    def setUp(self):
        self._saved = {
            "vins": volvo.vins,
            "token_expires_at": getattr(volvo, "token_expires_at", None),
            "carName": settings.get("carName"),
            "flatPrefix": settings.get("flatPrefix"),
            "updateInterval": settings.get("updateInterval"),
        }
        volvo.vins = [VIN]
        volvo.token_expires_at = datetime.now(util.TZ) + timedelta(hours=1)
        settings.set("carName", "XC40")
        settings.set("flatPrefix", "volvo")
        mqtt.assumed_climate_state.clear()
        mqtt.engine_status.clear()
        mqtt.climate_timer.clear()
        flat.state["last_command"] = ""
        self.client = Mock()
        flat.set_client(self.client)

    def tearDown(self):
        flat.set_client(None)
        volvo.vins = self._saved["vins"]
        volvo.token_expires_at = self._saved["token_expires_at"]
        for key in ("carName", "flatPrefix", "updateInterval"):
            settings.set(key, self._saved[key])


# --------------------------------------------------------------------------- (1) POST mit json={} und 415-Fallback
class PostCommandTests(CommandTestBase):
    def test_post_sends_empty_json_body(self):
        ok = response(200, {"data": {"invokeStatus": "COMPLETED"}})
        with patch.object(volvo.session, "post", return_value=ok) as post, \
                patch.object(volvo.requests, "post") as fallback:
            volvo.api_call(CAR_LOCK_URL, "POST", VIN)

        post.assert_called_once_with(CAR_LOCK_URL.format(VIN), json={}, timeout=60)
        fallback.assert_not_called()
        self.assertIn("lock: HTTP 200, COMPLETED", flat.state["last_command"])

    def test_415_retries_once_without_body_and_content_type(self):
        rejected = response(415, {"error": {"message": "Unsupported Media Type"}})
        ok = response(200, {"data": {"invokeStatus": "COMPLETED"}})
        with patch.object(volvo.session, "post", return_value=rejected) as post, \
                patch.object(volvo.requests, "post", return_value=ok) as fallback:
            volvo.api_call(CAR_LOCK_URL, "POST", VIN)

        post.assert_called_once()
        fallback.assert_called_once()
        args, kwargs = fallback.call_args
        self.assertEqual(args, (CAR_LOCK_URL.format(VIN),))
        self.assertNotIn("json", kwargs)
        self.assertNotIn("data", kwargs)
        self.assertEqual(kwargs["timeout"], 60)
        header_names = {k.lower() for k in kwargs["headers"]}
        self.assertNotIn("content-type", header_names)
        self.assertIn("vcc-api-key", header_names)
        # Ergebnis des zweiten Versuchs zählt
        self.assertIn("HTTP 200, COMPLETED", flat.state["last_command"])

    def test_415_fallback_keeps_session_headers_unchanged(self):
        rejected = response(415, {})
        ok = response(200, {"data": {"invokeStatus": "COMPLETED"}})
        before = dict(volvo.session.headers)
        with patch.object(volvo.session, "post", return_value=rejected), \
                patch.object(volvo.requests, "post", return_value=ok):
            volvo.api_call(CAR_LOCK_URL, "POST", VIN)
        self.assertEqual(dict(volvo.session.headers), before)

    def test_network_error_is_reported_as_command_result(self):
        err = volvo.requests.exceptions.ConnectionError("boom")
        with patch.object(volvo.session, "post", side_effect=err):
            self.assertIsNone(volvo.api_call(CAR_LOCK_URL, "POST", VIN))
        self.assertIn("lock: HTTP 0", flat.state["last_command"])
        self.assertIn("keine Antwort von Volvo (ConnectionError)", flat.state["last_command"])

    def test_rejected_climate_start_resets_assumed_state(self):
        mqtt.assumed_climate_state[VIN] = "ON"
        rejected = response(200, {"data": {"invokeStatus": "REJECTED", "message": "Car in use"}})
        with patch.object(volvo.session, "post", return_value=rejected), \
                patch.object(mqtt, "update_car_data") as update:
            volvo.api_call(CLIMATE_START_URL, "POST", VIN)
        self.assertEqual(mqtt.assumed_climate_state[VIN], "OFF")
        update.assert_called()


# --------------------------------------------------------------------------- (2) Klima stoppen ohne vorherigen Start
class StopClimateWithoutStartTests(CommandTestBase):
    def test_stop_climate_without_prior_start(self):
        with patch.object(mqtt, "Thread", InlineThread), \
                patch.object(volvo, "api_call") as api_call, \
                patch.object(mqtt, "update_car_data") as update:
            mqtt.stop_climate(VIN)

        api_call.assert_called_once_with(CLIMATE_STOP_URL, "POST", VIN)
        self.assertEqual(mqtt.assumed_climate_state[VIN], "OFF")
        update.assert_called_once()

    def test_stop_climate_stops_running_engine_check_and_timer(self):
        engine = Mock(); engine.is_alive.return_value = True
        timer = Mock(); timer.is_alive.return_value = True
        mqtt.engine_status[VIN] = engine
        mqtt.climate_timer[VIN] = timer
        with patch.object(mqtt, "Thread", InlineThread), \
                patch.object(volvo, "api_call"), \
                patch.object(mqtt, "update_car_data"):
            mqtt.stop_climate(VIN)
        self.assertFalse(engine.do_run)
        timer.cancel.assert_called_once()

    def test_disable_climate_without_prior_start(self):
        with patch.object(mqtt, "update_car_data") as update:
            volvo.disable_climate(VIN)
        self.assertEqual(mqtt.assumed_climate_state[VIN], "OFF")
        update.assert_called_once()

    def test_disable_climate_stops_engine_check(self):
        engine = Mock()
        mqtt.engine_status[VIN] = engine
        with patch.object(mqtt, "update_car_data"):
            volvo.disable_climate(VIN)
        self.assertFalse(engine.do_run)


# --------------------------------------------------------------------------- (3) volvo/<name>/set/<cmd>
def message(topic, payload, retain=False):
    return Mock(topic=topic, payload=payload.encode("utf-8"), retain=retain)


class FlatCommandTopicTests(CommandTestBase):
    def setUp(self):
        super().setUp()
        patches = {name: patch.object(mqtt, name) for name in
                   ("start_climate", "stop_climate", "lock_car", "unlock_car", "update_car_data")}
        self.m = {name: p.start() for name, p in patches.items()}
        for p in patches.values():
            self.addCleanup(p.stop)

    def send(self, topic, payload, retain=False):
        mqtt.on_message(self.client, None, message(topic, payload, retain))

    def called(self):
        return {name for name, m in self.m.items() if m.called}

    def test_climate_on_off(self):
        self.send("volvo/XC40/set/climate_status", "ON")
        self.m["start_climate"].assert_called_once_with(VIN)
        self.send("volvo/XC40/set/climate_status", "OFF")
        self.m["stop_climate"].assert_called_once_with(VIN)

    def test_lock_unlock(self):
        self.send("volvo/XC40/set/lock_status", "LOCK")
        self.m["lock_car"].assert_called_once_with(VIN)
        self.send("volvo/XC40/set/lock_status", "UNLOCK")
        self.m["unlock_car"].assert_called_once_with(VIN)

    def test_payload_whitespace_is_ignored(self):
        self.send("volvo/XC40/set/lock_status", " LOCK\n")
        self.m["lock_car"].assert_called_once_with(VIN)

    def test_update_data_accepts_any_payload(self):
        for payload in ("", "1", "PRESS"):
            self.m["update_car_data"].reset_mock()
            self.send("volvo/XC40/set/update_data", payload)
            self.m["update_car_data"].assert_called_once_with(True)

    def test_update_interval(self):
        self.send("volvo/XC40/set/update_interval", "600")
        self.assertEqual(settings.get("updateInterval"), 600)
        self.send("volvo/XC40/set/update_interval", "10")   # zu klein → unverändert
        self.assertEqual(settings.get("updateInterval"), 600)
        self.send("volvo/XC40/set/update_interval", "-1")
        self.assertEqual(settings.get("updateInterval"), -1)

    def test_vin_works_as_car_name(self):
        self.send(f"volvo/{VIN}/set/climate_status", "ON")
        self.m["start_climate"].assert_called_once_with(VIN)

    def test_custom_prefix(self):
        settings.set("flatPrefix", "home/auto")
        self.send("home/auto/XC40/set/lock_status", "LOCK")
        self.m["lock_car"].assert_called_once_with(VIN)
        self.send("volvo/XC40/set/lock_status", "UNLOCK")   # alter Präfix greift nicht mehr
        self.m["unlock_car"].assert_not_called()

    def test_unknown_car_does_nothing(self):
        self.send("volvo/Polestar/set/climate_status", "ON")
        self.assertEqual(self.called(), set())

    def test_unknown_payload_does_nothing(self):
        self.send("volvo/XC40/set/climate_status", "MAYBE")
        self.send("volvo/XC40/set/lock_status", "on")
        self.assertEqual(self.called(), set())

    def test_retained_command_is_cleared_not_executed(self):
        self.send("volvo/XC40/set/lock_status", "UNLOCK", retain=True)
        self.m["unlock_car"].assert_not_called()
        self.client.publish.assert_called_once_with("volvo/XC40/set/lock_status", "", retain=True)

    def test_status_topics_are_ignored(self):
        self.send("volvo/XC40/climate_status", "ON")
        self.send("volvo/status", "running")
        self.assertEqual(self.called(), set())

    def test_legacy_homeassistant_topic_still_works(self):
        self.send(f"homeassistant/switch/{VIN}_climate_status/command", "ON")
        self.m["start_climate"].assert_called_once_with(VIN)


# --------------------------------------------------------------------------- (4) flat.note_command → last_command
class NoteCommandTests(CommandTestBase):
    URL = CLIMATE_START_URL.format(VIN)

    def note(self, status_code, data):
        ok = flat.note_command(VIN, self.URL, status_code, data)
        return ok, flat.state["last_command"]

    def test_completed(self):
        ok, text = self.note(200, {"data": {"vin": VIN, "invokeStatus": "COMPLETED", "message": ""}})
        self.assertTrue(ok)
        self.assertRegex(text, r"^\d\d\.\d\d\. \d\d:\d\d climatization-start: HTTP 200, COMPLETED$")

    def test_rejected_with_message(self):
        ok, text = self.note(200, {"data": {"invokeStatus": "REJECTED", "message": "Car in use"}})
        self.assertFalse(ok)
        self.assertTrue(text.endswith("climatization-start: HTTP 200, REJECTED – Car in use"))

    def test_status_is_case_insensitive(self):
        ok, _ = self.note(200, {"data": {"invokeStatus": "delivered"}})
        self.assertTrue(ok)

    def test_flat_body_without_data_wrapper(self):
        ok, text = self.note(200, {"invokeStatus": "SENT"})
        self.assertTrue(ok)
        self.assertTrue(text.endswith("HTTP 200, SENT"))

    def test_http_error_with_error_object(self):
        ok, text = self.note(403, {"error": {"message": "Forbidden scope"}})
        self.assertFalse(ok)
        self.assertTrue(text.endswith("climatization-start: HTTP 403 – Forbidden scope"))

    def test_http_error_with_top_level_message(self):
        ok, text = self.note(415, {"message": "Unsupported Media Type"})
        self.assertFalse(ok)
        self.assertTrue(text.endswith("climatization-start: HTTP 415 – Unsupported Media Type"))

    def test_non_dict_body(self):
        ok, text = self.note(500, None)
        self.assertFalse(ok)
        self.assertTrue(text.endswith("climatization-start: HTTP 500"))

    def test_trailing_slash_in_url(self):
        flat.note_command(VIN, self.URL + "/", 200, {})
        self.assertIn("climatization-start: HTTP 200", flat.state["last_command"])

    def test_published_to_mqtt_and_state(self):
        _, text = self.note(200, {"data": {"invokeStatus": "COMPLETED"}})
        self.client.publish.assert_any_call("volvo/XC40/last_command", text, retain=True)
        self.assertEqual(flat.state["cars"][VIN]["values"]["last_command"]["value"], text)


if __name__ == "__main__":
    unittest.main()
