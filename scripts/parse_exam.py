"""
KICPA 시험 문제 파싱 통합 파이프라인

각 과목 PDF → page PNG → 문항별 .md → questions.json

Usage:
  python scripts/parse_exam.py 회계학
  python scripts/parse_exam.py 세법
  python scripts/parse_exam.py 경영학
  python scripts/parse_exam.py --answers        # 최종정답 → questions.json 반영
  python scripts/parse_exam.py --all            # 모든 과목 + 정답 반영
  python scripts/parse_exam.py 세법 --force     # 기존 md 무시하고 재변환
"""
import argparse
import base64
import json
import os
import re
import subprocess
import time
from pathlib import Path
from typing import Any

# .env 로드
_env = Path(__file__).parent.parent / ".env"
if _env.exists():
    for _l in _env.read_text(encoding="utf-8").splitlines():
        _l = _l.strip()
        if _l and not _l.startswith("#") and "=" in _l:
            _k, _v = _l.split("=", 1)
            os.environ.setdefault(_k.strip(), _v.strip())

import anthropic
import fitz

ROOT = Path(__file__).parent.parent

# ──────────────────────────────────────────────────────────────────
# 과목 설정
#
# part: PDF 내 한 개의 시험 블록
#   page_range  : (시작, 끝) 페이지 번호 inclusive, 1-indexed
#   max_q       : 이 블록의 최대 문항 번호
#   sections    : [(섹션명, q_start, q_end), ...]  q_end inclusive
#   header_re   : 제거할 헤더/푸터 패턴 목록
#   dot_fix_re  : 두 컬럼 아티팩트 패턴 (None이면 스킵)
#   has_text    : pdftotext로 텍스트 추출 가능 여부
# ──────────────────────────────────────────────────────────────────
SUBJECTS: dict[str, dict[str, Any]] = {
    "회계학": {
        "pdf": "problems/raw_pdfs/회계학_2026_1차.pdf",
        "pages_dir": "problems/pages/회계학_2026_1차",
        "output_dir": "problems/회계학",
        "points": 2.0,
        "has_text": True,
        "parts": [
            {
                "page_range": (1, 15),
                "max_q": 50,
                "sections": [
                    ("재무회계",      1, 35),
                    ("정부회계",     36, 40),
                    ("원가관리회계", 41, 50),
                ],
                "header_re": [
                    r"[①②③④⑤]형 \d+/16\s*\n*회계학\s*\n*제3교시\s*",
                    r"제3교시\s*\n*회계학\s*\n*[①②③④⑤]형 \d+/16\s*",
                    r"책형을 다시 한 번 확인하십시오\.?",
                ],
                "dot_fix_re": r"(?:^|\n)\.(3[124])\s+",
            }
        ],
    },
    "세법": {
        "pdf": "problems/raw_pdfs/세법_2026_1차.pdf",
        "pages_dir": "problems/pages/세법_2026_1차",
        "output_dir": "problems/세법",
        "points": 2.0,
        "has_text": True,
        "parts": [
            {
                "page_range": (1, 7),
                "max_q": 40,
                "sections": [("기업법", 1, 40)],
                "header_re": [
                    r"[①②③④⑤]형 \d+/16\s*\n*세법\s*\n*제2교시\s*",
                    r"제2교시\s*\n*세법\s*\n*[①②③④⑤]형 \d+/16\s*",
                    r"\d+/16\s*\n*세법\s*\n*제2교시\s*",
                    r"제2교시\s*\n*세법\s*\n*\d+/16\s*",
                    r"기업법\s*", r"세법개론\s*",
                    r"다음 문제 풀이에.+\n",
                    r"\(주어진.+최소화된.+\)",
                    r"책형을 다시 한 번 확인하십시오\.?",
                ],
                "dot_fix_re": None,
            },
            {
                "page_range": (8, 15),
                "max_q": 40,
                "sections": [("세법개론", 1, 40)],
                "header_re": [
                    r"[①②③④⑤]형 \d+/16\s*\n*세법\s*\n*제2교시\s*",
                    r"제2교시\s*\n*세법\s*\n*[①②③④⑤]형 \d+/16\s*",
                    r"\d+/16\s*\n*세법\s*\n*제2교시\s*",
                    r"제2교시\s*\n*세법\s*\n*\d+/16\s*",
                    r"기업법\s*", r"세법개론\s*",
                    r"다음 문제 풀이에.+\n",
                    r"\(주어진.+최소화된.+\)",
                    r"책형을 다시 한 번 확인하십시오\.?",
                ],
                "dot_fix_re": None,
            },
        ],
    },
    "경영학": {
        "pdf": "problems/raw_pdfs/경영학_2026_1차.pdf",
        "pages_dir": "problems/pages/경영학_2026_1차",
        "output_dir": "problems/경영학",
        "points": 2.5,
        "has_text": False,   # pdftotext 실패 → Vision 직접 추출
        "parts": [
            {
                "page_range": (1, 7),
                "max_q": 32,
                "sections": [
                    ("경영학일반", 1, 24),
                    ("재무관리",  25, 32),
                ],
            }
        ],
    },
}

