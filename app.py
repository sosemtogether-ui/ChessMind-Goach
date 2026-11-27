"""ChessMind Goach — веб-приложение: анализ выгорания и тильта по партиям Lichess."""

import base64
import html
from pathlib import Path

import plotly.graph_objects as go
import streamlit as st

from ai_coach import generate_coach_report, get_skill_level
from analyzer import analyze_player
from lichess_fetcher import cache_path, load_games

st.set_page_config(page_title="ChessMind Goach", layout="wide")

st.markdown("""
<style>
    .stApp { background-color: #0B0F19; color: #F3F4F6; }
    [data-testid="stSidebar"] {
        background-color: #111827; color: #F3F4F6;
        border-right: 1px solid #2a3242;
    }
    [data-testid="stSidebar"] * { color: #F3F4F6; }
    [data-testid="stSidebar"] input {
        background-color: #0B0F19; color: #F3F4F6;
        border: 1px solid #2a3242; border-radius: 8px;
    }
    [data-testid="stSidebar"] input::placeholder { color: #9aa4b5; }
    [data-testid="stSidebar"] .science,
    [data-testid="stSidebar"] .science * { color: #9aa4b5; }
    [data-testid="stHeader"] { background-color: #0B0F19; }
    [data-testid="stHeader"] * { color: #F3F4F6; }
    [data-testid="stMetric"] {
        background: #1a1f2b;
        border: 1px solid #2a3242;
        border-radius: 12px;
        padding: 16px 20px;
    }
    [data-testid="stMetricLabel"] { color: #9aa4b5; }
    [data-testid="stMetricValue"] {
        color: #ffffff; font-weight: 700; font-size: 1.6rem;
        white-space: nowrap; overflow: visible; text-overflow: clip;
    }
    [data-testid="stMetricDelta"] { font-size: 0.85rem; white-space: normal; }
    .main-result { font-size: 28px; font-weight: 800; color: #f5d67b; margin: 6px 0 10px 0; }
    .main-result-acpl { font-size: 20px; font-weight: 600; color: #9aa4b5; }
    .coach-card {
        background: #1a1f2b;
        border: 1px solid #2a3242;
        border-radius: 12px;
        padding: 18px 22px;
        margin-bottom: 14px;
        min-height: 210px;
        line-height: 1.55;
    }
    .coach-card h4 { margin: 0 0 10px 0; font-size: 1.05rem; }
    .coach-card p { margin: 0; color: #d5dbe5; font-size: 0.95rem; white-space: normal; }
    .coach-dialog { display: flex; gap: 24px; align-items: flex-start; margin: 8px 0 20px 0; }
    .coach-avatar { width: 150px; min-width: 150px; text-align: center; }
    .coach-badge {
        margin-top: 10px;
        background: linear-gradient(90deg, #c9962e, #f5d67b);
        color: #1a1f2b; font-weight: 700; font-size: 0.85rem;
        padding: 5px 10px; border-radius: 20px;
    }
    .speech {
        position: relative; flex: 1;
        background: #1f2735; border: 1px solid #34405a;
        border-radius: 14px; padding: 18px 22px;
    }
    .speech:before {
        content: ""; position: absolute; left: -10px; top: 44px;
        border-top: 10px solid transparent; border-bottom: 10px solid transparent;
        border-right: 10px solid #34405a;
    }
    .speech-title { font-size: 1.3rem; font-weight: 700; color: #ffffff; margin-bottom: 8px; }
    .speech-text { color: #c7d0df; line-height: 1.5; }
    .science { font-size: 0.85rem; color: #9aa4b5; line-height: 1.5; }
</style>
""", unsafe_allow_html=True)

