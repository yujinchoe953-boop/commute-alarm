"""통학 경로 계산 = 이 서비스의 '지능' 부분.

1) 사용자가 만든 경로(도보 → 지하철 → 환승 도보 → ...)의 각 구간 실시간 도착 정보를 모은다
   (실시간 정보가 없는 노선은 사용자가 입력한 배차 간격으로 추정)
2) 지금부터 N분 뒤에 출발하는 경우를 1분 단위로 전부 시뮬레이션
3) 같은 시각에 도착하는 경우 중 '가장 늦게 출발해도 되는 시각'을 고른다 → 역에서 덜 기다림
4) 실측 보정: collector로 측정한 '이 역·방향은 예측보다 평균 몇 분 늦게 오는지'를 실시간 도착 시각에 반영
5) 환승 성공 확률: 환승 여유 시간 ÷ 실측 예측 오차(표준편차) → 정규분포
6) 최적 출발(가장 빨리 도착) vs 안전 출발(환승 성공 90% 이상 중 가장 빨리 도착) 두 가지 추천
7) 목표 도착 시각이 있으면 '늦어도 몇 시에 나가야 하는지' 계산
"""
import math
import re
from datetime import datetime, timedelta

import config
import stats
from services import subway
from services.common import KST, now, grid_departures, line_headway, is_peak

MAX_LEGS = 6
SAFE_P = 0.9       # '안전 출발' 기준 환승 성공 확률
MAX_BIAS_MIN = 5   # 실측 보정은 최대 ±5분까지만


# ── 입력 검증 (아무나 쓰는 사이트이므로 서버에서 꼭 확인) ─────────────
def _num(v, lo, hi, default):
    try:
        return max(lo, min(hi, float(v)))
    except (TypeError, ValueError):
        return default


def _txt(v, n=20):
    return re.sub(r"[<>\"'`]", "", str(v or ""))[:n].strip()


def _geo(v):
    """지도·노선도용 역 좌표 [[위도, 경도, 역이름], ...] (경로 자동 만들기에서 채워짐)."""
    out = []
    for p in (v if isinstance(v, list) else [])[:80]:
        try:
            lat, lng = float(p[0]), float(p[1])
        except (TypeError, ValueError, IndexError):
            continue
        if 33 <= lat <= 39 and 124 <= lng <= 132:
            out.append([round(lat, 5), round(lng, 5), _txt(p[2] if len(p) > 2 else "")])
    return out


def sanitize_route(r: dict) -> dict:
    if not isinstance(r, dict):
        raise ValueError("경로 형식이 올바르지 않아요")
    legs_in = r.get("legs") or []
    if not isinstance(legs_in, list) or not 1 <= len(legs_in) <= MAX_LEGS:
        raise ValueError(f"구간은 1~{MAX_LEGS}개여야 해요")
    legs = []
    for l in legs_in:
        if not isinstance(l, dict):
            raise ValueError("구간 형식이 올바르지 않아요")
        common = {"station": _txt(l.get("station")).removesuffix("역"), "alight": _txt(l.get("alight")).removesuffix("역"),
                  "ride": _num(l.get("ride"), 1, 180, 10), "walk_after": _num(l.get("walk_after"), 0, 60, 0),
                  "geo": _geo(l.get("geo")), "line_name": _txt(l.get("line_name"))}
        if l.get("type") == "fixed":
            legs.append({"type": "fixed", "name": _txt(l.get("name")) or "기타 노선",
                         "headway": _num(l.get("headway"), 1, 60, 10), **common})
        else:
            line_id, updn = str(l.get("line_id", "")), _txt(l.get("updn"), 4)
            if not re.fullmatch(r"\d{4}", line_id) or updn not in ("상행", "하행", "내선", "외선"):
                raise ValueError("지하철 구간의 노선/방향을 선택해 주세요")
            if not common["station"]:
                raise ValueError("승차역을 입력해 주세요")
            legs.append({"type": "subway", "line_id": line_id, "updn": updn,
                         "dir_label": _txt(l.get("dir_label"), 40), "no_express": bool(l.get("no_express")),
                         "next": _txt(l.get("next")),
                         **common})
    target = _txt(r.get("target"), 5)
    return {"name": _txt(r.get("name"), 30) or "내 경로", "start_walk": _num(r.get("start_walk"), 0, 60, 0),
            "legs": legs, "target": target if re.fullmatch(r"\d{2}:\d{2}", target) else ""}


def _place(leg: dict, key: str) -> str:
    """지하철은 '수원역', 기타 노선(버스 등)은 '회사앞'처럼 이름 그대로."""
    name = leg.get(key) or ""
    return f"{name}역" if name and leg["type"] == "subway" else name


