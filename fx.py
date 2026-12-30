#!/usr/bin/env python3
"""ECB observations -> exact KRW crosses -> deterministic static pages (stdlib only)."""
from __future__ import annotations

import argparse
import calendar
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, localcontext
from fractions import Fraction
from html import escape as e
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
from urllib.parse import urlencode
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent
SITE_URL = "https://fx.ditoaxis.com"
RECENT_MONTHS = 12  # month pages kept in the index; older ones are noindex,follow
API = "https://api.frankfurter.dev/v2/providers/ecb/rates"
START = date(2015, 1, 1)
CLIENT = "ca-pub-4557219410513767"
# name, displayed foreign units, singular input unit
CURRENCIES = {
    "USD": ("달러", 1, "달러"), "JPY": ("엔화", 100, "엔"),
    "EUR": ("유로", 1, "유로"), "CNY": ("위안화", 1, "위안"),
    "GBP": ("파운드", 1, "파운드"),
}
QUOTES = {"KRW", "USD", "JPY", "CNY", "GBP"}
TOPIC = {"달러": "는", "엔": "은", "유로": "는", "위안": "은", "파운드": "는"}
TOWARD = {"달러": "로", "엔": "으로", "유로": "로", "위안": "으로", "파운드": "로"}
ECB_URL = "https://www.ecb.europa.eu/stats/policy_and_exchange_rates/euro_reference_exchange_rates/html/index.en.html"
TERMS_URL = "https://www.ecb.europa.eu/services/using-our-site/disclaimer/html/index.en.html"


def iso(value: str) -> date:
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValueError(f"Invalid observation date: {value!r}")
    return date.fromisoformat(value)


def rate_string(value) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int, float, Decimal)):
        raise ValueError("Rate must be a positive finite number")
    try:
        number = Decimal(str(value))
    except Exception as exc:
        raise ValueError("Invalid rate") from exc
    if not number.is_finite() or number <= 0 or number > Decimal("1e12"):
        raise ValueError("Rate must be positive, finite and at most 1e12")
    return format(number, "f")


def empty_history() -> dict:
    return {"schema": 1, "base": "EUR", "provider": "ECB", "rates": {}}


def validate_history(history: dict) -> dict:
    if not isinstance(history, dict) or any(history.get(k) != v for k, v in
            (("schema", 1), ("base", "EUR"), ("provider", "ECB"))):
        raise ValueError("Expected schema 1, base EUR, provider ECB")
    rates = history.get("rates")
    if not isinstance(rates, dict):
        raise ValueError("History rates must be an object")
    clean = empty_history()
    today = datetime.now(timezone.utc).date()
    for day, quotes in sorted(rates.items()):
        observed = iso(day)
        if observed < START or observed > today or observed.weekday() >= 5:
            raise ValueError(f"Invalid ECB observation day: {day}")
        if not isinstance(quotes, dict) or not quotes or not set(quotes) <= QUOTES:
            raise ValueError(f"Invalid EUR quotes on {day}")
        clean["rates"][day] = {c: rate_string(v) for c, v in sorted(quotes.items())}
    return clean


def load_history(path: Path) -> dict:
    if not path.exists():
        return empty_history()
    return validate_history(json.loads(path.read_text(encoding="utf-8"), parse_float=Decimal))


def write_history(path: Path, history: dict) -> None:
    """Replace only after every response has validated; preserve the old file on failure."""
    history = validate_history(history)
    path.parent.mkdir(parents=True, exist_ok=True)
    content = json.dumps(history, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                     delete=False) as out:
        temporary = Path(out.name)
        out.write(content)
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def fetch_rows(start: date, end: date) -> list:
    params = {"base": "EUR", "quotes": ",".join(sorted(QUOTES)),
              "from": start.isoformat(), "to": end.isoformat()}
    request = Request(API + "?" + urlencode(params), headers={
        "Accept": "application/json", "User-Agent": "fx-web/1.0 (fx.ditoaxis.com)"})
    with urlopen(request, timeout=45) as response:
        return json.load(response, parse_float=Decimal)


def parse_rows(rows: list, start: date, end: date) -> dict:
    """Validate ECB quotes and omit the API's pre-window boundary observations."""
    if not isinstance(rows, list):
        raise ValueError("Expected a Frankfurter v2 array")
    result = {}
    dropped = 0
    pre_window_day = None
    for row in rows:
        if (not isinstance(row, dict) or not isinstance(row.get("base"), str)
                or row["base"].upper() != "EUR"):
            raise ValueError("Expected EUR base in every API row")
        day = row.get("date")
        observed = iso(day)
        if observed > end or (observed >= start and observed.weekday() >= 5):
            raise ValueError(f"Out-of-range or weekend observation: {day}")
        if not isinstance(row.get("quote"), str):
            raise ValueError("Expected a quote currency code")
        quote = row["quote"].upper()
        if quote not in QUOTES:
            raise ValueError(f"Unexpected quote: {quote}")
        value = rate_string(row.get("rate"))
        # Holiday/weekend starts can include the preceding observation. Validate
        # its fields, but never relabel, persist or merge it outside this window.
        if observed < start:
            if (start - observed).days > 7:
                raise ValueError(f"Pre-window observation {day} is more than 7 days before {start}")
            if pre_window_day is not None and observed != pre_window_day:
                raise ValueError(f"Multiple pre-window dates before {start}: {pre_window_day}, {day}")
            pre_window_day = observed
            dropped += 1
            continue
        previous = result.setdefault(day, {}).get(quote)
        if previous is not None and Decimal(previous) != Decimal(value):
            raise ValueError(f"Conflicting duplicate observation: {day}/{quote}")
        result[day][quote] = value
    if dropped:
        print(f"fx-web: Dropped {dropped} pre-window observations before {start} "
              f"(requested {start}..{end})", file=sys.stderr)
    return result


def update_history(path: Path, *, today: date | None = None, backfill=False,
                   fetcher=fetch_rows) -> dict:
    today = today or datetime.now(timezone.utc).date()
    old = load_history(path)
    dates = sorted(old["rates"])
    # Re-read an overlap for provider corrections and late arriving observations.
    start = START if backfill or not dates else max(START, iso(dates[-1]) - timedelta(days=7))
    if today < start or (dates and today < iso(dates[-1])):
        raise ValueError("Update end precedes stored history")
    merged = {d: dict(q) for d, q in old["rates"].items()}
    cursor = start
    while cursor <= today:
        end = min(today, date(cursor.year, 12, 31))
        fetched = parse_rows(fetcher(cursor, end), cursor, end)
        if not fetched and (end - cursor).days >= 7:
            raise ValueError(f"Empty response for {cursor}..{end}; retained history")
        for day, quotes in fetched.items():
            merged.setdefault(day, {}).update(quotes)
        cursor = end + timedelta(days=1)
    new = validate_history({**empty_history(), "rates": merged})
    changed = new != old
    if changed:
        write_history(path, new)
    return {"changed": changed, "new_days": len(set(merged) - set(old["rates"])),
            "corrected_days": sum(merged[d] != old["rates"][d] for d in old["rates"]),
            "latest": max(merged, default=None)}


def series(history: dict, currency: str) -> list[tuple[str, Fraction]]:
    multiplier = CURRENCIES[currency][1]
    points = []
    for day, quotes in sorted(history["rates"].items()):
        if "KRW" not in quotes or (currency != "EUR" and currency not in quotes):
            continue
        denominator = Fraction(quotes[currency]) if currency != "EUR" else Fraction(1)
        points.append((day, Fraction(quotes["KRW"]) / denominator * multiplier))
    return points


