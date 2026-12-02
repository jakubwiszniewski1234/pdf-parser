import json
import re
import unicodedata
from dataclasses import asdict, dataclass
from typing import List, Optional, Tuple
import fitz
import argparse

ACCENT_REPLACEMENTS = [
    (r"\s*[´\u0301]\s*s", "ś"),
    (r"\s*[´\u0301]\s*S", "Ś"),
    (r"\s*[´\u0301]\s*c", "ć"),
    (r"\s*[´\u0301]\s*C", "Ć"),
    (r"\s*[´\u0301]\s*n", "ń"),
    (r"\s*[´\u0301]\s*N", "Ń"),
    (r"\s*[´\u0301]\s*z", "ź"),
    (r"\s*[´\u0301]\s*Z", "Ź"),
    (r"\s*[´\u0301]\s*o", "ó"),
    (r"\s*[´\u0301]\s*O", "Ó"),
    (r"\s*[˙\u0307]\s*z", "ż"),
    (r"\s*[˙\u0307]\s*Z", "Ż"),
    (r"\s*[˛\u0328]\s*a", "ą"),
    (r"\s*[˛\u0328]\s*A", "Ą"),
    (r"\s*[˛\u0328]\s*e", "ę"),
    (r"\s*[˛\u0328]\s*E", "Ę"),
]

RUNNING_HEADER_RE = re.compile(r"^ROZDZIAŁ\s+(\d+)\.\s+(.+)$")
CHAPTER_START_RE = re.compile(r"^Rozdział\s+(\d+)\.?$")
CHAPTER_INLINE_RE = re.compile(r"^Rozdział\s+(\d+)\.?\s+(.+)$")
SECTION_NUM_RE = re.compile(r"^(\d+\.\d+)\.?$")
SECTION_INLINE_RE = re.compile(r"^(\d+\.\d+)\.\s+(.+)$")
FOOTNOTE_RE = re.compile(r"^\d+[A-ZĄĆĘŁŃÓŚŹŻ][a-ząćęłńóśźż]{2,}")
BLOCK_HEADER_RE = re.compile(
    r"^(?P<type>Definicja|Twierdzenie|Lemat|Fakt|Wniosek|Przykład|Uwaga|Dowód|Ćwiczenie|Aksjomat|Stwierdzenie)"
    r"(?:\s+(?P<num>\d+(?:\.\d+)?))?"
    r"(?:\s*\([^)]+\))?"
    r"(?:\.|\s|$)"
)


@dataclass
class MathChunk:
    chunk_id: int
    chapter: str
    section: str
    block_type: str
    title: str
    page_start: int
    page_end: int
    content: str


def normalize_polish_accents(text: str) -> str:
    for pattern, replacement in ACCENT_REPLACEMENTS:
        text = re.sub(pattern, replacement, text)
    return unicodedata.normalize("NFC", text)