COACH_SVG = """
<svg width="140" height="140" viewBox="0 0 140 140" xmlns="http://www.w3.org/2000/svg">
  <defs>
    <linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0" stop-color="#2b3a67"/>
      <stop offset="1" stop-color="#10182b"/>
    </linearGradient>
    <linearGradient id="gold" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" stop-color="#f5d67b"/>
      <stop offset="1" stop-color="#c9962e"/>
    </linearGradient>
    <clipPath id="clip"><circle cx="70" cy="70" r="66"/></clipPath>
  </defs>
  <g clip-path="url(#clip)">
    <rect width="140" height="140" fill="url(#bg)"/>
    <g opacity="0.16" fill="#ffffff">
      <rect x="0" y="100" width="20" height="20"/><rect x="40" y="100" width="20" height="20"/>
      <rect x="80" y="100" width="20" height="20"/><rect x="120" y="100" width="20" height="20"/>
      <rect x="20" y="120" width="20" height="20"/><rect x="60" y="120" width="20" height="20"/>
      <rect x="100" y="120" width="20" height="20"/>
    </g>
    <g transform="translate(92,14)" fill="url(#gold)">
      <circle cx="4" cy="8" r="4"/><circle cx="16" cy="4" r="4.5"/><circle cx="28" cy="8" r="4"/>
      <path d="M2 12 L6 26 L26 26 L30 12 L22 20 L16 10 L10 20 Z"/>
      <rect x="5" y="28" width="22" height="4" rx="2"/>
      <path d="M8 32 L24 32 L28 44 L4 44 Z"/>
      <rect x="2" y="45" width="28" height="5" rx="2.5"/>
    </g>
    <path d="M28 140 L30 108 Q32 92 52 90 L66 90 Q86 92 88 108 L90 140 Z" fill="#232c40"/>
    <path d="M52 90 L59 112 L66 90 L62 88 L56 88 Z" fill="#e8ecf4"/>
    <path d="M56 92 L59 104 L62 92 L60 90 L58 90 Z" fill="#c9962e"/>
    <circle cx="59" cy="64" r="21" fill="#e8b98a"/>
    <path d="M38 62 Q36 40 59 40 Q82 40 80 62 L76 54 Q70 46 59 47 Q46 47 42 56 Z" fill="#3a3f4d"/>
    <circle cx="51" cy="63" r="6" fill="none" stroke="#1a1f2b" stroke-width="2"/>
    <circle cx="68" cy="63" r="6" fill="none" stroke="#1a1f2b" stroke-width="2"/>
    <path d="M57 63 L62 63 M45 62 L40 60 M74 62 L79 60" stroke="#1a1f2b" stroke-width="2"/>
    <path d="M52 76 Q59 81 66 76" stroke="#a06a3c" stroke-width="2.5" fill="none" stroke-linecap="round"/>
    <path d="M46 52 Q51 49 56 52 M63 52 Q68 49 73 52" stroke="#3a3f4d" stroke-width="2.5" fill="none"/>
  </g>
  <circle cx="70" cy="70" r="66" fill="none" stroke="url(#gold)" stroke-width="4"/>
</svg>
"""


def avatar_html():
    """Локальный coach.png/coach.jpg, если есть; иначе встроенный SVG-портрет."""
    for name in ("coach.png", "coach.jpg"):
        path = Path(__file__).parent / name
        if path.exists():
            mime = "image/png" if name.endswith(".png") else "image/jpeg"
            encoded = base64.b64encode(path.read_bytes()).decode()
            return (f'<img src="data:{mime};base64,{encoded}" '
                    'style="width:140px;height:140px;object-fit:cover;border-radius:50%;'
                    'border:4px solid #c9962e">')
    return COACH_SVG


# ---------- Доступ к данным (всё через .get — устойчиво к неполным данным) ----------

def pawns(acpl):
    """Индекс ошибок из сантипешек в пешки для отображения (43.08 -> 0.43)."""
    return None if acpl is None else round(acpl / 100, 2)


def stop_point(analysis):
    """Номер партии для остановки или None, если усталость не выявлена."""
    return (analysis.get("burnout") or {}).get("stop_after_game")


def _base_layout(fig, title):
    fig.update_layout(
        title=title,
        template="plotly_dark",
        height=360,
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        margin=dict(l=40, r=40, t=60, b=40),
        legend=dict(orientation="h", y=1.12),
    )
    return fig


def chart_session(analysis):
    """1. Индекс ошибок и винрейт по номеру партии подряд + линия остановки."""
    rows = (analysis.get("burnout") or {}).get("by_game_in_session") or []
    if not rows:
        return None
    x = [f"{r['game_in_session']}+" if r["game_in_session"] == 8 else str(r["game_in_session"]) for r in rows]
    fig = go.Figure()
    fig.add_bar(x=x, y=[pawns(r.get("acpl")) for r in rows], name="Потеря пешек за ход", marker_color="#e8836b")
    fig.update_layout(yaxis=dict(title="Потеря пешек за ход"))
    stop = stop_point(analysis)
    if stop and 1 <= stop <= len(rows):
        # Линия сразу за правой границей столбца неудачной партии № N.
        fig.add_vline(x=stop - 1 + 0.45, line_dash="dash", line_color="red",
                      annotation_text=f"Стоп после {stop}-й игры", annotation_font_color="red")
    return _base_layout(fig, "Индекс ошибок (пешки за ход) по номеру партии подряд")


