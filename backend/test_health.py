import json
import unittest

from backend.main import app


class HealthTests(unittest.IsolatedAsyncioTestCase):
    async def request_health(self, method):
        messages = []

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            messages.append(message)

        await app(
            {
                "type": "http",
                "method": method,
                "path": "/health",
                "headers": [],
                "query_string": b"",
            },
            receive,
            send,
        )
        response_start, response_body = messages
        return (
            response_start["status"],
            dict(response_start["headers"]),
            json.loads(response_body["body"]),
        )

    async def test_get_health_returns_json(self):
        status, headers, body = await self.request_health("GET")

        self.assertEqual(status, 200)
        self.assertEqual(headers[b"content-type"], b"application/json")
        self.assertEqual(body, {"status": "ok"})

    async def test_health_rejects_post(self):
        status, headers, _ = await self.request_health("POST")

        self.assertEqual(status, 405)
        self.assertEqual(headers[b"allow"], b"GET")
