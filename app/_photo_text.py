"""메모 사진 속 글자 읽기(2026-12-08 사용자 요청: 상담 메모 '사진 업로드').

읽는 순서: ① 메모 정리와 같은 AI(.env 의 LLM 설정, adapters/llm.py 로만 호출)
          ② AI 를 못 쓰면 Tesseract(pytesseract + 한국어 학습자료 kor)
          ③ 둘 다 안 되면 '연결 안 됨'으로 알린다.
읽기에 실패하면 글을 지어내지 않고 빈 값과 이유를 돌려준다(CLAUDE.md 3장 3·4).
"""
from __future__ import annotations

import io
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NOT_CONNECTED = "사진 글자 읽기 엔진이 아직 연결되지 않음. 사진을 보고 오른쪽 칸에 직접 옮겨 적어 주세요."
NO_TEXT = "사진에서 읽힌 글자가 없음. 더 밝고 가깝게 다시 찍거나 직접 옮겨 적어 주세요."
PROMPT_VERSION = "photo-ocr-v1"
_SYSTEM = ("너는 돌봄 상담 메모 사진의 글자를 옮겨 적는 도구다. 사진에 보이는 글자만 줄바꿈을 살려 그대로 옮겨 적는다. "
           "고치거나 요약하거나 설명을 덧붙이지 않는다. 알아볼 수 없는 글자는 [?]로 적는다. "
           "글자가 하나도 없으면 '글자 없음'만 적는다.")
_USER = "이 사진 속 글을 그대로 옮겨 적어 주세요."
_MAX_SIDE = 1568           # 이보다 큰 사진은 줄여 보낸다(AI 쪽에서도 이 크기로 줄인다)


def _clean(text: str) -> str:
    return "\n".join(line.rstrip() for line in text.splitlines()).strip()


def _for_ai(data: bytes) -> bytes:
    """휴대폰 사진의 회전 정보를 반영하고, 너무 크면 줄인다. 열 수 없으면 원본 그대로."""
    try:
        from PIL import Image, ImageOps
        img = Image.open(io.BytesIO(data))
        if max(img.size) <= _MAX_SIDE and len(data) <= 3_500_000 and not img.getexif().get(0x0112):
            return data                          # 작고 회전 정보도 없으면 그대로
        img = ImageOps.exif_transpose(img)
        img.thumbnail((_MAX_SIDE, _MAX_SIDE))
        buf = io.BytesIO()
        img.convert("RGB").save(buf, format="JPEG", quality=90)
        return buf.getvalue()
    except Exception:
        return data


def _read_ai(data: bytes) -> tuple[str | None, str] | None:
    """AI 로 읽기. 설정(키)이 없으면 None(다음 엔진으로). 실패하면 (None, 이유)."""
    from adapters import llm
    cfg = llm.load_config(ROOT / ".env")
    if cfg is None:
        return None
    try:
        res = llm.complete(_SYSTEM, _USER, prompt_version=PROMPT_VERSION, config=cfg, images=[_for_ai(data)],
                           max_tokens=2000, purpose="photo_ocr", cache_dir=ROOT / "data" / "llm_cache",
                           log_path=ROOT / "data" / "llm_logs" / "calls.jsonl")
    except llm.LLMError as e:
        return None, f"AI가 사진을 읽지 못함({e})."
    text = _clean(res.text)
    if not text or text.strip("'\" .") == "글자 없음":
        return None, NO_TEXT
    return text, ""


def _read_tesseract(data: bytes) -> tuple[str | None, str]:
    try:
        import pytesseract
        from PIL import Image
    except ImportError:
        return None, NOT_CONNECTED
    import os
    try:
        from dotenv import load_dotenv
        load_dotenv(ROOT / ".env")
    except ImportError:
        pass
    if os.environ.get("TESSERACT_CMD"):        # 실행 파일이 PATH 에 없으면 .env 에 경로를 적는다
        pytesseract.pytesseract.tesseract_cmd = os.environ["TESSERACT_CMD"]
    try:
        img = Image.open(io.BytesIO(data))
        text = pytesseract.image_to_string(img, lang="kor+eng")
    except Exception as e:  # 엔진 실행 파일·한국어 자료가 없거나 사진을 못 연 경우
        return None, f"사진에서 글자를 읽지 못함({type(e).__name__}). 직접 옮겨 적어 주세요."
    text = _clean(text)
    if not text:
        return None, NO_TEXT
    return text, ""


def read_photo_text(data: bytes) -> tuple[str | None, str]:
    """사진 바이트 → (읽은 글 | None, 문제가 있으면 그 이유 · 없으면 빈 글)."""
    ai = _read_ai(data)
    if ai is not None and (ai[0] or ai[1] == NO_TEXT):   # AI 가 읽었거나, 읽었는데 글자가 없다고 한 경우
        return ai
    text, why = _read_tesseract(data)
    if text:
        return text, ""
    if ai is not None:                           # AI 실패 + Tesseract 도 안 됨 → AI 실패 이유를 알린다
        return None, f"{ai[1]} 사진을 보고 직접 옮겨 적어 주세요."
    return None, why
