"""Unified diff helpers for proposals."""

from __future__ import annotations

import difflib
from dataclasses import dataclass

from unidiff import PatchSet

from exceptions import ValidationError


@dataclass
class DiffHunk:
    id: str
    header: str
    old_start: int
    old_lines: int
    new_start: int
    new_lines: int
    patch_fragment: str


def apply_patch_to_text(base: str, patch: str, *, filename: str = "note.md") -> str:
    if not patch.strip():
        return base
    lines = base.splitlines(keepends=True)
    if not lines:
        lines = [""]
    elif not lines[-1].endswith("\n"):
        lines[-1] += "\n"
    try:
        pset = PatchSet(patch if patch.endswith("\n") else patch + "\n")
    except Exception as exc:
        raise ValidationError(f"Invalid patch: {exc}") from exc
    for patched_file in pset:
        for hunk in patched_file:
            start = hunk.source_start - 1
            new_chunk: list[str] = []
            for line in hunk:
                if line.is_added or line.is_context:
                    new_chunk.append(line.value)
            end = start + hunk.source_length
            lines[start:end] = new_chunk
    return "".join(lines)


def make_unified_diff(old: str, new: str, filename: str = "note.md") -> str:
    old_lines = old.splitlines(keepends=True)
    new_lines = new.splitlines(keepends=True)
    return "".join(
        difflib.unified_diff(
            old_lines,
            new_lines,
            fromfile=f"a/{filename}",
            tofile=f"b/{filename}",
        )
    )


def parse_hunks(patch: str) -> list[DiffHunk]:
    if not patch.strip():
        return []
    try:
        ps = PatchSet(patch if patch.endswith("\n") else patch + "\n")
    except Exception as exc:
        raise ValidationError(f"Invalid patch: {exc}") from exc
    hunks: list[DiffHunk] = []
    idx = 0
    for patched_file in ps:
        for hunk in patched_file:
            idx += 1
            header = f"@@ -{hunk.source_start},{hunk.source_length} +{hunk.target_start},{hunk.target_length} @@"
            frag_lines = [header + "\n"]
            for line in hunk:
                frag_lines.append(str(line))
            hunks.append(
                DiffHunk(
                    id=f"h{idx}",
                    header=header,
                    old_start=hunk.source_start,
                    old_lines=hunk.source_length,
                    new_start=hunk.target_start,
                    new_lines=hunk.target_length,
                    patch_fragment="".join(frag_lines),
                )
            )
    return hunks