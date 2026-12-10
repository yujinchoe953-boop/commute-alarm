"""서비스 설정. 경로는 이제 사용자가 웹에서 직접 만들고, 여기 있는 것은 '예시 경로'입니다."""
import os

from dotenv import load_dotenv

load_dotenv()

# ── API 키 (.env 파일에 넣기, 코드/GitHub에 직접 쓰지 말 것!) ──────────
SEOUL_SUBWAY_KEY = os.getenv("SEOUL_SUBWAY_KEY", "").strip()  # 서울 열린데이터광장 '실시간 지하철' 인증키
DEMO_SUBWAY = not SEOUL_SUBWAY_KEY  # 키가 없으면 가상 데이터로 동작
ODSAY_KEY = os.getenv("ODSAY_KEY", "").strip()  # ODsay LAB 대중교통 길찾기 키 (경로 자동 만들기)
DEMO_ODSAY = not ODSAY_KEY
ODSAY_DAILY_LIMIT = int(os.getenv("ODSAY_DAILY_LIMIT", "28"))  # Basic 등급은 하루 30건

DB_PATH = os.getenv("DB_PATH", os.path.join(os.path.dirname(os.path.abspath(__file__)), "commute.db"))

# ── API 호출 한도 (실시간 지하철: 하루 1,000건) ─────────────────────
DAILY_LIMIT = int(os.getenv("DAILY_LIMIT", "1000"))
DAILY_RESERVE = 30     # 혹시 몰라 남겨두는 여유분
CACHE_SEC = 60         # 같은 역은 60초 동안 모든 사용자가 같은 결과를 공유

# ── 노선별 대략적인 배차 간격(분): 실시간 목록이 끝난 뒤를 추정할 때 사용 ──
HEADWAY_DEFAULT = {"peak": 5, "normal": 8}
HEADWAY = {
    "1001": {"peak": 6, "normal": 10},   # 1호선(경부선 구간)
    "1075": {"peak": 8, "normal": 12},   # 수인분당선
    "1077": {"peak": 5, "normal": 8},    # 신분당선
    "1063": {"peak": 10, "normal": 15},  # 경의중앙선
    "1002": {"peak": 3, "normal": 6},    # 2호선
}
PEAK_HOURS = [(7, 9), (18, 20)]

# 실시간 정보가 없는 노선(경전철 등)을 자동으로 추가할 때 쓰는 배차 간격(분)
FIXED_HEADWAY = {"에버라인": 6, "의정부": 6, "김포": 4, "인천": 6}
FIXED_HEADWAY_DEFAULT = 8

# 예측 오차 기본값(분). collector가 데이터를 모으면 실측 값으로 바뀜.
DEFAULT_SIGMA = 1.5
FIXED_SIGMA = 1.0   # 실시간 정보가 없는 노선(배차간격 입력)

# ── 수집기 (예측 정확도 분석용) ─────────────────────────────────────
# 하루 1,000건 한도 때문에 '출퇴근 시간에만, 2분마다, 역 2곳'만 모은다.
#   2곳 × 30회/시간 × 6시간 = 하루 약 360건  → 나머지 ~600건은 사이트 방문자용
WATCH_SUBWAY = [("수원", "1001"), ("기흥", "1075")]
COLLECT_HOURS = [(7, 10), (17, 20)]
COLLECT_INTERVAL = 120
COLLECT_BUDGET_FLOOR = 300  # 남은 호출이 이보다 적으면 수집을 멈추고 방문자에게 양보

# ── 예시 경로 (처음 방문한 사람이 눌러볼 수 있는 경로) ──────────────
# type: subway(실시간) / fixed(실시간 없음 → 배차 간격 직접 입력)
PRESETS = [
    {
        "name": "등교 · 동백 → 교통대 의왕",
        "start_walk": 6,
        "legs": [
            {"type": "fixed", "name": "에버라인", "station": "동백", "alight": "기흥",
             "headway": 5, "ride": 12, "walk_after": 4},
            {"type": "subway", "station": "기흥", "line_id": "1075", "updn": "하행",
             "dir_label": "수인분당선 하행 (인천 방면)", "alight": "수원", "ride": 18, "walk_after": 6},
            {"type": "subway", "station": "수원", "line_id": "1001", "updn": "상행",
             "dir_label": "1호선 상행 (서울 방면)", "alight": "의왕", "ride": 8, "no_express": True,
             "walk_after": 15},
        ],
        "target": "09:00",
    },
    {
        "name": "하교 · 교통대 의왕 → 동백",
        "start_walk": 15,
        "legs": [
            {"type": "subway", "station": "의왕", "line_id": "1001", "updn": "하행",
             "dir_label": "1호선 하행 (천안 방면)", "alight": "수원", "ride": 8, "no_express": True,
             "walk_after": 6},
            {"type": "subway", "station": "수원", "line_id": "1075", "updn": "상행",
             "dir_label": "수인분당선 상행 (왕십리 방면)", "alight": "기흥", "ride": 18, "walk_after": 4},
            {"type": "fixed", "name": "에버라인", "station": "기흥", "alight": "동백",
             "headway": 5, "ride": 12, "walk_after": 6},
        ],
        "target": "",
    },
]

FAVORITE_STATIONS = ["강남", "서울", "수원", "의왕", "기흥", "판교", "홍대입구"]
