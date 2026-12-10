# AI 유튜브 인기 영상 수집기

AI로 만든 유튜브 영상을 키워드별로 조회수 순으로 모아 CSV로 저장합니다.
Python 3만 있으면 되고, 따로 설치할 패키지는 없습니다.

## 폴더 구조 (유튜브마스터 진행 순서)

| 폴더 | 단계 | 만드는 사람 |
|---|---|---|
| `1_results/` | 인기 영상 조회 결과 CSV, 썸네일 | 기획자 (`scripts/youtube_ai_trends.py`) |
| `2_plans/` | 기획안 `<기본이름>.txt` | 기획자 |
| `3_prompts/` | Veo 8초 클립 프롬프트 `<기본이름>/<기본이름>_1.txt` …, 롱폼 콘티 `<기본이름>_conti.txt`(AI 클립 + 파생 컷 순서) | 연출자 |
| `4_clips/` | Veo에서 생성한 클립 `<기본이름>_<n>.mp4` + `제작기록.txt` (직접 넣을 땐 파일 이름 자유) | 제작자 (브라우저로 Flow 조작) 또는 사용자 |
| `5_videos/` | 완성 영상, 편집 기록, 업로드 기록 (`shorts/`: 쇼츠, `longform/`: 가로 롱폼·모음집, 롱폼의 파생 컷은 `cuts/` — `scripts/make_cut.py`) | 편집자, 업로더 |
| `6_reports/` | 채널 분석·운영 전략 리포트 | 분석가 (`scripts/youtube_analytics.py`) |
| `7_characters/` | 다시 쓸 수 있는 캐릭터 이미지·설명 `<영문이름>/` + `목록.txt` | 제작자 (Flow 캐릭터 만들기) |
| `scripts/` | 파이썬 도구 모음 | |
| `config/` | API 키, 텔레그램, 유튜브 OAuth (깃 제외) | |
| `docs/` | 설정 안내서 | |

`1_results/` ~ `6_reports/`의 생성 결과물(기획안, 프롬프트, 클립, 영상, 리포트)은 깃허브에 올리지 않습니다. 폴더 구조만 `.gitkeep`으로 남깁니다.

`<기본이름>` = `날짜_한글영상이름` (예: `20261117_우산고양이`). 모든 단계 폴더에서 같은 이름을 씁니다.
스크립트는 저장소 루트에서 `python3 scripts/<파일>.py` 형식으로 실행합니다.

## 1. YouTube API 키 발급 (최초 1회, 약 5분)

1. https://console.cloud.google.com 에 Google 계정으로 로그인
2. 상단 프로젝트 선택 → **새 프로젝트** → 이름 입력(예: `youtube-research`) → 만들기
3. 왼쪽 메뉴 **API 및 서비스 → 라이브러리** → `YouTube Data API v3` 검색 → **사용**
4. **API 및 서비스 → 사용자 인증 정보** → **+ 사용자 인증 정보 만들기 → API 키**
5. 생성된 키 복사
6. (권장) 키 옆 **수정** → *API 제한사항*에서 `YouTube Data API v3`만 선택 → 저장

> 무료이며 결제 정보 없이 사용할 수 있습니다. 하루 10,000 유닛까지 무료입니다.

## 2. 키 설정

API 키는 `config/` 폴더의 JSON 파일로 관리합니다.

```bash
cp config/google_api_keys.json.example config/google_api_keys.json
```

`config/google_api_keys.json` 파일을 열어 키를 넣습니다.

```json
{
  "youtube_api_key": "발급받은_API_키"
}
```

## 3. 실행

기본 실행 (AI 관련 키워드 8개, 최근 90일):

```bash
python3 scripts/youtube_ai_trends.py
```

한국 영상만, 최근 30일:

```bash
python3 scripts/youtube_ai_trends.py --region KR --lang ko --days 30
```

원하는 키워드로 Shorts만, 아웃라이어 비율 순 정렬:

```bash
python3 scripts/youtube_ai_trends.py -k "AI 고양이" "AI ASMR" "Veo 3" --shorts-only --sort outlier_ratio
```

결과는 `1_results/` 폴더에 CSV로 저장되며 엑셀에서 바로 열 수 있습니다.

## 옵션

| 옵션 | 설명 | 기본값 |
|---|---|---|
| `-k`, `--keywords` | 검색 키워드 (여러 개, 공백 포함 시 따옴표) | AI 키워드 8개 |
| `--days` | 최근 며칠 이내 업로드 | 90 |
| `--max` | 키워드당 최대 영상 수 | 50 |
| `--region` | 국가 코드 (KR, US, JP…) | 전체 |
| `--lang` | 언어 코드 (ko, en…) | 전체 |
| `--shorts-only` | 3분 이하 Shorts만 | 끔 |
| `--sort` | `views` / `outlier_ratio` / `views_per_day` | views |
| `-o`, `--output` | CSV 저장 경로 | 1_results/ai_videos_날짜.csv |

## CSV 컬럼 보는 법

- **outlier_ratio**: 조회수 ÷ 구독자 수. **10 이상**이면 채널 규모와 상관없이 포맷 자체가 터진 영상이라 따라 해볼 가치가 큽니다.
- **views_per_day**: 하루 평균 조회수. 최근 영상끼리 비교할 때 유용합니다.
- **like_rate_%**: 좋아요 ÷ 조회수. 시청자 반응이 얼마나 좋은지 보여줍니다.
- **matched_keywords**: 이 영상이 걸린 검색 키워드들.

## API 사용량

- 키워드 1개당 50개 검색 = 100 유닛 → 기본 실행 시 약 **810 유닛**
- 하루 10,000 유닛이므로 기본 설정으로 하루 약 12번 실행 가능

## 참고

- 검색 결과에는 AI로 만들지 않은 영상도 섞여 있을 수 있으니 상위 영상은 직접 확인하세요.
- `config/google_api_keys.json` 파일(API 키)은 다른 사람과 공유하거나 깃허브에 올리지 마세요.

## 유튜브 자동 업로드 (선택)

완성 영상을 유튜브에 **비공개**로 올리는 `scripts/youtube_upload.py`가 있습니다 (표준 라이브러리만 사용).
OAuth 클라이언트 설정과 최초 로그인이 필요합니다: [docs/youtube_upload_setup.md](docs/youtube_upload_setup.md)

```bash
python3 scripts/youtube_upload.py --auth     # 최초 1회 로그인
python3 scripts/youtube_upload.py --check    # 설정 확인
```
