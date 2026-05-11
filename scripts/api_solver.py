"""
@brief KICPA 1차 시험 문제를 여러 LLM API에 보내고 답안을 수집하는 메인 스크립트

@usage
    python scripts/api_solver.py --list-models
    python scripts/api_solver.py --subject 회계학 --section 재무회계
    python scripts/api_solver.py --subject 세법 --section 법인세법 --models "Claude Opus 4.5"
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field, fields, asdict
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from tqdm import tqdm

# API SDKs - lazy imported so missing ones don't break --list-models
try:
    import anthropic
except ImportError:
    anthropic = None

try:
    from openai import OpenAI
except ImportError:
    OpenAI = None

try:
    from google import genai
    from google.genai import types as genai_types
except ImportError:
    genai = None
    genai_types = None


# ============================================================================
# Data classes
# ============================================================================

@dataclass
class Question:
    """
    @brief 문제 하나에 대한 메타데이터 + 텍스트 로더
    """
    number: int
    type: str  # "multiple_choice" | "multiple_select"
    choices: list[int]
    correct_answer: int | list[int]
    points: float
    topic: str
    question_path: str
    image_paths: list[str] = field(default_factory=list)
    has_calculation: bool = False

    def load_text(self, base_dir: Path) -> str:
        """@brief 문제 본문 텍스트 파일에서 읽어옴"""
        path = base_dir / self.question_path
        if not path.exists():
            raise FileNotFoundError(f"Question file not found: {path}")
        return path.read_text(encoding="utf-8")

    def load_images(self, base_dir: Path) -> list[Path]:
        """@brief 첨부된 이미지 경로 리스트 반환 (실제 파일 존재 검증)"""
        paths = []
        for rel in self.image_paths:
            p = base_dir / rel
            if p.exists():
                paths.append(p)
        return paths


@dataclass
class ModelConfig:
    """@brief 각 LLM 모델의 API 설정"""
    name: str
    api_type: str  # "anthropic" | "openai" | "google"
    api_key_env: str
    model_id: str
    max_tokens: int = 32000
    rate_limit_rpm: int = 10
    base_url: str | None = None
    thinking_budget: int | None = None
    reasoning_effort: str | None = None  # OpenAI: "low" | "medium" | "high"
    temperature: float | None = None
    price_input_1m: float = 0.0   # USD per 1M input tokens
    price_output_1m: float = 0.0  # USD per 1M output tokens

    @classmethod
    def from_dict(cls, d: dict) -> "ModelConfig":
        """@brief config.json 딕셔너리에서 생성 (알 수 없는 키 무시)"""
        valid = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in d.items() if k in valid})


@dataclass
class APIResponse:
    """@brief API 응답 결과"""
    question_number: int
    model_name: str
    success: bool
    raw_response: str = ""
    error: str = ""
    input_tokens: int = 0
    output_tokens: int = 0
    thinking_tokens: int = 0
    cost_usd: float = 0.0
    elapsed_seconds: float = 0.0


# ============================================================================
# API Clients
# ============================================================================

class APIClient(ABC):
    """@brief 모든 API 클라이언트의 베이스"""

    def __init__(self, config: ModelConfig, system_prompt: str):
        self.config = config
        self.system_prompt = system_prompt
        self._last_request_at: float = 0.0

    def rate_limit(self) -> None:
        """@brief rate_limit_rpm에 맞춰 sleep"""
        if self.config.rate_limit_rpm <= 0:
            return
        min_interval = 60.0 / self.config.rate_limit_rpm
        elapsed = time.time() - self._last_request_at
        if elapsed < min_interval:
            time.sleep(min_interval - elapsed)
        self._last_request_at = time.time()

    @abstractmethod
    def send_request(self, question: Question, base_dir: Path) -> APIResponse:
        """@brief 질문 하나를 API에 보내고 응답 반환"""
        ...

    def _build_user_text(self, question: Question, base_dir: Path) -> str:
        """@brief 모델에 보낼 사용자 메시지 텍스트 구성"""
        body = question.load_text(base_dir)
        if question.image_paths:
            body = f"[참고: 본 문제에는 {len(question.image_paths)}개의 이미지가 첨부되어 있습니다.]\n\n{body}"
        body += "\n\n마지막에 반드시 '정답: N' 형식(N은 1~5 중 하나)으로 최종 답을 명시하세요."
        return body


class AnthropicClient(APIClient):
    """@brief Anthropic Claude API 클라이언트"""

    def __init__(self, config: ModelConfig, system_prompt: str):
        super().__init__(config, system_prompt)
        if anthropic is None:
            raise ImportError("anthropic SDK가 설치되지 않았습니다. `pip install anthropic`")
        api_key = os.getenv(config.api_key_env)
        if not api_key:
            raise ValueError(f"환경변수 {config.api_key_env}가 설정되지 않았습니다.")
        self.client = anthropic.Anthropic(api_key=api_key)

    def send_request(self, question: Question, base_dir: Path) -> APIResponse:
        self.rate_limit()
        text = self._build_user_text(question, base_dir)
        content: list[dict[str, Any]] = []

        # 이미지 첨부
        for img_path in question.load_images(base_dir):
            mime = _mime_from_ext(img_path)
            with open(img_path, "rb") as f:
                data = base64.standard_b64encode(f.read()).decode("utf-8")
            content.append({
                "type": "image",
                "source": {"type": "base64", "media_type": mime, "data": data},
            })
        content.append({"type": "text", "text": text})

        # thinking 설정
        kwargs: dict[str, Any] = {
            "model": self.config.model_id,
            "max_tokens": self.config.max_tokens,
            "system": self.system_prompt,
            "messages": [{"role": "user", "content": content}],
        }
        if self.config.thinking_budget:
            kwargs["thinking"] = {
                "type": "enabled",
                "budget_tokens": self.config.thinking_budget,
            }

        start = time.time()
        try:
            resp = self.client.messages.create(**kwargs)
            elapsed = time.time() - start
            raw = "".join(
                block.text for block in resp.content if block.type == "text"
            )
            thinking_chars = sum(
                len(block.thinking) for block in resp.content
                if block.type == "thinking" and hasattr(block, "thinking")
            )
            # Anthropic: thinking tokens not exposed separately; estimate ~4 chars/token
            thinking_tok = thinking_chars // 4
            in_tok = resp.usage.input_tokens
            out_tok = resp.usage.output_tokens
            cost = (in_tok * self.config.price_input_1m + out_tok * self.config.price_output_1m) / 1_000_000
            return APIResponse(
                question_number=question.number,
                model_name=self.config.name,
                success=True,
                raw_response=raw,
                input_tokens=in_tok,
                output_tokens=out_tok,
                thinking_tokens=thinking_tok,
                cost_usd=cost,
                elapsed_seconds=elapsed,
            )
        except Exception as e:
            return APIResponse(
                question_number=question.number,
                model_name=self.config.name,
                success=False,
                error=str(e),
                elapsed_seconds=time.time() - start,
            )


class OpenAIClient(APIClient):
    """@brief OpenAI 호환 API 클라이언트 (OpenAI / DeepSeek / Grok)"""

    def __init__(self, config: ModelConfig, system_prompt: str):
        super().__init__(config, system_prompt)
        if OpenAI is None:
            raise ImportError("openai SDK가 설치되지 않았습니다. `pip install openai`")
        api_key = os.getenv(config.api_key_env)
        if not api_key:
            raise ValueError(f"환경변수 {config.api_key_env}가 설정되지 않았습니다.")
        kwargs = {"api_key": api_key}
        if config.base_url:
            kwargs["base_url"] = config.base_url
        self.client = OpenAI(**kwargs)

    def send_request(self, question: Question, base_dir: Path) -> APIResponse:
        self.rate_limit()
        text = self._build_user_text(question, base_dir)
        content: list[dict[str, Any]] = [{"type": "text", "text": text}]

        for img_path in question.load_images(base_dir):
            mime = _mime_from_ext(img_path)
            with open(img_path, "rb") as f:
                data = base64.standard_b64encode(f.read()).decode("utf-8")
            content.append({
                "type": "image_url",
                "image_url": {"url": f"data:{mime};base64,{data}"},
            })

        kwargs: dict[str, Any] = {
            "model": self.config.model_id,
            "max_completion_tokens": self.config.max_tokens,
            "messages": [
                {"role": "system", "content": self.system_prompt},
                {"role": "user", "content": content},
            ],
        }
        if self.config.reasoning_effort:
            kwargs["reasoning_effort"] = self.config.reasoning_effort
        if self.config.temperature is not None:
            kwargs["temperature"] = self.config.temperature

        start = time.time()
        try:
            resp = self.client.chat.completions.create(**kwargs)
            elapsed = time.time() - start
            raw = resp.choices[0].message.content or ""
            in_tok = resp.usage.prompt_tokens
            out_tok = resp.usage.completion_tokens
            cost = (in_tok * self.config.price_input_1m + out_tok * self.config.price_output_1m) / 1_000_000
            return APIResponse(
                question_number=question.number,
                model_name=self.config.name,
                success=True,
                raw_response=raw,
                input_tokens=in_tok,
                output_tokens=out_tok,
                cost_usd=cost,
                elapsed_seconds=elapsed,
            )
        except Exception as e:
            return APIResponse(
                question_number=question.number,
                model_name=self.config.name,
                success=False,
                error=str(e),
                elapsed_seconds=time.time() - start,
            )


class GoogleClient(APIClient):
    """@brief Google Gemini API 클라이언트"""

    def __init__(self, config: ModelConfig, system_prompt: str):
        super().__init__(config, system_prompt)
        if genai is None:
            raise ImportError("google-genai SDK가 설치되지 않았습니다. `pip install google-genai`")
        api_key = os.getenv(config.api_key_env)
        if not api_key:
            raise ValueError(f"환경변수 {config.api_key_env}가 설정되지 않았습니다.")
        self.client = genai.Client(api_key=api_key)

    def send_request(self, question: Question, base_dir: Path) -> APIResponse:
        self.rate_limit()
        text = self._build_user_text(question, base_dir)
        parts: list[Any] = []

        for img_path in question.load_images(base_dir):
            with open(img_path, "rb") as f:
                img_bytes = f.read()
            parts.append(genai_types.Part.from_bytes(
                data=img_bytes,
                mime_type=_mime_from_ext(img_path),
            ))
        parts.append(text)

        start = time.time()
        try:
            resp = self.client.models.generate_content(
                model=self.config.model_id,
                contents=parts,
                config=genai_types.GenerateContentConfig(
                    system_instruction=self.system_prompt,
                    max_output_tokens=self.config.max_tokens,
                ),
            )
            elapsed = time.time() - start
            usage = resp.usage_metadata
            in_tok = getattr(usage, "prompt_token_count", 0) or 0
            out_tok = getattr(usage, "candidates_token_count", 0) or 0
            cost = (in_tok * self.config.price_input_1m + out_tok * self.config.price_output_1m) / 1_000_000
            return APIResponse(
                question_number=question.number,
                model_name=self.config.name,
                success=True,
                raw_response=resp.text or "",
                input_tokens=in_tok,
                output_tokens=out_tok,
                cost_usd=cost,
                elapsed_seconds=elapsed,
            )
        except Exception as e:
            return APIResponse(
                question_number=question.number,
                model_name=self.config.name,
                success=False,
                error=str(e),
                elapsed_seconds=time.time() - start,
            )


# ============================================================================
# Helpers
# ============================================================================

def _mime_from_ext(path: Path) -> str:
    """@brief 파일 확장자로부터 MIME 타입 추정"""
    ext = path.suffix.lower()
    return {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".webp": "image/webp",
        ".gif": "image/gif",
    }.get(ext, "image/png")


def _build_client(config: ModelConfig, system_prompt: str) -> APIClient:
    """@brief api_type에 따라 적절한 클라이언트 인스턴스화"""
    if config.api_type == "anthropic":
        return AnthropicClient(config, system_prompt)
    elif config.api_type in ("openai", "deepseek", "grok"):
        return OpenAIClient(config, system_prompt)
    elif config.api_type == "google":
        return GoogleClient(config, system_prompt)
    else:
        raise ValueError(f"Unknown api_type: {config.api_type}")


# ============================================================================
# Solver
# ============================================================================

class KICPASolver:
    """@brief 메인 오케스트레이터"""

    def __init__(self, config_path: Path, problems_dir: Path, output_dir: Path):
        self.problems_dir = problems_dir
        self.output_dir = output_dir
        self.output_dir.mkdir(parents=True, exist_ok=True)

        with open(config_path, encoding="utf-8") as f:
            cfg = json.load(f)
        self.system_prompt: str = cfg["system_prompt"]
        self.model_configs: list[ModelConfig] = [
            ModelConfig.from_dict(m) for m in cfg["models"]
        ]

    def list_models(self) -> list[str]:
        return [m.name for m in self.model_configs]

    def load_questions(self, subject: str, section: str) -> list[Question]:
        """@brief 특정 과목/영역의 문제 목록 로드"""
        meta_path = self.problems_dir / subject / "questions.json"
        if not meta_path.exists():
            raise FileNotFoundError(f"questions.json not found: {meta_path}")
        with open(meta_path, encoding="utf-8") as f:
            data = json.load(f)
        # questions.json은 과목당 하나, 모든 영역을 포함
        questions = []
        for q in data["questions"]:
            if q.get("section") == section or section == "전체":
                # section은 questions 안에 들어있을 수도, json 최상단에 있을 수도
                questions.append(Question(**{k: v for k, v in q.items() if k != "section"}))
        return questions

    def solve(
        self,
        subject: str,
        section: str,
        model_names: list[str] | None = None,
    ) -> None:
        """@brief 특정 과목/영역의 문제를 지정한 모델들로 풀이"""
        questions = self.load_questions(subject, section)
        print(f"📝 {subject}-{section}: {len(questions)}문제 로드")

        configs = self.model_configs
        if model_names:
            configs = [c for c in configs if c.name in model_names]
            if not configs:
                print(f"❌ 매칭되는 모델 없음: {model_names}")
                return

        for cfg in configs:
            print(f"\n🤖 {cfg.name} ({cfg.model_id})")
            try:
                client = _build_client(cfg, self.system_prompt)
            except (ImportError, ValueError) as e:
                print(f"  ⚠️  Skip: {e}")
                continue

            responses: list[APIResponse] = []
            for q in tqdm(questions, desc=f"  {cfg.name}"):
                resp = client.send_request(q, self.problems_dir.parent)
                responses.append(resp)

            total_cost = sum(r.cost_usd for r in responses)
            total_in = sum(r.input_tokens for r in responses)
            total_out = sum(r.output_tokens for r in responses)
            print(f"  tokens: {total_in:,} in / {total_out:,} out | cost: ${total_cost:.4f}")

            self._save_results(cfg.name, subject, section, responses)

        print(f"\n✅ 완료. 결과: {self.output_dir}")

    def _save_results(
        self,
        model_name: str,
        subject: str,
        section: str,
        responses: list[APIResponse],
    ) -> None:
        """@brief 결과 JSON 저장"""
        safe_name = model_name.replace("/", "_").replace(" ", "_")
        out_path = self.output_dir / f"{safe_name}_{subject}_{section}.json"
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(
                {
                    "model": model_name,
                    "subject": subject,
                    "section": section,
                    "responses": [asdict(r) for r in responses],
                },
                f,
                ensure_ascii=False,
                indent=2,
            )


# ============================================================================
# CLI
# ============================================================================

def main():
    load_dotenv()

    parser = argparse.ArgumentParser(description="KICPA LLM Solver")
    parser.add_argument("--config", default="config.json", help="설정 파일 경로")
    parser.add_argument("--problems", default="problems", help="문제 폴더")
    parser.add_argument("--output", default="results", help="결과 저장 폴더")
    parser.add_argument("--subject", help="과목 (예: 회계학)")
    parser.add_argument("--section", help="영역 (예: 재무회계)")
    parser.add_argument("--models", nargs="*", help="사용할 모델 이름 (생략 시 전체)")
    parser.add_argument("--list-models", action="store_true", help="설정된 모델 목록")
    parser.add_argument("--all", action="store_true", help="모든 과목/영역 일괄 실행")

    args = parser.parse_args()

    solver = KICPASolver(
        config_path=Path(args.config),
        problems_dir=Path(args.problems),
        output_dir=Path(args.output),
    )

    if args.list_models:
        print("사용 가능한 모델:")
        for name in solver.list_models():
            print(f"  - {name}")
        return

    if args.all:
        # problems/ 폴더 탐색하여 모든 (subject, section) 조합 실행
        for subject_dir in Path(args.problems).iterdir():
            if not subject_dir.is_dir() or subject_dir.name == "images":
                continue
            for section_dir in subject_dir.iterdir():
                if section_dir.is_dir():
                    solver.solve(subject_dir.name, section_dir.name, args.models)
        return

    if not args.subject or not args.section:
        parser.error("--subject와 --section을 지정하거나 --all을 사용하세요.")

    solver.solve(args.subject, args.section, args.models)


if __name__ == "__main__":
    main()
