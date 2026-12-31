from pathlib import Path
from string import Template

from repair.settings import PROMPT_VERSION

PROMPT_DIR = Path(__file__).parent


def fill_prompt(name: str, **values: object) -> str:
    """Fill a prompt file. Shop data can't close its own <shop_data> block early."""
    text = (PROMPT_DIR / f"{name}_{PROMPT_VERSION}.md").read_text(encoding="utf-8")
    safe = {key: str(value).replace("shop_data>", "shop data>") for key, value in values.items()}
    return Template(text).substitute(safe)