ANSWERS_PDF = "problems/raw_pdfs/최종정답확정_2026.pdf"
ANSWERS_PAGES_DIR = "problems/pages/정답_2026"
ANSWERS_JSON = "problems/raw_pdfs/정답_2026.json"

ANSWERS_SUBJECT_MAP = {
    "경영학":  "problems/경영학/questions.json",
    "경제원론": "problems/경제원론/questions.json",
    "기업법":  "problems/세법/questions.json",
    "세법개론": "problems/세법/questions.json",
    "회계학":  "problems/회계학/questions.json",
}

# ──────────────────────────────────────────────────────────────────
# 공통 유틸
# ──────────────────────────────────────────────────────────────────

def _b64(path: Path) -> str:
    with open(path, "rb") as f:
        return base64.standard_b64encode(f.read()).decode()


def _load_env_client() -> anthropic.Anthropic:
    return anthropic.Anthropic()


# ──────────────────────────────────────────────────────────────────
# STEP 1: PDF → PNG
# ──────────────────────────────────────────────────────────────────

def render_pages(pdf: Path, pages_dir: Path, dpi: int = 288) -> int:
    pages_dir.mkdir(parents=True, exist_ok=True)
    doc = fitz.open(str(pdf))
    total = len(doc)
    mat = fitz.Matrix(dpi / 72, dpi / 72)
    rendered = 0
    for i in range(total):
        out = pages_dir / f"page_{i+1:03d}.png"
        if not out.exists():
            doc[i].get_pixmap(matrix=mat).save(str(out))
            rendered += 1
    doc.close()
    print(f"  PNG: {total}페이지 ({rendered}개 새로 렌더링)")
    return total


# ──────────────────────────────────────────────────────────────────
# STEP 2 (text mode): 텍스트 추출 → 문항 분리
# ──────────────────────────────────────────────────────────────────

def _extract_text_pdftotext(pdf: Path, out_txt: Path) -> str:
    if out_txt.exists():
        return out_txt.read_text(encoding="utf-8")
    result = subprocess.run(
        ["pdftotext.exe", "-enc", "UTF-8", str(pdf), str(out_txt)],
        capture_output=True,
    )
    if not out_txt.exists():
        raise RuntimeError(f"pdftotext 실패: {result.stderr.decode(errors='ignore')}")
    return out_txt.read_text(encoding="utf-8")


def _clean_text(text: str, header_patterns: list[str], dot_fix_re: str | None) -> str:
    for pat in header_patterns:
        text = re.sub(pat, "\n", text)
    if dot_fix_re:
        text = re.sub(dot_fix_re, lambda m: f"\n{m.group(1)}. ", text, flags=re.MULTILINE)
    return text


def _split_questions(text: str, max_q: int) -> dict[int, str]:
    pattern = re.compile(r"(?:^|\n)(\d{1,2})\.[ 　]?(?=\S|\n)", re.MULTILINE)
    seen: set[int] = set()
    positions: list[tuple[int, int]] = []
    for m in pattern.finditer(text):
        n = int(m.group(1))
        if 1 <= n <= max_q and n not in seen:
            seen.add(n)
            positions.append((n, m.start()))
    positions.sort(key=lambda x: x[1])
    result: dict[int, str] = {}
    for i, (n, start) in enumerate(positions):
        end = positions[i + 1][1] if i + 1 < len(positions) else len(text)
        content = re.sub(r"\n{3,}", "\n\n", text[start:end].strip())
        result[n] = content
    return result


