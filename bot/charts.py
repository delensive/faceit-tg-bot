"""Dark-theme FACEIT-style PNG chart generators using matplotlib."""

from __future__ import annotations

import io
from datetime import datetime, timedelta, timezone
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import MaxNLocator

from bot.analytics import LEVEL_THRESHOLDS, MapStat, normalize_map_name, to_float, to_int
from bot.db import StoredMatch

BG_DARK = "#121316"
PANEL_DARK = "#1b1d22"
GRID_COLOR = "#2c2f36"
TEXT_COLOR = "#e8eaed"
MUTED_TEXT = "#9aa0a6"
FACEIT_ORANGE = "#ff5500"
GREEN = "#2ecc71"
RED = "#e74c3c"
GOLD = "#f1c40f"


def render_elo_chart(
    matches: list[StoredMatch],
    nickname: str,
    *,
    current_elo: int | None,
    elo_goal: int | None,
    tz_offset_hours: int = 3,
) -> bytes:
    """Render an ELO history chart as PNG bytes."""
    chronological = sorted(
        (m for m in matches if m.elo_after is not None),
        key=lambda m: m.finished_at,
    )

    fig, ax = plt.subplots(figsize=(9, 4.8), dpi=150)
    fig.patch.set_facecolor(BG_DARK)
    ax.set_facecolor(PANEL_DARK)

    if len(chronological) >= 2:
        tz = timezone(timedelta(hours=tz_offset_hours))
        xs = list(range(1, len(chronological) + 1))
        ys = [int(m.elo_after) for m in chronological if m.elo_after is not None]
        labels = [
            datetime.fromtimestamp(m.finished_at, tz=tz).strftime("%d.%m")
            for m in chronological
        ]

        ax.plot(
            xs,
            ys,
            color=FACEIT_ORANGE,
            linewidth=2.4,
            marker="o",
            markersize=5.5,
            markerfacecolor="#ffffff",
            markeredgecolor=FACEIT_ORANGE,
            zorder=4,
        )
        ax.fill_between(xs, ys, min(ys) - 25, color=FACEIT_ORANGE, alpha=0.12, zorder=2)

        step = max(1, len(xs) // 8)
        ax.set_xticks(xs[::step])
        ax.set_xticklabels(labels[::step], color=MUTED_TEXT, fontsize=9)
        y_min = min(ys) - 35
        y_max = max(ys) + 35
    else:
        base_elo = current_elo if current_elo is not None else 1000
        ax.scatter([1], [base_elo], color=FACEIT_ORANGE, s=90, zorder=4)
        ax.set_xticks([1])
        ax.set_xticklabels(["Сейчас"], color=MUTED_TEXT, fontsize=9)
        ax.text(
            0.5,
            0.12,
            "Точки графика будут добавляться автоматически после каждого нового матча",
            transform=ax.transAxes,
            ha="center",
            color=MUTED_TEXT,
            fontsize=9.5,
        )
        y_min = base_elo - 80
        y_max = base_elo + 80

    if elo_goal is not None:
        y_min = min(y_min, elo_goal - 25)
        y_max = max(y_max, elo_goal + 25)
        ax.axhline(
            elo_goal,
            color=GREEN,
            linestyle="--",
            linewidth=1.4,
            alpha=0.9,
            label=f"Цель: {elo_goal} ELO",
        )

    for lvl, low, _ in LEVEL_THRESHOLDS:
        if y_min <= low <= y_max:
            ax.axhline(low, color=GRID_COLOR, linestyle=":", linewidth=1.0, zorder=1)
            ax.text(
                0.99,
                low + 2,
                f"Lvl {lvl}",
                transform=ax.get_yaxis_transform(),
                ha="right",
                va="bottom",
                color=MUTED_TEXT,
                fontsize=8,
            )

    ax.set_ylim(y_min, y_max)
    ax.yaxis.set_major_locator(MaxNLocator(integer=True))
    ax.tick_params(axis="y", colors=MUTED_TEXT, labelsize=9)
    ax.grid(axis="y", color=GRID_COLOR, linestyle="-", linewidth=0.6, alpha=0.7)

    for spine in ax.spines.values():
        spine.set_color(GRID_COLOR)

    title_elo = f" — {current_elo} ELO" if current_elo is not None else ""
    ax.set_title(
        f"Прогресс ELO: {nickname}{title_elo}",
        color=TEXT_COLOR,
        fontsize=13,
        fontweight="bold",
        pad=12,
    )
    if elo_goal is not None:
        ax.legend(
            facecolor=PANEL_DARK,
            edgecolor=GRID_COLOR,
            labelcolor=TEXT_COLOR,
            loc="upper left",
            fontsize=9,
        )

    fig.tight_layout()
    buf = io.BytesIO()
    fig.savefig(buf, format="png", facecolor=BG_DARK)
    plt.close(fig)
    return buf.getvalue()


def render_recent_form_chart(
    recent_items: list[dict[str, Any]],
    nickname: str,
) -> bytes:
    """Render K/D and win/loss performance chart over the last N finished CS2 matches."""
    chronological = list(reversed(recent_items[:20]))

    fig, ax = plt.subplots(figsize=(9.5, 4.8), dpi=150)
    fig.patch.set_facecolor(BG_DARK)
    ax.set_facecolor(PANEL_DARK)

    if chronological:
        xs = list(range(1, len(chronological) + 1))
        kds: list[float] = []
        colors: list[str] = []
        labels: list[str] = []

        for item in chronological:
            st = item.get("stats") or {}
            kills = to_int(st.get("Kills"))
            deaths = to_int(st.get("Deaths"))
            kd = (kills / deaths) if deaths > 0 else float(kills)
            is_win = str(st.get("Result", "0")).strip() == "1"
            kds.append(kd)
            colors.append(GREEN if is_win else RED)
            labels.append(normalize_map_name(st.get("Map"))[:3])

        bars = ax.bar(xs, kds, color=colors, width=0.62, alpha=0.88, zorder=3)
        ax.axhline(1.0, color=MUTED_TEXT, linestyle="--", linewidth=1.0, alpha=0.7, zorder=2)

        for bar, kd_val in zip(bars, kds):
            ax.text(
                bar.get_x() + bar.get_width() / 2,
                bar.get_height() + 0.04,
                f"{kd_val:.2f}",
                ha="center",
                va="bottom",
                color=TEXT_COLOR,
                fontsize=7.5,
            )

        ax.set_xticks(xs)
        ax.set_xticklabels(labels, color=MUTED_TEXT, fontsize=8.5)
        ax.set_ylim(0, max(max(kds) + 0.35, 1.6))
    else:
        ax.text(
            0.5,
            0.5,
            "Нет недавних матчей CS2 для графика формы",
            transform=ax.transAxes,
            ha="center",
            color=MUTED_TEXT,
            fontsize=11,
        )

    ax.tick_params(axis="y", colors=MUTED_TEXT, labelsize=9)
    ax.grid(axis="y", color=GRID_COLOR, linestyle="-", linewidth=0.6, alpha=0.7)
    for spine in ax.spines.values():
        spine.set_color(GRID_COLOR)

    ax.set_title(
        f"K/D по последним {len(chronological)} играм CS2: {nickname} (зелёный = победа)",
        color=TEXT_COLOR,
        fontsize=12.5,
        fontweight="bold",
        pad=12,
    )

    fig.tight_layout()
    buf = io.BytesIO()
    fig.savefig(buf, format="png", facecolor=BG_DARK)
    plt.close(fig)
    return buf.getvalue()


def render_maps_chart(map_stats: list[MapStat], nickname: str) -> bytes:
    """Render horizontal bar chart of CS2 map winrates as PNG bytes."""
    top_maps = list(reversed(map_stats[:10]))

    fig, ax = plt.subplots(figsize=(9, max(4.2, 0.55 * len(top_maps) + 1.5)), dpi=150)
    fig.patch.set_facecolor(BG_DARK)
    ax.set_facecolor(PANEL_DARK)

    names = [m.map_name for m in top_maps]
    winrates = [m.win_rate for m in top_maps]
    colors = [
        GREEN if wr >= 54.0 else (RED if wr <= 46.0 else FACEIT_ORANGE)
        for wr in winrates
    ]

    bars = ax.barh(names, winrates, color=colors, height=0.58, zorder=3)
    ax.axvline(50.0, color=MUTED_TEXT, linestyle="--", linewidth=1.0, alpha=0.6, zorder=2)

    for bar, stat in zip(bars, top_maps):
        ax.text(
            min(bar.get_width() + 1.5, 102),
            bar.get_y() + bar.get_height() / 2,
            f"{stat.win_rate:.0f}% ({stat.matches} игр | K/D {stat.kd_ratio:.2f})",
            va="center",
            ha="left",
            color=TEXT_COLOR,
            fontsize=9,
        )

    ax.set_xlim(0, 128)
    ax.tick_params(axis="x", colors=MUTED_TEXT, labelsize=9)
    ax.tick_params(axis="y", colors=TEXT_COLOR, labelsize=10)
    ax.grid(axis="x", color=GRID_COLOR, linestyle="-", linewidth=0.6, alpha=0.7)

    for spine in ax.spines.values():
        spine.set_color(GRID_COLOR)

    ax.set_title(
        f"Винрейт по картам CS2: {nickname}",
        color=TEXT_COLOR,
        fontsize=13,
        fontweight="bold",
        pad=12,
    )

    fig.tight_layout()
    buf = io.BytesIO()
    fig.savefig(buf, format="png", facecolor=BG_DARK)
    plt.close(fig)
    return buf.getvalue()


def render_recent_form_chart(
    recent_items: list[dict[str, Any]],
    nickname: str,
) -> bytes:
    """Render K/D and win/loss performance chart over the last N finished CS2 matches."""
    chronological = list(reversed(recent_items[:20]))

    fig, ax = plt.subplots(figsize=(9.5, 4.8), dpi=150)
    fig.patch.set_facecolor(BG_DARK)
    ax.set_facecolor(PANEL_DARK)

    if chronological:
        xs = list(range(1, len(chronological) + 1))
        kds: list[float] = []
        colors: list[str] = []
        labels: list[str] = []

        for item in chronological:
            st = item.get("stats") or {}
            kills = to_int(st.get("Kills"))
            deaths = to_int(st.get("Deaths"))
            kd = (kills / deaths) if deaths > 0 else float(kills)
            is_win = str(st.get("Result", "0")).strip() == "1"
            kds.append(kd)
            colors.append(GREEN if is_win else RED)
            labels.append(normalize_map_name(st.get("Map"))[:3])

        bars = ax.bar(xs, kds, color=colors, width=0.62, alpha=0.88, zorder=3)
        ax.axhline(1.0, color=MUTED_TEXT, linestyle="--", linewidth=1.0, alpha=0.7, zorder=2)

        for bar, kd_val in zip(bars, kds):
            ax.text(
                bar.get_x() + bar.get_width() / 2,
                bar.get_height() + 0.04,
                f"{kd_val:.2f}",
                ha="center",
                va="bottom",
                color=TEXT_COLOR,
                fontsize=7.5,
            )

        ax.set_xticks(xs)
        ax.set_xticklabels(labels, color=MUTED_TEXT, fontsize=8.5)
        ax.set_ylim(0, max(max(kds) + 0.35, 1.6))
    else:
        ax.text(
            0.5,
            0.5,
            "Нет недавних матчей CS2 для графика формы",
            transform=ax.transAxes,
            ha="center",
            color=MUTED_TEXT,
            fontsize=11,
        )

    ax.tick_params(axis="y", colors=MUTED_TEXT, labelsize=9)
    ax.grid(axis="y", color=GRID_COLOR, linestyle="-", linewidth=0.6, alpha=0.7)
    for spine in ax.spines.values():
        spine.set_color(GRID_COLOR)

    ax.set_title(
        f"K/D по последним {len(chronological)} играм CS2: {nickname} (зелёный = победа)",
        color=TEXT_COLOR,
        fontsize=12.5,
        fontweight="bold",
        pad=12,
    )

    fig.tight_layout()
    buf = io.BytesIO()
    fig.savefig(buf, format="png", facecolor=BG_DARK)
    plt.close(fig)
    return buf.getvalue()