def fix_latex_encoding(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    text = normalize_polish_accents(text)
    text = text.replace("\u0000", "(").replace("\u0001", ")")
    return text.replace("-\n", "")


def strip_page_numbers(lines: List[str]) -> List[str]:
    if lines and lines[0].isdigit():
        lines = lines[1:]
    if lines and lines[-1].isdigit():
        lines = lines[:-1]
    return lines


def extract_page_lines(page: fitz.Page) -> List[str]:
    cleaned = fix_latex_encoding(page.get_text("text"))
    lines = [line.strip() for line in cleaned.split("\n") if line.strip()]
    return strip_page_numbers(lines)


def match_chapter_header(lines: List[str], idx: int) -> Optional[Tuple[str, int]]:
    running = RUNNING_HEADER_RE.match(lines[idx])
    if running:
        step = 2 if (idx + 1 < len(lines) and lines[idx + 1].isdigit()) else 1
        return f"Rozdział {running.group(1)}: {running.group(2).strip().capitalize()}", step

    inline = CHAPTER_INLINE_RE.match(lines[idx])
    if inline:
        return f"Rozdział {inline.group(1)}: {inline.group(2).strip()}", 1

    start = CHAPTER_START_RE.match(lines[idx])
    if start and idx + 1 < len(lines):
        return f"Rozdział {start.group(1)}: {lines[idx + 1].strip()}", 2

    return None


def match_section_header(lines: List[str], idx: int) -> Optional[Tuple[str, int]]:
    inline = SECTION_INLINE_RE.match(lines[idx])
    if inline:
        return f"{inline.group(1)}. {inline.group(2).strip()}", 1

    num_only = SECTION_NUM_RE.match(lines[idx])
    if num_only and idx + 1 < len(lines) and not match_block_header(lines[idx + 1]):
        return f"{num_only.group(1)}. {lines[idx + 1].strip()}", 2

    return None


def match_block_header(line: str) -> Optional[Tuple[str, str]]:
    match = BLOCK_HEADER_RE.match(line)
    if not match:
        return None
    raw_type = match.group("type")
    num = match.group("num") or ""
    return raw_type.lower(), f"{raw_type} {num}".strip()


def is_footnote_line(line: str) -> bool:
    return bool(FOOTNOTE_RE.match(line))


def is_proof_end(block_type: str, line: str) -> bool:
    return block_type == "dowód" and (line.endswith("□") or line == "□")


def create_chunk(
    chunk_id: int,
    chapter: str,
    section: str,
    block_type: str,
    title: str,
    page_num: int,
) -> MathChunk:
    return MathChunk(
        chunk_id=chunk_id,
        chapter=chapter,
        section=section,
        block_type=block_type,
        title=title,
        page_start=page_num,
        page_end=page_num,
        content="",
    )


def flush_active_block(
    chunks: List[MathChunk],
    active_block: Optional[MathChunk],
    buffer_lines: List[str],
    chunk_counter: int,
    end_page: int,
) -> Tuple[Optional[MathChunk], List[str], int]:
    if active_block and buffer_lines:
        active_block.content = fix_latex_encoding("\n".join(buffer_lines).strip())
        active_block.page_end = end_page
        chunks.append(active_block)
        chunk_counter += 1
    return None, [], chunk_counter


def parse_math_script_from_bytes(
    pdf_bytes: bytes, start_page: int = 1, end_page: Optional[int] = None
) -> List[MathChunk]:
    doc = fitz.open(stream = pdf_bytes, filetype = "pdf")
    last_page = min(end_page or len(doc), len(doc))
    chunks: List[MathChunk] = []
    chapter = "Wprowadzenie"
    section = "Ogólne"
    active_block: Optional[MathChunk] = None
    buffer_lines: List[str] = []
    chunk_counter = 1

    for page_idx in range(start_page - 1, last_page):
        page_num = page_idx + 1
        lines = extract_page_lines(doc[page_idx])
        idx = 0

        while idx < len(lines):
            chap_res = match_chapter_header(lines, idx)
            if chap_res:
                active_block, buffer_lines, chunk_counter = flush_active_block(
                    chunks, active_block, buffer_lines, chunk_counter, page_num
                )
                chapter, step = chap_res
                idx += step
                continue

            sec_res = match_section_header(lines, idx)
            if sec_res:
                active_block, buffer_lines, chunk_counter = flush_active_block(
                    chunks, active_block, buffer_lines, chunk_counter, page_num
                )
                section, step = sec_res
                idx += step
                continue

            if is_footnote_line(lines[idx]):
                active_block, buffer_lines, chunk_counter = flush_active_block(
                    chunks, active_block, buffer_lines, chunk_counter, page_num
                )
                idx += 1
                continue

            block_res = match_block_header(lines[idx])
            if block_res:
                active_block, buffer_lines, chunk_counter = flush_active_block(
                    chunks, active_block, buffer_lines, chunk_counter, page_num
                )
                b_type, title = block_res
                active_block = create_chunk(
                    chunk_counter, chapter, section, b_type, title, page_num
                )
                buffer_lines = [lines[idx]]
                idx += 1
                continue

            if active_block is not None:
                buffer_lines.append(lines[idx])
                if is_proof_end(active_block.block_type, lines[idx]):
                    active_block, buffer_lines, chunk_counter = flush_active_block(
                        chunks, active_block, buffer_lines, chunk_counter, page_num
                    )

            idx += 1

    flush_active_block(chunks, active_block, buffer_lines, chunk_counter, last_page)
    return chunks


def preview_chunks(chunks: List[MathChunk], limit: int = 5) -> None:
    print(f"Wyodrębniono {len(chunks)} bloków logicznych.\n")
    for item in chunks[:limit]:
        print(f"[{item.block_type.upper()}] {item.title} (str. {item.page_start}) | {item.section}")
        print(item.content[:200] + ("..." if len(item.content) > 200 else ""))
        print("-" * 60)


def export_to_jsonl(chunks: List[MathChunk], output_path: str) -> None:
    with open(output_path, "w", encoding="utf-8") as file:
        for item in chunks:
            file.write(json.dumps(asdict(item), ensure_ascii=False) + "\n")

def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("pdf_path", type=str)
    parser.add_argument("-o", "--output", type=str, default="chunks_matematyka.jsonl")
    parser.add_argument("--start-page", type=int, default=1)
    parser.add_argument("--end-page", type=int, default=None)
    return parser.parse_args()