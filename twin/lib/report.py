"""HTML-отчёты цифрового двойника. Язык — русский, подпись — «Михаил Губин»."""
from __future__ import annotations

import html
import json
from datetime import datetime
from pathlib import Path
from typing import Any

STATUS_TITLE = {
    "ok": "Выполнено",
    "failed": "Ошибка",
    "blocked": "Заблокировано политикой",
    "partial": "Частично",
    "running": "Выполняется",
}
STATUS_CLASS = {
    "ok": "ok",
    "failed": "fail",
    "blocked": "block",
    "partial": "warn",
    "running": "warn",
}


def _esc(text: Any) -> str:
    return html.escape(str(text if text is not None else ""), quote=True)


def _human_ms(ms: int | float | None) -> str:
    if ms is None:
        return "—"
    ms = int(ms)
    if ms < 1000:
        return f"{ms} мс"
    if ms < 60_000:
        return f"{ms / 1000:.1f} с"
    return f"{ms // 60_000} мин {ms % 60_000 // 1000} с"


CSS = """
:root {
  --bg: #f6f8fb;
  --card: #ffffff;
  --ink: #14202e;
  --muted: #5b6b7d;
  --line: #dde4ec;
  --accent: #1f5fbf;
  --ok: #1a7f37;
  --ok-bg: #e6f4ea;
  --fail: #b42318;
  --fail-bg: #fdecea;
  --warn: #8a5a00;
  --warn-bg: #fff4d6;
  --block: #6b21a8;
  --block-bg: #f3e8ff;
  --code-bg: #0f172a;
  --code-ink: #e6edf7;
}
* { box-sizing: border-box; }
body {
  margin: 0; background: var(--bg); color: var(--ink);
  font: 15px/1.55 "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
}
.wrap { max-width: 1100px; margin: 0 auto; padding: 28px 20px 60px; }
header.top { border-bottom: 3px solid var(--accent); padding-bottom: 14px; margin-bottom: 22px; }
header.top .kicker { color: var(--accent); font-weight: 600; letter-spacing: .04em; text-transform: uppercase; font-size: 12px; }
header.top h1 { margin: 6px 0 4px; font-size: 26px; line-height: 1.25; }
header.top .sub { color: var(--muted); font-size: 14px; }
.grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(210px, 1fr)); gap: 12px; margin-bottom: 20px; }
.card { background: var(--card); border: 1px solid var(--line); border-radius: 10px; padding: 12px 14px; }
.card .k { color: var(--muted); font-size: 12px; text-transform: uppercase; letter-spacing: .03em; }
.card .v { font-size: 15px; font-weight: 600; margin-top: 3px; word-break: break-word; }
.summary { display: flex; gap: 10px; flex-wrap: wrap; margin: 0 0 20px; }
.chip { border-radius: 999px; padding: 5px 12px; font-size: 13px; font-weight: 600; border: 1px solid transparent; }
.chip.ok { background: var(--ok-bg); color: var(--ok); border-color: #bfe3c8; }
.chip.fail { background: var(--fail-bg); color: var(--fail); border-color: #f5c2bc; }
.chip.block { background: var(--block-bg); color: var(--block); border-color: #dcc4f5; }
.chip.warn { background: var(--warn-bg); color: var(--warn); border-color: #f0dca4; }
.chip.neutral { background: #eef2f7; color: var(--muted); border-color: var(--line); }
h2 { font-size: 18px; margin: 26px 0 10px; }
.step { background: var(--card); border: 1px solid var(--line); border-radius: 10px; margin-bottom: 12px; overflow: hidden; }
.step > summary { cursor: pointer; padding: 11px 14px; display: flex; gap: 10px; align-items: center; flex-wrap: wrap; list-style: none; }
.step > summary::-webkit-details-marker { display: none; }
.step > summary::before { content: "▸"; color: var(--muted); font-size: 13px; }
.step[open] > summary::before { content: "▾"; }
.step .num { color: var(--muted); font-variant-numeric: tabular-nums; }
.step .name { font-weight: 600; flex: 1 1 240px; }
.badge { font-size: 12px; font-weight: 700; padding: 2px 9px; border-radius: 999px; }
.badge.ok { background: var(--ok-bg); color: var(--ok); }
.badge.fail { background: var(--fail-bg); color: var(--fail); }
.badge.block { background: var(--block-bg); color: var(--block); }
.badge.warn { background: var(--warn-bg); color: var(--warn); }
.step .body { padding: 0 14px 14px; border-top: 1px solid var(--line); }
.label { color: var(--muted); font-size: 12px; text-transform: uppercase; letter-spacing: .03em; margin: 12px 0 4px; }
pre.cmd, pre.out {
  margin: 0; padding: 10px 12px; border-radius: 8px; overflow: auto;
  font: 12.5px/1.5 "Cascadia Mono", Consolas, "Courier New", monospace;
}
pre.cmd { background: #eef2f7; color: #14202e; white-space: pre-wrap; word-break: break-word; }
pre.out { background: var(--code-bg); color: var(--code-ink); max-height: 380px; white-space: pre-wrap; word-break: break-word; }
pre.out.err { border-left: 3px solid var(--fail); }
.note { background: var(--warn-bg); border-left: 3px solid #d9a300; padding: 9px 12px; border-radius: 0 8px 8px 0; margin: 10px 0; font-size: 14px; }
.notes-box { background: var(--card); border: 1px solid var(--line); border-radius: 10px; padding: 12px 16px; white-space: pre-wrap; }
footer.sign { margin-top: 34px; padding-top: 14px; border-top: 1px solid var(--line); display: flex; justify-content: space-between; gap: 12px; flex-wrap: wrap; color: var(--muted); font-size: 13px; }
footer.sign .who { color: var(--ink); font-weight: 700; font-size: 15px; }
.small { font-size: 12.5px; color: var(--muted); }
@media print { body { background: #fff; } .step { break-inside: avoid; } pre.out { max-height: none; } }
"""


