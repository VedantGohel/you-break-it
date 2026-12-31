"""The shop as a program: reads a list of requests from stdin, writes the pages to stdout."""

import json
import os
import sys
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, StrictUndefined
from markupsafe import Markup

from shop.auth import current_user, log_in, log_out
from shop.cart import CartError, add_item, item_count, price_cart, read_quantity, set_quantity
from shop.catalog import care_note, categories, find_product, search_products
from shop.config import load_config
from shop.coupons import coupon_problem, find_coupon
from shop.logs import ShopLog
from shop.orders import CheckoutError, cancel_order, place_order
from shop.pricing import format_money
from shop.store import Store

SHOP_DIR = Path(__file__).parent
MAX_REDIRECTS = 3


@dataclass
class Request:
    method: str
    path: str
    session_id: str
    now: datetime
    form: dict[str, str] = field(default_factory=dict)


@dataclass
class Response:
    status: int
    html: str = ""
    location: str | None = None


def redirect(location: str) -> Response:
    return Response(303, location=location)


class ShopApp:
    def __init__(self, data_dir: Path):
        self.config = load_config()
        self.store = Store(data_dir / "shop.db")
        self.log = ShopLog(data_dir / "shop.log")
        self.services_file = data_dir / "services.json"
        self.pages = Environment(
            loader=FileSystemLoader(SHOP_DIR / "templates"),
            autoescape=True,
            undefined=StrictUndefined,
        )
        self.pages.filters["money"] = lambda paise: format_money(paise, self.config.currency)
        self.pages.filters["day"] = lambda text: f"{date.fromisoformat(text):%a, %d %b %Y}"
        self.pages.globals["art"] = self.product_art
        self.pages.globals["css"] = Markup(
            (SHOP_DIR / "static" / "shop.css").read_text(encoding="utf-8")
        )

    def product_art(self, sku: str) -> Markup:
        return Markup((SHOP_DIR / "static" / f"{sku}.svg").read_text(encoding="utf-8"))

    def handle(self, request: Request, request_id: str) -> Response:
        self.log.start_request(request_id, request.now)
        try:
            session = self.store.load_session(request.session_id)
            response = self.route(request, session)
            self.store.save_session(request.session_id, session)
        except Exception as error:
            # The error page is the last stop for any crash, so it has to catch everything.
            self.log.crash(error)
            response = Response(500, (SHOP_DIR / "static" / "error.html").read_text("utf-8"))
        self.log.info("request", method=request.method, path=request.path, status=response.status)
        return response

    def route(self, request: Request, session: dict) -> Response:
        user = current_user(session, request.now, self.config.session_minutes)
        parts = request.path.partition("?")[0].strip("/").split("/")
        match (request.method, *parts):
            case ("GET", ""):
                return self.product_list(request, session, user)
            case ("GET", "product", sku):
                return self.product_page(sku, session, user)
            case ("GET", "cart"):
                return self.cart_page(request, session, user)
            case ("POST", "cart", "add" | "update" as action):
                return self.change_cart(action, request, session, user)
            case ("POST", "cart", "coupon"):
                return self.apply_coupon(request, session, user)
            case ("GET", "login"):
                return self.page("login.html", session, user)
            case ("POST", "login"):
                return self.submit_login(request, session)
            case ("POST", "logout"):
                log_out(session)
                return redirect("/")
            case ("GET", "checkout"):
                return self.checkout_page(request, session, user)
            case ("POST", "checkout"):
                return self.submit_checkout(request, session, user)
            case ("GET", "order", order_id):
                return self.order_page(order_id, session, user)
            case ("POST", "order", order_id, "cancel"):
                return self.submit_cancel(order_id, session, user)
        return self.not_found(session, user)

    def page(self, name: str, session: dict, user: dict | None, status: int = 200, **values):
        values.setdefault("error", None)
        html = self.pages.get_template(name).render(
            user=user, cart_count=item_count(session["cart"]), config=self.config, **values
        )
        return Response(status, html)

    def not_found(self, session: dict, user: dict | None) -> Response:
        return self.page("not_found.html", session, user, status=404)

    def product_list(self, request: Request, session: dict, user: dict | None) -> Response:
        text = request.form.get("q", "")
        category = request.form.get("category", "")
        return self.page(
            "products.html",
            session,
            user,
            products=search_products(text, category),
            categories=categories(),
            text=text,
            category=category,
        )

    def product_page(self, sku: str, session: dict, user: dict | None) -> Response:
        product = find_product(sku)
        if product is None:
            return self.not_found(session, user)
        return self.page(
            "product.html",
            session,
            user,
            product=product,
            care=care_note(product),
            stock=self.store.stock_count(sku),
        )

    def cart_page(
        self, request: Request, session: dict, user: dict | None, error: str | None = None
    ) -> Response:
        lines, totals = price_cart(session, self.config, request.now.date())
        return self.page(
            "cart.html",
            session,
            user,
            lines=lines,
            totals=totals,
            coupon=session["coupon"],
            error=error,
        )

    def change_cart(
        self, action: str, request: Request, session: dict, user: dict | None
    ) -> Response:
        sku = request.form["sku"]
        if find_product(sku) is None:
            return self.not_found(session, user)
        change = add_item if action == "add" else set_quantity
        try:
            quantity = read_quantity(request.form["quantity"])
            change(session["cart"], sku, quantity, self.store, self.config)
        except CartError as error:
            return self.cart_page(request, session, user, error=str(error))
        self.log.info("cart_changed", action=action, sku=sku, quantity=quantity)
        return redirect("/cart")

    def apply_coupon(self, request: Request, session: dict, user: dict | None) -> Response:
        coupon = find_coupon(request.form.get("code"))
        _, totals = price_cart(session, self.config, request.now.date())
        problem = coupon_problem(coupon, totals.subtotal, request.now.date())
        if problem:
            self.log.info("coupon_refused", code=request.form.get("code"), reason=problem)
            return self.cart_page(request, session, user, error=problem)
        session["coupon"] = coupon.code
        self.log.info("coupon_applied", code=coupon.code)
        return redirect("/cart")

    def submit_login(self, request: Request, session: dict) -> Response:
        problem = log_in(
            session, request.form.get("email", ""), request.form.get("password", ""), request.now
        )
        if problem:
            self.log.info("login_refused", reason=problem)
            return self.page("login.html", session, None, status=401, error=problem)
        self.log.info("login_accepted")
        return redirect("/checkout" if session["cart"] else "/")

    def checkout_page(
        self, request: Request, session: dict, user: dict | None, error: str | None = None
    ) -> Response:
        if user is None:
            return redirect("/login")
        lines, totals = price_cart(session, self.config, request.now.date())
        return self.page("checkout.html", session, user, lines=lines, totals=totals, error=error)

    def submit_checkout(self, request: Request, session: dict, user: dict | None) -> Response:
        if user is None:
            return redirect("/login")
        try:
            order = place_order(
                self.store,
                session,
                user,
                request.form.get("address", ""),
                request.now,
                self.config,
                self.services_file,
                self.log,
            )
        except CheckoutError as error:
            return self.checkout_page(request, session, user, error=str(error))
        return redirect(f"/order/{order['id']}")

    def order_page(self, order_id: str, session: dict, user: dict | None) -> Response:
        order = self.store.load_order(order_id)
        if user is None or order is None or order["email"] != user["email"]:
            return self.not_found(session, user)
        return self.page("order.html", session, user, order=order)

    def submit_cancel(self, order_id: str, session: dict, user: dict | None) -> Response:
        order = self.store.load_order(order_id)
        if user is None or order is None or order["email"] != user["email"]:
            return self.not_found(session, user)
        cancel_order(self.store, order, self.log)
        return redirect(f"/order/{order_id}")


def visit(app: ShopApp, raw: dict) -> dict:
    """Handle one request and follow redirects, as a browser would."""
    request = Request(
        method=raw["method"],
        path=raw["path"],
        session_id=raw["session_id"],
        now=datetime.fromisoformat(raw["now"]),
        form=raw.get("form", {}),
    )
    response = app.handle(request, raw["request_id"])
    for _ in range(MAX_REDIRECTS):
        if response.location is None:
            break
        request = Request("GET", response.location, request.session_id, request.now)
        response = app.handle(request, raw["request_id"])
    return {"status": response.status, "path": request.path, "html": response.html}


def main() -> None:
    app = ShopApp(Path(os.environ["SHOP_DATA"]))
    pages = [visit(app, raw) for raw in json.load(sys.stdin)]
    print(json.dumps(pages))


if __name__ == "__main__":
    main()
