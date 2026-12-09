from flask import Flask, jsonify, render_template, request

import config
import planner
import stats
from services import odsay, subway
from services.common import now

app = Flask(__name__)
app.json.ensure_ascii = False


def page(template, **kw):
    return render_template(template, demo=config.DEMO_SUBWAY, **kw)


@app.route("/")
def index():
    return page("index.html", presets=config.PRESETS)


@app.route("/build")
def build():
    return page("build.html", presets=config.PRESETS)


@app.route("/station")
def station_page():
    return page("station.html", favorites=config.FAVORITE_STATIONS, name=request.args.get("name", ""))


@app.route("/stats")
def stats_page():
    return page("stats.html")


# ── JSON API ─────────────────────────────────────────────────────
@app.post("/api/plan")
def api_plan():
    """브라우저에 저장된 사용자 경로를 받아 출발 시각을 계산."""
    try:
        return jsonify(planner.plan(request.get_json(silent=True) or {}))
    except ValueError as e:
        return jsonify(error=str(e)), 400


@app.route("/api/directions")
def api_directions():
    """경로 만들기: 승차역에서 탈 수 있는 노선·방향 목록."""
    name = request.args.get("station", "").strip()[:20]
    try:
        return jsonify(station=name.removesuffix("역"), directions=subway.directions(name))
    except subway.ApiUnavailable as e:
        return jsonify(error=str(e)), 502


@app.route("/api/search-station")
def api_search_station():
    """경로 자동 만들기: 역 이름 자동완성 (ODsay 역 검색)."""
    try:
        return jsonify(stations=odsay.search_station(request.args.get("q", "")), demo=config.DEMO_ODSAY)
    except odsay.OdsayUnavailable as e:
        return jsonify(error=str(e)), 502


@app.post("/api/auto-route")
def api_auto_route():
    """출발역·도착역 → 지하철 경로 후보 (노선, 환승, 구간별 탑승 시간, 역 좌표 자동 입력)."""
    body = request.get_json(silent=True) or {}
    try:
        return jsonify(candidates=odsay.find_routes(body.get("from") or {}, body.get("to") or {}),
                       demo=config.DEMO_ODSAY)
    except odsay.OdsayUnavailable as e:
        return jsonify(error=str(e)), 502


@app.route("/api/station")
def api_station():
    name = request.args.get("name", "").strip()[:20]
    try:
        rows = subway.fetch_arrivals(name)
    except subway.ApiUnavailable as e:
        return jsonify(error=str(e)), 502
    return jsonify(station=name.removesuffix("역"), arrivals=rows, demo=config.DEMO_SUBWAY,
                   generated_at=now().timestamp())


@app.route("/api/stats")
def api_stats():
    return jsonify(stats.analyze())


@app.route("/api/status")
def api_status():
    return jsonify(demo=config.DEMO_SUBWAY, calls_today=subway.calls_today(), daily_limit=config.DAILY_LIMIT,
                   odsay_demo=config.DEMO_ODSAY, odsay_calls_today=odsay.calls_today(),
                   odsay_daily_limit=config.ODSAY_DAILY_LIMIT)


@app.route("/health")
def health():
    return "ok"


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=True)
