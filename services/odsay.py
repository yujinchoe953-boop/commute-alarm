"""ODsay LAB 대중교통 길찾기 API → '경로 자동 만들기'.

출발역·도착역만 고르면
  - 어떤 노선을 타고, 어디서 환승하는지
  - 구간별로 타는 시간(분), 환승 도보 시간
  - 지나가는 역 목록과 좌표(지도·노선도 표시용)
를 받아서, 이 서비스의 경로 형식(legs)으로 바꿔 준다.
사용자는 '방향 찾기'나 '탑승 시간'을 직접 입력할 필요가 없다.

  역 검색: https://api.odsay.com/v1/api/searchStation?apiKey=..&stationName=수원&stationClass=2
  길찾기:  https://api.odsay.com/v1/api/searchPubTransPathT?apiKey=..&SX=..&SY=..&EX=..&EY=..&SearchPathType=1
  - SearchPathType=1 → 지하철(경전철 포함)만 쓰는 경로
  - 키는 ODsay LAB에서 발급, 서버 IP 등록 필요. 하루 호출 수 제한이 있어서 결과를 SQLite에 캐시한다.
"""
import json
import re
import time

import requests

import config
from db import connect
from services import subway
from services.common import today

BASE = "https://api.odsay.com/v1/api/"
CACHE_STATION = 30 * 86400   # 역 검색 결과는 거의 안 바뀜
CACHE_PATH = 7 * 86400       # 길찾기 결과도 시간표가 바뀌기 전까지 같음


class OdsayUnavailable(Exception):
    pass


# ── 호출 + 캐시 ───────────────────────────────────────────────────
def _calls_key():
    return "odsay-" + today()


def calls_today() -> int:
    con = connect()
    row = con.execute("SELECT n FROM api_calls WHERE day=?", (_calls_key(),)).fetchone()
    con.close()
    return row["n"] if row else 0


def _call(endpoint: str, params: dict, ttl: int) -> dict:
    key = endpoint + "?" + json.dumps(params, sort_keys=True, ensure_ascii=False)
    con = connect()
    try:
        hit = con.execute("SELECT ts, body FROM odsay_cache WHERE k=?", (key,)).fetchone()
        if hit and time.time() - hit["ts"] < ttl:
            return json.loads(hit["body"])
        if calls_today() >= config.ODSAY_DAILY_LIMIT:
            raise OdsayUnavailable("오늘 길찾기 API 호출 한도(하루 30건)를 다 썼어요. 내일 다시 하거나 아래에서 직접 입력해 주세요")
        con.execute("INSERT INTO api_calls(day, n) VALUES (?, 1) ON CONFLICT(day) DO UPDATE SET n = n + 1",
                    (_calls_key(),))
        con.commit()
        try:
            data = requests.get(BASE + endpoint, params={"apiKey": config.ODSAY_KEY, **params}, timeout=8).json()
        except (requests.RequestException, ValueError) as e:
            raise OdsayUnavailable(f"길찾기 서버 응답 없음 ({type(e).__name__})")
        err = data.get("error")
        if err:
            # 형식이 두 가지: {"error": {"code":..,"msg":..}} 또는 {"error": [{"code":..,"message":..}]}
            e = err[0] if isinstance(err, list) else err
            msg = e.get("msg") or e.get("message") or ""
            if str(e.get("code")) in ("-98", "-99", "3", "4", "5", "6"):  # 결과 없음 / 너무 가까움 등
                data = {"result": {}}
            else:
                raise OdsayUnavailable(f"길찾기 오류 {e.get('code', '')} {msg}".strip())
        con.execute("INSERT OR REPLACE INTO odsay_cache VALUES (?,?,?)",
                    (key, time.time(), json.dumps(data, ensure_ascii=False)))
        con.commit()
        return data
    finally:
        con.close()


# ── 노선 이름 정리 ────────────────────────────────────────────────
# ODsay 노선 이름 → 서울 실시간 API 노선 ID (긴 이름부터 비교)
LANE_TO_SEOUL = [
    ("수인분당", "1075"), ("수인.분당", "1075"), ("분당선", "1075"), ("신분당", "1077"),
    ("경의중앙", "1063"), ("경의선", "1063"), ("중앙선", "1063"), ("공항철도", "1065"), ("경춘", "1067"),
    ("경강", "1081"), ("우이신설", "1092"), ("서해", "1093"), ("신림", "1094"), ("GTX-A", "1032"),
    ("인천", None), ("에버라인", None), ("의정부", None), ("김포", None),  # 서울 실시간 API 미지원
] + [(f"{n}호선", f"100{n}") for n in range(1, 10)]


