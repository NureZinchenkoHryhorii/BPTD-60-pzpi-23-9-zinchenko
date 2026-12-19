import base64
import hashlib
import hmac
import json
import os
import re
from decimal import Decimal

import httpx


API_VERSION = 7
CHECKOUT_URL = "https://www.liqpay.ua/api/3/checkout"
STATUS_URL = "https://www.liqpay.ua/api/request"


class SandboxKeysError(ValueError):
    pass


class LiqPay:
    def __init__(self):
        self.public_key = os.getenv("LIQPAY_PUBLIC_KEY", "").strip()
        self._private_key = os.getenv("LIQPAY_PRIVATE_KEY", "").strip()
        if not all(
            re.fullmatch(r"sandbox_\S+", key)
            for key in (self.public_key, self._private_key)
        ):
            raise SandboxKeysError

    def signature(self, data: str) -> str:
        message = f"{self._private_key}{data}{self._private_key}".encode("utf-8")
        return base64.b64encode(hashlib.sha3_256(message).digest()).decode("ascii")

    def signed_fields(self, **parameters) -> dict:
        payload = {"version": API_VERSION, "public_key": self.public_key, **parameters}
        message = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        data = base64.b64encode(message.encode("utf-8")).decode("ascii")
        return {"data": data, "signature": self.signature(data)}

    def callback_payload(self, data: str, signature: str) -> dict:
        if not hmac.compare_digest(self.signature(data).encode(), signature.encode()):
            raise PermissionError
        payload = json.loads(base64.b64decode(data, validate=True), parse_float=Decimal)
        if not isinstance(payload, dict):
            raise ValueError
        return payload

    def payment_status(self, order_id: str) -> dict:
        response = httpx.post(
            STATUS_URL,
            data=self.signed_fields(action="status", order_id=order_id),
            timeout=8.0,
            follow_redirects=False,
        )
        response.raise_for_status()
        payload = response.json(parse_float=Decimal)
        if not isinstance(payload, dict):
            raise ValueError
        return payload
