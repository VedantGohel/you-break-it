import json
import shutil
from dataclasses import asdict, dataclass
from pathlib import Path

from repair.edits import Edit, apply_edit

SHOP_SOURCE = Path(__file__).parents[1] / "shop"


@dataclass(frozen=True)
class Release:
    number: int
    time: str
    note: str
    files: list[str]


class ShopCopy:
    """One visitor's own shop: its code, its data and a snapshot of every release."""

    def __init__(self, folder: Path):
        self.folder = folder
        self.shop_dir = folder / "shop"
        self.data_dir = folder / "data"
        self.snapshots = folder / "releases"
        self.candidate = folder / "candidate"
        self.history_file = folder / "history.json"
        self.log_file = self.data_dir / "shop.log"
        self.services_file = self.data_dir / "services.json"

    @classmethod
    def create(cls, folder: Path, time: str, note: str) -> "ShopCopy":
        copy = cls(folder)
        shutil.copytree(SHOP_SOURCE, copy.shop_dir, ignore=shutil.ignore_patterns("__pycache__"))
        copy.data_dir.mkdir()
        copy.snapshots.mkdir()
        copy.save_history([], last_good=1)
        copy.add_release(time, note, files=[])
        return copy

    def releases(self) -> list[Release]:
        return [Release(**entry) for entry in self.read_history()["releases"]]

    def last_good(self) -> int:
        return self.read_history()["last_good"]

    def read_history(self) -> dict:
        return json.loads(self.history_file.read_text(encoding="utf-8"))

    def save_history(self, releases: list[Release], last_good: int) -> None:
        history = {"last_good": last_good, "releases": [asdict(entry) for entry in releases]}
        self.history_file.write_text(json.dumps(history, indent=2), encoding="utf-8")

    def add_release(self, time: str, note: str, files: list[str]) -> int:
        """Snapshot the current code as a new release."""
        releases = self.releases()
        number = releases[-1].number + 1 if releases else 1
        shutil.make_archive(str(self.snapshots / str(number)), "zip", self.shop_dir)
        self.save_history([*releases, Release(number, time, note, files)], self.last_good())
        return number

    def mark_good(self, number: int) -> None:
        self.save_history(self.releases(), last_good=number)

    def roll_back(self) -> None:
        """Undo the most recent release."""
        self.return_to(self.releases()[-2].number)

    def restore_last_good(self) -> None:
        self.return_to(self.last_good())

    def return_to(self, number: int) -> None:
        shutil.rmtree(self.shop_dir)
        shutil.unpack_archive(self.snapshots / f"{number}.zip", self.shop_dir)
        kept = [entry for entry in self.releases() if entry.number <= number]
        self.save_history(kept, self.last_good())

    def prepare_fix(self, edits: list[Edit]) -> None:
        """Try edits on a separate copy, so the live shop never runs untested code."""
        self.clear_candidate()
        shutil.copytree(self.shop_dir, self.candidate / "shop")
        for edit in edits:
            apply_edit(self.candidate / "shop", edit)

    def prepare_roll_back(self) -> None:
        self.clear_candidate()
        previous = self.releases()[-2].number
        shutil.unpack_archive(self.snapshots / f"{previous}.zip", self.candidate / "shop")

    def clear_candidate(self) -> None:
        if self.candidate.exists():
            shutil.rmtree(self.candidate)

    def release_candidate(self, time: str, note: str, files: list[str]) -> None:
        shutil.rmtree(self.shop_dir)
        shutil.move(self.candidate / "shop", self.shop_dir)
        self.mark_good(self.add_release(time, note, files))

    def services(self) -> str:
        if not self.services_file.exists():
            return "{}"
        return self.services_file.read_text(encoding="utf-8")

    def add_log_lines(self, text: str) -> None:
        with self.log_file.open("a", encoding="utf-8") as file:
            file.write(text)