def seoul_line_id(lane_name: str):
    name = lane_name.replace(" ", "")
    for kw, lid in LANE_TO_SEOUL:
        if kw.replace(" ", "") in name:
            return lid
    return None


def short_lane(lane_name: str) -> str:
    n = re.sub(r"^(수도권|서울|인천|부산|대구|광주|대전)\s*", "", lane_name or "").strip()
    n = n.replace("용인", "").replace("수인.분당선", "수인분당선")
    return n or lane_name


def station_name(n: str) -> str:
    return (n or "").strip().removesuffix("역")


def _r(v):
    try:
        return round(float(v), 5)
    except (TypeError, ValueError):
        return None


# ── 공개 함수 ────────────────────────────────────────────────────
JAMO = re.compile(r"[ㄱ-ㅎㅏ-ㅣ]")


def _remember(stations: list[dict]):
    """받아 온 역을 저장해 두고, 다음 자동완성부터는 호출 없이 쓴다."""
    con = connect()
    con.executemany("INSERT OR REPLACE INTO odsay_station VALUES (?,?,?,?,?,?)",
                    [(s["name"], s["line"], s["line_id"], s["x"], s["y"], s.get("city", ""))
                     for s in stations if s.get("name") and s.get("x") is not None])
    con.commit()
    con.close()


def _local(q: str) -> list[dict]:
    con = connect()
    rows = con.execute("SELECT * FROM odsay_station WHERE name LIKE ? ORDER BY name = ? DESC, length(name), name LIMIT 12",
                       (q + "%", q)).fetchall()
    con.close()
    return [dict(r) for r in rows]


def search_station(q: str) -> list[dict]:
    q = station_name(q)[:20]
    if not q or JAMO.search(q):  # 한글 조합 중(ㄱ, 가ㄴ …)에는 호출하지 않음
        return []
    if config.DEMO_ODSAY:
        return [s for s in _DEMO_STATIONS if q in s["name"]][:8]
    hit = _local(q) or (_remember(_DEMO_STATIONS) or _local(q))  # 처음엔 기본 역 몇 개를 넣어 둠
    if hit:  # 예전에 받아 둔 역 → API 호출 0번
        return hit
    rows = (_call("searchStation", {"stationName": q, "stationClass": 2}, CACHE_STATION)
            .get("result", {}).get("station", []))
    out, seen = [], set()
    for s in rows:
        name, lane = station_name(s.get("stationName")), s.get("laneName", "")
        k = (name, lane)
        if k in seen or _r(s.get("x")) is None:
            continue
        seen.add(k)
        out.append({"name": name, "line": short_lane(lane), "line_id": seoul_line_id(lane),
                    "x": _r(s.get("x")), "y": _r(s.get("y")), "city": s.get("laneCity", "")})
    _remember(out)
    return out[:12]


def _headway_for(lane: str) -> int:
    for kw, hw in config.FIXED_HEADWAY.items():
        if kw in lane:
            return hw
    return config.FIXED_HEADWAY_DEFAULT


def _convert(path: dict) -> dict | None:
    """ODsay 경로 1개 → {summary, route(legs)}."""
    info = path.get("info", {})
    legs, pending_walk, first_walk = [], 0, 0
    for sp in path.get("subPath", []):
        t = sp.get("trafficType")
        if t == 3:  # 도보
            if legs:
                pending_walk += sp.get("sectionTime", 0) or 0
            else:
                first_walk += sp.get("sectionTime", 0) or 0
            continue
        if t != 1:  # 버스가 섞인 경로는 쓰지 않음 (지하철 전용 검색)
            return None
        if legs:
            legs[-1]["walk_after"] = max(1, pending_walk or 2)  # 환승 도보 (0으로 나오면 최소 2분)
        pending_walk = 0
        lane = (sp.get("lane") or [{}])[0]
        lane_name = lane.get("name", "")
        stops = (sp.get("passStopList") or {}).get("stations", [])
        geo = [[_r(s.get("y")), _r(s.get("x")), station_name(s.get("stationName"))[:20]]
               for s in stops if _r(s.get("x")) is not None][:80]
        nxt = station_name(stops[1].get("stationName")) if len(stops) > 1 else ""
        board, alight = station_name(sp.get("startName")), station_name(sp.get("endName"))
        ride = max(1, int(sp.get("sectionTime") or 1))
        lid = seoul_line_id(lane_name)
        common = {"station": board, "alight": alight, "ride": ride, "walk_after": 0, "geo": geo,
                  "line_name": short_lane(lane_name)}
        if lid:
            way = sp.get("wayCode")
            updn = ("내선" if way == 1 else "외선") if lid == "1002" else ("상행" if way == 1 else "하행")
            legs.append({"type": "subway", "line_id": lid, "updn": updn, "next": nxt,
                         "dir_label": f"{subway.LINE_NAMES.get(lid, lid)} {nxt}방면" if nxt else "",
                         "no_express": True, **common})
        else:
            legs.append({"type": "fixed", "name": short_lane(lane_name), "headway": _headway_for(lane_name),
                         **common})
    if not legs:
        return None
    transfers = len(legs) - 1
    return {
        "summary": {"total_min": int(info.get("totalTime") or 0), "transfers": transfers,
                    "lines": [l.get("line_name") for l in legs],
                    "stations": sum(max(0, len(l["geo"]) - 1) for l in legs)},
        "route": {"name": f"{legs[0]['station']} → {legs[-1]['alight']}", "start_walk": 5,
                  "legs": legs, "target": ""},
    }


