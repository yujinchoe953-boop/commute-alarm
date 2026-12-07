"""실시간 도착정보를 DB에 쌓는 수집기 (서버에서 계속 실행).

하루 API 호출 1,000건 제한 때문에
  - config.COLLECT_HOURS (출퇴근 시간)에만
  - config.COLLECT_INTERVAL (2분) 간격으로
  - config.WATCH_SUBWAY (역 2곳)만 모으고
  - 남은 호출이 COLLECT_BUDGET_FLOOR 보다 적으면 사이트 방문자를 위해 쉰다.

사용법
  python collector.py            # 계속 수집
  python collector.py --once     # 지금 한 번만 수집 (테스트용, 시간대 무시)
  python collector.py --demo-history 3   # 분석 화면 확인용 '가상' 데이터 3일치 생성 (demo로 표시됨)
"""
import argparse
import random
import time
from datetime import datetime, timedelta

import config
from db import connect
from services import subway
from services.common import KST, now


def collect_once(con):
    t = time.time()
    day = datetime.fromtimestamp(t, KST).strftime("%Y-%m-%d")
    n = 0
    for station, line_id in config.WATCH_SUBWAY:
        try:
            # 방문자가 30초 안에 조회했으면 그 결과를 그대로 기록 (호출 절약)
            rows = [r for r in subway.fetch_arrivals(station, max_age=30) if r["line_id"] == line_id]
        except Exception as e:
            print(f"[subway] {station} 실패: {e}")
            continue
        for r in rows:
            con.execute("INSERT INTO subway_snap VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                        (t, day, station, line_id, r["updn"], r["train_no"], r["dest"], r["kind"],
                         r["seconds"], r["arvl_cd"], r["msg"], int(config.DEMO_SUBWAY)))
            n += 1
        con.commit()  # 역마다 바로 저장해야 다음 역 조회(호출 카운터 기록)와 DB 잠금이 겹치지 않음
    return n


def demo_history(con, days):
    """가상 데이터: 출근 시간대에 더 늦게 오고, 멀리 있는 예측일수록 더 많이 틀리도록 생성."""
    rnd = random.Random(42)
    con.execute("DELETE FROM subway_snap WHERE demo=1")
    profile = {"1001": (0.8, 1.2), "1075": (0.5, 0.9)}
    base = now().replace(hour=0, minute=0, second=0, microsecond=0)
    count = 0
    for d in range(1, days + 1):
        day0 = base - timedelta(days=d)
        day = day0.strftime("%Y-%m-%d")
        for key, (mu, sd) in profile.items():
            hw = 10
            for k in range(6 * 60 // hw, 23 * 60 // hw):
                actual = day0 + timedelta(minutes=k * hw + rnd.randint(0, 3))
                peak = 7 <= actual.hour < 9 or 18 <= actual.hour < 20
                train = f"{key}-{k}"
                for lead in range(1, 26):
                    err = rnd.gauss(mu * (1.8 if peak else 0.6), sd * (0.4 + lead / 8))
                    ts = actual.timestamp() - lead * 60
                    est = max(0, int(lead * 60 - err * 60))
                    con.execute("INSERT INTO subway_snap VALUES (?,?,?,?,?,?,?,?,?,?,?,1)",
                                (ts, day, "수원", key, "상행", train, "", "일반", est, "99", "demo"))
                    count += 1
                con.execute("INSERT INTO subway_snap VALUES (?,?,?,?,?,?,?,?,?,?,?,1)",
                            (actual.timestamp(), day, "수원", key, "상행", train, "", "일반", 0, "1", "demo"))
    con.commit()
    print(f"가상 데이터 {count}건 생성 (demo=1, 실제 데이터 수집 후에는 삭제하세요)")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--interval", type=int, default=config.COLLECT_INTERVAL)
    ap.add_argument("--demo-history", type=int, default=0)
    ap.add_argument("--clear-demo", action="store_true")
    args = ap.parse_args()
    con = connect()
    if args.clear_demo:
        con.execute("DELETE FROM subway_snap WHERE demo=1")
        con.commit()
        print("가상 데이터 삭제 완료")
        return
    if args.demo_history:
        demo_history(con, args.demo_history)
        return
    if args.once:
        print(f"저장 {collect_once(con)}건 · 오늘 API 호출 {subway.calls_today(con)}건")
        return
    while True:
        t = now()
        in_hours = any(a <= t.hour < b for a, b in config.COLLECT_HOURS)
        if in_hours and subway.budget_left(con) > config.COLLECT_BUDGET_FLOOR:
            n = collect_once(con)
            print(f"{t:%m-%d %H:%M:%S} 저장 {n}건 · 오늘 호출 {subway.calls_today(con)}건", flush=True)
        time.sleep(args.interval)


if __name__ == "__main__":
    main()
