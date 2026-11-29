"""One plot: each run's difference from the benchmark in one metric, against rerun noise.

A row for each run, a dot at its difference with a line over its 95% interval, a vertical
line at zero and a grey band as wide as the rerun-noise bar. The figure has no title and
nothing bold; the caption, written beside it, carries the explanation.
"""

from __future__ import annotations

from html import escape

from pydantic import BaseModel

from ablations.compare import Row

WIDTH = 640
ROW_HEIGHT = 28
LABEL_WIDTH = 170
MARGIN = 16
AXIS_HEIGHT = 44
INK = "#191919"
QUIET = "#666666"
BAND = "#efefef"
MARK = "#257de0"
FONT = 'font-family="Helvetica, Arial, sans-serif" font-size="12" font-weight="normal"'
# The smallest half-width of the difference axis.
MIN_SPAN = 0.1


class Plotted(BaseModel):
    """One row of the plot: a run and its difference in the plotted metric."""

    run: str
    row: Row


def span_of(plotted: list[Plotted]) -> float:
    """The half-width of the axis: enough for every interval and the band, rounded up to a
    tenth."""
    reach = [MIN_SPAN]
    for item in plotted:
        row = item.row
        reach += [abs(value) for value in (row.difference, row.bar) if value is not None]
        reach += [abs(value) for value in row.interval or ()]
    return -(-max(reach) * 10 // 1) / 10


def difference_plot(plotted: list[Plotted], axis_label: str) -> str:
    """The plot as SVG."""
    span = span_of(plotted)
    left, right = MARGIN + LABEL_WIDTH, WIDTH - 2 * MARGIN
    height = MARGIN + ROW_HEIGHT * len(plotted) + AXIS_HEIGHT
    bottom = MARGIN + ROW_HEIGHT * len(plotted)

    def x(value: float) -> float:
        return round(left + (value + span) / (2 * span) * (right - left), 1)

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{height}" '
        f'viewBox="0 0 {WIDTH} {height}" role="img">',
        f'<rect width="{WIDTH}" height="{height}" fill="#ffffff"/>',
    ]
    bars = [item.row.bar for item in plotted if item.row.bar is not None]
    if bars:
        band = max(bars)
        parts.append(
            f'<rect x="{x(-band)}" y="{MARGIN}" width="{round(x(band) - x(-band), 1)}" '
            f'height="{bottom - MARGIN}" fill="{BAND}"><title>rerun noise, '
            f"{band:.3f} either side of zero</title></rect>"
        )
    parts.append(
        f'<line x1="{x(0)}" y1="{MARGIN}" x2="{x(0)}" y2="{bottom}" stroke="{QUIET}" '
        'stroke-width="1"/>'
    )
    for index, item in enumerate(plotted):
        y = MARGIN + ROW_HEIGHT * index + ROW_HEIGHT / 2
        parts.append(
            f'<text x="{left - 10}" y="{y + 4}" text-anchor="end" fill="{INK}" {FONT}>'
            f"{escape(item.run)}</text>"
        )
        row = item.row
        if row.difference is None:
            continue
        low, high = row.interval or (row.difference, row.difference)
        told = f"{item.run}: {row.difference:+.3f} ({low:+.3f} to {high:+.3f})"
        parts.append(
            f"<g><title>{escape(told)}</title>"
            f'<line x1="{x(low)}" y1="{y}" x2="{x(high)}" y2="{y}" stroke="{MARK}" '
            'stroke-width="2" stroke-linecap="round"/>'
            f'<circle cx="{x(row.difference)}" cy="{y}" r="5" fill="{MARK}" stroke="#ffffff" '
            'stroke-width="2"/></g>'
        )
    for tick in (-span, -span / 2, 0.0, span / 2, span):
        parts.append(
            f'<text x="{x(tick)}" y="{bottom + 16}" text-anchor="middle" fill="{QUIET}" {FONT}>'
            f"{tick:+.2f}</text>"
        )
    parts.append(
        f'<text x="{(left + right) / 2}" y="{bottom + 36}" text-anchor="middle" fill="{QUIET}" '
        f"{FONT}>{escape(axis_label)}</text>"
    )
    parts.append("</svg>")
    return "\n".join(parts) + "\n"


def caption(model: str, metric: str, over: str, tasks: int) -> str:
    return (
        f"Each run's {metric} minus the benchmark's, {model}, {over}, on the {tasks} sampled "
        "tasks both ran. Dots are the differences and lines their 95% intervals from "
        "resampling the tasks in pairs. The grey band is rerun noise: how far the same "
        "sessions run again can lie from the benchmark's. A difference inside the band is "
        "not an effect.\n"
    )