def _detect_page_map(full_text: str, page_range: tuple[int, int], max_q: int) -> dict[int, int]:
    """form-feed로 페이지 분리 후 문항→페이지 매핑"""
    all_pages = full_text.split("\x0c")
    q_to_page: dict[int, int] = {}
    start_page, end_page = page_range
    for i in range(start_page - 1, min(end_page, len(all_pages))):
        page_text = all_pages[i]
        nums = re.findall(r"(?:^|\n)(\d{1,2})\.[ 　]?(?=\S|\n)", page_text, re.MULTILINE)
        for s in nums:
            n = int(s)
            if 1 <= n <= max_q and n not in q_to_page:
                q_to_page[n] = i + 1   # 1-indexed
    return q_to_page


# ──────────────────────────────────────────────────────────────────
# STEP 3 (text mode): Claude Vision으로 md 변환
# ──────────────────────────────────────────────────────────────────

_REFORMAT_PROMPT = """아래는 KICPA(한국공인회계사) 1차 시험 문제입니다.
첨부된 시험지 페이지 이미지와 raw 텍스트를 참고해서, 해당 문제를 깔끔한 Markdown으로 재작성해 주세요.

규칙:
1. 문제 번호와 본문을 그대로 유지
2. 표는 Markdown 테이블로 변환
3. 불릿 항목(·, ㄱ, ㄴ, ㄷ 등)은 원문 형식 유지
4. 선지(①②③④⑤) 각각 별도 줄로
5. 금액 ￦ 기호 그대로 유지
6. 첫 줄은 반드시 "번호. "으로 시작 (예: "7. 다음 중...")
7. 헤더(#), 설명, 주석 등 추가 내용 금지
8. 출력은 Markdown 텍스트만 (코드블록 없이)

Raw 텍스트:
{raw_text}"""

_EXTRACT_PROMPT = """이 이미지는 KICPA(한국공인회계사) 1차 시험 시험지 페이지입니다.

이 페이지에 있는 모든 문항을 추출해서 아래 형식으로 출력하세요.

형식:
===Q{번호}===
{문항 전체 내용 (Markdown 형식)}
===END===

규칙:
1. 이 페이지의 모든 문항을 빠짐없이 추출
2. 각 문항은 ===Q번호=== 로 시작하고 ===END=== 로 끝냄
3. 표 → Markdown 테이블, 불릿 유지
4. 첫 줄은 "번호. 문항 내용"으로 시작
5. 선지(①②③④⑤) 각각 별도 줄로
6. 헤더/푸터(교시·형·페이지번호) 제외
7. 문항 없으면 ===NONE=== 출력"""

_ANSWER_EXTRACT_PROMPT = """이 이미지는 KICPA 2026년 1차 시험 최종정답 확정표입니다.
모든 과목의 정답을 추출해서 아래 JSON 형식으로 출력하세요.

{
  "경영학": {"1": 5, "2": 2, ...},
  "경제원론": {"1": 1, ...},
  "기업법": {"1": 2, ...},
  "세법개론": {"1": 2, ..., "37": [2,3,5], ...},
  "회계학": {"1": 5, ...}
}

규칙:
1. ①형 정답만 사용
2. 단일 선지 → 정수 (① → 1)
3. 복수 정답 → 정수 배열 ([2,3,5])
4. 문항번호는 문자열 키
5. JSON만 출력"""


