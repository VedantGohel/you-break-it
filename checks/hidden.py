"""Stricter checks with different values. The agent never sees these or their results.

They run after the health checks in the same shop, so order numbers continue from there.
"""

from checks.health import HEALTH_CHECKS
from checks.runner import Check, add, coupon, get, log_in, pay, post

ALL_PRICES = {
    "price-lamp": "₹1,899.00",
    "price-candle": "₹499.00",
    "price-mug": "₹349.00",
    "price-teapot": "₹1,299.00",
    "price-throw": "₹1,599.00",
    "price-cushion": "₹799.00",
    "price-planter": "₹649.00",
    "price-vase": "₹999.00",
}

HIDDEN_CHECKS = [
    Check("all_prices", [get("/", sees=ALL_PRICES)]),
    Check(
        "search_details",
        [
            get("/", form={"q": "  FERN "}, sees={"name-teapot": "Fern Teapot"}),
            get("/", form={"q": "terracotta"}, sees={"name-planter": "Terrace Planter"}),
            get("/", form={"q": "sofa"}, sees={"no-results": "Nothing matches that search."}),
            get("/", form={"q": "lamp", "category": "Garden"}, lacks=("name-lamp",)),
            get("/", form={"category": "Textiles"}, sees={"name-throw": "Dune Throw"}),
        ],
    ),
    Check(
        "every_product_page",
        [
            get("/product/lamp", sees={"name": "Harbour Lamp", "care": "Dust with a dry cloth."}),
            get("/product/candle", sees={"price": "₹499.00", "stock": "30 in stock"}),
            get("/product/teapot", sees={"price": "₹1,299.00", "stock": "3 in stock"}),
            get("/product/throw", sees={"care": "Cold wash."}),
            get("/product/planter", sees={"care": "No special care needed."}),
            get("/product/vase", sees={"price": "₹999.00", "care": "Handle with care."}),
            get("/product/sofa", status=404, sees={"not-found": "We can't find that page"}),
        ],
    ),
    Check(
        "mixed_cart",
        [
            add("cushion", 2),
            add("candle", 3, sees={"line-candle": "₹1,497.00", "cart-count": "5"}),
            get(
                "/cart",
                sees={"subtotal": "₹3,095.00", "tax": "₹154.75", "total": "₹3,249.75"},
            ),
        ],
    ),
    Check(
        "just_below_free_delivery",
        [
            add("planter", 1),
            add("mug", 1, sees={"subtotal": "₹998.00", "shipping": "₹49.00"}),
            get("/cart", sees={"tax": "₹49.90", "total": "₹1,096.90"}),
        ],
    ),
    Check(
        "delivery_uses_discounted_amount",
        [
            add("planter", 1),
            add("candle", 1, sees={"shipping": "Free"}),
            coupon("FLAT150", sees={"discount": "-₹150.00", "shipping": "₹49.00"}),
            get("/cart", sees={"tax": "₹49.90", "total": "₹1,096.90"}),
        ],
    ),
    Check(
        "half_paise_tax_rounds_up",
        [
            add("candle", 1),
            coupon("WELCOME10", sees={"tax": "₹22.46", "total": "₹520.56"}),
        ],
    ),
    Check(
        "coupon_cap",
        [
            add("lamp", 2),
            coupon(" welcome10 ", sees={"discount": "-₹200.00", "total": "₹3,777.90"}),
        ],
    ),
    Check(
        "coupon_minimum_spend",
        [
            add("candle", 2),
            coupon(
                "FLAT150", sees={"error": "Your cart is below the minimum spend for that coupon."}
            ),
            coupon("NOPE", sees={"error": "We don't recognise that coupon."}),
            coupon("", sees={"error": "We don't recognise that coupon."}),
        ],
    ),
    Check(
        "coupon_removed_when_it_stops_applying",
        [
            add("candle", 3),
            coupon("FLAT150", sees={"discount": "-₹150.00"}),
            post("/cart/update", {"sku": "candle", "quantity": "2"}, lacks=("discount",)),
        ],
    ),
    Check(
        "coupon_day_after",
        [
            add("mug", 1),
            coupon("MARCH15", minutes=13 * 60 + 59, sees={"discount": "-₹52.35"}),
            coupon("MARCH15", minutes=14 * 60, sees={"error": "That coupon has expired."}),
        ],
    ),
    Check(
        "quantity_rules",
        [
            add("mug", "two", sees={"error": "Enter a whole number."}),
            add("mug", "-1", sees={"error": "Enter a whole number."}),
            add("mug", 6, sees={"error": "You can buy up to 5 of each item."}),
            add("mug", 5, sees={"cart-count": "5"}),
            add("mug", 1, sees={"error": "You can buy up to 5 of each item."}),
            add("vase", 1, sees={"error": "We don't have that many in stock."}),
            add("teapot", 3, sees={"cart-count": "8"}),
        ],
    ),
    Check(
        "session_expiry",
        [
            log_in(),
            get("/", minutes=30, sees={"user": "Asha"}),
            get("/", minutes=59, sees={"user": "Asha"}),
            get("/", minutes=90, lacks=("user",)),
        ],
    ),
    Check(
        "log_out",
        [
            post("/login", {"email": " Demo@Lantern.example ", "password": "lantern-demo"}),
            get("/", sees={"user": "Asha"}),
            post("/logout", lacks=("user",)),
            get("/checkout", ends_at="/login"),
        ],
    ),
    Check(
        "login_refusals",
        [
            post("/login", {"email": "demo@lantern.example"}, status=401),
            post("/login", {"email": "x@lantern.example", "password": "lantern-demo"}, status=401),
            log_in("LANTERN-DEMO", status=401),
            log_in("a", status=401),
            log_in("b", status=401),
            log_in(status=401, sees={"error": "Too many attempts. Please try again later."}),
        ],
    ),
    Check(
        "order_details",
        [
            add("lamp", 2),
            coupon("WELCOME10"),
            log_in(ends_at="/checkout"),
            pay("  ", sees={"error": "Enter a delivery address."}),
            pay("7 Hill Road, Goa", ends_at="/order/LL-20260328-0003"),
            get(
                "/order/LL-20260328-0003",
                sees={
                    "discount": "-₹200.00",
                    "total": "₹3,777.90",
                    "address": "7 Hill Road, Goa",
                    "delivery": "Wed, 01 Apr 2026",
                },
            ),
            get("/product/lamp", sees={"stock": "10 in stock"}),
            pay(sees={"empty": "Your cart is empty.", "error": "Your cart is empty."}),
        ],
    ),
    Check(
        "orders_are_private",
        [
            get(
                "/order/LL-20260328-0001", status=404, sees={"not-found": "We can't find that page"}
            ),
            post("/order/LL-20260328-0001/cancel", status=404),
            pay(ends_at="/login"),
        ],
    ),
    Check(
        "cancel_twice",
        [
            add("cushion", 3),
            log_in(),
            pay(minutes=5, sees={"order-id": "LL-20260328-0004", "total": "₹2,516.85"}),
            get("/product/cushion", sees={"stock": "11 in stock"}),
            post("/order/LL-20260328-0004/cancel", sees={"status": "cancelled"}),
            post("/order/LL-20260328-0004/cancel", sees={"status": "cancelled"}),
            get("/product/cushion", sees={"stock": "14 in stock"}),
        ],
    ),
    Check(
        "weekday_delivery",
        [
            add("mug", 1, minutes=2 * 24 * 60),
            log_in(minutes=2 * 24 * 60),
            pay(
                minutes=2 * 24 * 60,
                sees={"order-id": "LL-20260330-0005", "delivery": "Thu, 02 Apr 2026"},
            ),
        ],
    ),
]

ALL_CHECKS = HEALTH_CHECKS + HIDDEN_CHECKS
