import json
from datetime import date, datetime, timedelta
from pathlib import Path

from shop.cart import price_cart
from shop.config import Config
from shop.logs import ShopLog
from shop.store import Store

SUNDAY = 6
SUPPORTED_PAYMENT_API = "v2"


class CheckoutError(Exception):
    """A checkout problem to show to the customer."""


def delivery_date(ordered_on: date, delivery_days: int) -> date:
    """Count forward the given number of days, skipping Sundays."""
    day = ordered_on
    remaining = delivery_days
    while remaining > 0:
        day += timedelta(days=1)
        if day.weekday() != SUNDAY:
            remaining -= 1
    return day


def service_state(services_file: Path, name: str) -> str:
    """Read the simulated state of an outside company, such as the payment provider."""
    if not services_file.exists():
        return "up"
    return json.loads(services_file.read_text(encoding="utf-8")).get(name, "up")


def charge(amount: int, config: Config, services_file: Path, log: ShopLog) -> str:
    state = service_state(services_file, "payment")
    if state != "up":
        log.warning("payment_failed", provider="PayLantern", reply=state)
        raise CheckoutError("Payment is unavailable right now. You have not been charged.")
    if config.payment_api != SUPPORTED_PAYMENT_API:
        log.warning("payment_failed", provider="PayLantern", reply="410 API version retired")
        raise CheckoutError("Payment is unavailable right now. You have not been charged.")
    if amount > config.payment_limit:
        log.warning("payment_failed", amount=amount, limit=config.payment_limit)
        raise CheckoutError("This order is above our payment limit.")
    log.info("payment_accepted", provider="PayLantern", amount=amount)
    return "paid"


def book_courier(order_id: str, services_file: Path, log: ShopLog) -> None:
    state = service_state(services_file, "courier")
    if state != "up":
        log.warning("courier_failed", provider="SwiftCart", order_id=order_id, reply=state)
        raise CheckoutError("We can't book a delivery right now. You have not been charged.")
    log.info("courier_booked", provider="SwiftCart", order_id=order_id)


def place_order(
    store: Store,
    session: dict,
    user: dict,
    address: str,
    now: datetime,
    config: Config,
    services_file: Path,
    log: ShopLog,
) -> dict:
    if not session["cart"]:
        raise CheckoutError("Your cart is empty.")
    if not address.strip():
        raise CheckoutError("Enter a delivery address.")
    for sku, quantity in session["cart"].items():
        if quantity > store.stock_count(sku):
            raise CheckoutError("An item in your cart has just sold out.")

    lines, totals = price_cart(session, config, now.date())
    order_id = f"LL-{now:%Y%m%d}-{store.next_order_number():04d}"
    book_courier(order_id, services_file, log)
    payment = charge(totals.total, config, services_file, log)

    for line in lines:
        store.change_stock(line["sku"], -line["quantity"])
    order = {
        "id": order_id,
        "email": user["email"],
        "address": address.strip(),
        "lines": lines,
        "subtotal": totals.subtotal,
        "discount": totals.discount,
        "tax": totals.tax,
        "shipping": totals.shipping,
        "total": totals.total,
        "payment": payment,
        "status": "confirmed",
        "delivery": delivery_date(now.date(), config.delivery_days).isoformat(),
    }
    store.save_order(order)
    session["cart"] = {}
    session["coupon"] = None
    log.info("order_placed", order_id=order_id, total=totals.total)
    return order


def cancel_order(store: Store, order: dict, log: ShopLog) -> None:
    if order["status"] == "cancelled":
        return
    for line in order["lines"]:
        store.change_stock(line["sku"], line["quantity"])
    order["status"] = "cancelled"
    store.save_order(order)
    log.info("order_cancelled", order_id=order["id"])
