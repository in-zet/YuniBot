-- skills/folders/migrations/004_undo.sql
-- 게임마다 마지막으로 바꾼 폴더 하나의 바꾸기 전 모습. "되돌려 줘"가 이걸로 되살리고, 되돌리기 직전 모습을 다시 담는다.
-- before가 NULL이면 그때 없던 폴더다(만든 것을 되돌리면 지운다). 지운 폴더도 되살리므로 folder_id는 외래 키가 아니다.
CREATE TABLE folders_undo (
    player_id TEXT NOT NULL REFERENCES players(id),
    game TEXT NOT NULL,
    folder_id INTEGER NOT NULL,
    action TEXT NOT NULL,
    before TEXT,
    changed_at TEXT NOT NULL,
    PRIMARY KEY (player_id, game)
);
