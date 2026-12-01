-- migrations/core/036_play_counts_yearly.sql
-- Arcaea Online은 채보마다 올해 플레이 횟수만 주고 1월 1일 0시(UTC)에 0으로 돌린다. 해마다 따로 남겨 해를 넘겨도
-- 쌓이게 한다(2026-12-01 사용자 결정). play_counts의 Arcaea 행은 이 표의 연도 합이다(services/game/play_counts.py `store_counts`).
CREATE TABLE play_counts_yearly (
    player_id TEXT NOT NULL REFERENCES players(id) ON DELETE CASCADE,
    game TEXT NOT NULL,
    song_key TEXT NOT NULL,
    chart_type TEXT NOT NULL DEFAULT '',
    year INTEGER NOT NULL,
    counts_json TEXT NOT NULL,
    fetched_at TEXT NOT NULL,
    PRIMARY KEY (player_id, game, song_key, chart_type, year)
);

-- 지금까지 저장한 Arcaea 값은 받은 해(UTC)의 값이다.
INSERT INTO play_counts_yearly (player_id, game, song_key, chart_type, year, counts_json, fetched_at)
    SELECT player_id, game, song_key, chart_type, CAST(substr(fetched_at, 1, 4) AS INTEGER), counts_json, fetched_at
    FROM play_counts WHERE game = 'arcaea';
