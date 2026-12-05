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

import json
import sys
from datetime import date
from pathlib import Path
from typing import Optional

import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import seaborn as sns
import plotly.graph_objects as go
import requests
from PIL import Image, ImageDraw, ImageFont
from playwright.sync_api import sync_playwright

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
        df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0)
        if (df[col] < 0).any():
            raise ValueError(f"Column {col!r} cannot contain negative values")

    # One row per date is recommended. If there are several rows per date,
    # total_users takes the last recorded value; daily event counters are summed.
    df = df.sort_values("date")
    df["date"] = df["date"].dt.normalize()
    df = (
        df.groupby("date", as_index=False)
          .agg(
              total_users=("total_users", "last"),
              bot_starts=("bot_starts", "sum"),
              blocked_users=("blocked_users", "sum"),
          )
    )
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


def make_matplotlib_seaborn_panel(df: pd.DataFrame, path: Path) -> None:
    """Seaborn + Matplotlib: cumulative total users, blue."""
    fig, ax = plt.subplots(figsize=(PANEL_W / 100, PANEL_H / 100), dpi=100)
    fig.patch.set_facecolor(COLORS["panel"])
    style_matplotlib_axis(ax)
    labels = df["date"].dt.strftime("%d.%m").tolist()
    values = df["total_users"].astype(float).tolist()
    sns.lineplot(x=labels, y=values, marker="o", linewidth=3,
                 color=COLORS["blue"], ax=ax)
    ax.fill_between(range(len(values)), values, color=COLORS["blue"], alpha=0.12)
    ax.set_ylim(0, max(1, max(values) + 1))
    ax.set_title("Люди в боте (создали анкету)", color=COLORS["text"],
                 fontsize=15, weight="bold", loc="left", pad=16)
    ax.set_xlabel("Дата")
    ax.set_ylabel("Пользователи")
    ax.tick_params(axis="x", rotation=0)
    fig.tight_layout(pad=2.0)
    fig.savefig(path, facecolor=fig.get_facecolor(), dpi=100)
    plt.close(fig)


def make_plotly_panel(df: pd.DataFrame, html_path: Path) -> None:
    """Plotly: daily /start activity, red. Saved as HTML for browser screenshot."""
    fig = go.Figure()
    labels = df["date"].dt.strftime("%d.%m").tolist()
    fig.add_trace(go.Bar(
        x=labels, y=df["bot_starts"], name="Команды /start",
        marker_color=COLORS["red"],
        hovertemplate="%{x}<br>/start: %{y}<extra></extra>",
    ))
    fig.update_layout(
        title={"text": "Запуски бота: команды /start", "x": 0.03,
                "font": {"color": COLORS["text"], "size": 19}},
        paper_bgcolor=COLORS["panel"], plot_bgcolor=COLORS["panel"],
        font={"color": COLORS["muted"], "family": "Arial"},
        margin={"l": 65, "r": 25, "t": 75, "b": 55},
        xaxis={"title": "Дата", "gridcolor": COLORS["grid"], "zerolinecolor": COLORS["grid"]},
        yaxis={"title": "Команды /start", "gridcolor": COLORS["grid"], "zerolinecolor": COLORS["grid"]},
        showlegend=False,
        width=PANEL_W,
        height=PANEL_H,
    )
    fig.write_html(html_path, include_plotlyjs=True, full_html=True,
                   config={"displayModeBar": False, "responsive": False})