def monthly_stats(points: list[tuple[str, Fraction]]) -> dict:
    if not points:
        return {"count": 0, "average": None, "low": None, "high": None}
    ordered = sorted(points)
    return {"count": len(points), "average": sum(v for _, v in points) / len(points),
            "low": min(ordered, key=lambda p: p[1]), "high": max(ordered, key=lambda p: p[1])}


def comparison(points, period: str):
    if len(points) < 2:
        return None
    latest_day, latest = points[-1]
    current = iso(latest_day)
    if period == "day":
        baseline = points[-2]
    else:
        if period == "week":
            target = current - timedelta(days=7)
        elif period == "year":
            target = current.replace(year=current.year - 1,
                                     day=min(current.day, calendar.monthrange(current.year - 1, current.month)[1]))
        else:
            raise ValueError("Unknown comparison period")
        # Weekend/holiday comparison uses a labeled actual date, not a new observation.
        candidates = [p for p in points if target - timedelta(days=7) <= iso(p[0]) <= target]
        if not candidates:
            return None
        baseline = candidates[-1]
    return {"date": baseline[0], "delta": latest - baseline[1],
            "percent": (latest / baseline[1] - 1) * 100}


def number(value: Fraction, signed=False) -> str:
    with localcontext() as ctx:
        ctx.prec = 40
        amount = Decimal(value.numerator) / Decimal(value.denominator)
        # Avoid confusing -0.00 after rounding solely for display.
        amount = amount.quantize(Decimal(".01"))
        if amount == 0:
            amount = abs(amount)
        return format(amount, "+,.2f" if signed else ",.2f")


def ko_day(day: str) -> str:
    value = iso(day)
    return f"{value.year}년 {value.month}월 {value.day}일"


def ko_month(month: str) -> str:
    return f"{int(month[:4])}년 {int(month[5:])}월"


def year_signal(points):
    """신호등: 오늘 환율을 최근 1년 관측 평균과 비교해요. 관측이 120개 미만이면 신호 없음. 환전 권유가 아니에요."""
    if not points:
        return None
    latest_day, latest = points[-1]
    start = iso(latest_day) - timedelta(days=365)
    window = [value for day, value in points if iso(day) > start]
    if len(window) < 120:
        return None
    average = sum(window) / len(window)
    low, high = min(window), max(window)
    position = lambda value: (value - low) / (high - low) * 100 if high != low else Fraction(50)
    percent = (latest / average - 1) * 100
    state = "up" if percent >= 2 else "down" if percent <= -2 else "flat"
    return {"percent": percent, "state": state, "count": len(window),
            "low": low, "high": high, "average": average, "latest": latest,
            "average_position": position(average), "today_position": position(latest)}


SIGNAL_TEXT = {"up": "1년 평균보다 높아요", "down": "1년 평균보다 낮아요", "flat": "1년 평균과 비슷해요"}


def signal_cell(signal) -> str:
    if signal is None:
        return ''
    average = number(signal["average_position"])
    today = number(signal["today_position"])
    description = (f'최근 1년 {signal["count"]}개 관측: 최저 {number(signal["low"])}원, '
                   f'최고 {number(signal["high"])}원, 평균 {number(signal["average"])}원, '
                   f'오늘 {number(signal["latest"])}원')
    return (f'<div class="signal {signal["state"]}"><div class="signal-range" role="img" aria-label="{description}">'
            f'<div class="signal-track" aria-hidden="true"><span class="signal-average" style="left:{average}%" '
            f'title="1년 평균 {number(signal["average"])}원"></span>'
            f'<span class="signal-position" data-average="{average}" data-today="{today}" '
            f'style="transform:translateX({today}%)"><i></i></span></div>'
            f'<div class="signal-extents" aria-hidden="true"><span>최저 {number(signal["low"])}</span>'
            f'<span>최고 {number(signal["high"])}</span></div></div>'
            f'<span class="signal-text">{SIGNAL_TEXT[signal["state"]]} ({number(signal["percent"], True)}%)</span></div>')


def delta_cell(value) -> str:
    if value is None:
        return '<span class="muted">비교 자료 대기</span>'
    direction = "up" if value["delta"] > 0 else "down" if value["delta"] < 0 else "flat"
    return (f'<span class="{direction}">{number(value["percent"], True)}%</span>'
            f'<small>{number(value["delta"], True)}원</small>')


def chart(points, label: str) -> str:
    if not points:
        return '<p class="empty">관측 자료가 쌓이면 그래프를 볼 수 있어요.</p>'
    first, last = iso(points[0][0]), iso(points[-1][0])
    values = [float(v) for _, v in points]
    low, high = min(values), max(values)
    spread = high - low or max(high * .01, .01)
    xy = [(20 + (iso(d) - first).days / max((last - first).days, 1) * 860,
           210 - (float(v) - low) / spread * 180) for d, v in points]
    # No interpolated observations or connecting lines over missing calendar days.
    lines = ''.join(f'<line x1="{xy[i-1][0]:.2f}" y1="{xy[i-1][1]:.2f}" '
                    f'x2="{xy[i][0]:.2f}" y2="{xy[i][1]:.2f}"/>'
                    for i in range(1, len(points)) if (iso(points[i][0]) - iso(points[i-1][0])).days == 1)
    dots = ''.join(f'<circle cx="{x:.2f}" cy="{y:.2f}" r="3"><title>{day}: {number(v)}원</title></circle>'
                   for (day, v), (x, y) in zip(points, xy))
    return (f'<div class="chart-scale"><span>최고 {number(max(v for _, v in points))}원</span>'
            f'<span>최저 {number(min(v for _, v in points))}원</span></div>'
            f'<svg class="chart" viewBox="0 0 900 240" preserveAspectRatio="none" role="img" aria-label="{e(label)}">'
            f'<title>{e(label)} · {points[0][0]}~{points[-1][0]} · {len(points)}개 관측</title>'
            '<path class="grid" d="M20 30H880M20 120H880M20 210H880"/>'
            f'<g class="observations">{lines}{dots}</g></svg>'
            f'<div class="chart-scale"><span>{points[0][0]}</span><span>{points[-1][0]}</span></div>')


def daily_table(points, unit: str) -> str:
    if not points:
        return '<p class="empty">관측 자료를 기다리고 있어요.</p>'
    rows = ''.join(f'<tr data-date="{day}"><th scope="row"><time datetime="{day}">{day}</time></th>'
                   f'<td>{number(value)}원</td></tr>' for day, value in reversed(points))
    return (f'<table class="daily"><caption>{e(unit)} 기준 · 관측한 날짜만 표시해요</caption>'
            '<thead><tr><th scope="col">기준일</th><th scope="col">원화 환율</th></tr></thead>'
            f'<tbody>{rows}</tbody></table>')


def money_text(value: Fraction) -> str:
    """Round only for display: whole won from 1,000원, otherwise two decimals."""
    return f"{round(value):,}" if value >= 1000 else number(value)