def render_run_report(run: dict[str, Any], signature: str = "Михаил Губин") -> str:
    """Собирает самодостаточный HTML-отчёт по прогону."""
    status = run.get("status", "running")
    steps = run.get("steps", []) or []
    target = run.get("target", {}) or {}

    n_ok = sum(1 for s in steps if s.get("status") == "ok")
    n_fail = sum(1 for s in steps if s.get("status") == "failed")
    n_block = sum(1 for s in steps if s.get("status") == "blocked")
    n_skip = sum(1 for s in steps if s.get("status") == "skipped")

    started = run.get("started", "")
    finished = run.get("finished", "")
    try:
        started_h = datetime.fromisoformat(started).strftime("%d.%m.%Y %H:%M:%S") if started else "—"
    except ValueError:
        started_h = str(started)

    cards = [
        ("Задача", run.get("title") or run.get("task_id") or "—"),
        ("Идентификатор прогона", run.get("run_id", "—")),
        ("Цель", f"{target.get('id', '—')} — {target.get('name', '')}".strip(" —")),
        ("Контур", target.get("contour", "—")),
        ("Транспорт", target.get("transport", "—")),
        ("Режим", run.get("mode", "—")),
        ("Начало", started_h),
        ("Длительность", _human_ms(run.get("duration_ms"))),
        ("Навык", run.get("skill") or "—"),
        ("Тикет / окно", run.get("ticket") or "—"),
    ]
    cards_html = "".join(
        f'<div class="card"><div class="k">{_esc(k)}</div><div class="v">{_esc(v)}</div></div>'
        for k, v in cards
    )

    chips = [
        f'<span class="chip {STATUS_CLASS.get(status, "neutral")}">Итог: {_esc(STATUS_TITLE.get(status, status))}</span>',
        f'<span class="chip ok">Шагов успешно: {n_ok}</span>',
    ]
    if n_fail:
        chips.append(f'<span class="chip fail">Ошибок: {n_fail}</span>')
    if n_block:
        chips.append(f'<span class="chip block">Заблокировано: {n_block}</span>')
    if n_skip:
        chips.append(f'<span class="chip neutral">Пропущено: {n_skip}</span>')

    steps_html: list[str] = []
    for i, st in enumerate(steps, start=1):
        st_status = st.get("status", "failed" if not st.get("ok") else "ok")
        cls = STATUS_CLASS.get(st_status, "warn")
        cmd = st.get("cmd") or st.get("command") or ""
        stdout = (st.get("stdout") or "").strip()
        stderr = (st.get("stderr") or "").strip()
        note = st.get("note") or ""
        open_attr = " open" if (cls in ("fail", "block") or len(steps) <= 3) else ""

        body = []
        if note:
            body.append(f'<div class="note">{_esc(note)}</div>')
        if cmd:
            body.append(f'<div class="label">Команда</div><pre class="cmd">{_esc(cmd)}</pre>')
        if stdout:
            body.append(f'<div class="label">Вывод</div><pre class="out">{_esc(stdout)}</pre>')
        if stderr:
            body.append(f'<div class="label">Ошибки (stderr)</div><pre class="out err">{_esc(stderr)}</pre>')
        if not stdout and not stderr and not note:
            body.append('<div class="label">Вывод</div><pre class="out">(пусто)</pre>')

        meta = f'<span class="small">rc={_esc(st.get("rc", "—"))} · {_human_ms(st.get("duration_ms"))}</span>'
        steps_html.append(
            f'<details class="step"{open_attr}>'
            f'<summary><span class="num">{i}.</span>'
            f'<span class="name">{_esc(st.get("title") or st.get("id") or "Шаг")}</span>'
            f'<span class="badge {cls}">{_esc(STATUS_TITLE.get(st_status, st_status))}</span>{meta}</summary>'
            f'<div class="body">{"".join(body)}</div></details>'
        )

    notes = (run.get("notes") or "").strip()
    notes_html = (
        f'<h2>Выводы и следующие шаги</h2><div class="notes-box">{_esc(notes)}</div>' if notes else ""
    )

    title = run.get("title") or run.get("task_id") or "Отчёт"
    finished_h = finished or datetime.now().isoformat(timespec="seconds")
    try:
        finished_h = datetime.fromisoformat(finished_h).strftime("%d.%m.%Y %H:%M")
    except ValueError:
        pass

    return f"""<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Отчёт: {_esc(title)} — {_esc(run.get('run_id', ''))}</title>
<style>{CSS}</style>
</head>
<body>
<div class="wrap">
  <header class="top">
    <div class="kicker">Цифровой двойник · Губин Михаил Сергеевич</div>
    <h1>{_esc(title)}</h1>
    <div class="sub">Отчёт о выполнении · {_esc(run.get('run_id', ''))} · {_esc(finished_h)}</div>
  </header>

  <div class="grid">{cards_html}</div>
  <div class="summary">{"".join(chips)}</div>

  <h2>Ход выполнения</h2>
  {''.join(steps_html) if steps_html else '<div class="note">Шаги не выполнялись.</div>'}

  {notes_html}

  <footer class="sign">
    <div>
      <div class="who">{_esc(signature)}</div>
      <div class="small">Цифровой двойник · отчёт сформирован автоматически</div>
    </div>
    <div class="small">Файл: reports/{_esc(run.get('run_id', 'run'))}.html</div>
  </footer>
</div>
</body>
</html>
"""