def chart_hours(analysis):
    """2. Винрейт и индекс ошибок по часам суток (0–23) с числом партий в подсказке."""
    rows = {r["hour"]: r for r in analysis.get("biorhythms") or []}
    if not rows:
        return None
    hours = list(range(24))
    customdata = []
    for h in hours:
        games = rows[h]["games"] if h in rows else 0
        note = " (мало данных для вывода)" if 0 < games < 3 else ""
        customdata.append([games, note])
    fig = go.Figure()
    fig.add_bar(
        x=hours,
        y=[(rows[h]["winrate"] or 0) * 100 if h in rows else 0 for h in hours],
        name="Винрейт, %", marker_color="#5ec9f5", customdata=customdata,
        hovertemplate="%{x}:00<br>Винрейт: %{y:.0f}%<br>Партий: %{customdata[0]}%{customdata[1]}<extra></extra>",
    )
    fig.update_layout(
        xaxis=dict(title="Час суток", range=[-0.5, 23.5], tickmode="linear", tick0=0, dtick=1),
        yaxis=dict(title="Винрейт, %", range=[0, 105]),
    )
    return _base_layout(fig, "Винрейт по часам суток")


def chart_phases(analysis):
    """3. Индекс ошибок по фазам партии."""
    phases = analysis.get("phases") or {}
    names = [("opening", "Дебют"), ("middlegame", "Миттельшпиль"), ("endgame", "Эндшпиль")]
    if not any(phases.get(key) is not None for key, _ in names):
        return None
    fig = go.Figure(go.Bar(
        x=[f"{label}<br>{get_skill_level(phases[key])}" if phases.get(key) is not None else label
           for key, label in names],
        y=[pawns(phases.get(key)) for key, _ in names],
        marker_color=["#7bd88f", "#f5c45e", "#e8836b"],
        text=[f"{pawns(phases[key]):.2f}" if phases.get(key) is not None else "" for key, _ in names],
        textposition="outside",
    ))
    fig.update_layout(yaxis=dict(title="Потеря пешек за ход"))
    return _base_layout(fig, "Индекс ошибок (пешки за ход) по фазам партии")


def chart_zeitnot(analysis):
    """4. Индекс ошибок в спокойной игре (>60 с) против цейтнота (<30 с)."""
    zeitnot = analysis.get("zeitnot") or {}
    relaxed, low = zeitnot.get("acpl_above_60s"), zeitnot.get("acpl_below_30s")
    if relaxed is None and low is None:
        return None
    fig = go.Figure(go.Bar(
        x=[f"Спокойно (>60 с)\n{zeitnot.get('moves_above_60s', 0)} ходов"
           + (f"<br>{get_skill_level(relaxed)}" if relaxed is not None else ""),
           f"Цейтнот (<30 с)\n{zeitnot.get('moves_below_30s', 0)} ходов"
           + (f"<br>{get_skill_level(low)}" if low is not None else "")],
        y=[pawns(relaxed), pawns(low)],
        marker_color=["#7bd88f", "#e74c3c"],
        text=[f"{pawns(v):.2f}" if v is not None else "" for v in (relaxed, low)],
        textposition="outside",
    ))
    fig.update_layout(yaxis=dict(title="Потеря пешек за ход"))
    return _base_layout(fig, "Стрессоустойчивость: спокойная игра vs цейтнот")


CHART_CAPTIONS = [
    "Средняя потеря за ход в пешках по номеру партии подряд (0.00 — идеальный ход). "
    "Стоп — когда ошибки растут 2 партии подряд или повышенные ошибки повторяются 2 партии подряд.",
    "Винрейт по часам суток. Наведи курсор — видно число партий; при менее чем 3 партиях выводы ненадёжны.",
    "Средняя потеря за ход в пешках в каждой фазе (0.00 — идеальный ход). Чем ниже столбец, тем точнее игра.",
    "Средняя потеря за ход в пешках при запасе времени (>60 с) против цейтнота (<30 с). 0.00 — идеальный ход.",
]


# ---------- Отрисовка ----------

