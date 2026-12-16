from pathlib import Path

import aiosqlite
import pytest

from core.migrations import MigrationError, run_migrations


@pytest.mark.asyncio
async def test_run_migrations_applies_in_order_and_records(tmp_path: Path) -> None:
    core_dir = tmp_path / "core"
    core_dir.mkdir()
    (core_dir / "001_init.sql").write_text("CREATE TABLE players (id TEXT PRIMARY KEY);")

    skill_dir = tmp_path / "demo"
    skill_dir.mkdir()
    (skill_dir / "001_init.sql").write_text("CREATE TABLE demo_notes (id INTEGER PRIMARY KEY);")

    async with aiosqlite.connect(":memory:") as conn:
        applied = await run_migrations(conn, roots=[("core", core_dir), ("demo", skill_dir)])
        assert applied == ["core/001_init.sql", "demo/001_init.sql"]

        cursor = await conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        tables = {row[0] for row in await cursor.fetchall()}
        assert {"players", "demo_notes", "schema_migrations"} <= tables


@pytest.mark.asyncio
async def test_run_migrations_is_idempotent(tmp_path: Path) -> None:
    core_dir = tmp_path / "core"
    core_dir.mkdir()
    (core_dir / "001_init.sql").write_text("CREATE TABLE players (id TEXT PRIMARY KEY);")

    async with aiosqlite.connect(":memory:") as conn:
        first = await run_migrations(conn, roots=[("core", core_dir)])
        second = await run_migrations(conn, roots=[("core", core_dir)])
        assert first == ["core/001_init.sql"]
        assert second == []


@pytest.mark.asyncio
async def test_run_migrations_rolls_back_failed_file(tmp_path: Path) -> None:
    core_dir = tmp_path / "core"
    core_dir.mkdir()
    (core_dir / "001_bad.sql").write_text(
        "CREATE TABLE ok_table (id INTEGER); THIS IS NOT SQL;"
    )

    async with aiosqlite.connect(":memory:") as conn:
        with pytest.raises(MigrationError):
            await run_migrations(conn, roots=[("core", core_dir)])

        cursor = await conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        tables = {row[0] for row in await cursor.fetchall()}
        assert "ok_table" not in tables


@pytest.mark.asyncio
async def test_run_migrations_applies_multi_statement_file_with_semicolon_in_string(
    tmp_path: Path,
) -> None:
    core_dir = tmp_path / "core"
    core_dir.mkdir()
    (core_dir / "001_init.sql").write_text(
        "CREATE TABLE players (id TEXT PRIMARY KEY, note TEXT DEFAULT 'a;b');\n"
        + "CREATE INDEX idx_players_note ON players(note);\n"
        + "INSERT INTO players (id) VALUES ('p1'); -- trailing comment with ; inside\n"
    )

    async with aiosqlite.connect(":memory:") as conn:
        applied = await run_migrations(conn, roots=[("core", core_dir)])
        assert applied == ["core/001_init.sql"]

        cursor = await conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        tables = {row[0] for row in await cursor.fetchall()}
        assert {"players"} <= tables

        cursor = await conn.execute("SELECT id, note FROM players")
        rows = await cursor.fetchall()
        assert [tuple(row) for row in rows] == [("p1", "a;b")]


@pytest.mark.asyncio
async def test_run_migrations_detects_changed_applied_file(tmp_path: Path) -> None:
    core_dir = tmp_path / "core"
    core_dir.mkdir()
    migration_file = core_dir / "001_init.sql"
    migration_file.write_text("CREATE TABLE players (id TEXT PRIMARY KEY);")

    async with aiosqlite.connect(":memory:") as conn:
        await run_migrations(conn, roots=[("core", core_dir)])

        migration_file.write_text("CREATE TABLE players (id TEXT PRIMARY KEY, nickname TEXT);")

        with pytest.raises(MigrationError, match="바뀌었다"):
            await run_migrations(conn, roots=[("core", core_dir)])