def make_quickchart_panel(df: pd.DataFrame) -> bytes:
    """Chart.js via QuickChart: daily blocked-user detections, orange."""
    chart_config = {
        "type": "bar",
        "data": {
            "labels": df["date"].dt.strftime("%d.%m").tolist(),
            "datasets": [{
                "label": "Заблокировали бота (обнаружено)",
                "data": df["blocked_users"].astype(int).tolist(),
                "backgroundColor": COLORS["orange"],
                "borderRadius": 5,
            }],
        },
        "options": {
            "responsive": False,
            "plugins": {
                "legend": {"labels": {"color": COLORS["text"]}},
                "title": {"display": True, "text": "Обнаруженные блокировки", "color": COLORS["text"],
                          "font": {"size": 18}},
            },
            "scales": {
                "x": {"ticks": {"color": COLORS["muted"]}, "grid": {"color": COLORS["grid"]}},
                "y": {"beginAtZero": True,
                      "suggestedMax": max(5, int(df["blocked_users"].max()) + 1),
                      "ticks": {"color": COLORS["muted"], "stepSize": 1},
                      "grid": {"color": COLORS["grid"]}},
            },
        },
    }
    response = requests.post(
        "https://quickchart.io/chart",
        json={
            "version": "4", "format": "png", "width": PANEL_W, "height": PANEL_H,
            "devicePixelRatio": 1, "backgroundColor": COLORS["panel"],
            "chart": chart_config,
        },
        timeout=30,
    )
    response.raise_for_status()
    if not response.headers.get("content-type", "").startswith("image/"):
        raise RuntimeError("QuickChart returned a non-image response")
    return response.content


def make_echarts_html(df: pd.DataFrame, html_path: Path) -> None:
    """Create the ECharts Stars panel; Playwright will render it to PNG."""
    labels = df["date"].dt.strftime("%d.%m").tolist()
    amount = df["stars_amount"].astype(float).tolist()
    count = df["stars_payments"].astype(int).tolist()
    option = {
        "backgroundColor": COLORS["panel"],
        "title": {"text": "Оплаты Telegram Stars", "left": 25, "top": 18,
                  "textStyle": {"color": COLORS["text"], "fontSize": 19}},
        "tooltip": {"trigger": "axis"},
        "legend": {"top": 52, "left": 25, "textStyle": {"color": COLORS["muted"]},
                   "data": ["Получено Stars", "Количество оплат"]},
        "grid": {"left": 72, "right": 70, "top": 100, "bottom": 60},
        "xAxis": {"type": "category", "data": labels,
                  "axisLabel": {"color": COLORS["muted"]},
                  "axisLine": {"lineStyle": {"color": COLORS["border"]}}},
        "yAxis": [
            {"type": "value", "name": "Stars", "axisLabel": {"color": COLORS["muted"]},
             "splitLine": {"lineStyle": {"color": COLORS["grid"]}}},
            {"type": "value", "name": "Оплаты", "axisLabel": {"color": COLORS["muted"]},
             "splitLine": {"show": False}},
        ],
        "series": [
            {"name": "Получено Stars", "type": "line", "smooth": True,
             "data": amount, "symbolSize": 7,
             "lineStyle": {"width": 3, "color": COLORS["green"]},
             "itemStyle": {"color": COLORS["green"]},
             "areaStyle": {"color": COLORS["green"], "opacity": 0.12}},
            {"name": "Количество оплат", "type": "bar", "yAxisIndex": 1,
             "data": count, "barWidth": 12,
             "itemStyle": {"color": COLORS["green"], "opacity": 0.4}},
        ],
    }
    # JSON is embedded safely in the page; </script> is escaped defensively.
    option_json = json.dumps(option, ensure_ascii=False).replace("</", "<\\/")
    html = f"""<!doctype html><html><head><meta charset='utf-8'>
    <style>html,body{{margin:0;width:{PANEL_W}px;height:{PANEL_H}px;background:{COLORS['panel']};overflow:hidden;}}
    #chart{{width:{PANEL_W}px;height:{PANEL_H}px;}}</style>
    <script src='https://cdn.jsdelivr.net/npm/echarts@5/dist/echarts.min.js'></script>
    </head><body><div id='chart'></div><script>
    const chart = echarts.init(document.getElementById('chart'), null, {{renderer:'canvas',width:{PANEL_W},height:{PANEL_H}}});
    chart.setOption({option_json});
    </script></body></html>"""
    html_path.write_text(html, encoding="utf-8")


def render_html_panels(plotly_html: Path, echarts_html: Path,
                       plotly_png: Path, echarts_png: Path) -> None:
    """Render Plotly and ECharts HTML panels to PNG using headless Chromium."""
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            page = browser.new_page(viewport={"width": PANEL_W, "height": PANEL_H},
                                    device_scale_factor=1)
            page.goto(plotly_html.resolve().as_uri(), wait_until="load", timeout=60000)
            page.wait_for_selector(".plotly-graph-div", timeout=30000)
            page.screenshot(path=str(plotly_png), full_page=True)

            page.goto(echarts_html.resolve().as_uri(), wait_until="load", timeout=60000)
            page.wait_for_function("window.echarts && document.querySelector('#chart canvas')", timeout=30000)
            page.screenshot(path=str(echarts_png), full_page=True)
        finally:
            browser.close()


