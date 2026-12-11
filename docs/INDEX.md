# 경로 색인

상태 태그: **관리대상**(계속 갱신됨) · 보존(참고용, 삭제 안 함) · 재생성 가능(언제든 지워도 됨) · **읽기전용**

문서를 어디에 쓸지는 `docs/doc-guide.md`를 따른다.

| 경로 | 설명 | 상태 |
|---|---|---|
| `CLAUDE.md` | 세션마다 자동 로드 — 스택·범위·제약 요약 + 문서 포인터 | **관리대상** |
| `docs/INDEX.md` · `docs/doc-guide.md` | 이 문서 · 문서 관리 지침 | **관리대상** |
| `docs/start.md` / `docs/end.md` | 세션 시작·종료 체크리스트(검증 명령은 `end.md` §1) | **관리대상** |
| `docs/plan.md` | 범위 · 작업 단계 · 결정 기록 · 리스크 | **관리대상** |
| `docs/plan/` | 날짜별 계획 수정(`YYYY-MM-DD_수정.md`) — 계획 밖에서 더한 단계의 상세. `plan.md` §4가 단계마다 가리킨다 | **관리대상** |
| `docs/conventions.md` · `docs/pitfalls.md` | 개발 규칙 · 겪은 함정 | **관리대상** |
| `docs/design/` | 기준 설계서: `00-core.md`(코어) + `skills/<스킬>.md` 22개 | **관리대상** |
| `docs/reference/` | CHUNITHM-NET·maimai DX NET(`maimai-net/`, 개인 정보를 지움) 페이지·Arcaea Online API 응답(`arcaea-online/`, 개인 정보를 지움)·Chunimaru 응답·업데이트 공지(`chunithm-updates/`·`maimai-updates/`) 저장본 — 파서 시험이 읽는다 | **읽기전용** |
| `docs/persona/yuni-lines/` | 유니 일본어 대사 원문: `uni/`(유니)·`navi/`(나비)·`setting/`(설정 안내문). 말투 튜닝 자료, 봇은 읽지 않는다 | **관리대상** |
| `skills/yuni-lore/lore.md` | 유니 설정집(우리말, 구간·스포일러 구분). `yuni-lore` 스킬의 `read_lore`가 읽는다 | **관리대상** |
| `progress/` | 날짜별 작업 일지(`YYYY-MM-DD.md`) — 실제 작업의 유일한 확정 기록 | **관리대상** |
| `core/` | 입구·에이전트·도구 실행기·레지스트리·이벤트·예약·LLM 어댑터 | **관리대상** |
| `services/common/` (aime 로그인 `aime_auth`·계정 쿠키 틀 `account_cookies`·`sega_cookies` 포함) · `services/game/` · `services/chunithm/` · `services/maimai/` · `services/arcaea/` | 공통 서비스 · 게임 공통 틀(기록·동기화 자료형 `sync_types`·곡 DB 틀·용어 `terms`·표 칸·프로필·등록부·builder·NET 설정 페이지 틀 `net_settings`·플레이 횟수 저장·수집 `play_counts`) · 츄니즘 전용(`data/terms.yaml`·`data/linked_verse.yaml`·한글 곡 별칭 `data/song_aliases_ko.yaml` 포함) · maimai 전용(곡 DB·프로필·레이팅 계산·NET 파서와 어댑터 `parser`·`maimai_net`·`sync_snapshot`·설정·즐겨찾기 `user_option`·용어 사전 `data/terms.yaml`) · Arcaea 전용(프로필·포텐셜 `rating`·곡 DB `songdb`(DoriTran 자료 캐시 + Tachi 보충 `tachi` + 영문 팬 위키 보충 `fanwiki` + 거꾸로 낸 상수)·Arcaea Online 접속 `arcaea_net`·용어 사전 `data/terms.yaml`) | **관리대상** |
| `skills/` | 스킬 폴더(`SKILL.md`·`skill.py`·`migrations/`·`tests/`), `_template/` | **관리대상** |
| `prompts/` | `rules.md`(규칙) · `persona.md`(말투) — 모델에 그대로 들어간다 | **관리대상** |
| `migrations/core/` | 코어·서비스 SQL. 적용한 파일은 고치지 않는다 | **관리대상** |
| `scripts/` | `sync_upstream.py`(third_party 교체) · `eval_agent.py`·`eval_scenarios.py`(해석 평가와 그 시나리오, 운영 모델로 LLM 호출) · `clear_global_commands.py`(옛 전역 슬래시 정리) · `replay_mention.py`(운영 멘션 재현: DB 복사본 + 운영 조립 + 디스코드 실제 대화) | **관리대상** |
| `tests/` | 코어·서비스 시험, `fixtures/`(연습·불량 스킬), `support/fake_llm.py` | **관리대상** |
| `third_party/chuni_penguin/` | chuni-penguin에서 가져온 코드 + 시드. `database/seeds/songs.json`(7.5MB)은 열지 않는다 | **읽기전용** |
| `third_party/patches/` | 가져온 코드에 자동 적용하는 패치와 이유 | **관리대상** |
| `.claude/settings.json` | 프로젝트 Claude Code 설정 — `songs.json` 읽기 차단 | **관리대상** |
| `Dockerfile` · `docker-compose.yml` · `pyproject.toml` · `uv.lock` · `.env.example` | 빌드·운영·의존성·환경 변수 틀(값 없음) | **관리대상** |
| `data/` | 운영 DB·캐시·로그(`yuni.db`, `http_cache.sqlite`, `images/`(재킷·캐릭터 그림 캐시, 지워도 안전), `logs/yuni.log` — 5MB씩 6개 돌려 씀) — git 제외 | 보존(운영) |
| `temp/` | 임시 파일·컨텍스트 스냅샷 — git 제외 | 재생성 가능 |