def converter(history: dict, selected: str, title_tag: str = "h2") -> str:
    """Amount + currency select; result is a polite live status. JS-off: disabled inputs and the rate."""
    latest = {c: series(history, c) for c in CURRENCIES}
    available = [c for c in CURRENCIES if latest[c]]
    if selected not in available:
        return f'<section class="converter-empty"><{title_tag}>원화로 얼마예요?</{title_tag}><p class="empty">환율 자료가 들어오면 계산할 수 있어요.</p></section>'
    day = latest[selected][-1][0]
    options = ''
    for c in available:
        name, divisor, unit = CURRENCIES[c]
        # JS gets the unrounded fraction, including JPY's divisor; input is real foreign units.
        rate = latest[c][-1][1] / divisor
        chosen = ' selected' if c == selected else ''
        options += (f'<option value="{c}" data-numerator="{rate.numerator}" data-denominator="{rate.denominator}" '
                    f'data-unit="{unit}" data-topic="{TOPIC[unit]}" data-toward="{TOWARD[unit]}"{chosen}>{name} {c}</option>')
    name, divisor, unit = CURRENCIES[selected]
    rate = latest[selected][-1][1] / divisor
    return f'''<section class="converter" data-converter aria-labelledby="converter-title">
<{title_tag} id="converter-title">원화로 얼마예요?</{title_tag}><p class="muted">기준일 {ko_day(day)}, 하루 한 번 바뀌어요</p>
<div class="converter-fields"><div><label for="amount">바꿀 금액({unit})</label><input id="amount" type="text" inputmode="decimal" autocomplete="off" aria-describedby="amount-reading" value="100" disabled><p class="amount-reading" id="amount-reading">100{unit}</p></div>
<div><label for="currency">통화</label><select id="currency" disabled>{options}</select></div></div>
<button type="button" class="swap" id="direction" data-direction="to-krw" hidden><svg class="swap-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 8h16m-4-4 4 4-4 4M20 16H4m4-4-4 4 4 4"/></svg><span data-swap-label>원화를 {unit}{TOWARD[unit]} 바꾸기</span></button>
<div class="result" role="status" aria-live="polite" aria-atomic="true"><span class="result-label" id="conversion-label">100{unit}{TOPIC[unit]} 약</span><div class="result-value"><output id="conversion" for="amount currency">{money_text(rate * 100)}원</output><span class="result-number" data-counter aria-hidden="true" hidden></span></div></div>
<p class="muted">ECB 참고 환율로 계산했어요. 은행에서 실제로 바꿀 때는 수수료 때문에 달라요.</p>
<noscript><p>계산기를 쓰려면 자바스크립트를 켜주세요. 1{unit} = {number(rate)}원이에요.</p></noscript></section>'''


ABOUT = f'''<article class="prose"><h1>환율을 모으는 기준</h1>
<h2>하루 한 번 발표하는 참고 환율</h2><p><a href="https://frankfurter.dev/">Frankfurter</a>의 ECB 전용 API에서
<a href="{ECB_URL}">유럽중앙은행(ECB) 기준 환율</a>을 받아요. 은행에서 환전할 때 적용하는 환율이나 실시간 시세가 아니에요.
ECB는 보통 영업일 16:00 중부유럽 시간 무렵에 발표해요. 발표와 수집 사이에는 차이가 있을 수 있어요.</p>
<h2>원화 환율 계산</h2><p>원자료는 1EUR당 각 통화 금액이에요. 같은 기준일(ECB 발표일)의 EUR→KRW를 EUR→외화로 나누면 외화 1단위의 원화 금액이 나와요.
엔화는 여기에 100을 곱해 100엔 기준으로 보여줘요. 유로는 EUR→KRW 값을 그대로 사용해요.</p>
<p>원자료의 소수 자릿수를 보존하고, 계산 중간에는 표시용 반올림을 하지 않아요. 표에서는 소수 둘째 자리까지 보여줘요.
원화 환산·증감률·월평균·그래프는 운영자가 계산한 가공 정보이며 ECB가 직접 발표한 값이 아니에요.</p>
<h2>빈 날짜와 비교 기준</h2><p>2015년부터 관측 자료를 모아요. 주말·휴일과 자료가 빠진 날짜에는 값을 만들거나 앞선 값을 채우지 않아요.
최신 환율에도 실제 기준일을 붙여요. 자료가 없는 날짜를 휴일이라고 단정하지 않아요.</p>
<p>"전 기준일보다"는 바로 앞 기준일과 비교해요. 1주 전은 7일 전, 1년 전은 전년 같은 날짜를 기준으로 해요(2월 29일은 전년 2월 28일).
그날 관측이 없으면 그 이전 7일 안의 가장 가까운 관측을 쓰고, 실제 비교일을 표시해요. 이 범위에도 자료가 없으면 비교를 보류해요.</p>
<h2>월평균과 그래프</h2><p>월평균은 해당 월에 수집한 관측값의 산술평균이에요. 달력의 모든 날짜로 나누지 않아요.
최저·최고가 여러 번이면 첫 기준일을 표시해요. 월이 지났어도 원자료가 빠질 수 있어 관측 수와 수집 범위를 함께 보여줘요.
그래프의 점은 실제 관측이며 빈 날짜 사이를 선으로 잇지 않아요. 1개월·3개월·1년 범위는 마지막 기준일부터 30일·90일·365일이에요.</p>
<h2>출처와 재사용</h2><p>자료 제공: Frankfurter / European Central Bank. 원자료는 <a href="{ECB_URL}">ECB 웹사이트에서 무료로 받을 수 있어요</a>.
<a href="{TERMS_URL}">ECB 재사용 조건과 면책 안내</a>에 따라 출처를 밝히고, 원자료를 정확히 전달하며, 가공 여부를 표시해요.
정보를 유료 문서에 넣어 재배포한다면 구매 전과 자료 이용 때마다 원자료가 무료라는 점을 알려야 해요. 상업적 링크는 ECB 페이지를 프레임 안에 넣지 않고 열어야 해요.</p>
<h2>운영과 문의</h2><p>운영자는 디토엑시스예요. 자료에 문제가 있으면 <a href="mailto:help.ditoaxis@gmail.com">help.ditoaxis@gmail.com</a>으로 알려주세요.</p>
<p>정보를 보여 드리는 서비스예요. 실제 거래 조건은 이용하는 금융기관에서 확인해 주세요.</p></article>'''

PRIVACY = '''<article class="prose"><h1>개인정보처리방침</h1>
<p>운영자: 디토엑시스 · 문의: <a href="mailto:help.ditoaxis@gmail.com">help.ditoaxis@gmail.com</a></p>
<h2>계산기와 접속 정보</h2><p>이 사이트는 회원가입을 받지 않습니다. 계산기에 입력한 금액은 브라우저 안에서 계산하며 운영자 서버로 보내거나 별도 저장하지 않습니다.
사이트는 GitHub Pages에서 제공합니다. 호스팅 제공자는 서비스 운영과 보안을 위해 IP 주소 등 접속 정보를 처리할 수 있습니다.
자세한 내용은 <a href="https://docs.github.com/en/site-policy/privacy-policies/github-general-privacy-statement">GitHub 개인정보처리방침</a>에서 확인할 수 있습니다.</p>
<h2>Google AdSense</h2><p>이 사이트는 Google AdSense 광고 스크립트를 사용합니다. Google과 광고 파트너는 광고 제공·측정 및 개인 맞춤 광고를 위해 쿠키, IP 주소, 기기·브라우저 정보 등을 처리할 수 있습니다.
광고 단위가 표시되지 않아도 광고 스크립트 요청은 발생할 수 있습니다.
<a href="https://policies.google.com/technologies/partner-sites">Google의 파트너 사이트 정보 사용 안내</a>와
<a href="https://policies.google.com/privacy">Google 개인정보처리방침</a>에서 처리 목적·보관·권리 행사 방법을 확인할 수 있습니다.</p>
<p><a href="https://myadcenter.google.com/">Google 광고 설정</a>에서 개인 맞춤 광고를 관리하거나 브라우저 설정에서 쿠키를 차단·삭제할 수 있습니다.</p>
<h2>방문 통계</h2><p><a href="https://www.cloudflare.com/web-analytics/">Cloudflare Web Analytics</a>로 방문 통계(페이지 주소, 유입 경로, 브라우저·기기 종류, 국가, 로딩 성능)를 수집합니다.
쿠키나 기기 식별자를 사용하지 않고 개인을 알아볼 수 없는 집계로만 확인합니다.</p>
<h2>문의 정보</h2><p>이메일 문의를 보내면 발신 주소와 문의 내용을 답변 목적으로 처리하며, 목적 달성 후 불필요한 정보를 삭제합니다. 열람·삭제 요청은 위 문의 주소로 보낼 수 있습니다.</p>
</article>'''


