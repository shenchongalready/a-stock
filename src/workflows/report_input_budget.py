from __future__ import annotations

from collections.abc import Sequence
from typing import Any


MESSAGE_ENVELOPE_TOKENS = 128
_TRIM_MARKER = "…[该节已裁剪]"


def estimate_prompt_tokens(text: str) -> int:
    """Conservative tokenizer-independent estimate for mixed Chinese/ASCII prompts."""
    if not text:
        return 0
    return (len(text.encode("utf-8")) + 2) // 3


def prompt_metrics(
    prompt: str,
    *,
    fixed_prompt: str = "",
    reserved_tokens: int = MESSAGE_ENVELOPE_TOKENS,
) -> dict[str, int]:
    combined = "\n".join(part for part in (fixed_prompt, prompt) if part)
    return {
        "chars": len(combined),
        "bytes": len(combined.encode("utf-8")),
        "estimated_tokens": estimate_prompt_tokens(combined) + max(0, int(reserved_tokens)),
    }


def budget_markdown_prompt(
    prompt: str,
    *,
    token_budget: int,
    fixed_prompt: str = "",
    section_priority: Sequence[str] = (),
    required_sections: Sequence[str] = ("输出要求",),
    reserved_tokens: int = MESSAGE_ENVELOPE_TOKENS,
) -> tuple[str, dict[str, Any]]:
    preamble, sections = _split_markdown_sections(prompt)
    required = set(required_sections)
    optional = [(name, text) for name, text in sections if name not in required]
    footer = "\n\n".join(text for name, text in sections if name in required)

    priority_index = {name: index for index, name in enumerate(section_priority)}
    optional.sort(key=lambda item: (priority_index.get(item[0], len(priority_index)), _section_index(sections, item[0])))

    def render(selected: dict[str, str], marker: str) -> str:
        chunks = [preamble]
        if marker:
            chunks.append(marker)
        chunks.extend(text for name, text in sections if name in selected for text in (selected[name],))
        if footer:
            chunks.append(footer)
        return "\n\n".join(chunk for chunk in chunks if chunk)

    return _budget_components(
        original=prompt,
        components=optional,
        render=render,
        token_budget=token_budget,
        fixed_prompt=fixed_prompt,
        reserved_tokens=reserved_tokens,
    )


def budget_prompt_chunks(
    prefix: str,
    chunks: Sequence[tuple[str, str]],
    *,
    token_budget: int,
    fixed_prompt: str = "",
    section_priority: Sequence[str] = (),
    reserved_tokens: int = MESSAGE_ENVELOPE_TOKENS,
) -> tuple[str, dict[str, Any]]:
    original = prefix + "\n\n".join(text for _, text in chunks)
    priority_index = {name: index for index, name in enumerate(section_priority)}
    ordered = sorted(
        chunks,
        key=lambda item: (priority_index.get(item[0], len(priority_index)), _section_index(chunks, item[0])),
    )

    def render(selected: dict[str, str], marker: str) -> str:
        body: list[str] = []
        if marker:
            body.append(marker)
        body.extend(text for name, text in chunks if name in selected for text in (selected[name],))
        return prefix + "\n\n".join(body)

    return _budget_components(
        original=original,
        components=ordered,
        render=render,
        token_budget=token_budget,
        fixed_prompt=fixed_prompt,
        reserved_tokens=reserved_tokens,
    )


