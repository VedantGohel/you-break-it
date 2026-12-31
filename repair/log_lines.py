import json
from collections import Counter

from repair.shop_copy import ShopCopy


def read_entries(copy: ShopCopy) -> list[dict]:
    if not copy.log_file.exists():
        return []
    return [json.loads(line) for line in copy.log_file.read_text(encoding="utf-8").splitlines()]


def without_repeats(entries: list[dict]) -> str:
    """Show each different line once, with a count. Time and request ID don't make it different."""
    seen: Counter[str] = Counter()
    first: dict[str, dict] = {}
    for entry in entries:
        rest = {name: entry[name] for name in entry if name not in ("time", "request_id")}
        key = json.dumps(rest, sort_keys=True)
        seen[key] += 1
        first.setdefault(key, entry)
    lines = []
    for key, entry in first.items():
        repeated = f" (seen {seen[key]} times)" if seen[key] > 1 else ""
        lines.append(json.dumps(entry, ensure_ascii=False) + repeated)
    return "\n".join(lines)
