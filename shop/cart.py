from datetime import date

from shop.catalog import PRODUCTS
from shop.config import Config
from shop.coupons import coupon_problem, discount_for, find_coupon
from shop.pricing import Totals, cart_totals, line_total, subtotal
from shop.store import Store


class CartError(Exception):
    """A cart change the customer needs to correct."""


def read_quantity(text: str) -> int:
    if not text.strip().isdigit():
        raise CartError("Enter a whole number.")
    return int(text)


def set_quantity(cart: dict, sku: str, quantity: int, store: Store, config: Config) -> None:
    if quantity == 0:
        cart.pop(sku, None)
        return
    if quantity > config.max_quantity:
        raise CartError(f"You can buy up to {config.max_quantity} of each item.")
    if quantity > store.stock_count(sku):
        raise CartError("We don't have that many in stock.")
    cart[sku] = quantity


def add_item(cart: dict, sku: str, quantity: int, store: Store, config: Config) -> None:
    set_quantity(cart, sku, cart.get(sku, 0) + quantity, store, config)


def item_count(cart: dict) -> int:
    return sum(cart.values())


def cart_lines(cart: dict) -> list[dict]:
    lines = []
    for sku, quantity in cart.items():
        product = PRODUCTS[sku]
        lines.append(
            {
                "sku": sku,
                "name": product.name,
                "price": product.price,
                "quantity": quantity,
                "total": line_total(product.price, quantity),
            }
        )
    return lines


def price_cart(session: dict, config: Config, today: date) -> tuple[list[dict], Totals]:
    lines = cart_lines(session["cart"])
    coupon = find_coupon(session["coupon"])
    amount = subtotal(lines)
    discount = 0
    if coupon and coupon_problem(coupon, amount, today) is None:
        discount = discount_for(coupon, amount)
    return lines, cart_totals(lines, discount, config)