COACH_CARDS = [
    ("strengths", "Сильные стороны", "#2ecc71"),
    ("leaks", "Главные утечки рейтинга", "#e74c3c"),
    ("stop_loss", "Правило остановки Stop-Loss", "#f39c12"),
    ("action_plan", "План действий на неделю", "#3498db"),
]


def coach_card(title, text, color):
    safe = html.escape(text or "—").replace("\n", "<br>")
    return (
        f'<div class="coach-card" style="border-left: 5px solid {color}">'
        f'<h4 style="color:{color}">{title}</h4><p>{safe}</p></div>'
    )


def render_dashboard(analysis, coach, player):
    burnout = analysis.get("burnout") or {}
    overall = burnout.get("overall_acpl")
    level = get_skill_level(overall) if overall is not None else None

    if level:
        st.markdown(
            f'<div class="main-result">Уровень игры: {html.escape(level)} '
            f'<span class="main-result-acpl">· Индекс ошибок: {pawns(overall):.2f} пешки за ход</span></div>',
            unsafe_allow_html=True,
        )
    st.caption(f"Игрок: **{player}** · партий загружено: {analysis.get('games_total', 0)} · "
               f"с оценками движка: {analysis.get('games_analyzed', 0)}")

    tilt = analysis.get("tilt") or {}
    cascade = analysis.get("error_cascade") or {}
    trap = analysis.get("won_position_trap") or {}

    stop = stop_point(analysis)
    k1, k2, k3, k4 = st.columns(4)
    stop_pct = burnout.get("stop_worsening_pct")
    if stop:
        reason = {
            "rising": "ошибки растут 2 партии подряд",
            "repeat": "ошибки повторяются 2 партии подряд",
        }.get(burnout.get("stop_reason"), "устойчивый спад точности")
        stop_delta = reason + (f" · потери {stop_pct:+d}%" if stop_pct else "")
        k1.metric("Точка остановки", f"После {stop}-й партии", stop_delta, delta_color="off",
                  help="Рекомендация остановиться строго после партии № N: "
                       "ошибки росли 2 партии подряд или повышенные ошибки "
                       "(на 5% выше твоей нормы) повторились 2 партии подряд. "
                       "Индекс ошибок — средняя потеря за ход в пешках (0.00 — идеальный ход)")
    else:
        k1.metric("Точка остановки", "Всё окей",
                  "Усталости не выявлено, можно продолжать", delta_color="normal",
                  help="Критического роста ошибок вплоть до 8+ партий подряд не обнаружено")

    if tilt.get("avg_time_after_loss_s") is not None and tilt.get("avg_time_normal_s"):
        tilt_time, normal_time = tilt["avg_time_after_loss_s"], tilt["avg_time_normal_s"]
        speedup = (normal_time - tilt_time) / normal_time * 100
        tilt_value = f"Быстрее на {speedup:.0f}%" if speedup >= 0 else f"Медленнее на {abs(speedup):.0f}%"
        k2.metric("Тильт после поражения", tilt_value,
                  f"{tilt_time} с/ход вместо {normal_time} с", delta_color="off",
                  help="Насколько быстрее ты начинаешь шлёпать ходами на эмоциях "
                       "сразу после проигрыша")
    else:
        k2.metric("Тильт после поражения", "—", help="Нет партий, начатых вскоре после поражения")

    k3.metric("Шанс зевка на ход", f"{cascade.get('cascade_rate_pct') or 0}%",
              f"{cascade.get('followed_by_blunder', 0)} из {cascade.get('total_blunders', 0)} зевков",
              delta_color="off",
              help="Вероятность грубо ошибиться снова в ближайшие 5 ходов после первой ошибки")
    k4.metric("Упущенные победы", f"{trap.get('failure_rate_pct') or 0}%",
              f"{trap.get('failed_to_convert', 0)} из {trap.get('games_reached_winning', 0)} партий",
              delta_color="off", help="Не выиграны партии, где перевес достигал +3.5 пешки")

    if coach:
        st.subheader("Живой тренер")
        if level:
            greeting = (f"Привет! Я разобрал твои последние партии. "
                        f"Твой текущий уровень: <b>{html.escape(level)}</b> "
                        f"(индекс ошибок: {pawns(overall):.2f} пешки за ход). Ниже — где ты силён "
                        f"и что чинить в первую очередь.")
        else:
            greeting = "Привет! Данных пока мало, но вот что уже видно по твоим партиям."
        st.markdown(
            f'<div class="coach-dialog"><div class="coach-avatar">{avatar_html()}'
            '<div class="coach-badge">ChessMind Goach</div></div>'
            f'<div class="speech"><div class="speech-title">Вердикт и план действий тренера</div>'
            f'<div class="speech-text">{greeting}</div></div></div>',
            unsafe_allow_html=True,
        )
        for row in (COACH_CARDS[:2], COACH_CARDS[2:]):
            cols = st.columns(2)
            for col, (key, title, color) in zip(cols, row):
                col.markdown(coach_card(title, coach.get(key), color), unsafe_allow_html=True)

    st.subheader("Визуализация закономерностей")
    captions = list(CHART_CAPTIONS)
    if not stop:
        captions[0] = ("Стабильная концентрация: критического роста ошибок вплоть до 8+ партий "
                       "подряд не обнаружено — останавливаться пока не нужно.")
    charts = [chart_session, chart_hours, chart_phases, chart_zeitnot]
    for i in range(0, 4, 2):
        cols = st.columns(2)
        for col, make_chart, caption in zip(cols, charts[i:i + 2], captions[i:i + 2]):
            fig = make_chart(analysis)
            if fig is not None:
                col.plotly_chart(fig, width="stretch")
                col.caption(caption)
            else:
                col.info("Недостаточно данных для графика.")


