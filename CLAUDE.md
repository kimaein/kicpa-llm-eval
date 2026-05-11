# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

이 프로젝트는 한국공인회계사(KICPA) 1차 시험 문제를 여러 LLM에게 풀게 하여 모델 성능을 비교하는 평가 프레임워크입니다.

Inspired by [hehee9/2026-CSAT](https://github.com/hehee9/2026-CSAT) — 수능 LLM 풀이 프로젝트의 구조를 KICPA에 맞게 변형.

### Scope

- **시험**: KICPA 1차
- **과목**: 회계학, 세법, 경영학(재무관리 포함), 경제원론, 상법
- **평가 대상 모델**: Claude / GPT / Gemini 시리즈 (config로 확장)
- **평가 방식**: API 호출 → 정답 추출 → 채점 → 시각화

### Why not fork the original repo?

수능 → KICPA로 도메인이 바뀌면서 데이터 스키마, 채점 로직, 시각화 모두 새로 짜야 해서 fork보다 새로 시작이 깔끔함. 다만 `api_solver.py`의 멀티 LLM 클라이언트 추상화 패턴은 원본을 참고함.

---

## Data Structure

### `problems/` 폴더 (gitignored)

저작권 보호를 위해 git에 올리지 않음. 회계사 기출은 한국공인회계사회 공식 사이트에서 PDF로 받을 수 있음.

```
problems/
├── 회계학/
│   ├── 재무회계/
│   │   ├── 1.txt        # 문제 본문 (지문 + 발문 + 선지)
│   │   ├── 2.txt
│   │   └── ...
│   ├── 원가관리회계/
│   ├── 정부회계/
│   └── questions.json   # 메타데이터
├── 세법/
│   ├── 국세기본법/
│   ├── 법인세법/
│   ├── 소득세법/
│   ├── 부가가치세법/
│   └── questions.json
├── 경영학/
│   ├── 경영학일반/
│   ├── 재무관리/
│   └── questions.json
├── 경제원론/
│   └── questions.json
├── 상법/
│   └── questions.json
└── images/
    ├── 회계학/
    │   └── 5_01.png     # {문항번호}_{이미지번호}.png
    └── 세법/
```

### `questions.json` 스키마

```json
{
  "subject": "회계학",
  "section": "재무회계",
  "year": 2024,
  "exam_round": 1,
  "questions": [
    {
      "number": 1,
      "type": "multiple_choice",
      "choices": [1, 2, 3, 4, 5],
      "correct_answer": 3,
      "points": 2.5,
      "topic": "재무회계 - 재고자산",
      "question_path": "problems/회계학/재무회계/1.txt",
      "image_paths": [],
      "has_calculation": true
    }
  ]
}
```

**필드 설명**:
- `type`: `multiple_choice` (단일 정답) 또는 `multiple_select` (모두 고른 것 - ㄱㄴㄷ)
- `correct_answer`: 정수 (`multiple_choice`) 또는 정수 배열 (`multiple_select`)
- `topic`: 세부 주제 (분석 시 grouping용)
- `has_calculation`: 계산형 여부 (KICPA는 계산문제 비중 높음 — 분석 시 유용)

### 수능 repo와의 차이

| 항목 | 수능 | KICPA |
|---|---|---|
| 과목 수 | 7개 (국·수·영·한국사·탐구 4과목) | 5개 (회계학·세법·경영학·경제·상법) |
| 배점 | 과목별 다름 | 1차는 거의 2.5점 균일 (40문제 100점) |
| 문제 유형 | 객관식 + 일부 단답형 | 거의 5지선다 (계산형 비중 매우 높음) |
| 이미지 | 그래프·도표·그림 많음 | 표(재무제표·세율표) 위주 |
| 채점 | 단순 일치 | 단순 일치 + 일부 "모두 고른 것" 처리 |

---

## API Solver

### `scripts/api_solver.py`

여러 LLM API에 문제를 보내고 답안을 수집하는 메인 스크립트.

### Architecture

```
problems/ (questions.json + .txt + images)
    ↓
KICPASolver → APIClient (Anthropic / OpenAI / Google)
    ↓
APIResponse → results/{모델명}_{과목}_{영역}.json
```

### Key Classes

- `Question`: 문제 메타데이터 + 텍스트 로딩
- `ModelConfig`: API 키, 모델 ID, rate limit 설정
- `APIClient`: 추상 베이스 클래스
- `AnthropicClient`, `OpenAIClient`, `GoogleClient`: API별 구현체
- `KICPASolver`: 오케스트레이터

### Running

```bash
# 사용 가능한 모델 목록
python scripts/api_solver.py --list-models

# 특정 과목/영역 풀기
python scripts/api_solver.py --subject 회계학 --section 재무회계

# 특정 모델만
python scripts/api_solver.py --subject 세법 --section 법인세법 \
  --models "Claude Opus 4.5" "GPT-5.1"

# 전체 과목 일괄 실행
python scripts/api_solver.py --all
```

### Adding a New Model

`config.json`에 모델 추가:

```json
{
  "name": "GPT-5.1 high",
  "api_type": "openai",
  "api_key_env": "OPENAI_API_KEY",
  "model_id": "gpt-5.1",
  "reasoning_effort": "high",
  "max_tokens": 128000,
  "rate_limit_rpm": 10
}
```

`api_type`이 `openai`면 OpenAIClient 사용. DeepSeek/Grok 등 OpenAI 호환 API는 `base_url`만 추가하면 됨.

---

## Scoring

### `scripts/score.py`

LLM 응답에서 답안을 추출하고 채점.

### 답안 추출 로직

1. 응답 끝의 `정답: X` 또는 `Answer: X` 패턴 우선
2. `### 정답` / `## 정답` 헤더 아래 첫 줄
3. 마지막에 등장한 ①~⑤ 또는 1~5 단일 숫자
4. `multiple_select`의 경우 ㄱ,ㄴ,ㄷ 추출

추출 실패 → 오답 처리.

### 채점

```bash
python scripts/score.py --results results/Claude_회계학_재무회계.json
python scripts/score.py --all  # 모든 결과 집계
```

출력: `all_results.json` (모든 모델 × 과목 × 영역 점수 통합)

---

## Visualization

### `scripts/generate_charts.py`

원본 repo와 유사하지만 KICPA용 차트 추가:

1. **종합 성적** (5과목 합산, 500점 만점)
2. **과목별 성적**
3. **영역별 정답률** (예: 회계학 → 재무회계 / 원가관리회계 / 정부회계)
4. **계산문제 vs 비계산문제** 정답률
5. **비용 효율성** (토큰 비용 vs 점수)

```bash
python scripts/generate_charts.py
python scripts/generate_charts.py --subjects 회계학
```

---

## Configuration

### `config.json` (gitignored)

`config.example.json` 복사해서 만들기. API 키는 환경변수에서 읽음 (`.env` 파일).

### `.env`

```
ANTHROPIC_API_KEY=sk-ant-...
OPENAI_API_KEY=sk-...
GOOGLE_API_KEY=...
```

---

## Coding Conventions

### 주석 스타일 (Doxygen / KDoc)

```python
"""
@brief 함수에 대한 간단한 설명
@param param_name 파라미터 설명
@return 반환값 설명
@throws ExceptionType 예외 발생 조건
"""
```

### 헬퍼 함수 네이밍

내부 헬퍼는 `_` prefix:

```python
def process_question(q):     # public
    ...

def _extract_answer(text):    # internal
    ...
```

### Type hints 필수

```python
def load_questions(path: Path) -> list[Question]:
    ...
```

---

## Development Workflow

1. **문제 입력**: PDF에서 OCR → `problems/{과목}/{영역}/{N}.txt` 저장
2. **메타 입력**: `questions.json`에 정답·배점 기록
3. **API 키 세팅**: `.env`에 키 입력
4. **솔버 실행**: `python scripts/api_solver.py --subject ... --section ...`
5. **채점**: `python scripts/score.py --all`
6. **시각화**: `python scripts/generate_charts.py`

---

## Copyright & License

- 본 repo는 MIT 라이선스
- KICPA 기출문제는 **한국공인회계사회(KICPA)** 저작물
- 본 저장소는 문제 원본을 포함하지 않으며, 모델 답변 결과와 분석 데이터만 포함
- `problems/` 폴더는 `.gitignore`에 등록되어 있음

---

## TODO (다음 작업)

- [ ] `api_solver.py` 기본 구현 (Anthropic/OpenAI/Google 클라이언트)
- [ ] `score.py` 답안 추출 로직
- [ ] 회계학 재무회계 파일럿 (10문제 정도)
- [ ] `generate_charts.py` 기본 차트
- [ ] GitHub Pages 대시보드 (`web/`)
