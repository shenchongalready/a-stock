from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SKIP_DIRS = {
    ".git",
    ".pytest_cache",
    ".venv",
    "__pycache__",
    "data",
    "dist",
    "logs",
    "node_modules",
    "reports",
}
TEXT_EXTENSIONS = {
    ".css",
    ".html",
    ".json",
    ".md",
    ".py",
    ".toml",
    ".ts",
    ".tsx",
    ".txt",
    ".yaml",
    ".yml",
}
MOJIBAKE_MARKERS = (
    "\u951b",
    "\u9286",
    "\u9225",
    "\ufffd",
    "\u052a",
)
MOJIBAKE_WORDS = (
    "\u6d93",
    "\u934f",
    "\u9428",
    "\u6d60",
    "\u7edb",
    "\u6924",
    "\u9a9e",
    "\u5bee",
    "\u9365",
    "\u741b",
    "\u7f01",
    "\u9422",
    "\u7039",
    "\u93c3",
    "\u9472",
    "\u942e",
    "\u68f0",
    "\u93cd",
    "\u934a",
    "\u74a7",
    "\u95b2",
    "\u6b0f",
    "\u7eef",
    "\u03f5",
)


def _iter_text_files():
    for path in ROOT.rglob("*"):
        if any(part in SKIP_DIRS for part in path.relative_to(ROOT).parts):
            continue
        if path.is_file() and path.suffix in TEXT_EXTENSIONS:
            yield path


def test_project_text_files_are_utf8_and_not_mojibake() -> None:
    failures: list[str] = []
    for path in _iter_text_files():
        rel = path.relative_to(ROOT).as_posix()
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError as exc:
            failures.append(f"{rel}: not utf-8: {exc}")
            continue
        for lineno, line in enumerate(text.splitlines(), start=1):
            if any(marker in line for marker in MOJIBAKE_MARKERS):
                failures.append(f"{rel}:{lineno}: mojibake marker")
                break
            if any(word in line for word in MOJIBAKE_WORDS):
                failures.append(f"{rel}:{lineno}: suspicious mojibake word")
                break

    assert failures == []