def structured_data(title: str, path: str, description: str) -> str:
    """One schema.org JSON-LD block from values the page already shows."""
    home = SITE_URL + "/"
    site = {"@type": "WebSite", "@id": home + "#website", "name": "환율 신호등", "url": home, "inLanguage": "ko"}
    if path == "":
        publisher = {"@type": "Organization", "name": "디토엑시스", "url": "https://ditoaxis.com/"}
        data = {"@context": "https://schema.org", "@graph": [
            {"@type": "WebApplication", "name": "환율 신호등", "url": home, "description": description,
             "applicationCategory": "FinanceApplication", "operatingSystem": "Web", "inLanguage": "ko",
             "isAccessibleForFree": True, "offers": {"@type": "Offer", "price": "0", "priceCurrency": "KRW"},
             "publisher": publisher},
            {**site, "publisher": publisher}]}
    else:
        url = SITE_URL + "/" + path
        page = {"@type": "WebPage", "name": title, "url": url, "description": description,
                "inLanguage": "ko", "isPartOf": site}
        parts = path.strip("/").split("/")
        if parts[0].upper() in CURRENCIES:
            crumbs = [("환율 신호등", home), (CURRENCIES[parts[0].upper()][0] + " 환율", f"{home}{parts[0]}/")]
            if len(parts) == 2:
                crumbs.append((title, url))
            data = {"@context": "https://schema.org", "@graph": [page, {"@type": "BreadcrumbList", "itemListElement": [
                {"@type": "ListItem", "position": i, "name": name, "item": item}
                for i, (name, item) in enumerate(crumbs, 1)]}]}
        else:
            data = {"@context": "https://schema.org", **page}
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    return f'<script type="application/ld+json">{payload}</script>'