def to_steps(route: dict) -> list[dict]:
    """사용자 경로 → 계산용 단계 목록 (도보 / 탑승)."""
    steps = []
    legs = route["legs"]
    if route["start_walk"]:
        steps.append({"kind": "walk", "label": f"출발지 → {_place(legs[0], 'station') or '첫 승차'} (도보)",
                      "minutes": route["start_walk"]})
    for i, l in enumerate(legs):
        name = subway.LINE_NAMES.get(l["line_id"], l["line_id"]) if l["type"] == "subway" else l["name"]
        steps.append({"kind": l["type"], "label": f"{name} {l['station']} → {l['alight'] or '?'}", **l})
        if l["walk_after"]:
            if i == len(legs) - 1:
                label = f"{_place(l, 'alight') or '하차'} → 목적지 (도보)"
            elif l["alight"] and l["alight"] != legs[i + 1]["station"]:
                label = f"{_place(l, 'alight')} → {_place(legs[i + 1], 'station')} (도보)"
            else:
                label = f"{_place(legs[i + 1], 'station')} 환승 (도보)"
            steps.append({"kind": "walk", "label": label, "minutes": l["walk_after"]})
    return steps


def _sigma_min(step):
    """이 교통수단의 도착 예측 오차(분): 실측값이 있으면 실측, 없으면 기본값."""
    if step["kind"] == "fixed":
        return config.FIXED_SIGMA
    rel = step.get("rel")
    return max(0.5, rel["sd"]) if rel else config.DEFAULT_SIGMA


# ── 시뮬레이션 ───────────────────────────────────────────────────
def collect_departures(steps):
    """단계별 [(도착시각 epoch, '실시간'|'추정')]. API가 안 되면 배차간격 추정으로 계속 동작."""
    t = now()
    result, notes = {}, []
    for i, s in enumerate(steps):
        if s["kind"] == "subway":
            s["rel"] = stats.lookup(s["line_id"], s["station"], s["updn"], is_peak(t))
            s["bias"] = max(-MAX_BIAS_MIN, min(MAX_BIAS_MIN, s["rel"]["mean"])) if s["rel"] else 0.0
            try:
                # 실측 보정: "평균 2분 늦게 온다"면 실시간 도착 예정 시각에 2분을 더해서 계산
                result[i] = [(r["arrive_at"] + s["bias"] * 60, "실시간", r.get("at") or "", r.get("msg") or "")
                             for r in subway.departures_for(s)]
                if not result[i]:
                    notes.append(f"{s['label']}: 지금 조회되는 열차가 없어 배차간격으로 추정했어요")
            except subway.ApiUnavailable as e:
                notes.append(f"{s['label']}: 실시간 정보 없음 ({e}) → 배차간격 추정")
                result[i] = [(d.timestamp(), "추정", "", "") for d in
                             grid_departures(line_headway(s["line_id"], t), s["station"] + s["updn"], t, count=6)]
        elif s["kind"] == "fixed":
            result[i] = [(d.timestamp(), "추정", "", "") for d in
                         grid_departures(s["headway"], s["station"] + s["name"], t, count=40)]
    return result, notes


def _headway_min(step, at):
    if step["kind"] == "fixed":
        return step["headway"]
    return line_headway(step["line_id"], datetime.fromtimestamp(at, KST))


def _next_vehicle(deps, at, step):
    """at 이후 가장 빠른 차량. 실시간 목록을 넘어가면 배차간격으로 이어붙여 추정."""
    for ts, src, where, msg in deps:
        if ts >= at:
            return ts, src, where, msg
    hw = _headway_min(step, at) * 60
    last = deps[-1][0] if deps else at
    k = max(1, math.ceil((at - last) / hw))
    return last + k * hw, "추정", "", ""


def simulate(steps, deps, leave_ts):
    t = leave_ts
    out = []
    for i, s in enumerate(steps):
        if s["kind"] == "walk":
            out.append({"label": s["label"], "kind": "walk", "start": t, "end": t + s["minutes"] * 60})
            t += s["minutes"] * 60
            continue
        board, src, where, msg = _next_vehicle(deps.get(i, []), t, s)
        out.append({"label": s["label"], "kind": s["kind"], "sigma": _sigma_min(s), "ready": t,
                    "board": board, "wait": board - t, "source": src, "end": board + s["ride"] * 60,
                    "where": where, "msg": msg, "via": [g[2] for g in s.get("geo", [])[1:-1]]})
        t = board + s["ride"] * 60
    return {"leave": leave_ts, "arrive": t, "steps": out}


