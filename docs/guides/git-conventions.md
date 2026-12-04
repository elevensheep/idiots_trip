# Git 컨벤션

이 저장소의 브랜치, 커밋, Pull Request(PR) 작성 규칙을 정한다. 원격 기본 브랜치인 `main`과 작업 브랜치로 운영한다.

## 브랜치

- `main`: 병합이 완료된 기본 브랜치. 원격 저장소의 기본 브랜치를 기준으로 한다.
- 작업은 `main`에서 새 브랜치를 만들어 진행한다.
- 하나의 브랜치는 하나의 목적을 다룬다. 별도의 `develop` 브랜치는 두지 않는다.
- 기존 원격 이력에서 작업 브랜치를 만들고 변경은 PR로 병합한다.

브랜치 이름은 `<type>/<short-description>` 형식으로 작성한다. 설명은 영문 소문자와 하이픈을 사용하고, 관련 이슈가 있다면 번호를 포함할 수 있다.

| 종류 | 용도 | 예시 |
| --- | --- | --- |
| `feat` | 기능 추가 | `feat/activity-recommendation` |
| `fix` | 오류 수정 | `fix/course-budget-calculation` |
| `docs` | 문서 작성·수정 | `docs/git-conventions` |
| `refactor` | 동작 변경 없이 구조 개선 | `refactor/recommendation-filter` |
| `test` | 테스트 추가·수정 | `test/course-duration` |
| `chore` | 설정·도구·의존성 관리 | `chore/project-setup` |

이슈 번호를 넣는 예: `feat/42-activity-recommendation`.

## 커밋 메시지

Conventional Commits 형식을 사용한다. 타입과 선택적 범위는 영어, 설명과 본문은 한국어로 작성한다.

```text
<type>(<scope>): <변경 내용>

<필요한 경우 변경 이유와 영향>

<관련 이슈 또는 호환성 변경 안내>
```

- 범위(`scope`)는 선택 사항이다. 사용한다면 `recommendation`, `course`, `docs`처럼 변경 영역을 적는다.
- 제목은 한 줄로 간결하게 쓰고 마침표를 붙이지 않는다. 가능하면 72자 이내로 작성한다.
- `수정`, `작업 중` 같은 표현 대신 무엇이 바뀌었는지 적는다.
- 하나의 커밋은 하나의 논리적 변경을 담는다. 관련 없는 문서 수정이나 리팩터링을 기능 변경과 섞지 않는다.
- 이유나 영향이 제목만으로 드러나지 않을 때 본문을 추가한다.

| 타입 | 사용 기준 | 예시 |
| --- | --- | --- |
| `feat` | 사용자 기능 추가 | `feat(course): 활동 교체 기능 추가` |
| `fix` | 잘못된 동작 수정 | `fix(course): 복귀 이동 시간을 총시간에 반영` |
| `docs` | 문서 변경 | `docs: Git 컨벤션 추가` |
| `refactor` | 기능 변화 없는 코드 구조 개선 | `refactor(recommendation): 조건 필터 분리` |
| `test` | 테스트 추가·수정 | `test(course): 예산 초과 검증 추가` |
| `style` | 코드 포맷·공백 등 동작에 영향 없는 변경 | `style: 코드 포맷 정리` |
| `chore` | 의존성·도구·일반 설정 변경 | `chore: 린터 설정 추가` |
| `build` | 빌드 시스템·배포 산출물 생성 설정 변경 | `build: 프로덕션 빌드 설정 추가` |
| `ci` | CI 워크플로 변경 | `ci: PR 검사 워크플로 추가` |
| `perf` | 성능 개선 | `perf(recommendation): 중복 장소 조회 제거` |
| `revert` | 기존 커밋 되돌림 | `revert: 활동 교체 기능 되돌림` |

화면 디자인이나 사용자 동작의 변경은 목적에 따라 `feat` 또는 `fix`를 사용한다. `style`은 코드 형식 변경에 사용한다.

호환성을 깨는 변경은 타입 또는 범위 뒤에 `!`를 붙이고, 본문 아래에 `BREAKING CHANGE:`로 영향과 필요한 대응을 적는다.

```text
feat(course)!: 코스 비용 응답을 항목별 구조로 변경

BREAKING CHANGE: totalCost 대신 costs.total을 사용해야 함
```

위 API 이름과 이슈 번호는 형식 예시이며 확정된 구현 명세가 아니다.

## PR과 병합

- PR 대상은 `main`로 한다.
- PR 제목도 커밋 메시지 형식을 따른다. Squash merge 시 최종 커밋 제목으로 사용한다.
- 본문에는 변경 목적, 주요 내용, 확인 방법과 결과를 적는다. UI 변경이 있으면 필요한 화면 자료를 첨부한다.
- 관련 이슈가 있으면 연결한다. 병합으로 해결되는 이슈에만 `Closes #42` 같은 종료 키워드를 사용한다.
- 협업 시 작성자 외 1명 이상의 리뷰 승인을 받은 뒤 병합한다. 1인 개발에서는 자체 검토 후 병합한다.
- 설정된 자동 검사가 있다면 통과해야 한다. 미실행한 검증은 사유를 적는다.
- 기본 병합 방식은 **Squash merge**로 하여 PR 하나를 논리적 커밋 하나로 남긴다.
- 병합 후 작업 브랜치는 정리한다.

PR 본문 예시:

```markdown
## 변경 목적

여행 중 조건이 달라졌을 때 활동 하나만 바꿀 수 있도록 한다.

## 주요 변경

- 활동 교체 후보 표시
- 교체 후 코스 시간과 비용 재계산

## 확인

- 활동 교체 후 나머지 활동이 유지되는지 확인
- 총시간과 비용이 갱신되는지 확인

## 관련 이슈

Closes #42
```

## 기본 작업 순서

아래는 원격 `main`에 첫 커밋이 올라간 이후의 예시다. 진행 중인 변경을 먼저 정리하고 실행한다.

```bash
git switch main
git pull --ff-only origin main
git switch -c docs/git-conventions

# 파일 수정 후 변경 내용을 확인하고 필요한 파일만 추가한다.
git diff
git add docs/guides/git-conventions.md docs/README.md
git diff --cached
git commit -m "docs: Git 컨벤션 추가"
git push -u origin docs/git-conventions

# GitHub에서 main를 대상으로 PR을 생성한다.
```

작업 중 기본 브랜치의 변경을 반영해야 한다면 작업 내용을 커밋한 뒤 `git fetch origin`, `git merge origin/main` 순서로 실행한다. 충돌을 해결한 경우 관련 동작을 다시 확인한다.

## 커밋 전 확인

- 변경 파일과 스테이징 내용을 확인하고, 작업과 관련된 파일만 포함한다.
- 비밀번호, API 키, 인증서, 실제 자격 증명이 담긴 `.env` 파일을 포함하지 않는다. 공유 설정 예시는 비밀 값 없이 작성한다.
- 생성물·캐시·로컬 설정은 프로젝트의 `.gitignore` 기준에 맞춘다.
- 코드 변경은 영향받는 동작과 설정된 검사를 확인한다. 문서 변경은 내용과 링크를 확인한다.
- 공유된 브랜치의 이력을 임의로 다시 쓰지 않는다. 특히 `main`에는 강제 푸시하지 않는다.