@pytest.mark.asyncio
async def test_022_023_move_stored_skill_names_and_login_tag_to_new_names(tmp_path: Path) -> None:
    real_core = Path("migrations/core")
    old_dir = tmp_path / "core_old"
    old_dir.mkdir()
    for sql in sorted(real_core.glob("*.sql")):
        if sql.name < "022":
            (old_dir / sql.name).write_text(sql.read_text())

    async with aiosqlite.connect(":memory:") as conn:
        await run_migrations(conn, roots=[("core", old_dir)])
        await conn.execute(
            "INSERT INTO schema_migrations (owner, filename, checksum, applied_at) VALUES "
            "('chunithm-sync', '001_init.sql', 'x', 't'), ('memory', '001_init.sql', 'x', 't')"
        )
        await conn.execute(
            "INSERT INTO settings_skill_toggles (guild_id, skill, enabled, updated_by, updated_at) VALUES "
            "('g', 'chunithm-account', 0, 'u', 't'), ('g', 'memory', 0, 'u', 't')"
        )
        await conn.execute(
            "INSERT INTO settings_values (scope, scope_id, skill, name, value, updated_at) "
            "VALUES ('guild', 'g', 'chunithm-sync', 'cooldown', '60', 't')"
        )
        await conn.execute(
            "INSERT INTO schedule_recurring (owner_skill, fn_name, cron, catch_up, next_run_at) "
            "VALUES ('chunithm-updates', 'check', '* * * * *', 1, 't')"
        )
        await conn.execute(
            "INSERT INTO schedule_once (owner_skill, event_name, payload, fire_at, catch_up) "
            "VALUES ('chunithm-goals', 'e', '{}', 't', 0)"
        )
        await conn.execute(
            "INSERT INTO conversation_skills (message_id, skills, created_at) "
            '''VALUES ('m', '["chunithm-song", "memory", "chunithm-sync"]', 0)'''
        )
        await conn.execute("INSERT INTO players (id, first_seen_at) VALUES ('p1', 't')")
        await conn.execute(
            "INSERT INTO player_tags (player_id, tag, source, granted_at) VALUES "
            "('p1', 'chunithm-linked', 'login', 't'), ('p1', 'chunithm-synced', 'sync', 't')"
        )
        await conn.commit()

        up_to_023 = tmp_path / "core_023"
        up_to_023.mkdir()
        for sql in sorted(real_core.glob("*.sql")):
            if sql.name < "024":
                (up_to_023 / sql.name).write_text(sql.read_text())
        applied = await run_migrations(conn, roots=[("core", up_to_023)])
        assert applied == ["core/022_rename_skills.sql", "core/023_rename_login_tag.sql"]

        async def column(sql: str) -> list[str]:
            cursor = await conn.execute(sql)
            return sorted(row[0] for row in await cursor.fetchall())

        assert await column("SELECT owner FROM schema_migrations WHERE filename = '001_init.sql'") == ["memory", "sync"]
        assert await column("SELECT skill FROM settings_skill_toggles") == ["memory", "sega-account"]
        assert await column("SELECT skill FROM settings_values") == ["sync"]
        assert await column("SELECT owner_skill FROM schedule_recurring") == ["updates"]
        assert await column("SELECT owner_skill FROM schedule_once") == ["goals"]
        assert await column("SELECT skills FROM conversation_skills") == ['["song", "memory", "sync"]']
        assert await column("SELECT tag FROM player_tags") == ["chunithm-synced", "sega-linked"]


