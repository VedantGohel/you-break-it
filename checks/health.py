"""What a customer does in the shop. The repair agent sees the results of these checks."""

from checks.runner import Check, add, coupon, get, log_in, pay, post

HEALTH_CHECKS = [
    Check(
        "browse",
        [
            get("/", sees={"price-mug": "₹349.00", "price-lamp": "₹1,899.00"}),
            get("/", sees={"name-vase": "Moon Vase", "cart-count": "0"}),
        ],
    ),
    Check(
        "search",
        [
            get("/", form={"q": "Lamp"}, sees={"name-lamp": "Harbour Lamp"}),
            get("/", form={"category": "Kitchen"}, sees={"name-mug": "Tide Mug"}),
            get("/", form={"category": "Kitchen"}, lacks=("name-lamp",)),
        ],
    ),
    Check(
        "product_pages",
        [
            get("/product/mug", sees={"price": "₹349.00", "care": "Dishwasher safe."}),
            get("/product/cushion", sees={"care": "No special care needed."}),
            get("/product/vase", sees={"stock": "Sold out"}),
        ],
    ),
    Check(
        "cart_total",
        [
            add("mug", 2, sees={"line-mug": "₹698.00", "cart-count": "2"}),
            get("/cart", sees={"tax": "₹34.90", "shipping": "₹49.00", "total": "₹781.90"}),
        ],
    ),
    Check(
        "change_cart",
        [
            add("mug", 1),
            add("mug", 1, sees={"cart-count": "2"}),
            post("/cart/update", {"sku": "mug", "quantity": "3"}, sees={"cart-count": "3"}),
            post(
                "/cart/update",
                {"sku": "mug", "quantity": "0"},
                sees={"empty": "Your cart is empty."},
            ),
        ],
    ),
    Check(
        "free_delivery",
        [add("lamp", 1, sees={"shipping": "Free", "total": "₹1,993.95"})],
    ),
    Check(
        "coupon",
        [
            add("candle", 2, sees={"subtotal": "₹998.00"}),
            coupon("WELCOME10", sees={"discount": "-₹99.80", "total": "₹992.11"}),
        ],
    ),
    Check(
        "coupon_last_day",
        [add("mug", 1), coupon("MARCH15", sees={"discount": "-₹52.35"})],
    ),
    Check(
        "expired_coupon",
        [
            add("mug", 1),
            coupon("DIWALI25", sees={"error": "That coupon has expired."}, lacks=("discount",)),
        ],
    ),
    Check(
        "stock_limit",
        [
            get("/product/teapot", sees={"stock": "3 in stock"}),
            add("teapot", 4, sees={"error": "We don't have that many in stock."}),
        ],
    ),
    Check(
        "log_in",
        [
            log_in("wrong", status=401, sees={"error": "Email or password is incorrect."}),
            log_in(ends_at="/", sees={"user": "Asha"}),
            get("/", minutes=29, sees={"user": "Asha"}),
            get("/", minutes=90, lacks=("user",)),
        ],
    ),
    Check(
        "checkout",
        [
            add("throw", 1),
            get("/checkout", ends_at="/login"),
            log_in(ends_at="/checkout", sees={"total": "₹1,678.95"}),
            pay(
                sees={
                    "status": "confirmed",
                    "total": "₹1,678.95",
                    "delivery": "Wed, 01 Apr 2026",
                    "cart-count": "0",
                }
            ),
            get("/product/throw", sees={"stock": "8 in stock"}),
        ],
    ),
    Check(
        "cancel_order",
        [
            add("planter", 2),
            log_in(),
            pay(sees={"order-id": "LL-20260328-0002"}),
            get("/product/planter", sees={"stock": "16 in stock"}),
            post("/order/LL-20260328-0002/cancel", sees={"status": "cancelled"}),
            get("/product/planter", sees={"stock": "18 in stock"}),
        ],
    ),
]
