import base64
import json
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import flat


def jwt(payload):
    body = base64.urlsafe_b64encode(json.dumps(payload).encode()).rstrip(b"=").decode()
    return "e30." + body + ".sig"


class LoginExpiryTests(unittest.TestCase):
    def test_volvo_field_wins(self):
        exp, src = flat.login_expiry({"refresh_token_expires_in": 86400, "login_at": 1}, now=1000)
        self.assertEqual((exp, src), (87400, "volvo"))

    def test_refresh_token_jwt_exp(self):
        exp, src = flat.login_expiry({"refresh_token": jwt({"exp": 5000})})
        self.assertEqual((exp, src), (5000, "volvo"))

    def test_estimate_from_login_at(self):
        exp, src = flat.login_expiry({"refresh_token": "opaque", "login_at": 1000})
        self.assertEqual((exp, src), (1000 + flat.TOKEN_VALID_DAYS * 86400, "estimated"))

    def test_estimate_from_auth_time(self):
        exp, src = flat.login_expiry({"id_token": jwt({"auth_time": 2000})})
        self.assertEqual((exp, src), (2000 + flat.TOKEN_VALID_DAYS * 86400, "estimated"))

    def test_unknown(self):
        self.assertEqual(flat.login_expiry({"refresh_token": "opaque"}), (None, "unknown"))

    def test_refresh_keeps_login_time_of_previous_file(self):
        data = flat.note_login({"refresh_token": "new"}, previous={"login_at": 1234})
        self.assertEqual(data["login_at"], 1234)
        self.assertEqual(flat.state["login_expires_source"], "estimated")

    def test_fresh_login_resets_clock(self):
        before = time.time()
        data = flat.note_login({"refresh_token": "x"}, previous={"login_at": 1}, fresh_login=True)
        self.assertGreaterEqual(data["login_at"], before)
        self.assertGreaterEqual(flat.days_left(), flat.TOKEN_VALID_DAYS - 1)

    def test_warning_logged_when_close(self):
        with self.assertLogs(level="WARNING") as logs:
            flat.note_login({"login_at": time.time() - (flat.TOKEN_VALID_DAYS - 3) * 86400})
        self.assertIn("läuft in", logs.output[0])


if __name__ == "__main__":
    unittest.main()
