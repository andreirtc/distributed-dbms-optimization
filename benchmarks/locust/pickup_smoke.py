"""Read-only smoke test for the experimental kro. pickup API."""

from locust import HttpUser, between, task


class PickupBrowser(HttpUser):
    wait_time = between(0.5, 1.5)

    @task
    def check_ready_and_browse(self):
        with self.client.get("/api/v1/health", timeout=5, catch_response=True) as response:
            if not self.check_json(response, lambda body: body == {"status": "ok"}):
                return

        def valid_catalog(body):
            return isinstance(body, dict) and all(
                isinstance(body.get(field), list) and body[field]
                for field in ("products", "branches", "pickup_slots")
            )

        with self.client.get("/api/v1/catalog", timeout=5, catch_response=True) as response:
            self.check_json(response, valid_catalog)

    @staticmethod
    def check_json(response, check):
        if response.status_code != 200:
            response.failure(f"Expected HTTP 200, received {response.status_code}.")
            return False
        try:
            body = response.json()
        except ValueError:
            response.failure("Expected a JSON response.")
            return False
        if not check(body):
            response.failure("Response JSON does not match the smoke test.")
            return False
        return True
