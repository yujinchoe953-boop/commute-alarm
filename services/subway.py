"""서울 열린데이터광장 '서울시 지하철 실시간 도착정보' API.

요청: http://swopenapi.seoul.go.kr/api/subway/{KEY}/json/realtimeStationArrival/0/30/{역이름}
  - 역 이름은 '역' 없이 (예: 수원, 의왕, 강남)
  - 1~9호선, 수인분당선, 신분당선, 경의중앙선 등 수도권 노선 지원 (경전철 일부는 미지원)
  - ⚠ 하루 호출 1,000건 제한 → 모든 사용자가 같은 역 결과를 공유하는 캐시 + 호출 수 카운터로 관리
"""
import json
import re
import time
from datetime import datetime
from urllib.parse import quote

import requests

import config
from db import connect
from services.common import KST, now, today, grid_departures, line_headway

LINE_NAMES = {
    "1001": "1호선", "1002": "2호선", "1003": "3호선", "1004": "4호선", "1005": "5호선",
    "1006": "6호선", "1007": "7호선", "1008": "8호선", "1009": "9호선",
    "1061": "중앙선", "1063": "경의중앙선", "1065": "공항철도", "1067": "경춘선",
    "1075": "수인분당선", "1077": "신분당선", "1081": "경강선", "1092": "우이신설선",
    "1093": "서해선", "1094": "신림선", "1032": "GTX-A",
}

# arvlCd: 0 진입, 1 도착, 2 출발, 3 전역출발, 4 전역진입, 5 전역도착, 99 운행중
ARVL_CD_SECONDS = {"0": 30, "1": 0, "3": 90, "4": 150, "5": 120}


class ApiUnavailable(Exception):
    """호출 한도 소진, 네트워크 오류, 잘못된 역 이름 등."""


# ── 호출 한도 관리 ────────────────────────────────────────────────
def calls_today(con=None) -> int:
    own = con is None
    con = con or connect()
    row = con.execute("SELECT n FROM api_calls WHERE day=?", (today(),)).fetchone()
    if own:
        con.close()
    return row["n"] if row else 0


def _count_call(con):
    con.execute("INSERT INTO api_calls(day, n) VALUES (?, 1) "
                "ON CONFLICT(day) DO UPDATE SET n = n + 1", (today(),))
    con.commit()


def budget_left(con=None) -> int:
    return config.DAILY_LIMIT - config.DAILY_RESERVE - calls_today(con)


# ── 응답 해석 ─────────────────────────────────────────────────────
def estimate_seconds(row: dict) -> int | None:
    """도착까지 남은 초. barvlDt가 0인 노선(코레일 구간 등)이 많아서 안내 문구도 해석한다."""
    try:
        sec = int(row.get("barvlDt") or 0)
    except ValueError:
        sec = 0
    if sec > 0:
        return sec
    cd = str(row.get("arvlCd", ""))
    if cd == "2":
        return None  # 이미 출발
    msg = row.get("arvlMsg2", "") or ""
    m = re.search(r"(\d+)분\s*(\d+)초", msg)
    if m:
        return int(m.group(1)) * 60 + int(m.group(2))
    m = re.search(r"(\d+)분", msg)
    if m:
        return int(m.group(1)) * 60
    m = re.search(r"\[(\d+)\]번째", msg)
    if m:
        return int(m.group(1)) * 120  # 한 역당 약 2분으로 추정
    return ARVL_CD_SECONDS.get(cd)


def _normalize(row: dict, fetched_at: float) -> dict | None:
    sec = estimate_seconds(row)
    if sec is None:
        return None
    # 실제 남은 초(barvlDt)가 있으면, 데이터 생성 시각(recptnDt) 이후 흐른 시간만큼 보정
    try:
        if int(row.get("barvlDt") or 0) > 0:
            recv = datetime.strptime(row.get("recptnDt", ""), "%Y-%m-%d %H:%M:%S").replace(tzinfo=KST)
            sec = max(0, int(sec - max(0, min(120, fetched_at - recv.timestamp()))))
    except ValueError:
        pass
    line_id = str(row.get("subwayId", ""))
    return {
        "line_id": line_id,
        "line": LINE_NAMES.get(line_id, line_id),
        "updn": row.get("updnLine", ""),
        "heading": row.get("trainLineNm", ""),
        "dest": row.get("bstatnNm", ""),
        "train_no": row.get("btrainNo", ""),
        "kind": row.get("btrainSttus") or "일반",
        "seconds": sec,
        "arrive_at": fetched_at + sec,
        "arvl_cd": str(row.get("arvlCd", "")),
        "msg": row.get("arvlMsg2", ""),
        "at": row.get("arvlMsg3", ""),  # 열차가 지금 있는 역
    }


def _mock(station: str) -> list[dict]:
    """API 키가 없을 때 쓰는 가상 데이터."""
    t = now()
    rows = []
    for line_id in ("1001", "1075"):
        for updn in ("상행", "하행"):
            dest = "청량리" if updn == "상행" else ("신창" if line_id == "1001" else "인천")
            for dep in grid_departures(line_headway(line_id, t), station + updn + line_id, t, count=3):
                sec = int(dep.timestamp() - t.timestamp())
                rows.append({
                    "line_id": line_id, "line": LINE_NAMES[line_id], "updn": updn,
                    "heading": f"{dest}행 - 데모", "dest": dest,
                    "train_no": f"D{line_id[-2:]}{updn[0]}{int(dep.timestamp()) // 60 % 1000}",
                    "kind": "일반", "seconds": sec, "arrive_at": dep.timestamp(),
                    "arvl_cd": "99", "msg": f"{sec // 60}분 {sec % 60}초 후 (데모)",
                })
    return sorted(rows, key=lambda r: r["seconds"])