@pytest.mark.asyncio
async def test_024_to_027_add_chart_type_game_columns_and_rename_cookies_keeping_rows(tmp_path: Path) -> None:
    real_core = Path("migrations/core")
    skill_dirs = {name: Path("skills") / name / "migrations" for name in ("folders", "notes", "yuni-bond")}

    def copy_before(source: Path, target: Path, first_new: str) -> Path:
        target.mkdir()
        for sql in sorted(source.glob("*.sql")):
            if sql.name < first_new:
                (target / sql.name).write_text(sql.read_text())
        return target

    # 028(용어 별칭 게임 칸)은 아래 테스트가 따로 본다 — 이 테스트는 024~027만 다룬다.
    old_roots = [("core", copy_before(real_core, tmp_path / "core", "024"))]
    old_roots += [(name, copy_before(path, tmp_path / name, "002")) for name, path in skill_dirs.items()]
    real_core_to_027 = copy_before(real_core, tmp_path / "core_to_027", "028")

    async with aiosqlite.connect(":memory:") as conn:
        await run_migrations(conn, roots=old_roots)
        await conn.executescript(
            """
            INSERT INTO players (id, first_seen_at) VALUES ('p1', 't');
            INSERT INTO records_sessions (id, player_id, play_date, created_at) VALUES ('s1', 'p1', '2026-10-23', 't');
            INSERT INTO records_pb (player_id, song_title, difficulty, score, rank, clear_lamp, combo_lamp,
                chain_lamp, const, rating, session_id, updated_at)
            VALUES ('p1', 'Song', 'MAS', 1009000, 'SSS+', 'CLEAR', 'AJ', 'NONE', 14.5, '16.65', 's1', 't');
            INSERT INTO songdb_aliases (alias, song_title, added_by, created_at) VALUES ('sg', 'Song', 'p1', 't');
            INSERT INTO chunithm_net_cookies (player_id, encrypted_cookie, linked_at, nickname)
            VALUES ('p1', x'00ff', 't', 'nick');
            INSERT INTO folders_folders (id, player_id, name, created_at, updated_at) VALUES (1, 'p1', 'f', 't', 't');
            INSERT INTO folders_charts (folder_id, song_title, difficulty, added_at) VALUES (1, 'Song', 'MAS', 't');
            INSERT INTO notes_notes (player_id, song_title, difficulty, body, updated_at)
            VALUES ('p1', 'Song', 'MAS', 'memo', 't');
            INSERT INTO yuni_bond_milestones (player_id, kind, song_title, difficulty, value, occurred_on)
            VALUES ('p1', 'first_sss', 'Song', 'MAS', 'SSS', '2026-10-23');
            """
        )
        await conn.commit()

        # 폴더 순서 칸(folders/003, 2026-12-16)처럼 이 뒤에 생긴 스킬 마이그레이션은 빼고 002까지만 적용한다.
        skill_to_002 = [(name, copy_before(path, tmp_path / f"{name}_to_002", "003")) for name, path in skill_dirs.items()]
        real_roots = [("core", real_core_to_027), *skill_to_002]
        applied = await run_migrations(conn, roots=real_roots)
        assert applied == [
            "core/024_records_chart_type.sql",
            "core/025_songdb_aliases_game.sql",
            "core/026_sega_cookies.sql",
            "core/027_players_main_game.sql",
            "folders/002_chart_type.sql",
            "notes/002_chart_type.sql",
            "yuni-bond/002_chart_type.sql",
        ]

        async def row(sql: str) -> tuple[object, ...]:
            cursor = await conn.execute(sql)
            fetched = await cursor.fetchone()
            assert fetched is not None
            return tuple(fetched)

        assert await row("SELECT chart_type, dx_score, score, session_id FROM records_pb") == ("", None, 1009000, "s1")
        assert await row("SELECT game, alias, song_title FROM songdb_aliases") == ("chunithm", "sg", "Song")
        assert await row("SELECT encrypted_cookie, nickname FROM sega_cookies") == (b"\x00\xff", "nick")
        assert await row("SELECT main_game FROM players") == ("",)
        assert await row("SELECT chart_type, difficulty FROM folders_charts") == ("", "MAS")
        assert await row("SELECT chart_type, difficulty, body FROM notes_notes") == ("", "MAS", "memo")
        assert await row("SELECT chart_type, kind, value FROM yuni_bond_milestones") == ("", "first_sss", "SSS")

        # 새 기본 키: 같은 곡·난이도라도 chart_type이 다르면 별개 채보다(STD/DX).
        await conn.execute(
            "INSERT INTO records_pb (player_id, song_title, chart_type, difficulty, score, rank, clear_lamp, "
            "combo_lamp, chain_lamp, rating, updated_at) VALUES ('p1', 'Song', 'DX', 'MAS', 1, 'D', 'CLEAR', "
            "'NONE', 'NONE', '0', 't')"
        )
        assert await row("SELECT COUNT(*) FROM records_pb") == (2,)
        await conn.execute(
            "INSERT INTO songdb_aliases (game, alias, song_title, added_by, created_at) "
            "VALUES ('maimai', 'sg', 'Other', 'p1', 't')"
        )
        assert await row("SELECT COUNT(*) FROM songdb_aliases") == (2,)


async def test_028_terms_aliases_get_a_game_column_keeping_rows(tmp_path: Path) -> None:
    real_core = Path("migrations/core")
    before = tmp_path / "before"
    before.mkdir()
    for sql in sorted(real_core.glob("*.sql")):
        if sql.name < "028":
            (before / sql.name).write_text(sql.read_text())

    async with aiosqlite.connect(":memory:") as conn:
        await run_migrations(conn, roots=[("core", before)])
        await conn.execute(
            "INSERT INTO terms_aliases (kind, alias, canonical, added_by, created_at) "
            "VALUES ('rank', '트플', 'SSS', 'p1', 't')"
        )
        await conn.commit()

        applied = await run_migrations(conn, roots=[("core", real_core)])
        assert applied == [f"core/{sql.name}" for sql in sorted(real_core.glob("*.sql")) if sql.name >= "028"]

        cursor = await conn.execute("SELECT game, kind, alias, canonical FROM terms_aliases")
        assert [tuple(r) for r in await cursor.fetchall()] == [("chunithm", "rank", "트플", "SSS")]
        # 같은 별칭이 게임마다 다른 뜻일 수 있다.
        await conn.execute(
            "INSERT INTO terms_aliases (game, kind, alias, canonical, added_by, created_at) "
            "VALUES ('maimai', 'rank', '트플', 'SSS+', 'p1', 't')"
        )


