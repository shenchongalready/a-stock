from __future__ import annotations

import ast
import re
import time
from dataclasses import dataclass
from pathlib import Path

import pytest


pytestmark = pytest.mark.unit


ROOT = Path(__file__).resolve().parents[2]
SCAN_ROOTS = (
    ROOT / "src" / "repositories",
    ROOT / "src" / "services",
    ROOT / "src" / "api",
)
USER_SCOPED_TABLES = (
    "investment_accounts",
    "account_positions",
    "account_trades",
    "account_cash_flows",
    "account_trade_reviews",
    "account_import_batches",
    "reports",
    "report_documents",
    "research_portfolios",
    "research_portfolio_positions",
    "research_portfolio_shares",
    "alert_rules",
    "alert_triggers",
    "action_queue",
    "watchlist",
    "watchlist_groups",
    "themes",
    "theme_members",
    "notification_logs",
    "system_recommendations",
    "trade_plans",
    "shadow_accounts",
)

SQL_KEYWORD_RE = re.compile(r"\b(select|insert|update|delete|with|from|join)\b", re.IGNORECASE)
USER_SCOPE_COLUMN = r"(?:\b\w+\.)?\b(?:user_id|owner_user_id|shared_with_user_id)\b"
USER_SCOPE_PARAM = r":\w*user\w*"
USER_SCOPE_PREDICATE_PATTERNS = (
    re.compile(rf"{USER_SCOPE_COLUMN}\s*=\s*{USER_SCOPE_PARAM}\b", re.IGNORECASE),
    re.compile(rf"{USER_SCOPE_PARAM}\b\s*=\s*{USER_SCOPE_COLUMN}", re.IGNORECASE),
    re.compile(rf"{USER_SCOPE_COLUMN}\s+IS\s+NOT\s+DISTINCT\s+FROM\s+{USER_SCOPE_PARAM}\b", re.IGNORECASE),
    re.compile(rf"{USER_SCOPE_COLUMN}\s+IN\s*\([^)]*{USER_SCOPE_PARAM}[^)]*\)", re.IGNORECASE),
    re.compile(rf"{USER_SCOPE_COLUMN}\s*=\s*ANY\s*\(\s*{USER_SCOPE_PARAM}\s*\)", re.IGNORECASE),
    re.compile(
        rf"COALESCE\s*\(\s*{USER_SCOPE_COLUMN}\s*,[^)]*\)\s*=\s*COALESCE\s*\(\s*{USER_SCOPE_PARAM}\b",
        re.IGNORECASE,
    ),
)
USER_SCOPE_INSERT_RE = re.compile(
    rf"\bINSERT\s+INTO\b[^(]*\([^)]*\b(?:user_id|owner_user_id|shared_with_user_id)\b[^)]*\)"
    rf"\s*VALUES\s*\([^)]*{USER_SCOPE_PARAM}[^)]*\)",
    re.IGNORECASE,
)
TENANT_OK_RE = re.compile(r"#\s*tenant-ok:\s*(?P<reason>\S.*)$")
TABLE_RE = re.compile(r"(?<![\w])(" + "|".join(re.escape(table) for table in USER_SCOPED_TABLES) + r")(?![\w])", re.IGNORECASE)


@dataclass(frozen=True)
class TenantFinding:
    path: str
    line: int
    table_names: tuple[str, ...]
    reason: str
    sql_preview: str


def _source_files() -> list[Path]:
    files: list[Path] = []
    for root in SCAN_ROOTS:
        files.extend(sorted(root.rglob("*.py")))
    return files


def _docstring_constant_ids(tree: ast.AST) -> set[int]:
    docstrings: set[int] = set()
    for node in ast.walk(tree):
        body = getattr(node, "body", None)
        if not isinstance(body, list) or not body:
            continue
        first = body[0]
        if (
            isinstance(first, ast.Expr)
            and isinstance(first.value, ast.Constant)
            and isinstance(first.value.value, str)
        ):
            docstrings.add(id(first.value))
    return docstrings


def _parent_map(tree: ast.AST) -> dict[ast.AST, ast.AST]:
    parents: dict[ast.AST, ast.AST] = {}
    for parent in ast.walk(tree):
        for child in ast.iter_child_nodes(parent):
            parents[child] = parent
    return parents


def _joined_string_value(node: ast.JoinedStr) -> str:
    pieces: list[str] = []
    for value in node.values:
        if isinstance(value, ast.Constant) and isinstance(value.value, str):
            pieces.append(value.value)
        elif isinstance(value, ast.FormattedValue):
            pieces.append("{expr}")
    return "".join(pieces)


def _sql_string_nodes(tree: ast.AST, docstrings: set[int]) -> list[tuple[ast.AST, str]]:
    parents = _parent_map(tree)
    values: list[tuple[ast.AST, str]] = []
    for node in ast.walk(tree):
        if id(node) in docstrings:
            continue
        if isinstance(node, ast.JoinedStr):
            values.append((node, _joined_string_value(node)))
            continue
        if (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and not isinstance(parents.get(node), ast.JoinedStr)
        ):
            values.append((node, node.value))
    return values


