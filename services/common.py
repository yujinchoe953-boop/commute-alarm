from datetime import datetime
from zoneinfo import ZoneInfo

import config

KST = ZoneInfo("Asia/Seoul")


def now() -> datetime:
    return datetime.now(KST)


def today() -> str:
    return now().strftime("%Y-%m-%d")


def is_peak(t: datetime) -> bool:
    return any(start <= t.hour < end for start, end in config.PEAK_HOURS)


def line_headway(line_id: str, t: datetime) -> int:
    """지하철 노선의 대략적인 배차 간격(분). 실시간 목록 이후를 추정할 때 사용."""
    h = config.HEADWAY.get(line_id, config.HEADWAY_DEFAULT)
    return h["peak"] if is_peak(t) else h["normal"]


def grid_departures(hw_min: float, seed: str, t: datetime, count: int = 4, first: str = "05:30"):
    """시간표 대신 '배차 간격 격자'로 다음 출발 시각을 추정 (실시간 정보가 없는 노선/데모용).
    seed(역 이름 등)로 오프셋을 줘서 역마다 다른 시각이 나오게 한다."""
    fh, fm = map(int, first.split(":"))
    start = t.replace(hour=fh, minute=fm, second=0, microsecond=0)
    if t < start:
        t = start
    hw = max(1.0, hw_min) * 60
    offset = (sum(map(ord, seed)) % 5) * 60
    k = int(((t - start).total_seconds() - offset) // hw) + 1
    return [datetime.fromtimestamp(start.timestamp() + offset + (k + i) * hw, KST) for i in range(count)]
