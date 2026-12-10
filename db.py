import sqlite3

import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS subway_snap (
    ts REAL, day TEXT, station TEXT, line_id TEXT, updn TEXT, train_no TEXT,
    dest TEXT, kind TEXT, est_sec INTEGER, arvl_cd TEXT, msg TEXT, demo INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_subway ON subway_snap(day, station, line_id, train_no);

-- 웹서버와 수집기가 함께 쓰는 API 응답 캐시 (같은 역은 모든 사용자가 공유)
CREATE TABLE IF NOT EXISTS api_cache (station TEXT PRIMARY KEY, ts REAL, body TEXT);

-- 날짜별 API 호출 횟수 (하루 1,000건 제한 관리)
CREATE TABLE IF NOT EXISTS api_calls (day TEXT PRIMARY KEY, n INTEGER);

-- ODsay 길찾기·역 검색 응답 캐시 (호출 수 절약)
CREATE TABLE IF NOT EXISTS odsay_cache (k TEXT PRIMARY KEY, ts REAL, body TEXT);

-- 한 번이라도 받아 온 역 (이름·노선·좌표). 자동완성은 여기서 먼저 찾아서 ODsay 호출을 아낀다
CREATE TABLE IF NOT EXISTS odsay_station (name TEXT, line TEXT, line_id TEXT, x REAL, y REAL, city TEXT,
                                          PRIMARY KEY (name, line));
"""


def connect():
    con = sqlite3.connect(config.DB_PATH, timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")  # 웹서버와 수집기가 동시에 써도 안전하게
    con.executescript(SCHEMA)
    return con
