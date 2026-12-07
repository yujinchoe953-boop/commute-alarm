"""collector.py가 모은 스냅샷으로 '도착 예측이 실제로 얼마나 틀리는지' 분석.

지하철: 같은 열차번호(btrainNo)를 2분마다 추적
  - '진입/도착' 상태가 잡히면 그 시각 = 실제 도착
  - 못 잡았으면 '곧 도착(3분 이내)'으로 보인 뒤 다음 조회에서 사라진 경우 → 그 사이 중간 시각을 실제 도착으로 추정
  이전 스냅샷의 '예측 도착 시각(조회시각+남은초)'과 비교 → 오차
오차 > 0 이면 예측보다 늦게 왔다는 뜻.
"""
import bisect
import statistics
import time
from collections import defaultdict
from datetime import datetime

import config
from db import connect
from services.common import KST
from services.subway import LINE_NAMES

_cache = {"t": 0, "data": None}
LEAD_BUCKETS = [(0, 3, "0–3분 전"), (3, 6, "3–6분 전"), (6, 10, "6–10분 전"), (10, 31, "10분+ 전")]


def _subway_errors(con):
    rows = con.execute("SELECT ts, day, station, line_id, updn, train_no, est_sec, arvl_cd, demo "
                       "FROM subway_snap WHERE train_no != '' ORDER BY ts").fetchall()
    groups = defaultdict(list)
    polls = defaultdict(set)  # (day, station, line) 별 조회 시각
    for r in rows:
        groups[(r["day"], r["station"], r["line_id"], r["updn"], r["train_no"])].append(r)
        polls[(r["day"], r["station"], r["line_id"])].add(r["ts"])
    polls = {k: sorted(v) for k, v in polls.items()}
    gap_max = config.COLLECT_INTERVAL * 1.6
    out = []
    for (day, station, line_id, updn, _), snaps in groups.items():
        actual = next((s["ts"] for s in snaps if s["arvl_cd"] in ("0", "1")), None)
        if actual is None:
            last = snaps[-1]
            if last["est_sec"] is None or last["est_sec"] > 180:
                continue
            ts_list = polls[(day, station, line_id)]
            j = bisect.bisect_right(ts_list, last["ts"])
            if j >= len(ts_list) or ts_list[j] - last["ts"] > gap_max:
                continue  # 다음 조회가 없거나 너무 늦음 → 판단 불가
            actual = (last["ts"] + ts_list[j]) / 2
            snaps = snaps[:-1]
        for s in snaps:
            if s["ts"] >= actual or not s["est_sec"] or actual - s["ts"] > 1800:
                continue
            hour = datetime.fromtimestamp(s["ts"], KST).hour
            out.append({"key": line_id, "station": station, "updn": updn,
                        "lead": s["est_sec"] / 60, "err": (actual - (s["ts"] + s["est_sec"])) / 60,
                        "hour": hour, "peak": any(a <= hour < b for a, b in config.PEAK_HOURS),
                        "demo": s["demo"]})
    return out


def _summ(errs):
    vals = [e["err"] for e in errs]
    if not vals:
        return {"n": 0, "mean": None, "sd": None, "within1": None}
    return {"n": len(vals), "mean": round(statistics.fmean(vals), 2),
            "sd": round(statistics.pstdev(vals), 2) if len(vals) > 1 else 0.0,
            "within1": round(sum(abs(v) <= 1 for v in vals) / len(vals) * 100)}


def analyze(force=False):
    if not force and _cache["data"] and time.time() - _cache["t"] < 60:
        return _cache["data"]
    con = connect()
    errs = _subway_errors(con)
    n_snap = con.execute("SELECT COUNT(*) FROM subway_snap").fetchone()[0]
    con.close()
    by_line = {}
    for key in sorted({e["key"] for e in errs}):
        sub = [e for e in errs if e["key"] == key]
        by_line[key] = {
            "label": LINE_NAMES.get(key, key), **_summ(sub),
            "by_lead": [{"bucket": b, **_summ([e for e in sub if lo <= e["lead"] < hi])} for lo, hi, b in LEAD_BUCKETS],
            "by_hour": [{"hour": h, **_summ([e for e in sub if e["hour"] == h])} for h in range(5, 25)],
        }
    # 경로 계산에서 쓰는 '신뢰도 프로필': 역·방향별 / 노선 전체, 출퇴근·평시 나눠서
    profiles = defaultdict(list)
    for e in errs:
        profiles[f"{e['key']}|{e['station']}|{e['updn']}"].append(e)
        profiles[e["key"]].append(e)
    prof = {k: {"all": _summ(v), "peak": _summ([e for e in v if e["peak"]]),
                "off": _summ([e for e in v if not e["peak"]])} for k, v in profiles.items()}
    data = {"lines": by_line, "profiles": prof, "n_errors": len(errs), "n_snapshots": n_snap,
            "demo": any(e["demo"] for e in errs)}
    _cache.update(t=time.time(), data=data)
    return data


MIN_N = 30  # 이보다 표본이 적으면 믿을 수 없으니 사용하지 않음


def lookup(line_id: str, station: str, updn: str, peak: bool):
    """이 역·방향·시간대의 '도착 예측 오차' 실측값. 가장 구체적인 것부터 찾는다.
    반환: {mean, sd, n, within1, scope, slot} 또는 None(측정 데이터 부족)"""
    try:
        prof = analyze()["profiles"]
    except Exception:
        return None
    slot = "peak" if peak else "off"
    for key, scope in ((f"{line_id}|{station}|{updn}", f"{station}역 {updn}"), (line_id, "노선 전체")):
        p = prof.get(key)
        if not p:
            continue
        for sl, label in ((slot, "출퇴근 시간" if peak else "평시"), ("all", "전체 시간")):
            if p[sl]["n"] >= MIN_N:
                return {**p[sl], "scope": scope, "slot": label}
    return None