async def test_030_records_profile_gets_a_username_column_keeping_rows(tmp_path: Path) -> None:
    """게임별 NET 이름 칸(유니가 주 게임 이름으로 부른다, 2026-11-27). 이미 있던 프로필 줄은 이름 없이 남는다."""
    real_core = Path("migrations/core")
    before = tmp_path / "before"
    before.mkdir()
    for sql in sorted(real_core.glob("*.sql")):
        if sql.name < "030":
            (before / sql.name).write_text(sql.read_text())

    async with aiosqlite.connect(":memory:") as conn:
        await run_migrations(conn, roots=[("core", before)])
        await conn.execute(
            "INSERT INTO records_profile (player_id, game, level, updated_at) VALUES ('p1', 'chunithm', 42, 't')"
        )
        await conn.commit()

        await run_migrations(conn, roots=[("core", real_core)])

        cursor = await conn.execute("SELECT player_id, game, level, username FROM records_profile")
        assert [tuple(r) for r in await cursor.fetchall()] == [("p1", "chunithm", 42, None)]


async def test_031_play_counts_tables_go_with_the_player(tmp_path: Path) -> None:
    """플레이 횟수 저장본(2026-11-28). 플레이어를 지우면 같이 지워진다."""
    async with aiosqlite.connect(":memory:") as conn:
        await conn.execute("PRAGMA foreign_keys = ON")
        await run_migrations(conn, roots=[("core", Path("migrations/core"))])
        await conn.execute("INSERT INTO players (id, first_seen_at) VALUES ('p1', 't')")
        await conn.execute(
            "INSERT INTO play_counts (player_id, game, song_key, counts_json, fetched_at) VALUES ('p1', 'chunithm', '5', '{}', 't')"
        )
        await conn.execute("INSERT INTO play_count_state (player_id, game, updated_at) VALUES ('p1', 'chunithm', 't')")
        await conn.execute("DELETE FROM players WHERE id = 'p1'")

        for table in ("play_counts", "play_count_state"):
            row = await (await conn.execute(f"SELECT COUNT(*) FROM {table}")).fetchone()
            assert row is not None and row[0] == 0


async def test_036_keeps_saved_arcaea_counts_as_the_year_they_were_fetched(tmp_path: Path) -> None:
    """Arcaea 올해 플레이 횟수를 해마다 남긴다(2026-12-01). 이미 받은 Arcaea 값은 받은 해 몫으로 옮기고, 다른 게임은 두지 않는다."""
    real_core = Path("migrations/core")
    before = tmp_path / "before"
    before.mkdir()
    for sql in sorted(real_core.glob("*.sql")):
        if sql.name < "036":
            (before / sql.name).write_text(sql.read_text())

    async with aiosqlite.connect(":memory:") as conn:
        await run_migrations(conn, roots=[("core", before)])
        await conn.execute("INSERT INTO players (id, first_seen_at) VALUES ('p1', 't')")
        for game, key in (("arcaea", "Song"), ("chunithm", "5")):
            await conn.execute(
                "INSERT INTO play_counts (player_id, game, song_key, counts_json, fetched_at) "
                "VALUES ('p1', ?, ?, '{\"FTR\": 7}', '2026-11-30T09:59:44+00:00')", (game, key),
            )
        await conn.commit()

        await run_migrations(conn, roots=[("core", real_core)])

        cursor = await conn.execute("SELECT game, song_key, year, counts_json FROM play_counts_yearly")
        assert [tuple(r) for r in await cursor.fetchall()] == [("arcaea", "Song", 2026, '{"FTR": 7}')]
        cursor = await conn.execute("SELECT total_plays FROM records_sync_log")
        assert await cursor.fetchall() == []  # 열이 있다(035)


async def test_032_arcaea_login_goes_with_the_player_and_observed_consts_stay(tmp_path: Path) -> None:
    """Arcaea 로그인 쿠키는 플레이어와 같이 지워지고, 거꾸로 낸 상수는 봇 전역이라 남는다(2026-11-28)."""
    async with aiosqlite.connect(":memory:") as conn:
        await conn.execute("PRAGMA foreign_keys = ON")
        await run_migrations(conn, roots=[("core", Path("migrations/core"))])
        await conn.execute("INSERT INTO players (id, first_seen_at) VALUES ('p1', 't')")
        await conn.execute(
            "INSERT INTO arcaea_sessions (player_id, encrypted_cookie, linked_at) VALUES ('p1', x'00', 't')"
        )
        await conn.execute(
            "INSERT INTO arcaea_const_observed (song_title, difficulty, const, observed_at) VALUES ('A', 'FTR', 9.8, 't')"
        )
        await conn.execute("DELETE FROM players WHERE id = 'p1'")

        sessions = await (await conn.execute("SELECT COUNT(*) FROM arcaea_sessions")).fetchone()
        observed = await (await conn.execute("SELECT COUNT(*) FROM arcaea_const_observed")).fetchone()
        assert sessions is not None and sessions[0] == 0
        assert observed is not None and observed[0] == 1
