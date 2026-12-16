-- skills/folders/migrations/003_position.sql
-- 폴더 안 채보에 순서를 둔다(전에는 곡 이름 가나다순으로만 보였다). 기존 폴더는 지금 보이는 순서대로 번호를 채워
-- 보이는 모습이 바뀌지 않는다. 채보를 빼면 빈 번호가 생겨도 되고(순서만 본다), 넣을 때 다시 매긴다.
ALTER TABLE folders_charts ADD COLUMN position INTEGER NOT NULL DEFAULT 0;

UPDATE folders_charts SET position = (
    SELECT COUNT(*) FROM folders_charts AS other
    WHERE other.folder_id = folders_charts.folder_id
      AND (other.song_title, other.chart_type, other.difficulty)
        <= (folders_charts.song_title, folders_charts.chart_type, folders_charts.difficulty)
);