def run_analysis(username, max_games, refresh=False):
    if not username:
        st.warning("Введите никнейм игрока Lichess в панели слева.")
        return
    try:
        if refresh:
            cache_path(username).unlink(missing_ok=True)
        progress = st.progress(0, text=f"Загружаю партии {username} (Lichess + Stockfish)…")
        load_games(username, max_games=max_games)
        progress.progress(60, text="Считаю поведенческие метрики…")
        analysis = analyze_player(username, max_games=max_games)
        coach = None
        if not analysis.get("error"):
            progress.progress(85, text="Готовлю разбор тренера…")
            coach = generate_coach_report(analysis)
        progress.progress(100, text="Готово!")
        progress.empty()
        st.session_state.update(analysis=analysis, coach=coach, player=username)
    except Exception as exc:
        st.error(f"Не удалось проанализировать {username}: {exc}")


# ---------- Боковая панель ----------

with st.sidebar:
    st.header("ChessMind Goach")
    with st.form("search_form"):
        username = st.text_input("Никнейм Lichess", value="",
                                 placeholder="Введите никнейм с Lichess, например DrNykterstein")
        max_games = st.slider("Количество партий", min_value=20, max_value=150, value=100, step=10)
        submitted = st.form_submit_button("Анализировать игрока", type="primary", width="stretch")
    if submitted:
        run_analysis(username.strip(), max_games)
    if st.button("Обновить данные (сбросить кэш)", width="stretch",
                 help="Удаляет кэш игрока, скачивает партии заново и дооценивает их через Stockfish"):
        run_analysis(username.strip(), max_games, refresh=True)

    st.markdown("---")
    st.markdown("**Научная база проекта**")
    st.markdown("""<div class="science">
    • <b>Charness &amp; de Bruin</b> — когнитивное истощение в длинных игровых сессиях.<br>
    • <b>Serpell</b> — импульсивный тильт и эмоциональные решения после стресса.<br>
    • <b>Afinogenova</b> — паника и рост ошибок при дефиците времени.<br>
    • <b>Gobet</b> — шаблоны мышления и ошибки по фазам партии.<br>
    • <b>Troubat</b> — связь игровой активности, биоритмов и качества решений.
    </div>""", unsafe_allow_html=True)

# ---------- Главный экран ----------

st.title("ChessMind Goach")
st.markdown("Анализ когнитивной усталости, тильта и точек остановки на основе истории партий")
st.caption("Индекс ошибок — средняя потеря за ход в пешках (0.00 — идеальный ход). "
           "Чем ниже значение, тем точнее игра.")

if "analysis" in st.session_state:
    analysis = st.session_state["analysis"]
    if analysis.get("error"):
        st.warning(f"{analysis['error']}. Попробуй другого игрока или увеличь число партий.")
    else:
        render_dashboard(analysis, st.session_state.get("coach"), st.session_state.get("player", ""))
else:
    st.info("Введите никнейм игрока Lichess в панели слева и нажмите «Анализировать игрока».")