def _shift(rows: list[dict], fetched_at: float) -> list[dict]:
    """캐시된 결과를 현재 시각 기준으로 남은 초를 다시 계산."""
    t = time.time()
    out = []
    for r in rows:
        r = dict(r)
        r["seconds"] = int(r["arrive_at"] - t)
        if r["seconds"] >= -30:
            r["seconds"] = max(0, r["seconds"])
            out.append(r)
    return out


# ── 공개 함수 ────────────────────────────────────────────────────
def fetch_arrivals(station: str, max_age: int | None = None) -> list[dict]:
    """역의 모든 노선/방향 도착 예정 열차 (가까운 순).
    max_age초 이내에 누군가 같은 역을 조회했다면 API를 부르지 않고 그 결과를 재사용한다."""
    station = station.strip().removesuffix("역")
    if not station:
        raise ApiUnavailable("역 이름이 비어 있어요")
    if config.DEMO_SUBWAY:
        return _mock(station)
    max_age = config.CACHE_SEC if max_age is None else max_age
    con = connect()
    try:
        hit = con.execute("SELECT ts, body FROM api_cache WHERE station=?", (station,)).fetchone()
        if hit and time.time() - hit["ts"] < max_age:
            return _shift(json.loads(hit["body"]), hit["ts"])
        if budget_left(con) <= 0:
            if hit and time.time() - hit["ts"] < 600:  # 10분 이내 캐시라도 있으면 사용
                return _shift(json.loads(hit["body"]), hit["ts"])
            raise ApiUnavailable("오늘 API 호출 한도를 다 썼어요")
        url = (f"http://swopenapi.seoul.go.kr/api/subway/{config.SEOUL_SUBWAY_KEY}"
               f"/json/realtimeStationArrival/0/40/{quote(station)}")
        fetched_at = time.time()
        _count_call(con)
        try:
            data = requests.get(url, timeout=6).json()
        except (requests.RequestException, ValueError) as e:
            raise ApiUnavailable(f"API 서버 응답 없음 ({type(e).__name__})")
        rows = data.get("realtimeArrivalList")
        if rows is None:  # 오류 응답: {"status":..., "code":"INFO-200", "message":"해당하는 데이터가 없습니다."}
            err = data.get("errorMessage") or data
            code, msg = err.get("code", ""), err.get("message", "")
            if code == "INFO-200":
                rows = []
            else:
                raise ApiUnavailable(f"{code} {msg}".strip())
        out = sorted((r for r in (_normalize(r, fetched_at) for r in rows) if r), key=lambda r: r["seconds"])
        con.execute("INSERT OR REPLACE INTO api_cache VALUES (?,?,?)",
                    (station, fetched_at, json.dumps(out, ensure_ascii=False)))
        con.commit()
        return out
    finally:
        con.close()


def is_express(r: dict) -> bool:
    """급행/특급/ITX 열차인지 (btrainSttus 또는 열차 이름의 '(급행)' 표시로 판단)."""
    text = f"{r.get('kind', '')} {r.get('heading', '')}"
    return any(w in text for w in ("급행", "특급", "ITX"))


def directions(station: str) -> list[dict]:
    """역에서 탈 수 있는 노선·방향 목록 (경로 만들기 화면에서 고르는 용도).
    예시 문구는 일반 열차를 우선으로 보여주고, 급행이 섞여 있으면 has_express로 알려준다."""
    seen = {}
    for r in fetch_arrivals(station):
        k = (r["line_id"], r["updn"])
        v = seen.setdefault(k, {"line_id": r["line_id"], "line": r["line"], "updn": r["updn"],
                                "example": "", "has_express": False, "dests": set(), "toward": set()})
        m = re.search(r"([^\s-]+)방면", r["heading"] or "")
        if m:
            v["toward"].add(m.group(1))  # '광운대행 - 화서방면' → 다음 역 '화서'
        if is_express(r):
            v["has_express"] = True
        elif not v["example"]:
            v["example"] = r["heading"]
        v["dests"].add(r["dest"])
        v.setdefault("_any", r["heading"])
    out = []
    for v in seen.values():
        v["example"] = v["example"] or v.pop("_any")
        v.pop("_any", None)
        v["dests"] = sorted(d for d in v["dests"] if d)
        v["toward"] = sorted(v["toward"])
        out.append(v)
    return sorted(out, key=lambda v: (v["line_id"], v["updn"]))


def departures_for(leg: dict) -> list[dict]:
    """경로 한 구간(leg)에 맞는 열차만 걸러서 반환."""
    rows = [r for r in fetch_arrivals(leg["station"])
            if r["line_id"] == leg["line_id"] and r["updn"] == leg["updn"]]
    if leg.get("no_express"):
        rows = [r for r in rows if not is_express(r)]
    return rows
