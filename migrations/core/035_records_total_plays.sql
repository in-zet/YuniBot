-- migrations/core/035_records_total_plays.sql
-- 동기화 때의 전체 플레이 수(2026-12-01 사용자 결정). CHUNITHM·maimai는 NET 플레이어 정보의 크레딧 수, Arcaea는 연결한
-- 해부터 쌓은 플레이 수(036의 play_counts_yearly 합). 리포트가 직전 동기화와 비교한다. 이 열이 생기기 전 행은 NULL이다.
ALTER TABLE records_sync_log ADD COLUMN total_plays INTEGER;