def render_plotly_only(plotly_html: Path, plotly_png: Path) -> None:
    """Render only the /start panel; the Stars/ECharts panel is not needed."""
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            page = browser.new_page(viewport={"width": PANEL_W, "height": PANEL_H},
                                    device_scale_factor=1)
            page.goto(plotly_html.resolve().as_uri(), wait_until="load", timeout=60000)
            page.wait_for_selector(".plotly-graph-div", timeout=30000)
            page.screenshot(path=str(plotly_png), full_page=True)
        finally:
            browser.close()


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
    draw.text((70, 95), "Всего людей в боте • запуски /start • блокировки бота",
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
        ("Запуски /start", starts, COLORS["red"], "Сколько раз запустили бота"),
        ("Блокировки бота", blocked, COLORS["orange"], "Обнаруженные блокировки"),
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
              "оранжевый — обнаруженные блокировки.",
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
        "date": date.today().isoformat(),
        "total_users": int(Store.user.count()),
        "bot_starts": int(metrics.get("bot_starts", 0)),
        "blocked_users": int(metrics.get("bot_blocked", 0)),
    }
    existing = (
        pd.read_csv(CSV_PATH)
        if CSV_PATH.exists() else pd.DataFrame(columns=REQUIRED_COLUMNS)
    )
    existing = existing[existing["date"] != row["date"]]
    pd.concat(
        [existing, pd.DataFrame([row])], ignore_index=True
    ).to_csv(CSV_PATH, index=False)
    print(f"Appended DB numbers for {row['date']} to {CSV_PATH}")


def main() -> int:
    WORK_DIR.mkdir(exist_ok=True)
    if "--from-db" in sys.argv:
        collect_from_db()
    df = load_data()

    if df.empty:
        panels = [
            placeholder_panel("Всего людей в боте (анкеты)"),
            placeholder_panel("Запуски бота: команды /start"),
            placeholder_panel("Обнаруженные блокировки", "Нет данных о попытках отправки и ошибках блокировки"),
        ]
        make_dashboard(df, panels).save(OUTPUT_PATH, format="PNG", optimize=True)
        print(f"No statistics yet. Created an empty dashboard: {OUTPUT_PATH}")
        print(f"Fill in {CSV_PATH} with real daily values, then run the script again.")
        return 0

    matplot_path = WORK_DIR / "users_seaborn_matplotlib.png"
    plotly_html = WORK_DIR / "starts_plotly.html"
    plotly_png = WORK_DIR / "starts_plotly.png"
    quickchart_path = WORK_DIR / "blocked_quickchart.png"

    # Panel 1: total users (blue).
    make_matplotlib_seaborn_panel(df, matplot_path)

    # Panel 2: /start launches (red).
    make_plotly_panel(df, plotly_html)
    try:
        render_plotly_only(plotly_html, plotly_png)
        plotly_panel = Image.open(plotly_png).convert("RGB")
    except Exception as exc:
        print(f"WARNING: browser rendering failed: {exc}", file=sys.stderr)
        plotly_panel = placeholder_panel("Запуски бота: команды /start", "Не удалось отрисовать Plotly — проверь Chromium")

    # Panel 3: detected bot blocks (orange).
    try:
        quickchart_bytes = make_quickchart_panel(df)
        quickchart_path.write_bytes(quickchart_bytes)
        quickchart_panel = Image.open(quickchart_path).convert("RGB")
    except Exception as exc:
        print(f"WARNING: QuickChart panel could not be generated: {exc}", file=sys.stderr)
        quickchart_panel = placeholder_panel("Обнаруженные блокировки", "QuickChart недоступен — проверь интернет")

    panels = [
        Image.open(matplot_path).convert("RGB"),
        plotly_panel,
        quickchart_panel,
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
