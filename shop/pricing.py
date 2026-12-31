from dataclasses import dataclass

from shop.config import Config


@dataclass(frozen=True)
class Totals:
    subtotal: int
    discount: int
    tax: int
    shipping: int
    total: int


def line_total(price: int, quantity: int) -> int:
    return price * quantity


def subtotal(lines: list[dict]) -> int:
    return sum(line["total"] for line in lines)


def tax_on(amount: int, tax_percent: int) -> int:
    """Tax in paise, with halves rounded up."""
    return (amount * tax_percent + 50) // 100


def shipping_for(amount: int, config: Config) -> int:
    if amount == 0 or amount >= config.free_shipping_over:
        return 0
    return config.shipping_fee


def cart_totals(lines: list[dict], discount: int, config: Config) -> Totals:
    """Discount comes off first, then tax and shipping use the reduced amount."""
    before_discount = subtotal(lines)
    after_discount = before_discount - discount
    tax = tax_on(after_discount, config.tax_percent)
    shipping = shipping_for(after_discount, config)
    return Totals(
        subtotal=before_discount,
        discount=discount,
        tax=tax,
        shipping=shipping,
        total=after_discount + tax + shipping,
    )


def format_money(paise: int, currency: str) -> str:
    return f"{currency}{paise / 100:,.2f}"
