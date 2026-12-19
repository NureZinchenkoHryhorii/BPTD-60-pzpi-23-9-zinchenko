import base64
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

import main
from liqpay import CHECKOUT_URL, STATUS_URL, LiqPay


class PaymentsTest(unittest.IsolatedAsyncioTestCase):
    """Local integration tests. Requests to LiqPay are replaced with fixtures."""

    async def asyncSetUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(main, "DB_PATH", Path(directory) / "test.sqlite3"))
        self.enterContext(patch.dict(os.environ, {
            "LIQPAY_PUBLIC_KEY": "sandbox_fixture_public",
            "LIQPAY_PRIVATE_KEY": "sandbox_fixture_private",
            "FRONTEND_URL": "http://127.0.0.1:5173",
            "LIQPAY_CALLBACK_URL": "https://example.test/api/liqpay/callback",
        }))
        await self.enterAsyncContext(main.lifespan(main.app))
        self.client = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.ASGITransport(app=main.app), base_url="http://testserver"
        ))
        self.liqpay = LiqPay()

    async def create(self, amount="50,25"):
        response = await self.client.post("/api/payments", json={"amount": amount})
        self.assertEqual(response.status_code, 201)
        return response.json()

    async def test_checkout_and_validation(self):
        for invalid in ["0", "10000.01", "10.001", "1e3", "NaN", "-1", True]:
            with self.subTest(invalid=invalid):
                response = await self.client.post("/api/payments", json={"amount": invalid})
                self.assertEqual(response.status_code, 422)
        for invalid_key in ["", "production_key", "sandbox_"]:
            with patch.dict(os.environ, {"LIQPAY_PRIVATE_KEY": invalid_key}):
                response = await self.client.post("/api/payments", json={"amount": "50"})
                self.assertEqual(response.status_code, 503)

        response = await self.create()
        self.assertEqual(response["checkout_url"], CHECKOUT_URL)
        self.assertEqual(set(response), {"checkout_url", "order_id", "data", "signature"})
        payload = self.liqpay.callback_payload(response["data"], response["signature"])
        self.assertNotIn("private_key", payload)
        self.assertEqual(payload["version"], 7)
        self.assertEqual(payload["amount"], "50.25")
        self.assertEqual(payload["currency"], "UAH")
        self.assertEqual(payload["server_url"], os.environ["LIQPAY_CALLBACK_URL"])
        self.assertEqual(main.get_payment(response["order_id"])["amount_minor"], 5025)

    async def test_return_and_status_api(self):
        order_id = (await self.create())["order_id"]
        path = f"/api/payments/{order_id}"
        response = await self.client.post(f"{path}/return?status=success", follow_redirects=False)
        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.headers["location"], f"http://127.0.0.1:5173/?order={order_id}")
        self.assertEqual(main.get_payment(order_id)["status"], "created")

        fixture = {"order_id": order_id, "public_key": self.liqpay.public_key,
                   "amount": 50.25, "currency": "UAH", "status": "failure", "payment_id": 4321}
        with patch("liqpay.httpx.post") as send:
            request = httpx.Request("POST", STATUS_URL)
            send.return_value = httpx.Response(
                200, json={"status": "error", "err_code": "payment_not_found"}, request=request
            )
            self.assertEqual((await self.client.get(path)).json()["outcome"], "pending")

            send.return_value = httpx.Response(200, json=fixture, request=request)
            response = await self.client.get(path)
            self.assertEqual(response.json()["outcome"], "failed")
            self.assertEqual(main.get_payment(order_id)["liqpay_payment_id"], "4321")
            self.assertEqual(send.call_args.args, (STATUS_URL,))
            payload = self.liqpay.callback_payload(**send.call_args.kwargs["data"])
            self.assertEqual(payload["action"], "status")
            self.assertEqual(payload["order_id"], order_id)

            send.side_effect = httpx.ReadTimeout("fixture timeout")
            self.assertEqual((await self.client.get(path)).status_code, 502)
            self.assertEqual(main.get_payment(order_id)["status"], "failure")

    async def test_only_matching_signed_callbacks_update_the_order(self):
        order_id = (await self.create())["order_id"]
        path = "/api/liqpay/callback"
        payload = {"order_id": order_id, "amount": "50.25", "currency": "UAH", "status": "sandbox"}
        fields = self.liqpay.signed_fields(**payload)

        forged = {**fields, "signature": "invalid"}
        self.assertEqual((await self.client.post(path, data=forged)).status_code, 403)
        for field, value in [("amount", "50.26"), ("currency", "USD"), ("public_key", "other")]:
            with self.subTest(field=field):
                wrong = self.liqpay.signed_fields(**{**payload, field: value})
                self.assertEqual((await self.client.post(path, data=wrong)).status_code, 400)
        self.assertEqual(main.get_payment(order_id)["status"], "created")

        self.assertEqual((await self.client.post(path, data=fields)).status_code, 200)
        self.assertEqual((await self.client.post(path, data=fields)).status_code, 200)
        old_fields = self.liqpay.signed_fields(**{**payload, "status": "processing"})
        self.assertEqual((await self.client.post(path, data=old_fields)).status_code, 200)
        self.assertEqual(main.get_payment(order_id)["status"], "sandbox")
        self.assertEqual(main.get_payment(order_id)["revision"], 1)

    def test_v7_signature_with_synthetic_keys(self):
        payload = {"public_key": self.liqpay.public_key, "version": 7, "action": "pay", "amount": "3",
                   "currency": "UAH", "description": "test", "order_id": "000001"}
        data = base64.b64encode(json.dumps(payload, separators=(",", ":")).encode()).decode()
        # Expected SHA3-256 signature for the local fixture, computed with Node.js.
        self.assertEqual(self.liqpay.signature(data), "aMeQuVrD1faskftTL+4e2q9gjJsW72X/SFYJlZFKliY=")


if __name__ == "__main__":
    unittest.main()