def _budget_components(
    *,
    original: str,
    components: Sequence[tuple[str, str]],
    render,
    token_budget: int,
    fixed_prompt: str,
    reserved_tokens: int,
) -> tuple[str, dict[str, Any]]:
    before = prompt_metrics(original, fixed_prompt=fixed_prompt, reserved_tokens=reserved_tokens)
    budget = max(1, int(token_budget))
    if before["estimated_tokens"] <= budget:
        return original, _meta(before, before, budget)

    marker = f"> ⚠️ 输入已裁剪：原始估算 {before['estimated_tokens']} tokens，预算 {budget} tokens。"
    selected: dict[str, str] = {}
    truncated: list[str] = []
    for name, text in components:
        trial = dict(selected)
        trial[name] = text
        if _fits(render(trial, marker), budget, fixed_prompt, reserved_tokens):
            selected = trial
            continue

        clipped = _largest_fitting_component(
            text,
            lambda value: render({**selected, name: value}, marker),
            budget,
            fixed_prompt,
            reserved_tokens,
        )
        if clipped:
            selected[name] = clipped
            truncated.append(name)
        break

    output = render(selected, marker)
    if not _fits(output, budget, fixed_prompt, reserved_tokens):
        output = _clip_utf8(output, _available_prompt_bytes(budget, fixed_prompt, reserved_tokens))

    after = prompt_metrics(output, fixed_prompt=fixed_prompt, reserved_tokens=reserved_tokens)
    omitted = [name for name, _ in components if name not in selected]
    return output, _meta(before, after, budget, omitted=omitted, truncated=truncated)


def _largest_fitting_component(
    text: str,
    render,
    token_budget: int,
    fixed_prompt: str,
    reserved_tokens: int,
) -> str:
    low, high = 0, len(text)
    best = ""
    while low <= high:
        middle = (low + high) // 2
        candidate = text[:middle].rstrip()
        if candidate:
            candidate = f"{candidate}\n{_TRIM_MARKER}"
        if candidate and _fits(render(candidate), token_budget, fixed_prompt, reserved_tokens):
            best = candidate
            low = middle + 1
        else:
            high = middle - 1
    return best


def _fits(prompt: str, token_budget: int, fixed_prompt: str, reserved_tokens: int) -> bool:
    return prompt_metrics(prompt, fixed_prompt=fixed_prompt, reserved_tokens=reserved_tokens)["estimated_tokens"] <= token_budget


def _available_prompt_bytes(token_budget: int, fixed_prompt: str, reserved_tokens: int) -> int:
    fixed_bytes = len((fixed_prompt + ("\n" if fixed_prompt else "")).encode("utf-8"))
    return max(0, (token_budget - max(0, int(reserved_tokens))) * 3 - fixed_bytes)


def _clip_utf8(text: str, max_bytes: int) -> str:
    if len(text.encode("utf-8")) <= max_bytes:
        return text
    return text.encode("utf-8")[:max_bytes].decode("utf-8", errors="ignore")


def _split_markdown_sections(prompt: str) -> tuple[str, list[tuple[str, str]]]:
    preamble: list[str] = []
    sections: list[tuple[str, list[str]]] = []
    current: tuple[str, list[str]] | None = None
    for line in prompt.splitlines():
        if line.startswith("## "):
            current = (line[3:].strip(), [line])
            sections.append(current)
        elif current is None:
            preamble.append(line)
        else:
            current[1].append(line)
    return "\n".join(preamble).rstrip(), [(name, "\n".join(lines).rstrip()) for name, lines in sections]


def _section_index(sections: Sequence[tuple[str, Any]], name: str) -> int:
    return next((index for index, (candidate, _) in enumerate(sections) if candidate == name), len(sections))


def _meta(
    before: dict[str, int],
    after: dict[str, int],
    token_budget: int,
    *,
    omitted: Sequence[str] = (),
    truncated: Sequence[str] = (),
) -> dict[str, Any]:
    degraded = before["estimated_tokens"] > token_budget
    return {
        "degraded": degraded,
        "reason": (
            f"输入已裁剪：估算 {before['estimated_tokens']}→{after['estimated_tokens']} tokens，预算 {token_budget}"
            if degraded
            else None
        ),
        "token_budget": token_budget,
        "chars_before": before["chars"],
        "chars_after": after["chars"],
        "estimated_tokens_before": before["estimated_tokens"],
        "estimated_tokens_after": after["estimated_tokens"],
        "omitted_sections": list(omitted),
        "truncated_sections": list(truncated),
    }


__all__ = [
    "MESSAGE_ENVELOPE_TOKENS",
    "budget_markdown_prompt",
    "budget_prompt_chunks",
    "estimate_prompt_tokens",
    "prompt_metrics",
]