def shell(title: str, path: str, body: str, slot="", noindex=False) -> str:
    canonical = SITE_URL + "/" + path
    description = title + ". 환율 신호등에서 원화 환산과 최근 1년 평균보다 높은지 낮은지를 바로 확인해요."
    tabs = currency_tabs(path) if path and path.rstrip("/").upper() not in CURRENCIES else ""
    ad = (f'<aside class="ad-slot" aria-label="광고"><p>광고</p><ins class="adsbygoogle" '
          f'data-ad-client="{CLIENT}" data-ad-slot="{e(slot)}" data-ad-format="auto" '
          'data-full-width-responsive="true"></ins></aside>'
          '<script>(window.adsbygoogle=window.adsbygoogle||[]).push({});</script>') if slot else ''
    return f'''<!doctype html>
<html lang="ko"><head><meta http-equiv="Content-Security-Policy" content="default-src 'self'; base-uri 'self'; object-src 'none'; script-src 'self' 'unsafe-inline' https://ditoaxis.com/m.js https://static.cloudflareinsights.com https://pagead2.googlesyndication.com https://googleads.g.doubleclick.net https://tpc.googlesyndication.com https://*.adtrafficquality.google https://www.google.com; style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; img-src 'self' data: https://pagead2.googlesyndication.com https://googleads.g.doubleclick.net https://tpc.googlesyndication.com https://*.adtrafficquality.google https://www.google.com; font-src 'self' https://cdn.jsdelivr.net; connect-src 'self' https://cloudflareinsights.com https://pagead2.googlesyndication.com https://googleads.g.doubleclick.net https://tpc.googlesyndication.com https://*.adtrafficquality.google https://www.google.com; frame-src https://pagead2.googlesyndication.com https://googleads.g.doubleclick.net https://tpc.googlesyndication.com https://*.adtrafficquality.google https://www.google.com; form-action 'self'"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="theme-color" content="#ffffff">
<title>{e(title)} | 환율 신호등</title><meta name="description" content="{e(description)}">
<link rel="canonical" href="{e(canonical)}"><meta property="og:url" content="{e(canonical)}">
<meta property="og:type" content="website"><meta property="og:locale" content="ko_KR"><meta property="og:site_name" content="환율 신호등">
<meta property="og:title" content="{e(title)}"><meta property="og:description" content="{e(description)}">
<meta property="og:image" content="{SITE_URL}/assets/og.png"><meta property="og:image:width" content="1200"><meta property="og:image:height" content="630">
<meta property="og:image:type" content="image/png"><meta property="og:image:alt" content="환율 신호등: 달러, 엔화, 유로, 위안화, 파운드를 오늘 환율로 원화 계산">
<meta name="twitter:card" content="summary_large_image"><meta name="twitter:title" content="{e(title)}"><meta name="twitter:description" content="{e(description)}">
<meta name="twitter:image" content="{SITE_URL}/assets/og.png">
{'<meta name="robots" content="noindex,follow">' if noindex else ''}
<link rel="icon" type="image/svg+xml" href="/assets/favicon.svg">
<link rel="preconnect" href="https://cdn.jsdelivr.net" crossorigin><link rel="stylesheet" href="https://cdn.jsdelivr.net/gh/orioncactus/pretendard@v1.3.9/dist/web/variable/pretendardvariable-dynamic-subset.min.css">
<link rel="stylesheet" href="/assets/site.css"><script src="/assets/site.js" defer></script>
<script async src="https://pagead2.googlesyndication.com/pagead/js/adsbygoogle.js?client={CLIENT}" crossorigin="anonymous"></script>
<script defer src="https://ditoaxis.com/m.js"></script>
{structured_data(title, path, description)}
</head><body><a class="skip" href="#main">본문으로 이동</a><nav class="dx-bar" aria-label="디토엑시스"><div class="dx-bar__in"><a class="dx-bar__home" href="https://ditoaxis.com/" aria-label="ditoaxis 디토엑시스 홈"><svg viewBox="0 0 215 44" fill="currentColor" fill-rule="evenodd" aria-hidden="true" focusable="false"><path d="M23 1h10v42h-9.6v-3.8Q20 44 13.8 44C5.6 44 0 37.3 0 27.7 0 18.2 5.6 11.5 13.8 11.5Q20 11.5 23 16ZM16.6 20c-4.1 0-6.7 3.2-6.7 7.7s2.6 7.8 6.7 7.8c4 0 6.8-3.3 6.8-7.8S20.6 20 16.6 20Z"/><circle cx="42" cy="5.5" r="5.5"/><path d="M37 13h10v30H37zM53.5 5.5l10-3.5v10.5H71v7.8h-7.5v11.1c0 3 1.6 4.1 4.5 4.1l3-.3V43q-2.4.8-6.3.8-11.2 0-11.2-11.2V20.3H49v-7.8h4.5Z"/><path d="M88.6 11.5c9.8 0 16.6 6.8 16.6 16.2S98.4 44 88.6 44 72 37.1 72 27.7s6.8-16.2 16.6-16.2ZM88.6 19.7c-4 0-6.7 3.3-6.7 8s2.7 8.1 6.7 8.1 6.7-3.4 6.7-8.1-2.7-8-6.7-8Z"/><path d="M130 16v-3.5h9.6V43H130v-3.8q-3.4 4.8-9.6 4.8c-8.2 0-13.8-6.7-13.8-16.3s5.6-16.2 13.8-16.2q6.2 0 9.6 4.5Zm-6.8 4c-4.1 0-6.7 3.2-6.7 7.7s2.6 7.8 6.7 7.8c4 0 6.8-3.3 6.8-7.8s-2.8-7.7-6.8-7.7Z"/><path d="M141.8 12.5h11.3l5 8.6 5.2-8.6h10.9L164 27.3 174.7 43h-11.4l-5.5-9.3-5.6 9.3h-11l10.7-15.5Z"/><circle cx="181" cy="5.5" r="5.5"/><path d="M176 13h10v30h-10zM214.5 21.5h-9.1c-.3-2.2-2-3.3-4.6-3.3-2.3 0-3.8 1-3.8 2.5 0 4.8 18 1.1 18 12.8 0 6.6-5.7 10.5-13.8 10.5-8.4 0-13.5-4-13.9-10.5h9.3c.4 2.4 2.1 3.6 5 3.6 2.6 0 4.2-1 4.2-2.6 0-4.8-18-1.1-18-12.9 0-6.1 5.3-10.1 13.2-10.1 8 0 13 3.8 13.5 10Z"/></svg></a><details class="dx-more"><summary>디토엑시스 다른 서비스<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false"><path d="m6 9 6 6 6-6"/></svg></summary><div class="dx-more__panel"><p class="dx-more__title" id="dx-more-title">디토엑시스가 만든 서비스</p><ul class="dx-more__list" aria-labelledby="dx-more-title"><li><a href="https://dito.ditoaxis.com/"><span class="dx-more__name">Dito</span><span class="dx-more__desc">살 물건 비교, 할인, 장바구니 시세를 한곳에서 봐요</span></a></li><li><a href="https://exit.ditoaxis.com/"><span class="dx-more__name">퇴사 정산서</span><span class="dx-more__desc">퇴직금과 남은 연차수당을 미리 계산해요</span></a></li><li><a href="https://fx.ditoaxis.com/" aria-current="page"><span class="dx-more__name">환율 신호등</span><span class="dx-more__desc">오늘 환율을 보고 원화로 바로 계산해요</span></a></li><li><a href="https://kospi.ditoaxis.com/"><span class="dx-more__name">밤사이 코스피</span><span class="dx-more__desc">어젯밤 미국 증시와 오늘 코스피를 나란히 봐요</span></a></li><li><a href="https://donbti.ditoaxis.com/"><span class="dx-more__name">지갑사주</span><span class="dx-more__desc">12문항으로 내 소비 유형을 알아봐요</span></a></li><li><a href="https://menu.ditoaxis.com/"><span class="dx-more__name">랜덤식탁</span><span class="dx-more__desc">오늘 먹을 메뉴를 골라 드려요</span></a></li><li><a href="https://giun.ditoaxis.com/"><span class="dx-more__name">오행 기운</span><span class="dx-more__desc">다섯 가지 기운을 만지며 잠깐 쉬어 가요</span></a></li></ul><a class="dx-more__all" href="https://ditoaxis.com/#products">디토엑시스 홈에서 전체 보기</a></div></details></div></nav><div class="wrap">
<header><a class="brand" href="/">환율 신호등<span>오늘 환율과 원화 계산</span></a><a href="/about/">집계 기준</a></header>
{tabs}<main id="main" tabindex="-1">{body}{ad}</main>
<footer><p>ECB 참고 환율이에요. 하루 한 번 발표되고, 은행 환율이나 실시간 시세와 달라요.</p>
<p>출처는 <a href="https://frankfurter.dev/">Frankfurter</a>와 <a href="{ECB_URL}">ECB</a>예요. 원화 환산과 통계는 가공 정보예요.</p>
<nav aria-label="사이트 안내"><a href="/about/">집계 기준과 재사용 조건</a><a href="/privacy/">개인정보처리방침</a></nav><div class="dx-footer dx-footer--flush"><div class="dx-footer__in"><a class="dx-footer__brand" href="https://ditoaxis.com/" aria-label="ditoaxis 디토엑시스 홈"><svg viewBox="0 0 215 44" fill="currentColor" fill-rule="evenodd" aria-hidden="true" focusable="false"><path d="M23 1h10v42h-9.6v-3.8Q20 44 13.8 44C5.6 44 0 37.3 0 27.7 0 18.2 5.6 11.5 13.8 11.5Q20 11.5 23 16ZM16.6 20c-4.1 0-6.7 3.2-6.7 7.7s2.6 7.8 6.7 7.8c4 0 6.8-3.3 6.8-7.8S20.6 20 16.6 20Z"/><circle cx="42" cy="5.5" r="5.5"/><path d="M37 13h10v30H37zM53.5 5.5l10-3.5v10.5H71v7.8h-7.5v11.1c0 3 1.6 4.1 4.5 4.1l3-.3V43q-2.4.8-6.3.8-11.2 0-11.2-11.2V20.3H49v-7.8h4.5Z"/><path d="M88.6 11.5c9.8 0 16.6 6.8 16.6 16.2S98.4 44 88.6 44 72 37.1 72 27.7s6.8-16.2 16.6-16.2ZM88.6 19.7c-4 0-6.7 3.3-6.7 8s2.7 8.1 6.7 8.1 6.7-3.4 6.7-8.1-2.7-8-6.7-8Z"/><path d="M130 16v-3.5h9.6V43H130v-3.8q-3.4 4.8-9.6 4.8c-8.2 0-13.8-6.7-13.8-16.3s5.6-16.2 13.8-16.2q6.2 0 9.6 4.5Zm-6.8 4c-4.1 0-6.7 3.2-6.7 7.7s2.6 7.8 6.7 7.8c4 0 6.8-3.3 6.8-7.8s-2.8-7.7-6.8-7.7Z"/><path d="M141.8 12.5h11.3l5 8.6 5.2-8.6h10.9L164 27.3 174.7 43h-11.4l-5.5-9.3-5.6 9.3h-11l10.7-15.5Z"/><circle cx="181" cy="5.5" r="5.5"/><path d="M176 13h10v30h-10zM214.5 21.5h-9.1c-.3-2.2-2-3.3-4.6-3.3-2.3 0-3.8 1-3.8 2.5 0 4.8 18 1.1 18 12.8 0 6.6-5.7 10.5-13.8 10.5-8.4 0-13.5-4-13.9-10.5h9.3c.4 2.4 2.1 3.6 5 3.6 2.6 0 4.2-1 4.2-2.6 0-4.8-18-1.1-18-12.9 0-6.1 5.3-10.1 13.2-10.1 8 0 13 3.8 13.5 10Z"/></svg></a><ul class="dx-footer__op" aria-label="운영 정보"><li>디토엑시스</li><li>대표 모준승</li><li>사업자 221-22-95805</li><li><a href="mailto:help.ditoaxis@gmail.com">문의 help.ditoaxis@gmail.com</a></li></ul><ul class="dx-footer__links"><li><a href="/privacy/">개인정보처리방침</a></li><li><a href="https://www.ftc.go.kr/www/selectBizCommList.do?key=254">사업자정보 확인</a></li><li><a href="https://ditoaxis.com/#products">디토엑시스 다른 서비스</a></li></ul><p class="dx-footer__copy">© 2026 디토엑시스</p></div></div></footer></div><script>document.addEventListener('click',e=>{{document.querySelectorAll('.dx-more[open]').forEach(d=>{{if(!d.contains(e.target))d.open=false}})}});document.addEventListener('keydown',e=>{{if(e.key!=='Escape')return;const d=document.querySelector('.dx-more[open]');if(d){{d.open=false;d.querySelector('summary').focus()}}}});</script></body></html>'''


