#!/usr/bin/env python3
"""Build a small PNG dashboard for our three bot goals.

Only three numbers are used:
  - total users (blue)
  - /start commands = bot launches (red)
  - detected bot blocks (orange)

CSV columns: date,total_users,bot_starts,blocked_users

The script can read the numbers straight from the bot database with
--from-db, or use an existing stats.csv. The dashboard/panel code is kept
almost unchanged from the original generator (only the Stars block was
removed).
"""

from __future__ import annotations

import sys
from datetime import datetime
from zoneinfo import ZoneInfo
from pathlib import Path

import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from PIL import Image, ImageDraw, ImageFont

BASE_DIR = Path(__file__).resolve().parent
CSV_PATH = BASE_DIR / "stats.csv"
OUTPUT_PATH = BASE_DIR / "telegram_stats.png"
WORK_DIR = BASE_DIR / "chart_parts"

# Palette requested: blue = total users, red = bot starts, green = Stars.
# Blocked users use orange so they remain distinct from starts.
COLORS = {
    "blue": "#3B82F6",
    "red": "#EF4444",
    "green": "#22C55E",
    "orange": "#F59E0B",
    "background": "#0B1220",
    "panel": "#111C2E",
    "border": "#263750",
    "text": "#EDF4FF",
    "muted": "#9FB0C8",
    "grid": "#2A3B55",
}

REQUIRED_COLUMNS = [
    "date", "total_users", "bot_starts", "blocked_users",
]

PANEL_W = 850
PANEL_H = 440


def ensure_csv_template() -> None:
    """Create an empty CSV template rather than inventing example statistics."""
    if not CSV_PATH.exists():
        pd.DataFrame(columns=REQUIRED_COLUMNS).to_csv(CSV_PATH, index=False)
        print(f"Created empty data template: {CSV_PATH}")


def load_data() -> pd.DataFrame:
    ensure_csv_template()
    df = pd.read_csv(CSV_PATH)
    missing = [c for c in REQUIRED_COLUMNS if c not in df.columns]
    if missing:
        raise ValueError(
            "stats.csv is missing columns: " + ", ".join(missing)
            + "\nRequired columns: " + ",".join(REQUIRED_COLUMNS)
        )
    if df.empty:
        return pd.DataFrame(columns=REQUIRED_COLUMNS)

    df["date"] = pd.to_datetime(df["date"], errors="coerce")
    df = df.dropna(subset=["date"]).copy()
    for col in REQUIRED_COLUMNS[1:]:
        df[col] = pd.to_numeric(df[col], errors="raise")
        if df[col].isna().any():
            raise ValueError(f"Column {col!r} contains empty values")
        if (df[col] < 0).any():
            raise ValueError(f"Column {col!r} cannot contain negative values")
        if ((df[col] % 1) != 0).any():
            raise ValueError(f"Column {col!r} must contain whole numbers")

    # The collector writes cumulative database snapshots. Keep the last
    # snapshot per date, then convert cumulative counters to daily increments.
    # This prevents repeated report generation from multiplying event totals.
    df = df.sort_values("date", kind="stable")
    df["date"] = df["date"].dt.normalize()
    df = df.drop_duplicates(subset=["date"], keep="last").reset_index(drop=True)

    for col in ("bot_starts", "blocked_users"):
        cumulative = df[col].astype("int64")
        daily = cumulative.diff()
        if not daily.empty:
            daily.iloc[0] = cumulative.iloc[0]
        # A lower value means the counter was reset; use it as a new baseline.
        reset = daily < 0
        daily.loc[reset] = cumulative.loc[reset]
        df[col] = daily.astype("int64")

    df["date"] = pd.to_datetime(df["date"])
    return df


def get_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    """Use Matplotlib's bundled DejaVu font for Cyrillic labels."""
    try:
        from matplotlib import font_manager
        from matplotlib.font_manager import FontProperties
        prop = FontProperties(family="DejaVu Sans", weight="bold" if bold else "normal")
        path = font_manager.findfont(prop, fallback_to_default=True)
        return ImageFont.truetype(path, size=size)
    except Exception:
        return ImageFont.load_default()