def _tenant_ok_reason(lines: list[str], start_line: int, end_line: int) -> str | None:
    start = max(0, start_line - 5)
    end = min(len(lines), end_line)
    for line in lines[start:end]:
        if "tenant-ok" not in line:
            continue
        match = TENANT_OK_RE.search(line)
        if match is None:
            return ""
        return match.group("reason").strip()
    return None


def _nearby_constructed_user_scope(lines: list[str], start_line: int) -> bool:
    window = "\n".join(lines[max(0, start_line - 80) : max(0, start_line - 1)])
    return _has_user_scope_predicate(window)


def _has_user_scope_predicate(sql: str) -> bool:
    normalized = " ".join(sql.split())
    return any(pattern.search(normalized) for pattern in USER_SCOPE_PREDICATE_PATTERNS) or bool(
        USER_SCOPE_INSERT_RE.search(normalized)
    )


def _tenant_ok_comment_errors(path: Path, lines: list[str]) -> list[TenantFinding]:
    errors: list[TenantFinding] = []
    display_path = _display_path(path)
    for index, line in enumerate(lines, start=1):
        if "tenant-ok" not in line:
            continue
        match = TENANT_OK_RE.search(line)
        if match is None:
            errors.append(
                TenantFinding(
                    path=display_path,
                    line=index,
                    table_names=(),
                    reason="tenant-ok missing reason",
                    sql_preview=line.strip(),
                )
            )
    return errors


def scan_source_text(path: Path, source: str) -> list[TenantFinding]:
    lines = source.splitlines()
    findings = _tenant_ok_comment_errors(path, lines)
    tree = ast.parse(source, filename=str(path))
    docstrings = _docstring_constant_ids(tree)
    relative_path = _display_path(path)

    for node, sql in _sql_string_nodes(tree, docstrings):
        table_names = tuple(sorted({match.group(1).lower() for match in TABLE_RE.finditer(sql)}))
        if not table_names or SQL_KEYWORD_RE.search(sql) is None:
            continue
        if _has_user_scope_predicate(sql):
            continue
        if "{expr}" in sql and _nearby_constructed_user_scope(lines, node.lineno):
            continue
        reason = _tenant_ok_reason(lines, node.lineno, getattr(node, "end_lineno", node.lineno))
        if reason:
            continue
        if reason == "":
            findings.append(
                TenantFinding(
                    path=relative_path,
                    line=node.lineno,
                    table_names=table_names,
                    reason="tenant-ok missing reason",
                    sql_preview=sql.strip().splitlines()[0][:160],
                )
            )
        else:
            findings.append(
                TenantFinding(
                    path=relative_path,
                    line=node.lineno,
                    table_names=table_names,
                    reason="missing user_id predicate or tenant-ok exemption",
                    sql_preview=" ".join(sql.strip().split())[:160],
                )
            )
    return findings


def _display_path(path: Path) -> str:
    if path.is_absolute():
        try:
            return str(path.relative_to(ROOT))
        except ValueError:
            return str(path)
    return str(path)


def test_tenant_sql_guard_detects_missing_user_scope() -> None:
    source = 'SQL = """SELECT * FROM reports WHERE id = :id"""'

    findings = scan_source_text(Path("sample.py"), source)

    assert findings
    assert findings[0].reason == "missing user_id predicate or tenant-ok exemption"


def test_tenant_sql_guard_rejects_projected_user_id_without_filter() -> None:
    source = 'SQL = """SELECT user_id FROM reports"""'

    findings = scan_source_text(Path("projected.py"), source)

    assert findings
    assert findings[0].reason == "missing user_id predicate or tenant-ok exemption"


def test_tenant_sql_guard_accepts_user_scope_and_reasoned_exemption() -> None:
    scoped = 'SQL = """SELECT * FROM reports WHERE user_id = :user_id"""'
    scoped_alias = 'SQL = """SELECT * FROM reports r WHERE r.user_id = :user_id"""'
    parent_subquery = (
        'SQL = """SELECT * FROM alert_triggers '
        'WHERE rule_id IN (SELECT id FROM alert_rules WHERE user_id = :user_id)"""'
    )
    exempt = '# tenant-ok: system report maintenance is admin-gated\nSQL = """SELECT * FROM reports"""'

    assert scan_source_text(Path("scoped.py"), scoped) == []
    assert scan_source_text(Path("scoped_alias.py"), scoped_alias) == []
    assert scan_source_text(Path("parent_subquery.py"), parent_subquery) == []
    assert scan_source_text(Path("exempt.py"), exempt) == []


def test_tenant_sql_guard_rejects_reasonless_exemption() -> None:
    source = '# tenant-ok:\nSQL = """SELECT * FROM reports"""'

    findings = scan_source_text(Path("reasonless.py"), source)

    assert findings
    assert findings[0].reason == "tenant-ok missing reason"


def test_user_scoped_sql_has_user_scope_or_reviewed_exemption() -> None:
    started = time.perf_counter()
    findings: list[TenantFinding] = []
    for path in _source_files():
        findings.extend(scan_source_text(path, path.read_text(encoding="utf-8-sig")))
    elapsed = time.perf_counter() - started

    assert elapsed < 5.0, f"tenant SQL guard took {elapsed:.3f}s"
    assert findings == []
