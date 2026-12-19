import os
import re
import sqlite3
from contextlib import asynccontextmanager, contextmanager
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, Form, HTTPException, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field, field_validator

from liqpay import CHECKOUT_URL, LiqPay, SandboxKeysError


BACKEND_DIR = Path(__file__).resolve().parent
load_dotenv(BACKEND_DIR / ".env")
DB_PATH = BACKEND_DIR / "payments.sqlite3"

OUTCOMES = {
    "sandbox": "paid",
    "success": "paid",
    "wait_compensation": "paid",
    "error": "failed",
    "failure": "failed",
    "try_again": "failed",
    "reversed": "reversed",
}
STATUS_ERROR = "Не вдалося перевірити статус у LiqPay. Спробуйте ще раз."


class Donation(BaseModel):
    amount: str = Field(strict=True, pattern=r"^[0-9]{1,5}([.,][0-9]{1,2})?$")

    @field_validator("amount")
    @classmethod
    def validate_range(cls, amount: str) -> str:
        if not Decimal("1") <= Decimal(amount.replace(",", ".")) <= Decimal("10000"):
            raise ValueError("Сума має бути від 1 до 10 000 грн")
        return amount


@contextmanager
def database():
    connection = sqlite3.connect(DB_PATH, timeout=5)
    connection.row_factory = sqlite3.Row
    try:
        with connection:
            yield connection
    finally:
        connection.close()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    with database() as connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS payments (
                order_id TEXT PRIMARY KEY,
                liqpay_payment_id TEXT,
                amount_minor INTEGER NOT NULL CHECK (amount_minor BETWEEN 100 AND 1000000),
                currency TEXT NOT NULL CHECK (currency = 'UAH'),
                created_at TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'created',
                revision INTEGER NOT NULL DEFAULT 0
            )
        """)
    yield


app = FastAPI(title="Підтримай ЗСУ · LiqPay Sandbox", lifespan=lifespan)


def sandbox_client() -> LiqPay:
    try:
        return LiqPay()
    except SandboxKeysError:
        raise HTTPException(503, "Потрібні обидва тестові ключі LiqPay Sandbox.") from None


def frontend_url() -> str:
    url = os.getenv("FRONTEND_URL", "http://127.0.0.1:5173").strip().rstrip("/")
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc or any(
        (parsed.path, parsed.query, parsed.fragment, parsed.username)
    ):
        raise HTTPException(503, "Неправильно налаштовано FRONTEND_URL.")
    return url


def get_payment(order_id: str) -> sqlite3.Row:
    with database() as connection:
        payment = connection.execute(
            "SELECT * FROM payments WHERE order_id = ?", (order_id,)
        ).fetchone()
    if payment is None:
        raise HTTPException(404, "Платіж не знайдено.")
    return payment


def decimal_amount(amount_minor: int) -> str:
    return f"{amount_minor // 100}.{amount_minor % 100:02d}"


def payment_result(payment: sqlite3.Row) -> dict:
    return {
        "order_id": payment["order_id"],
        "amount": decimal_amount(payment["amount_minor"]),
        "currency": payment["currency"],
        "created_at": payment["created_at"],
        "status": payment["status"],
        "outcome": OUTCOMES.get(payment["status"], "pending"),
    }


def save_provider_status(
    payment: sqlite3.Row, payload: dict, public_key: str, *, callback: bool = False
) -> sqlite3.Row:
    try:
        amount_matches = Decimal(str(payload.get("amount"))) == Decimal(
            decimal_amount(payment["amount_minor"])
        )
    except InvalidOperation:
        amount_matches = False
    status = payload.get("status")
    if (
        payload.get("order_id") != payment["order_id"]
        or payload.get("public_key") != public_key
        or payload.get("currency") != payment["currency"]
        or not amount_matches
        or not isinstance(status, str)
        or not re.fullmatch(r"[a-z0-9_]{1,40}", status)
    ):
        raise ValueError("Payment details do not match")

    provider_id = payload.get("payment_id")
    provider_id = str(provider_id) if provider_id is not None else None
    if provider_id and not re.fullmatch(r"[0-9]{1,30}", provider_id):
        raise ValueError("Invalid payment ID")

    with database() as connection:
        connection.execute("BEGIN IMMEDIATE")
        current = connection.execute(
            "SELECT * FROM payments WHERE order_id = ?", (payment["order_id"],)
        ).fetchone()
        if not callback and current["revision"] != payment["revision"]:
            return current  # Another status update arrived during the HTTPS request.

        previous = OUTCOMES.get(current["status"], "pending")
        incoming = OUTCOMES.get(status, "pending")
        if callback and (
            (previous != "pending" and incoming == "pending")
            or (previous == "paid" and incoming == "failed")
            or (previous == "reversed" and incoming != "reversed")
        ):
            return current  # A delayed notification must not undo a final result.

        provider_id = provider_id or current["liqpay_payment_id"]
        if status == current["status"] and provider_id == current["liqpay_payment_id"]:
            return current

        return connection.execute(
            """UPDATE payments SET status = ?, liqpay_payment_id = ?, revision = revision + 1
               WHERE order_id = ? RETURNING *""",
            (status, provider_id, payment["order_id"]),
        ).fetchone()


@app.post("/api/payments", status_code=201)
def create_payment(donation: Donation):
    liqpay = sandbox_client()
    order_id = str(uuid4())
    amount_minor = int(Decimal(donation.amount.replace(",", ".")) * 100)
    created_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    parameters = {
        "action": "pay",
        "amount": decimal_amount(amount_minor),
        "currency": "UAH",
        "description": "Підтримай ЗСУ · навчальний платіж Sandbox",
        "order_id": order_id,
        "language": "uk",
        "paytypes": "card",
        "result_url": f"{frontend_url()}/api/payments/{order_id}/return",
    }
    callback_url = os.getenv("LIQPAY_CALLBACK_URL", "").strip()
    if callback_url:
        parsed = urlsplit(callback_url)
        if parsed.scheme != "https" or not parsed.netloc or parsed.fragment or parsed.username:
            raise HTTPException(503, "Для callback потрібна публічна HTTPS-адреса.")
        parameters["server_url"] = callback_url

    checkout = liqpay.signed_fields(**parameters)
    with database() as connection:
        connection.execute(
            "INSERT INTO payments (order_id, amount_minor, currency, created_at) "
            "VALUES (?, ?, 'UAH', ?)",
            (order_id, amount_minor, created_at),
        )
    return {"order_id": order_id, "checkout_url": CHECKOUT_URL, **checkout}


@app.api_route("/api/payments/{order_id}/return", methods=["GET", "POST"], include_in_schema=False)
def payment_return(order_id: UUID):
    # The browser return only carries an order reference. It never writes a status.
    return RedirectResponse(f"{frontend_url()}/?order={order_id}", status_code=303)


@app.get("/api/payments/{order_id}")
def verify_payment(order_id: UUID, response: Response):
    payment = get_payment(str(order_id))
    liqpay = sandbox_client()
    response.headers["Cache-Control"] = "no-store"
    try:
        payload = liqpay.payment_status(str(order_id))
        if payload.get("err_code") == "payment_not_found":
            return payment_result(get_payment(str(order_id)))
        payment = save_provider_status(payment, payload, liqpay.public_key)
    except (httpx.HTTPError, ValueError):
        raise HTTPException(502, STATUS_ERROR) from None
    return payment_result(payment)


@app.post("/api/liqpay/callback")
def liqpay_callback(data: str = Form(max_length=32768), signature: str = Form(max_length=128)):
    liqpay = sandbox_client()
    try:
        payload = liqpay.callback_payload(data, signature)
        order_id = UUID(str(payload.get("order_id")))
    except PermissionError:
        raise HTTPException(403, "Невірний підпис callback.") from None
    except ValueError:
        raise HTTPException(400, "Некоректні дані callback.") from None

    payment = get_payment(str(order_id))
    try:
        save_provider_status(payment, payload, liqpay.public_key, callback=True)
    except ValueError:
        raise HTTPException(400, "Дані callback не відповідають платежу.") from None
    return {"ok": True}