def reformat_question(
    q_num: int,
    raw: str,
    page_png: Path,
    client: anthropic.Anthropic,
    model: str = "claude-haiku-4-5-20251001",
) -> str:
    resp = client.messages.create(
        model=model,
        max_tokens=2048,
        messages=[{"role": "user", "content": [
            {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": _b64(page_png)}},
            {"type": "text", "text": _REFORMAT_PROMPT.format(raw_text=raw)},
        ]}],
    )
    return resp.content[0].text.strip()


def extract_page_vision(
    page_png: Path,
    client: anthropic.Anthropic,
    model: str = "claude-haiku-4-5-20251001",
) -> dict[int, str]:
    resp = client.messages.create(
        model=model,
        max_tokens=4096,
        messages=[{"role": "user", "content": [
            {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": _b64(page_png)}},
            {"type": "text", "text": _EXTRACT_PROMPT},
        ]}],
    )
    text = resp.content[0].text.strip()
    if "===NONE===" in text:
        return {}
    result: dict[int, str] = {}
    for m in re.finditer(r"===Q(\d+)===(.*?)===END===", text, re.DOTALL):
        result[int(m.group(1))] = m.group(2).strip()
    return result


# ──────────────────────────────────────────────────────────────────
# STEP 4: 섹션 판별 + md 저장 + questions.json 생성
# ──────────────────────────────────────────────────────────────────

def _section_for(q_num: int, sections: list[tuple[str, int, int]]) -> str:
    for name, start, end in sections:
        if start <= q_num <= end:
            return name
    return sections[-1][0]


def save_md(q_num: int, content: str, section: str, output_dir: Path) -> Path:
    sec_dir = output_dir / section
    sec_dir.mkdir(parents=True, exist_ok=True)
    p = sec_dir / f"{q_num}.md"
    p.write_text(content, encoding="utf-8")
    return p


def build_questions_json(
    meta: list[dict],
    output_dir: Path,
    subject: str,
    year: int,
    points: float,
) -> None:
    data = {
        "subject": subject,
        "year": year,
        "exam_round": 1,
        "total_questions": len(meta),
        "total_points": round(len(meta) * points, 1),
        "_note": "correct_answer는 정답 확인 후 채워주세요 (1~5 정수)",
        "questions": sorted(meta, key=lambda q: q["number"]),
    }
    path = output_dir / "questions.json"
    # 기존 파일이 있으면 correct_answer 유지
    if path.exists():
        old = json.loads(path.read_text(encoding="utf-8"))
        old_answers = {q["number"]: q.get("correct_answer") for q in old.get("questions", [])}
        for q in data["questions"]:
            if q["correct_answer"] is None and old_answers.get(q["number"]) is not None:
                q["correct_answer"] = old_answers[q["number"]]
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"  questions.json: {len(meta)}문항 저장")


# ──────────────────────────────────────────────────────────────────
# 과목별 파이프라인
# ──────────────────────────────────────────────────────────────────

def run_subject(subject_name: str, force: bool = False) -> None:
    cfg = SUBJECTS[subject_name]
    pdf = ROOT / cfg["pdf"]
    pages_dir = ROOT / cfg["pages_dir"]
    output_dir = ROOT / cfg["output_dir"]
    output_dir.mkdir(parents=True, exist_ok=True)

    print(f"\n{'='*50}")
    print(f"[{subject_name}] 파싱 시작")
    print(f"{'='*50}")

    print("\n[1/3] PDF → PNG")
    render_pages(pdf, pages_dir)

    client = _load_env_client()
    all_meta: list[dict] = []

    if cfg["has_text"]:
        # ── 텍스트 모드 ─────────────────────────────────
        txt_path = ROOT / "problems" / "raw_pdfs" / f"extracted_{subject_name}_nolayout.txt"
        print(f"\n[2/3] 텍스트 추출")
        full_text = _extract_text_pdftotext(pdf, txt_path)
        all_pages = full_text.split("\x0c")

        for part in cfg["parts"]:
            p_start, p_end = part["page_range"]
            max_q = part["max_q"]
            sections = part["sections"]

            part_pages = all_pages[p_start - 1 : p_end]
            part_text = "\x0c".join(part_pages)
            part_text = _clean_text(part_text, part["header_re"], part.get("dot_fix_re"))

            questions = _split_questions(part_text, max_q)
            page_map = _detect_page_map(
                "\x0c".join(all_pages),
                (p_start, p_end),
                max_q,
            )

            # 누락 문항 보고
            all_nums = set(range(1, max_q + 1))
            missing = sorted(all_nums - set(questions.keys()))
            section_name = sections[0][0] if len(sections) == 1 else f"{sections[0][0]}~{sections[-1][0]}"
            print(f"  [{section_name}] {len(questions)}문항 감지" + (f", 누락: {missing}" if missing else ""))

            print(f"\n[3/3] Claude Vision md 변환 [{section_name}]")
            for n in sorted(questions.keys()):
                section = _section_for(n, sections)
                md_path = output_dir / section / f"{n}.md"

                if not force and md_path.exists() and md_path.stat().st_size > 100:
                    first = md_path.read_text(encoding="utf-8").split("\n")[0]
                    if re.match(r"^\d+\.", first):
                        rel = str(md_path.relative_to(ROOT)).replace("\\", "/")
                        all_meta.append(_q_meta(n, section, rel, cfg["points"]))
                        continue

                page_num = page_map.get(n)
                if page_num is None:
                    print(f"  Q{n:02d}: 페이지 매핑 없음, 건너뜀")
                    continue

                page_png = pages_dir / f"page_{page_num:03d}.png"
                print(f"  Q{n:02d} (page {page_num})...", end=" ", flush=True)
                try:
                    md = reformat_question(n, questions[n], page_png, client)
                    md_path = save_md(n, md, section, output_dir)
                    print("완료")
                except Exception as e:
                    save_md(n, questions[n], section, output_dir)
                    print(f"실패({e}), raw 저장")

                rel = str((output_dir / section / f"{n}.md").relative_to(ROOT)).replace("\\", "/")
                all_meta.append(_q_meta(n, section, rel, cfg["points"]))
                time.sleep(0.3)

    else:
        # ── Vision 전용 모드 ─────────────────────────────
        for part in cfg["parts"]:
            p_start, p_end = part["page_range"]
            sections = part["sections"]
            max_q = part["max_q"]

            print(f"\n[2-3/3] Vision 추출 (pages {p_start}-{p_end})")
            collected: dict[int, str] = {}

            for page_num in range(p_start, p_end + 1):
                page_png = pages_dir / f"page_{page_num:03d}.png"
                if not page_png.exists():
                    continue
                print(f"  page {page_num}...", end=" ", flush=True)
                try:
                    qs = extract_page_vision(page_png, client)
                    # 이미 수집된 문항은 첫 번째 형(型) 우선
                    new = {n: v for n, v in qs.items() if n not in collected}
                    collected.update(new)
                    print(f"{sorted(qs.keys())}")
                except Exception as e:
                    print(f"실패: {e}")
                time.sleep(0.5)

            missing = [n for n in range(1, max_q + 1) if n not in collected]
            if missing:
                print(f"  누락 {missing} → Sonnet으로 재시도")
                # 누락 문항이 있는 페이지를 Sonnet으로 재시도
                retry_pages = set()
                for n in missing:
                    # 근처 페이지 추측 (균등 분포 가정)
                    approx = p_start + int((n - 1) / max_q * (p_end - p_start + 1))
                    retry_pages.add(max(p_start, min(p_end, approx)))
                for page_num in sorted(retry_pages):
                    page_png = pages_dir / f"page_{page_num:03d}.png"
                    print(f"  Sonnet: page {page_num}...", end=" ", flush=True)
                    try:
                        qs = extract_page_vision(page_png, client, model="claude-sonnet-4-6")
                        new = {n: v for n, v in qs.items() if n not in collected}
                        collected.update(new)
                        print(f"{sorted(qs.keys())}")
                    except Exception as e:
                        print(f"실패: {e}")
                    time.sleep(0.5)

            for n, content in sorted(collected.items()):
                if not force and (output_dir / _section_for(n, sections) / f"{n}.md").exists():
                    continue
                section = _section_for(n, sections)
                md_path = save_md(n, content, section, output_dir)
                rel = str(md_path.relative_to(ROOT)).replace("\\", "/")
                all_meta.append(_q_meta(n, section, rel, cfg["points"]))

    build_questions_json(all_meta, output_dir, subject_name, 2026, cfg["points"])
    print(f"\n[{subject_name}] 완료")


def _q_meta(n: int, section: str, rel_path: str, points: float) -> dict:
    return {
        "number": n,
        "section": section,
        "type": "multiple_choice",
        "choices": [1, 2, 3, 4, 5],
        "correct_answer": None,
        "points": points,
        "topic": None,
        "question_path": rel_path,
        "image_paths": [],
        "has_calculation": False,
    }


# ──────────────────────────────────────────────────────────────────
# 정답 파이프라인
# ──────────────────────────────────────────────────────────────────

def run_answers() -> None:
    print("\n[정답] 최종정답 확정표 파싱 시작")
    ans_pdf = ROOT / ANSWERS_PDF
    ans_pages_dir = ROOT / ANSWERS_PAGES_DIR
    ans_json_path = ROOT / ANSWERS_JSON

    print("  PDF → PNG")
    render_pages(ans_pdf, ans_pages_dir)

    client = _load_env_client()

    if ans_json_path.exists():
        print("  기존 정답 JSON 사용")
        answers = json.loads(ans_json_path.read_text(encoding="utf-8"))
    else:
        print("  Claude Vision으로 정답 추출...")
        page_pngs = sorted(ans_pages_dir.glob("page_*.png"))
        content = [
            {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": _b64(p)}}
            for p in page_pngs
        ]
        content.append({"type": "text", "text": _ANSWER_EXTRACT_PROMPT})
        resp = client.messages.create(
            model="claude-sonnet-4-6", max_tokens=4096,
            messages=[{"role": "user", "content": content}],
        )
        m = re.search(r"\{[\s\S]+\}", resp.content[0].text)
        if not m:
            raise ValueError("정답 JSON 파싱 실패")
        answers = json.loads(m.group())
        ans_json_path.write_text(json.dumps(answers, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"  정답 저장: {ans_json_path.name}")

    # 세법 JSON은 기업법+세법개론 통합 처리
    세법_path = ROOT / ANSWERS_SUBJECT_MAP["기업법"]
    세법_data = json.loads(세법_path.read_text(encoding="utf-8")) if 세법_path.exists() else None

    for subject, ans_map in answers.items():
        if subject in ("기업법", "세법개론"):
            if 세법_data is None:
                print(f"  세법/{subject}: questions.json 없음")
                continue
            updated = sum(
                1 for q in 세법_data["questions"]
                if q["section"] == subject and str(q["number"]) in ans_map
                and _apply_answer(q, ans_map[str(q["number"])])
            )
            print(f"  세법/{subject}: {updated}문항")
            continue

        json_path = ROOT / ANSWERS_SUBJECT_MAP.get(subject, "")
        if not json_path.exists():
            print(f"  {subject}: questions.json 없음, 건너뜀")
            continue
        data = json.loads(json_path.read_text(encoding="utf-8"))
        updated = sum(
            1 for q in data["questions"]
            if str(q["number"]) in ans_map and _apply_answer(q, ans_map[str(q["number"])])
        )
        json_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"  {subject}: {updated}문항")

    if 세법_data:
        세법_path.write_text(json.dumps(세법_data, ensure_ascii=False, indent=2), encoding="utf-8")

    print("[정답] 완료")


def _apply_answer(q: dict, val: Any) -> bool:
    q["correct_answer"] = val
    if isinstance(val, list):
        q["type"] = "multiple_select"
    return True


# ──────────────────────────────────────────────────────────────────
# CLI
# ──────────────────────────────────────────────────────────────────

def main() -> None:
    parser = argparse.ArgumentParser(description="KICPA 시험 문제 파싱 파이프라인")
    parser.add_argument("subject", nargs="?", choices=list(SUBJECTS.keys()), help="파싱할 과목")
    parser.add_argument("--answers", action="store_true", help="최종정답 → questions.json 반영")
    parser.add_argument("--all", action="store_true", help="모든 과목 파싱 + 정답 반영")
    parser.add_argument("--force", action="store_true", help="기존 md 파일 무시하고 재변환")
    args = parser.parse_args()

    if args.all:
        for name in SUBJECTS:
            run_subject(name, force=args.force)
        run_answers()
    elif args.answers:
        run_answers()
    elif args.subject:
        run_subject(args.subject, force=args.force)
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