def write_report(policy: Any, run: dict[str, Any]) -> Path:
    """Пишет HTML-отчёт в reports/ и возвращает путь."""
    out_dir: Path = policy.report_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d")
    path = out_dir / f"{stamp}_{run.get('run_id', 'run')}.html"
    path.write_text(render_run_report(run, policy.signature), encoding="utf-8")
    return path


def write_named_report(policy: Any, name: str, title: str, run: dict[str, Any]) -> Path:
    """Отчёт с осмысленным именем файла (для итоговых и сводных отчётов)."""
    out_dir: Path = policy.report_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{name}.html"
    data = dict(run)
    data["title"] = title
    path.write_text(render_run_report(data, policy.signature), encoding="utf-8")
    return path


def render_audit_html(records: list[dict[str, Any]], signature: str = "Михаил Губин") -> str:
    """Сводный HTML по журналу аудита."""
    rows = []
    for r in records:
        cls = "ok" if r.get("ok") else ("block" if r.get("status") == "blocked" else "fail")
        cmd = str(r.get("cmd", ""))[:160]
        rows.append(
            "<tr>"
            f"<td>{_esc(r.get('ts', ''))}</td>"
            f"<td>{_esc(r.get('run_id', ''))}</td>"
            f"<td>{_esc(r.get('target', ''))}</td>"
            f"<td>{_esc(r.get('mode', ''))}</td>"
            f"<td><code>{_esc(cmd)}</code></td>"
            f'<td><span class="badge {cls}">{_esc(r.get("status", "—"))}</span></td>'
            f"<td>{_esc(r.get('rc', ''))}</td>"
            "</tr>"
        )
    table = (
        "<table style='width:100%;border-collapse:collapse;font-size:13px'>"
        "<thead><tr>"
        "<th style='text-align:left;border-bottom:2px solid #dde4ec;padding:6px'>Время</th>"
        "<th style='text-align:left;border-bottom:2px solid #dde4ec;padding:6px'>Прогон</th>"
        "<th style='text-align:left;border-bottom:2px solid #dde4ec;padding:6px'>Цель</th>"
        "<th style='text-align:left;border-bottom:2px solid #dde4ec;padding:6px'>Режим</th>"
        "<th style='text-align:left;border-bottom:2px solid #dde4ec;padding:6px'>Команда</th>"
        "<th style='text-align:left;border-bottom:2px solid #dde4ec;padding:6px'>Статус</th>"
        "<th style='text-align:left;border-bottom:2px solid #dde4ec;padding:6px'>rc</th>"
        "</tr></thead><tbody>" + "".join(rows) + "</tbody></table>"
    )
    return f"""<!DOCTYPE html>
<html lang="ru"><head><meta charset="utf-8"><title>Журнал аудита двойника</title>
<style>{CSS}</style></head><body><div class="wrap">
<header class="top"><div class="kicker">Цифровой двойник · аудит</div>
<h1>Журнал действий</h1>
<div class="sub">Записей: {len(records)} · {_esc(datetime.now().strftime('%d.%m.%Y %H:%M'))}</div></header>
{table if records else '<div class="note">Журнал пуст.</div>'}
<footer class="sign"><div><div class="who">{_esc(signature)}</div>
<div class="small">Цифровой двойник · сводка по журналу аудита</div></div></footer>
</div></body></html>"""