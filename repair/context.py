from checks.runner import CheckResult
from repair.safety import source_files
from repair.shop_copy import ShopCopy
from repair.tools import build_tools, describe_checks, describe_releases


def build_context(copy: ShopCopy, failed: list[CheckResult]) -> str:
    """What the AI sees first: failed checks, their log lines, releases and file names."""
    read_logs = build_tools(copy)["read_logs"]
    request_ids = list(dict.fromkeys(result.request_id for result in failed if result.request_id))
    logs = "\n".join(read_logs.invoke({"request_id": name}) for name in request_ids[:3])
    sections = {
        "Failed health checks": describe_checks(failed),
        "Log lines for the failed requests": logs or "None.",
        "Releases, newest first": describe_releases(copy),
        "Source files": "\n".join(source_files(copy.shop_dir)),
    }
    return "\n\n".join(f"{title}:\n{text}" for title, text in sections.items())
