# 실시간 통학 출발 시각 추천 서비스

실시간 지하철 도착 예측을 직접 측정·보정해서, 환승까지 고려한 출발 시각을 알려주는 웹 서비스입니다.
출발역과 도착역을 고르면 경로가 만들어지고, 경로를 열면 지금 몇 분 뒤에 나가면 되는지와 환승 성공 확률을 보여줍니다.

- 웹서버: http://52.64.249.167:5000
- 지능사물인터넷 기말프로젝트 · 2420026 최유진

## 주요 기능
| 화면 | 내용 |
|---|---|
| 내 경로 (`/`) | 최적 출발 / 안전 출발, 환승 성공 확률, 출발 시각별 비교, 구간별 타임라인, 목표 도착 시각 역산 (30초마다 갱신) |
| 경로 만들기 (`/build`) | 출발역·도착역 검색 → 노선, 환승역, 탑승 시간, 방향 자동 입력. 직접 입력도 가능 |
| 경로 지도 | 노선 색으로 경로와 출발·환승·도착역 표시 |
| 역 검색 (`/station`) | 역별 실시간 도착정보 |
| 예측 분석 (`/stats`) | 수집한 데이터로 도착 예측 오차 분석 |
| 공유 | 경로를 링크로 공유 (회원가입 없음, 경로는 브라우저에 저장) |

## 동작 원리
1. **측정**: 같은 열차번호를 추적해 예측 도착과 실제 도착을 비교 (역·방향·시간대별 평균 오차, 표준편차, ±1분 적중률)
2. **보정**: 표본이 30개 이상인 구간은 평균 오차만큼 도착 시각을 보정 (최대 ±5분)
3. **환승 성공 확률**: 환승 여유 시간과 앞 열차의 오차(표준편차)로 정규분포 누적확률 계산
4. **출발 추천**: 1분 단위로 출발 시각을 시뮬레이션해 가장 빨리 도착하는 출발(최적)과 환승 성공 90% 이상 중 가장 빠른 출발(안전)을 추천

## 사용한 API
| API | 용도 |
|---|---|
| 서울 열린데이터광장 실시간 지하철 도착정보 | 도착 예측, 열차 추적, 방향, 열차 위치 (하루 1,000건) |
| ODsay LAB 대중교통 길찾기 | 역 검색, 경로, 구간별 탑승 시간, 역 좌표 (하루 30건) |
| Leaflet + OpenStreetMap | 지도 |

호출 한도 관리: 같은 역 결과는 60초 동안 공유, 수집은 출퇴근 시간(7–10시, 17–20시)에만 2분 간격, ODsay 결과는 SQLite에 저장해 재사용.

## 구조
```
app.py              Flask 웹서버 (페이지 + JSON API)
planner.py          출발 시각 계산, 환승 성공 확률, 목표 시각 역산
stats.py            예측 오차 분석
collector.py        실시간 데이터 수집기
services/subway.py  실시간 지하철 API, 캐시, 호출 한도 관리
services/odsay.py   ODsay 길찾기 (경로 자동 만들기)
static/routemap.js  경로 지도
config.py           설정 (호출 한도, 배차 간격, 수집 대상)
templates/          화면
deploy/             systemd 서비스 파일
```

## 실행
```bash
python -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements.txt
python app.py                   # http://localhost:5000
```
`.env` 파일에 API 키를 넣습니다 (`.env.example` 참고). 키가 없으면 데모 데이터로 동작합니다.
```
SEOUL_SUBWAY_KEY=서울 열린데이터광장 실시간 지하철 인증키
ODSAY_KEY=ODsay LAB API 키 (Server 플랫폼, 서버 IP 등록)
```

## 배포 (AWS EC2)
Ubuntu 24.04 · 보안 그룹 5000번 포트 허용 · 탄력적 IP 연결
```bash
git clone https://github.com/yujinchoe953-boop/commute-alarm.git && cd commute-alarm
python3 -m venv venv && venv/bin/pip install -r requirements.txt
sudo cp deploy/*.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now commute-web commute-collector
```

## 개발 참고
코드 작성 및 디버깅 과정에서 AI 도구(Claude)의 도움을 받았습니다. (일부 커밋 작성자가 `claude`로 표시됩니다.)