def find_routes(a: dict, b: dict, limit=3) -> list[dict]:
    """a, b = {"name", "x", "y"} (역 검색 결과). 지하철 경로 후보 최대 limit개."""
    try:
        sx, sy, ex, ey = (float(a["x"]), float(a["y"]), float(b["x"]), float(b["y"]))
    except (KeyError, TypeError, ValueError):
        raise OdsayUnavailable("출발역과 도착역을 검색 목록에서 골라 주세요")
    if config.DEMO_ODSAY:
        paths = _demo_paths(a, b)
    else:
        paths = (_call("searchPubTransPathT", {"SX": sx, "SY": sy, "EX": ex, "EY": ey, "SearchPathType": 1},
                       CACHE_PATH).get("result", {}).get("path", []))
    out, seen = [], set()
    for p in paths:
        c = _convert(p)
        if not c:
            continue
        sig = tuple((l["station"], l["alight"]) for l in c["route"]["legs"])
        if sig in seen:
            continue
        seen.add(sig)
        out.append(c)
        if len(out) >= limit:
            break
    if not config.DEMO_ODSAY:  # 지나가는 역도 저장 → 다음 검색은 호출 없이
        _remember([{"name": g[2], "line": short_lane(l.get("line_name", "")), "line_id": l.get("line_id"),
                    "x": g[1], "y": g[0]} for c in out for l in c["route"]["legs"] for g in l.get("geo", [])])
    return out


# ── 데모 데이터 (ODsay 키가 없을 때) ────────────────────────────────
_DEMO_STATIONS = [
    {"name": "동백", "line": "에버라인", "line_id": None, "x": 127.1527, "y": 37.2693, "city": "데모"},
    {"name": "기흥", "line": "수인분당선", "line_id": "1075", "x": 127.1159, "y": 37.2756, "city": "데모"},
    {"name": "수원", "line": "1호선", "line_id": "1001", "x": 127.0001, "y": 37.2660, "city": "데모"},
    {"name": "의왕", "line": "1호선", "line_id": "1001", "x": 126.9483, "y": 37.3207, "city": "데모"},
    {"name": "강남", "line": "2호선", "line_id": "1002", "x": 127.0276, "y": 37.4979, "city": "데모"},
]


def _demo_paths(a, b):
    def st(n, x, y):
        return {"stationName": n, "x": x, "y": y}
    return [{
        "info": {"totalTime": 52},
        "subPath": [
            {"trafficType": 1, "sectionTime": 12, "lane": [{"name": "용인에버라인"}], "startName": "동백",
             "endName": "기흥", "passStopList": {"stations": [st("동백", 127.1527, 37.2693), st("어정", 127.1433, 37.2744),
                                                              st("지석", 127.1265, 37.2701), st("기흥", 127.1159, 37.2756)]}},
            {"trafficType": 3, "sectionTime": 4},
            {"trafficType": 1, "sectionTime": 18, "wayCode": 2, "lane": [{"name": "수인.분당선"}], "startName": "기흥",
             "endName": "수원", "passStopList": {"stations": [st("기흥", 127.1159, 37.2756), st("상갈", 127.1088, 37.2617),
                                                              st("청명", 127.0790, 37.2597), st("영통", 127.0716, 37.2512),
                                                              st("망포", 127.0577, 37.2456), st("매탄권선", 127.0409, 37.2526),
                                                              st("수원시청", 127.0313, 37.2618), st("매교", 127.0153, 37.2654),
                                                              st("수원", 127.0001, 37.2660)]}},
            {"trafficType": 3, "sectionTime": 5},
            {"trafficType": 1, "sectionTime": 8, "wayCode": 1, "lane": [{"name": "수도권 1호선"}], "startName": "수원",
             "endName": "의왕", "passStopList": {"stations": [st("수원", 127.0001, 37.2660), st("화서", 126.9895, 37.2840),
                                                              st("성균관대", 126.9711, 37.3001), st("의왕", 126.9483, 37.3207)]}},
        ],
    }]