def compare_dates_line(history: dict, latest) -> str:
    """One line under the table instead of a date in every cell."""
    for c in CURRENCIES:
        points = series(history, c)
        if points and points[-1][0] == latest:
            parts = []
            for period, label in [("day", "전 기준일"), ("week", "1주 전"), ("year", "1년 전")]:
                found = comparison(points, period)
                if found:
                    day = iso(found["date"])
                    text = f"{day.month}월 {day.day}일" if day.year == iso(latest).year else f"{day.year}년 {day.month}월 {day.day}일"
                    parts.append(f'{label} <time datetime="{found["date"]}">{text}</time>')
            return ('<p class="muted compare-dates">비교 날짜: ' + ' · '.join(parts) + '</p>') if parts else ''
    return ''


def overview(history):
    latest = max(history["rates"], default=None)
    records = {c: series(history, c) for c in CURRENCIES}
    signals = {c: year_signal(points) for c, points in records.items() if points and points[-1][0] == latest}
    return latest, records, signals


def gap_amount(signal):
    if not signal or signal["state"] == "flat":
        return ""
    gap = abs(signal["latest"] - signal["average"])
    return f"{round(gap):,}" if gap >= 1 else number(max(gap, Fraction(1, 100)))


def currency_tabs(path, featured=None, signals=None):
    links = []
    for code, (_, _, unit) in CURRENCIES.items():
        target = code.lower() + "/"
        state = ' aria-current="page"' if path.startswith(target) else ' data-featured' if code == featured else ''
        if signals and (amount := gap_amount(signals.get(code))):
            state += f' data-gap="{amount}"'
        links.append(f'<a href="/{target}"{state}>{code}<span>{unit}</span></a>')
    return '<nav class="currencies" aria-label="통화 선택">' + ''.join(links) + '</nav>'


def coin(currency):
    symbol = {"USD": "$", "JPY": "¥", "EUR": "€", "CNY": "元", "GBP": "£", None: "₩"}[currency]
    return f'''<svg class="coin" viewBox="0 0 270 270" aria-hidden="true" focusable="false">
<defs><linearGradient id="fx-rim" x2="1" y2="1"><stop stop-color="#ffe9a3"/><stop offset=".5" stop-color="#f7bf3c"/><stop offset="1" stop-color="#d98c16"/></linearGradient>
<linearGradient id="fx-face" x1="1" y1="1" x2="0" y2="0"><stop stop-color="#ffe08a"/><stop offset="1" stop-color="#e9a52a"/></linearGradient></defs>
<circle cx="141" cy="141" r="122" fill="#b86f0c"/><circle cx="132" cy="134" r="122" fill="url(#fx-rim)"/>
<circle cx="132" cy="134" r="98" fill="url(#fx-face)" stroke="#c47d12" stroke-width="3"/>
<text x="132" y="184" text-anchor="middle" font-size="142" font-weight="800" fill="#653600">{symbol}</text>
<path d="M52 92a92 92 0 0 1 58-50" stroke="#fff" stroke-opacity=".75" stroke-width="10" stroke-linecap="round" fill="none"/></svg>'''


def rate_scene(currency, points, signals, latest, *, home=False):
    signal = signals.get(currency)
    name, multiplier, unit = CURRENCIES[currency] if currency else ("원화", "", "")
    title = f"{name} 환율"
    tone = "waiting"
    message = "자료 대기"
    quote = "첫 관측 자료를 기다리고 있어요."
    stamp = ""
    wide = False
    if points:
        day, rate = points[-1]
        wide = len(number(rate)) > 10
        title = f'{multiplier}{unit} 환율'
        # The published detail rate is protected verbatim by rebuild_ui.
        tag = "spot" if home else "rate"
        price = (f'<p class="{tag}">{number(rate)}<span>원</span></p>'
                 f'<time datetime="{day}">{ko_day(day)} 기준</time>')
        message = price
        quote = "최신 자료가 없어요." if day != latest else "1년 평균을 낼 자료가 부족해요."
    if signal:
        state = signal["state"]
        title = f'{multiplier}{unit}, 1년 평균'
        quote = 'ECB 참고 환율' + price
        amount = gap_amount(signal)
        wide = wide or len(amount) > 6
        if not amount:
            tone, title, message = "near", title + "과", "비슷해요"
        else:
            tone, suffix = ("cheap", "싸요") if state == "down" else ("dear", "비싸요")
            if abs(signal["latest"] - signal["average"]) < Fraction(1, 100):
                suffix = "미만 " + suffix
            title += "보다"
            message = f'<span class="gap-number">{amount}</span><span>원 {suffix}</span>'
        stamp = '<span class="lamps" aria-hidden="true"><i></i><i></i><i></i></span>' + SIGNAL_TEXT[state]
    heading = f'<span class="dx-sr">{name} 환율 </span>' if signal else ''
    size = " data-wide" if wide else ""
    classes = "scene" if home else "scene currency-overview"
    tabs = currency_tabs("" if home else currency.lower() + "/", currency, signals)
    return (f'<div class="{classes}" data-tone="{tone}"{size}>'
            f'<div class="verdict"><h1>{heading}{title}</h1><div class="gap">{message}</div></div>'
            f'<div class="quote">{quote}</div>{coin(currency)}'
            f'<div class="stamp">{stamp}</div></div>{tabs}')


