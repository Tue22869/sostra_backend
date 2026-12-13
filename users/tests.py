from django.test import SimpleTestCase
from django.urls import reverse


class WebLoginCorsTests(SimpleTestCase):
    def test_login_and_profile_preflight(self):
        origin = "https://web.appsostra.ru"
        for route, method, header in (
            ("token_obtain_pair", "POST", "content-type"),
            ("whoami", "GET", "authorization"),
        ):
            with self.subTest(route=route):
                response = self.client.options(
                    reverse(route),
                    secure=True,
                    HTTP_ORIGIN=origin,
                    HTTP_ACCESS_CONTROL_REQUEST_METHOD=method,
                    HTTP_ACCESS_CONTROL_REQUEST_HEADERS=header,
                )
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response["Access-Control-Allow-Origin"], origin)
                self.assertIn(method, response["Access-Control-Allow-Methods"].split(", "))
                allowed = response["Access-Control-Allow-Headers"].lower()
                self.assertIn(header, [name.strip() for name in allowed.split(",")])