def placeholder_panel(title: str, reason: str = "Нет данных для построения графика") -> Image.Image:
    img = Image.new("RGB", (PANEL_W, PANEL_H), COLORS["panel"])
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle((1, 1, PANEL_W - 2, PANEL_H - 2), radius=22,
                           outline=COLORS["border"], width=2, fill=COLORS["panel"])
    draw.text((30, 26), title, font=get_font(25, True), fill=COLORS["text"])
    draw.line((30, 75, PANEL_W - 30, 75), fill=COLORS["border"], width=2)
    draw.text((PANEL_W // 2, PANEL_H // 2 - 10), reason,
              font=get_font(18), fill=COLORS["muted"], anchor="mm")
    return img


def style_matplotlib_axis(ax) -> None:
    ax.set_facecolor(COLORS["panel"])
    ax.tick_params(colors=COLORS["muted"], labelsize=9)
    ax.xaxis.label.set_color(COLORS["muted"])
    ax.yaxis.label.set_color(COLORS["muted"])
    ax.grid(True, color=COLORS["grid"], alpha=0.7, linewidth=0.7)
    for spine in ax.spines.values():
        spine.set_color(COLORS["border"])


def make_line_panel(
    df: pd.DataFrame,
    path: Path,
    *,
    column: str,
    title: str,
    color: str,
    ylabel: str,
) -> None:
    """Render a local Matplotlib line chart without browser or network services."""
    fig, ax = plt.subplots(figsize=(PANEL_W / 100, PANEL_H / 100), dpi=100)
    fig.patch.set_facecolor(COLORS["panel"])
    style_matplotlib_axis(ax)

    labels = df["date"].dt.strftime("%d.%m").tolist()
    values = df[column].astype(float).tolist()
    x_values = list(range(len(labels)))
    ax.plot(x_values, values, marker="o", linewidth=3, color=color)
    ax.fill_between(x_values, values, color=color, alpha=0.12)
    ax.set_xticks(x_values, labels)
    ax.set_ylim(0, max(1, max(values, default=0) + 1))
    ax.set_title(title, color=COLORS["text"], fontsize=15,
                 weight="bold", loc="left", pad=16)
    ax.set_xlabel("Дата")
    ax.set_ylabel(ylabel)
    fig.tight_layout(pad=2.0)
    fig.savefig(path, facecolor=fig.get_facecolor(), dpi=100)
    plt.close(fig)


def make_bar_panel(
    df: pd.DataFrame,
    path: Path,
    *,
    column: str,
    title: str,
    color: str,
    ylabel: str,
) -> None:
    """Render a local daily-event bar chart using Matplotlib only."""
    fig, ax = plt.subplots(figsize=(PANEL_W / 100, PANEL_H / 100), dpi=100)
    fig.patch.set_facecolor(COLORS["panel"])
    style_matplotlib_axis(ax)

    labels = df["date"].dt.strftime("%d.%m").tolist()
    values = df[column].astype(int).tolist()
    x_values = list(range(len(labels)))
    ax.bar(x_values, values, color=color, width=0.65)
    ax.set_xticks(x_values, labels)
    ax.set_ylim(0, max(1, max(values, default=0) + 1))
    ax.set_title(title, color=COLORS["text"], fontsize=15,
                 weight="bold", loc="left", pad=16)
    ax.set_xlabel("Дата")
    ax.set_ylabel(ylabel)
    fig.tight_layout(pad=2.0)
    fig.savefig(path, facecolor=fig.get_facecolor(), dpi=100)
    plt.close(fig)


def draw_kpi(draw: ImageDraw.ImageDraw, x: int, y: int, w: int, h: int,
             title: str, value: str, color: str, subtitle: str) -> None:
    draw.rounded_rectangle((x, y, x + w, y + h), radius=20,
                           fill=COLORS["panel"], outline=COLORS["border"], width=2)
    draw.rounded_rectangle((x + 22, y + 25, x + 31, y + h - 25), radius=4, fill=color)
    draw.text((x + 52, y + 24), title, font=get_font(19, True), fill=COLORS["muted"])
    draw.text((x + 52, y + 63), value, font=get_font(32, True), fill=COLORS["text"])
    draw.text((x + 52, y + h - 35), subtitle, font=get_font(12), fill=COLORS["muted"])


def make_dashboard(df: pd.DataFrame, panels: list[Image.Image]) -> Image.Image:
    width, height = 1800, 1450
    canvas = Image.new("RGB", (width, height), COLORS["background"])
    draw = ImageDraw.Draw(canvas)

    draw.rounded_rectangle((35, 25, width - 35, 135), radius=24,
                           fill=COLORS["panel"], outline=COLORS["border"], width=2)
    draw.text((70, 48), "СТАТИСТИКА TELEGRAM-БОТА", font=get_font(31, True), fill=COLORS["text"])
    draw.text((70, 95), "Всего людей в боте • запуски /start • ошибки доступа (403)",
              font=get_font(16), fill=COLORS["muted"])
    period = "Нет данных"
    if not df.empty:
        period = f"{df['date'].min():%d.%m.%Y} — {df['date'].max():%d.%m.%Y}"
    draw.text((width - 70, 90), period, font=get_font(15), fill=COLORS["muted"], anchor="ra")

    if df.empty:
        total_users = starts = blocked = "—"
    else:
        total_users = f"{int(df['total_users'].iloc[-1]):,}".replace(",", " ")
        starts = f"{int(df['bot_starts'].sum()):,}".replace(",", " ")
        blocked = f"{int(df['blocked_users'].sum()):,}".replace(",", " ")

    kpi_y, kpi_h, gap = 160, 145, 22
    kpi_w = (width - 2 * 35 - 2 * gap) // 3
    cards = [
        ("Всего людей в боте", total_users, COLORS["blue"], "Прошли регистрацию и создали анкету"),
        ("Запуски /start", starts, COLORS["red"], "Уникальные первые запуски /start"),
        ("Ошибки доступа Telegram (403)", blocked, COLORS["orange"], "Ошибки доступа Telegram (403)"),
    ]
    for i, (title, value, color, subtitle) in enumerate(cards):
        draw_kpi(draw, 35 + i * (kpi_w + gap), kpi_y, kpi_w, kpi_h,
                 title, value, color, subtitle)

    positions = [
        (35, 335), (915, 335), (475, 800),
    ]
    for panel, (x, y) in zip(panels[:3], positions):
        panel = panel.convert("RGB").resize((PANEL_W, PANEL_H), Image.Resampling.LANCZOS)
        canvas.paste(panel, (x, y))

    draw.text((40, 1275), "Цвета: синий — люди в боте (анкеты); красный — запуски /start; "
              "оранжевый — ответы Telegram Forbidden (403).",
              font=get_font(13), fill=COLORS["muted"])
    draw.text((40, 1310), "Важно: для динамики нужны ежедневные записи в CSV. "
              "Без исходных событий графики не заполняются.",
              font=get_font(12), fill=COLORS["muted"])
    draw.text((40, 1350), "Сформировано локально из агрегированной статистики бота.",
              font=get_font(11), fill=COLORS["muted"])
    return canvas


def collect_from_db() -> None:
    """Append today's numbers from the bot database to stats.csv."""
    sys.path.insert(0, str(BASE_DIR.parent))
    import config  # noqa: F401  (sets BASE_PATH/config for Store)
    from store import Store

    metrics = Store.metrics.get_all()
    row = {
        "date": datetime.now(ZoneInfo("Europe/Kyiv")).date().isoformat(),
        "total_users": int(Store.user.count()),
        "bot_starts": int(metrics.get("bot_starts", 0)),
        "blocked_users": int(metrics.get("bot_blocked", 0)),
    }
    ensure_csv_template()
    existing = pd.read_csv(CSV_PATH)
    missing = [column for column in REQUIRED_COLUMNS if column not in existing.columns]
    if missing:
        raise ValueError(
            "stats.csv is missing columns: " + ", ".join(missing)
            + "\\nRequired columns: " + ",".join(REQUIRED_COLUMNS)
        )
    existing["date"] = existing["date"].astype(str)
    existing = existing[existing["date"] != row["date"]]
    snapshot = pd.concat(
        [existing[REQUIRED_COLUMNS], pd.DataFrame([row])], ignore_index=True
    )
    # Atomic replacement prevents a partial CSV if the process stops mid-write.
    temp_path = CSV_PATH.with_suffix(".csv.tmp")
    snapshot.to_csv(temp_path, index=False)
    temp_path.replace(CSV_PATH)
    print(f"Saved cumulative DB snapshot for {row['date']} to {CSV_PATH}")


def main() -> int:
    WORK_DIR.mkdir(exist_ok=True)
    if "--from-db" in sys.argv:
        collect_from_db()
    df = load_data()

    if df.empty:
        panels = [
            placeholder_panel("Всего людей в боте (анкеты)"),
            placeholder_panel("Уникальные первые /start"),
            placeholder_panel(
                "Ошибки доступа Telegram (403)",
                "Нет данных об ответах Forbidden (403)",
            ),
        ]
        make_dashboard(df, panels).save(OUTPUT_PATH, format="PNG", optimize=True)
        print(f"No statistics yet. Created an empty dashboard: {OUTPUT_PATH}")
        print(f"Fill in {CSV_PATH} with real daily values, then run the script again.")
        return 0

    users_path = WORK_DIR / "users.png"
    starts_path = WORK_DIR / "starts.png"
    blocked_path = WORK_DIR / "forbidden.png"

    # All three panels are generated locally: no Chromium, CDN, or QuickChart.
    make_line_panel(
        df, users_path, column="total_users",
        title="Люди в боте (создали анкету)",
        color=COLORS["blue"], ylabel="Анкеты",
    )
    make_bar_panel(
        df, starts_path, column="bot_starts",
        title="Уникальные первые /start за день",
        color=COLORS["red"], ylabel="Новые запуски",
    )
    make_bar_panel(
        df, blocked_path, column="blocked_users",
        title="Ответы Telegram Forbidden (403)",
        color=COLORS["orange"], ylabel="Ошибки 403",
    )

    panels = [
        Image.open(users_path).convert("RGB"),
        Image.open(starts_path).convert("RGB"),
        Image.open(blocked_path).convert("RGB"),
    ]
    make_dashboard(df, panels).save(OUTPUT_PATH, format="PNG", optimize=True)
    print(f"Dashboard saved: {OUTPUT_PATH}")
    return 0

if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
