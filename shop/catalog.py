from dataclasses import dataclass


@dataclass(frozen=True)
class Product:
    sku: str
    name: str
    category: str
    price: int
    opening_stock: int
    description: str
    # Some products have no care note.
    care: str | None = None


PRODUCTS = {
    product.sku: product
    for product in [
        Product(
            "lamp",
            "Harbour Lamp",
            "Lighting",
            189900,
            12,
            "A brass table lamp with a warm, dimmable glow.",
            "Dust with a dry cloth.",
        ),
        Product(
            "candle",
            "Monsoon Candle",
            "Lighting",
            49900,
            30,
            "Soy wax with vetiver and wet earth. Burns for 40 hours.",
            "Trim the wick before each use.",
        ),
        Product(
            "mug",
            "Tide Mug",
            "Kitchen",
            34900,
            25,
            "Stoneware glazed in two blues. Holds 350 ml.",
            "Dishwasher safe.",
        ),
        Product(
            "teapot",
            "Fern Teapot",
            "Kitchen",
            129900,
            3,
            "Cast iron with a fern pattern and a steel infuser.",
            "Rinse with water only.",
        ),
        Product(
            "throw",
            "Dune Throw",
            "Textiles",
            159900,
            9,
            "A woven cotton throw in sand and rust.",
            "Cold wash.",
        ),
        Product(
            "cushion",
            "Pebble Cushion",
            "Textiles",
            79900,
            14,
            "A round linen cushion with a feather filling.",
        ),
        Product(
            "planter",
            "Terrace Planter",
            "Garden",
            64900,
            18,
            "Terracotta with a matching saucer. 18 cm wide.",
        ),
        Product(
            "vase",
            "Moon Vase",
            "Garden",
            99900,
            0,
            "Hand-thrown white porcelain. Back next month.",
            "Handle with care.",
        ),
    ]
}


def find_product(sku: str) -> Product | None:
    return PRODUCTS.get(sku)


def categories() -> list[str]:
    return sorted({product.category for product in PRODUCTS.values()})


def search_products(text: str = "", category: str = "") -> list[Product]:
    wanted = text.strip().lower()
    return [
        product
        for product in PRODUCTS.values()
        if wanted in f"{product.name} {product.description}".lower()
        and category in ("", product.category)
    ]


def care_note(product: Product) -> str:
    if product.care is None:
        return "No special care needed."
    return product.care.strip()