def home(history: dict, snapshot=None) -> str:
    latest, records, signals = snapshot or overview(history)
    featured = max(signals, key=lambda c: abs(signals[c]["percent"]) if signals[c] else -1, default=None)
    if featured is None:
        featured = max((c for c in records if records[c]), key=lambda c: records[c][-1][0], default=None)
    body = rate_scene(featured, records.get(featured), signals, latest, home=True)
    if latest:
        body += '<div class="fx-top">' + converter(history, "USD")
        body += f'<section class="today" aria-labelledby="today-title"><h2 id="today-title">오늘 환율</h2><p class="muted">기준일 <strong>{ko_day(latest)}</strong>, ECB 참고 환율이에요. 은행 환율이나 실시간 시세와 달라요.</p>'
        body += '<table class="comparison"><caption class="dx-sr">통화별 원화 환율과 변화</caption><thead><tr><th scope="col">통화</th><th scope="col">원화 환율</th><th scope="col">전 기준일보다</th><th scope="col">1주 전보다</th><th scope="col">1년 전보다</th></tr></thead>'
        for c, (name, multiplier, unit) in CURRENCIES.items():
            points = records[c]
            has_current = c in signals
            cells = ''.join(f'<td data-label="{label}">{delta_cell(comparison(points, period) if has_current else None)}</td>' for period, label in [('day', '전 기준일보다'), ('week', '1주 전보다'), ('year', '1년 전보다')])
            value = number(points[-1][1]) + '원' if has_current else '자료 대기'
            signal = signal_cell(signals.get(c))
            body += f'<tbody class="currency-group"><tr class="currency-row"><th scope="row"><a href="/{c.lower()}/"><span class="code">{c}</span>{name}</a><small>{multiplier}{unit} 기준</small></th><td data-label="원화 환율"><strong>{value}</strong></td>{cells}</tr>'
            if signal:
                body += f'<tr class="signal-row"><td colspan="5">{signal}</td></tr>'
            body += '</tbody>'
        body += '</table>' + compare_dates_line(history, latest)
        body += '<p class="muted">신호등은 오늘 환율을 최근 1년 관측 평균과 비교한 거예요. 환전을 권하는 뜻은 아니에요. 자료가 없는 날은 값을 채우지 않아요. 비교 방법은 <a href="/about/">집계 기준</a>에 있어요.</p></section>'
    body += '<section class="recent-months"><h2>월별 환율 찾아보기</h2><p>달을 누르면 평균과 최저, 최고 환율을 날짜별 기록과 함께 볼 수 있어요.</p><div class="archive-links">'
    for c, (name, _, _) in CURRENCIES.items():
        months = sorted({d[:7] for d, _ in records[c]}, reverse=True)[:3]
        body += f'<div><h3>{name}</h3>' + (''.join(f'<a href="/{c.lower()}/{m}/">{ko_month(m)}</a>' for m in months) or '<p class="muted">기록을 기다리고 있어요.</p>') + '</div>'
    return body + '</div></section>' + ('</div>' if latest else '')


def currency_page(history: dict, currency: str, snapshot=None) -> str:
    name, multiplier, unit = CURRENCIES[currency]
    latest, records, signals = snapshot or overview(history)
    points = records[currency]
    body = rate_scene(currency, points, signals, latest)
    body += '<div class="detail-grid">'
    if points:
        body += converter(history, currency)
    body += '<section class="trend"><h2>환율 흐름</h2>'
    body += '<div class="range-buttons" role="group" aria-label="그래프 기간" hidden>'
    body += ''.join(f'<button type="button" data-range="{days}" aria-pressed="{str(days == 365).lower()}">{label}</button>' for days, label in [(30, '1개월'), (90, '3개월'), (365, '1년'), (0, '전체')]) + '</div>'
    recent = [p for p in points if iso(p[0]) >= iso(points[-1][0]) - timedelta(days=364)] if points else []
    body += f'<div id="trend-chart">{chart(recent, name + " 원화 환율")}</div>'
    body += '<p class="muted" id="chart-summary" aria-live="polite">점은 실제 관측이에요. 빈 날짜는 선으로 잇지 않아요.</p>'
    body += signal_cell(signals.get(currency)) + '</section></div>'
    body += '<p class="muted">ECB 참고 환율이에요. 실제 환전 금액은 은행에서 확인해 주세요.</p>'
    if points:
        payload = json.dumps([[d, float(v)] for d, v in points], separators=(',', ':'))
        body += f'<script type="application/json" id="chart-data">{payload}</script>'
    body += f'<section><h2>최근 관측 기록</h2>{daily_table(points[-20:], f"{multiplier}{unit}")}</section>'
    body += '<section class="month-archive"><h2>월별 평균 환율</h2>'
    months = sorted({d[:7] for d, _ in points}, reverse=True)
    years = sorted({month[:4] for month in months}, reverse=True)
    for i, year in enumerate(years):
        year_months = [month for month in months if month.startswith(year)]
        body += f'<details class="archive-year"{" open" if i == 0 else ""}><summary><span>{year}년</span><span class="month-count">{len(year_months)}개월 기록</span></summary><a class="year-link" href="/{currency.lower()}/{year}/">{year}년 정리 보기</a><div class="month-links">'
        body += ''.join(f'<a href="/{currency.lower()}/{month}/">{ko_month(month)}</a>' for month in year_months)
        body += '</div></details>'
    if not months:
        body += '<p class="empty">관측 자료가 쌓이면 월별 기록을 볼 수 있어요.</p>'
    return body + '</section>'


def month_page(currency: str, month: str, points) -> str:
    name, multiplier, unit = CURRENCIES[currency]
    stats = monthly_stats(points)
    heading = f'{ko_month(month)} {name} 평균 환율'
    body = (f'<div class="heading"><a href="/{currency.lower()}/{month[:4]}/">← {int(month[:4])}년 {name} 환율 정리</a>'
            f'<h1>{heading}</h1><p>{multiplier}{unit} 기준, ECB 참고 환율</p></div>')
    body += f'<div class="stats"><div><span>평균</span><strong>{number(stats["average"])}원</strong></div>'
    for key, label in [('low', '최저'), ('high', '최고')]:
        day, value = stats[key]
        body += f'<div><span>{label}</span><strong>{number(value)}원</strong><small>{ko_day(day)}</small></div>'
    body += f'</div><p>{stats["count"]}개 관측, 수집 범위 {ko_day(points[0][0])}~{ko_day(points[-1][0])}</p>'
    body += '<p class="muted">이 달에 수집한 관측값만 집계했어요. 월말 이전이거나 자료가 추가되면 통계가 달라질 수 있어요.</p>'
    body += f'<section><h2>이 달의 흐름</h2>{chart(points, heading)}</section><section><h2>날짜별 환율</h2>{daily_table(points, f"{multiplier}{unit}")}</section>'
    return body


def change_text(new: Fraction, old: Fraction) -> str:
    delta = new - old
    if number(delta) == "0.00":
        return "거의 같았어요"
    word = "높았어요" if delta > 0 else "낮았어요"
    return f'{number(abs(delta))}원({number(abs(new / old - 1) * 100)}%) {word}'


