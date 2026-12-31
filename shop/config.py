import json
from dataclasses import dataclass
from pathlib import Path

CONFIG_FILE = Path(__file__).with_name("config.json")


@dataclass(frozen=True)
class Config:
    """Shop settings. All money values are in paise."""

    currency: str
    tax_percent: int
    shipping_fee: int
    free_shipping_over: int
    max_quantity: int
    session_minutes: int
    delivery_days: int
    payment_api: str
    payment_limit: int


def load_config() -> Config:
    return Config(**json.loads(CONFIG_FILE.read_text(encoding="utf-8")))