def _phi(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def add_risk(plan):
    """환승 성공 확률: 앞 차가 예측보다 늦게 와도 다음 차를 탈 수 있을 만큼 여유가 있나?
    여유(wait) ÷ 예측 오차 표준편차(시그마) → 정규분포 누적확률."""
    p_total = 1.0
    rides = [s for s in plan["steps"] if s["kind"] != "walk"]
    for n, s in enumerate(rides):
        if n == 0:
            s["p_success"] = 1.0  # 첫 차는 집에서 나서는 시각으로 이미 맞췄음
            continue
        sigma = rides[n - 1]["sigma"] * 60  # 앞 차가 늦게 오면 이번 환승이 위험해짐
        s["p_success"] = round(_phi((s["wait"] + 30) / sigma), 3)
        p_total *= s["p_success"]
    plan["p_success"] = round(p_total, 3)
    return plan


def _scan(steps, deps, minutes):
    """지금부터 minutes분 뒤까지 1분 간격 출발을 전부 시뮬레이션 (환승 성공 확률 포함)."""
    base = now().replace(second=0, microsecond=0)
    start = now().timestamp()
    sims = []
    for m in range(0, int(minutes) + 1):
        leave = max(start, (base + timedelta(minutes=m)).timestamp())
        sims.append(add_risk(simulate(steps, deps, leave)))
    return sims


def _group_by_arrival(sims):
    """같은 시각에 도착하는 경우 중 가장 늦게 나가는 것만 남김 (역에서 기다리는 시간 최소화)."""
    best = {}
    for p in sims:
        a = round(p["arrive"])
        if a not in best or p["leave"] > best[a]["leave"]:
            best[a] = p
    return [best[a] for a in sorted(best)]


def _pick_safe(sims):
    """환승 성공 확률 SAFE_P 이상인 것 중 가장 빨리 도착 → 같으면 가장 늦게 출발."""
    ok = [p for p in sims if p["p_success"] >= SAFE_P]
    if not ok:
        return None  # 살펴본 시간 안에는 충분히 안전한 선택이 없음
    return min(ok, key=lambda p: (round(p["arrive"]), -p["leave"]))


def status_of(o):
    if o["leave_in_min"] <= 1:
        level, text = "warning", "지금 바로 출발!"
    else:
        level, text = "good", f"{o['leave_in_min']}분 뒤 출발"
    if o["p_success"] < 0.6:
        level, text = "serious", text + " · 환승 빠듯함"
    return {"level": level, "text": text}


def plan(route_in: dict, count=3):
    route = sanitize_route(route_in)
    steps = to_steps(route)
    deps, notes = collect_departures(steps)
    t = now()
    horizon = 45
    target_dt = None
    if route["target"]:
        hh, mm = map(int, route["target"].split(":"))
        target_dt = t.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if target_dt < t:
            target_dt += timedelta(days=1)
        if (target_dt - t).total_seconds() <= 240 * 60:
            horizon = max(horizon, (target_dt - t).total_seconds() / 60)
    sims = _scan(steps, deps, horizon)
    options = _group_by_arrival(sims)
    now_ts = t.timestamp()

    def finish(o):
        o["leave_in_min"] = max(0, int((o["leave"] - now_ts) // 60))
        o["total_min"] = round((o["arrive"] - o["leave"]) / 60)
        o["status"] = status_of(o)
        return o

    shown = [finish(o) for o in options[:count]]
    optimal = shown[0]
    safe = _pick_safe(sims)
    choice = {"optimal": optimal, "safe": None, "same": False, "safe_p": SAFE_P, "horizon_min": round(horizon)}
    if safe:
        safe = finish(dict(safe))
        choice["safe"] = safe
        choice["same"] = round(safe["arrive"]) == round(optimal["arrive"]) and optimal["p_success"] >= SAFE_P
        # 양수 = 안전 쪽이 더 늦게 출발/도착 (다음 열차), 음수 = 더 일찍 출발
        choice["leave_diff_min"] = round((safe["leave"] - optimal["leave"]) / 60)
        choice["arrive_diff_min"] = round((safe["arrive"] - optimal["arrive"]) / 60)
    reliability = [{"label": s["label"], "kind": s["kind"], "rel": s.get("rel"), "bias": s.get("bias", 0.0),
                    "sigma": _sigma_min(s)} for s in steps if s["kind"] != "walk"]

    target = None
    if target_dt and (target_dt - t).total_seconds() > 240 * 60:
        # 4시간 이상 남음 → 실시간 정보는 의미 없으니 '배차 운이 최악이어도 늦지 않는' 시각으로 계산
        worst = sum(s.get("minutes", 0) + s.get("ride", 0) + (_headway_min(s, target_dt.timestamp()) if s["kind"] != "walk" else 0)
                    for s in steps)
        leave_by = target_dt.timestamp() - worst * 60
        target = {"time": route["target"], "leave_by": leave_by, "arrive": target_dt.timestamp(), "late": False,
                  "leave_in_min": max(0, int((leave_by - now_ts) // 60)), "far": True}
    elif target_dt:
        ok = [o for o in options if o["arrive"] <= target_dt.timestamp()]
        if ok:
            last = ok[-1]
            target = {"time": route["target"], "leave_by": last["leave"], "arrive": last["arrive"],
                      "leave_in_min": max(0, int((last["leave"] - now_ts) // 60)), "late": False,
                      "far": (target_dt - t).total_seconds() > 3600}
        else:
            first = options[0]
            target = {"time": route["target"], "late": True, "arrive": first["arrive"],
                      "late_min": round((first["arrive"] - target_dt.timestamp()) / 60)}
    if target:
        target["tomorrow"] = target_dt.date() != t.date()
    return {"route": route, "options": shown, "choice": choice, "reliability": reliability,
            "target": target, "notes": notes,
            "demo": config.DEMO_SUBWAY, "generated_at": now_ts}
