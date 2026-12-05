from django.test import TestCase, override_settings
from rest_framework.test import APIClient
from django.contrib.auth import get_user_model


@override_settings(CORS_ALLOWED_ORIGINS=["https://echo.onesmarter.com"], CSRF_TRUSTED_ORIGINS=["https://echo.onesmarter.com"], PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class DomainTests(TestCase):
    def test_preflight_allows_exact_origin_and_echo_headers(self):
        response = self.client.options("/api/state/", HTTP_ORIGIN="https://echo.onesmarter.com", HTTP_ACCESS_CONTROL_REQUEST_METHOD="GET", HTTP_ACCESS_CONTROL_REQUEST_HEADERS="content-type,x-csrftoken,x-echo-pages,x-echo-compact")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Access-Control-Allow-Origin"], "https://echo.onesmarter.com")
        self.assertEqual(response["Access-Control-Allow-Credentials"], "true")
        self.assertIn("x-echo-pages", response["Access-Control-Allow-Headers"])
        self.assertIn("origin", response["Vary"].lower())
        rejected = self.client.get("/api/session/", HTTP_ORIGIN="https://attacker.onesmarter.com")
        self.assertNotIn("Access-Control-Allow-Origin", rejected)

    def test_cross_origin_login_requires_csrf_and_keeps_host_only_session(self):
        get_user_model().objects.create_user("domains@example.com", password="synthetic-long-password")
        client = APIClient(enforce_csrf_checks=True)
        origin = {"HTTP_ORIGIN": "https://echo.onesmarter.com"}
        session = client.get("/api/session/", **origin)
        token = session.json()["csrfToken"]
        payload = {"email": "domains@example.com", "password": "synthetic-long-password"}
        self.assertEqual(client.post("/api/login/", payload, format="json", **origin).status_code, 403)
        response = client.post("/api/login/", payload, format="json", HTTP_X_CSRFTOKEN=token, **origin)
        self.assertEqual(response.status_code, 200, response.content)
        import pyotp
        self.assertEqual(client.get("/api/state/", **origin).status_code, 403)
        response = client.post("/api/login/totp/", {"code": pyotp.TOTP(response.json()["secret"]).now()}, format="json", HTTP_X_CSRFTOKEN=response.json()["csrfToken"], **origin)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.cookies["sessionid"]["domain"], "")
        self.assertTrue(response.cookies["sessionid"]["httponly"])
        self.assertEqual(response.cookies["sessionid"]["samesite"], "Lax")
        self.assertEqual(response["Access-Control-Allow-Origin"], "https://echo.onesmarter.com")
        self.assertEqual(client.get("/api/state/", **origin).status_code, 200)