def year_page(currency: str, year: str, points, previous) -> str:
    """연도 요약: 월별 페이지 12개를 한 번에 읽을 수 있게 비교 문장과 월별 표로 묶어요."""
    name, multiplier, unit = CURRENCIES[currency]
    stats = monthly_stats(points)
    months = sorted({d[:7] for d, _ in points})
    monthly = {m: monthly_stats([p for p in points if p[0].startswith(m)]) for m in months}
    lines = []
    if previous:
        lines.append(f'{year}년 평균은 {int(year) - 1}년 평균 {number(monthly_stats(previous)["average"])}원보다 '
                     + change_text(stats["average"], monthly_stats(previous)["average"]) + '.')
    first, last = points[0], points[-1]
    move = (last[1] / first[1] - 1) * 100
    lines.append(f'첫 관측 {ko_day(first[0])} {number(first[1])}원에서 마지막 관측 {ko_day(last[0])} {number(last[1])}원으로 '
                 + (f'{number(abs(move))}% {"올랐어요" if move > 0 else "내렸어요"}.' if number(move) != "0.00" else '거의 그대로였어요.'))
    if len(months) > 1:
        top = max(months, key=lambda m: monthly[m]["average"])
        bottom = min(months, key=lambda m: monthly[m]["average"])
        lines.append(f'월평균이 가장 높았던 달은 {int(top[5:])}월({number(monthly[top]["average"])}원), '
                     f'가장 낮았던 달은 {int(bottom[5:])}월({number(monthly[bottom]["average"])}원)이에요.')
        steps = [(months[i], monthly[months[i]]["average"] / monthly[months[i - 1]]["average"] - 1) for i in range(1, len(months))]
        month, step = max(steps, key=lambda s: abs(s[1]))
        lines.append(f'전달보다 월평균이 가장 크게 움직인 달은 {int(month[5:])}월로, '
                     f'{number(abs(step) * 100)}% {"올랐어요" if step > 0 else "내렸어요"}.')
    spread = (stats["high"][1] / stats["low"][1] - 1) * 100
    lines.append(f'한 해 최저와 최고의 차이는 {number(stats["high"][1] - stats["low"][1])}원({number(spread)}%)이에요.')
    heading = f'{year}년 {name} 환율 정리'
    body = (f'<div class="heading"><a href="/{currency.lower()}/">← {name} 환율 전체 보기</a><h1>{heading}</h1>'
            f'<p>{multiplier}{unit} 기준, ECB 참고 환율</p></div>')
    body += f'<div class="stats"><div><span>연평균</span><strong>{number(stats["average"])}원</strong></div>'
    for key, label in [('low', '최저'), ('high', '최고')]:
        day, value = stats[key]
        body += f'<div><span>{label}</span><strong>{number(value)}원</strong><small>{ko_day(day)}</small></div>'
    body += f'</div><p>{stats["count"]}개 관측, 수집 범위 {ko_day(first[0])}~{ko_day(last[0])}</p>'
    if len(months) < 12:
        body += '<p class="muted">아직 한 해가 끝나지 않았거나 자료가 빠진 달이 있어요. 관측이 추가되면 숫자가 달라질 수 있어요.</p>'
    body += '<section class="year-summary"><h2>한눈에 보기</h2>' + ''.join('<p>' + re.sub(r'[\d,.]+(?:원|%)', lambda m: f'<span class="num">{m.group()}</span>', line) + '</p>' for line in lines) + '</section>'
    body += f'<section><h2>한 해 흐름</h2>{chart(points, heading)}</section>'
    rows, before = '', None
    for m in months:
        st = monthly[m]
        delta = delta_cell(None if before is None else {"delta": st["average"] - before, "percent": (st["average"] / before - 1) * 100})
        rows += (f'<tr><th scope="row"><a href="/{currency.lower()}/{m}/">{int(m[5:])}월</a></th><td>{number(st["average"])}원</td>'
                 f'<td>{number(st["low"][1])}원</td><td>{number(st["high"][1])}원</td><td>{delta}</td></tr>')
        before = st["average"]
    body += ('<section><h2>월별 평균</h2><table class="year-table"><caption class="dx-sr">' + e(heading) + ' 월별 평균·최저·최고</caption>'
             '<thead><tr><th scope="col">월</th><th scope="col">평균</th><th scope="col">최저</th><th scope="col">최고</th>'
             f'<th scope="col">전달보다</th></tr></thead><tbody>{rows}</tbody></table>'
             '<p class="muted">월을 누르면 그달의 최저·최고와 날짜별 환율을 볼 수 있어요. 이유나 전망은 담지 않고 관측값만 비교했어요.</p></section>')
    return body


def build(history: dict, output: Path, slot="") -> int:
    history = validate_history(history)
    if slot and not re.fullmatch(r"\d+", slot):
        raise ValueError("ADSENSE_SLOT must contain digits only")
    output.mkdir(parents=True, exist_ok=True)
    # Only clean generated currency pages. Never remove persisted data or the branch's .git.
    for currency in CURRENCIES:
        folder = output / currency.lower()
        if folder.exists():
            shutil.rmtree(folder)
    (output / "assets").mkdir(exist_ok=True)
    for filename in ("site.css", "site.js", "favicon.svg", "og.png"):
        shutil.copyfile(ROOT / "assets" / filename, output / "assets" / filename)
    # Root /favicon.ico for crawlers and browsers that ignore <link rel=icon> (same mark as assets/favicon.svg).
    shutil.copyfile(ROOT / "assets" / "favicon.ico", output / "favicon.ico")
    snapshot = overview(history)
    _, records, _ = snapshot
    pages = [("", "오늘 환율, 달러·엔화·유로를 원화로", home(history, snapshot), not history["rates"]),
             ("about/", "집계 기준과 출처", ABOUT, False), ("privacy/", "개인정보처리방침", PRIVACY, False)]
    for currency, (name, _, _) in CURRENCIES.items():
        points = records[currency]
        pages.append((currency.lower() + "/", name + " 환율, 추이와 원화 계산기", currency_page(history, currency, snapshot), not points))
        months = sorted({d[:7] for d, _ in points})
        for year in sorted({m[:4] for m in months}):
            yearly = [p for p in points if p[0].startswith(year)]
            previous = [p for p in points if p[0].startswith(str(int(year) - 1))]
            pages.append((f'{currency.lower()}/{year}/', f'{year}년 {name} 환율 정리', year_page(currency, year, yearly, previous), False))
        # Older months stay reachable but leave the index: near-identical number pages read as thin to Google.
        recent = set(months[-RECENT_MONTHS:])
        for month in months:
            monthly = [p for p in points if p[0].startswith(month)]
            pages.append((f'{currency.lower()}/{month}/', f'{ko_month(month)} {name} 평균 환율', month_page(currency, month, monthly), month not in recent))
    for path, title, body, noindex in pages:
        destination = output / path / "index.html"
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(shell(title, path, body, slot, noindex), encoding="utf-8")
    (output / "404.html").write_text(shell(
        "페이지를 찾을 수 없어요", "404.html",
        '<div class="heading"><p class="eyebrow">404</p><h1>페이지를 찾을 수 없어요</h1>'
        '<p>주소가 바뀌었거나 없는 페이지예요. 홈에서 통화별 환율을 찾아볼 수 있어요.</p>'
        '<p><a href="/">홈으로 돌아가기</a></p></div>', noindex=True), encoding="utf-8")
    urls = ''.join(f'<url><loc>{SITE_URL}/{path}</loc></url>\n' for path, _, _, noindex in pages if not noindex)
    (output / "sitemap.xml").write_text('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n' + urls + '</urlset>\n', encoding="utf-8")
    (output / "robots.txt").write_text(f'User-agent: *\nAllow: /\nSitemap: {SITE_URL}/sitemap.xml\n', encoding="utf-8")
    (output / "CNAME").write_text('fx.ditoaxis.com\n', encoding="utf-8")
    (output / ".nojekyll").write_text('', encoding="utf-8")
    # Remove the previous generated subdomain file on rebuild, too.
    (output / "ads.txt").unlink(missing_ok=True)
    return len(pages) + 1


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    update = sub.add_parser("update", help="Fetch ECB observations (bootstrap from 2015 if empty)")
    update.add_argument("--history", type=Path, default=Path("site/data/history.json"))
    update.add_argument("--backfill", action="store_true", help="Re-fetch from 2015, merging with stored records")
    render = sub.add_parser("build", help="Build static pages without network access")
    render.add_argument("--history", type=Path, default=Path("site/data/history.json"))
    render.add_argument("--output", type=Path, default=Path("site"))
    args = parser.parse_args(argv)
    try:
        if args.command == "update":
            print(json.dumps(update_history(args.history, backfill=args.backfill), sort_keys=True))
        else:
            count = build(load_history(args.history), args.output, os.environ.get("ADSENSE_SLOT", "").strip())
            print(f"Built {count} pages in {args.output}")
    except (ValueError, OSError, ArithmeticError) as exc:
        print(f"fx-web: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
