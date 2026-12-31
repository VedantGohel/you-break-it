from langchain_core.tools import BaseTool, ToolException, tool
from pydantic import ValidationError

from checks.health import HEALTH_CHECKS
from checks.runner import CheckResult, run_checks
from repair.answers import ToolRequest
from repair.log_lines import read_entries, without_repeats
from repair.safety import source_files
from repair.settings import LIMITS
from repair.shop_copy import ShopCopy


def describe_checks(results: list[CheckResult]) -> str:
    return "\n".join(
        f"{result.name}: passed"
        if result.passed
        else f"{result.name}: FAILED at {result.request_id or 'start-up'}. {result.problem}"
        for result in results
    )


def describe_releases(copy: ShopCopy) -> str:
    """Release notes and file names only. The changed lines are never shown."""
    return "\n".join(
        f"{release.number}. {release.time} {release.note} ({', '.join(release.files) or 'all'})"
        for release in reversed(copy.releases())
    )


def build_tools(copy: ShopCopy) -> dict[str, BaseTool]:
    """Read-only tools that can see one shop copy and nothing else."""

    @tool
    def read_logs(request_id: str = "") -> str:
        """Show warnings and errors, or every line for one request ID."""
        wanted = [
            entry
            for entry in read_entries(copy)
            if (entry["request_id"] == request_id if request_id else entry["level"] != "INFO")
        ]
        return without_repeats(wanted) or "No lines."

    @tool
    def list_files() -> str:
        """List the shop's source files."""
        return "\n".join(source_files(copy.shop_dir))

    @tool
    def read_file(file: str, first_line: int = 1, last_line: int = 400) -> str:
        """Show part of a source file."""
        if file not in source_files(copy.shop_dir):
            raise ToolException(f"There is no source file called {file}.")
        lines = (copy.shop_dir / file).read_text(encoding="utf-8").splitlines()
        return "\n".join(lines[max(first_line, 1) - 1 : last_line]) or "No lines there."

    @tool
    def search_code(text: str) -> str:
        """Find every source line that contains the exact text."""
        found = [
            f"{file}:{number}: {line.strip()}"
            for file in source_files(copy.shop_dir)
            for number, line in enumerate(
                (copy.shop_dir / file).read_text(encoding="utf-8").splitlines(), start=1
            )
            if text in line
        ]
        return "\n".join(found) or "No matches."

    @tool
    def recent_changes() -> str:
        """List releases, newest first, with the files each one touched."""
        return describe_releases(copy)

    @tool
    def view_config() -> str:
        """Show the shop's settings. They change through releases, not code edits."""
        return (copy.shop_dir / "config.json").read_text(encoding="utf-8")

    @tool
    def run_health_checks() -> str:
        """Run every health check again."""
        results, _ = run_checks(copy.folder, HEALTH_CHECKS, copy.services())
        return describe_checks(results)

    tools = [
        read_logs,
        list_files,
        read_file,
        search_code,
        recent_changes,
        view_config,
        run_health_checks,
    ]
    return {entry.name: entry for entry in tools}


def use_tool(copy: ShopCopy, request: ToolRequest) -> tuple[str, bool]:
    """Return the tool's result, and whether the request worked."""
    chosen = build_tools(copy)[request.tool]
    given = request.model_dump(exclude={"tool"}, exclude_none=True)
    arguments = {name: value for name, value in given.items() if name in chosen.args}
    try:
        result = chosen.invoke(arguments)
    except ValidationError:
        return f"{request.tool} is missing an argument it needs.", False
    except ToolException as error:
        return str(error), False
    if len(result) > LIMITS.tool_result_characters:
        result = result[: LIMITS.tool_result_characters] + "\n[cut: ask for a smaller part]"
    return result, True
