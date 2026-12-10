"""Pure label sizing rules shared by repository and generated BPMN layouts."""

from __future__ import annotations


def estimated_text_width(value: str) -> float:
    width = 0.0
    for character in value:
        if character.isspace():
            width += 3.4
        elif character in "ilI1.,:;'|!":
            width += 3.3
        elif character in "mwMW@%&#":
            width += 9.2
        elif ord(character) > 127:
            width += 12.0
        elif character.isupper():
            width += 7.2
        else:
            width += 6.1
    return width


def task_label_lines(label: str) -> tuple[str, ...]:
    words = tuple(label.split())
    if not words:
        return ("",)
    if estimated_text_width(label) <= 156.0:
        return (label,)
    if len(words) == 1:
        # No whitespace boundary exists; retain the full name for the renderer.
        return (label,)
    best: tuple[tuple[float, ...], tuple[str, ...]] | None = None
    maximum_lines = min(3, len(words))
    for line_count in range(2, maximum_lines + 1):
        if line_count == 2:
            partitions = ((index,) for index in range(1, len(words)))
        else:
            partitions = (
                (first, second)
                for first in range(1, len(words) - 1)
                for second in range(first + 1, len(words))
            )
        for breaks in partitions:
            starts = (0, *breaks)
            ends = (*breaks, len(words))
            lines = tuple(" ".join(words[start:end]) for start, end in zip(starts, ends))
            widths = tuple(estimated_text_width(line) for line in lines)
            orphan_penalty = sum(
                1 for line in lines[1:] if len(line.split()) == 1 and len(line) <= 8
            )
            score = (
                float(orphan_penalty),
                max(0.0, max(widths) - 210.0),
                float(line_count),
                max(widths) - min(widths),
                max(widths),
                sum(width * width for width in widths),
                *breaks,
            )
            candidate = (score, lines)
            if best is None or candidate < best:
                best = candidate
    assert best is not None
    return best[1]


def activity_size(label: str, *, text_scale: float = 1.0) -> tuple[float, float]:
    """Use the repository dimensions; enlarge generated CJK labels for 18px text."""

    if text_scale == 1.0:
        lines = task_label_lines(label)
        if len(lines) == 1:
            return 180.0, 80.0
        widest = max(estimated_text_width(line) for line in lines)
        width = min(260.0, max(200.0, round((widest + 28.0) / 10.0) * 10.0))
        return width, 80.0 if len(lines) == 2 else 96.0
    measured = estimated_text_width(label) * text_scale
    if measured <= 150.0:
        return 180.0, 80.0
    width = min(300.0, max(200.0, round((min(measured, 270.0) + 30.0) / 10.0) * 10.0))
    rows = max(1, int((measured + width - 31) // (width - 30)))
    return width, max(80.0, rows * 26.0 + 28.0)
