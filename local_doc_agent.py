from __future__ import annotations

import argparse
import csv
import re
from datetime import datetime
from pathlib import Path
from typing import Literal

import cv2
from docx import Document
from ollama import chat
import numpy as np
from PIL import Image, ImageOps
from pydantic import BaseModel, Field
from pypdf import PdfReader
import pypdfium2 as pdfium
import pytesseract

# --- Configuration ---
MODEL_NAME = "llama3.1:8b"
BASE_DIR = Path("./workspace_agent")
INBOX_DIR = BASE_DIR / "Inbox"
SORTED_DIR = BASE_DIR / "Sorted"
REVIEW_DIR = BASE_DIR / "Staging_Review"
REPORTS_DIR = BASE_DIR / "Reports"
LOGS_DIR = BASE_DIR / "Logs"

ALLOWED_CATEGORIES = Literal["Invoices", "Contracts", "Reports", "Notes", "Other"]
EmailTone = Literal["clear", "polite", "firm"]
WriteupFormat = Literal["sop", "status"]
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".bmp"}
IGNORED_SUFFIXES = {
    ".tmp",
    ".temp",
    ".bak",
    ".swp",
    ".swo",
    ".crdownload",
    ".part",
    ".download",
}

CONFIDENCE_THRESHOLD = 0.70
DRY_RUN = True  # Set to False to actually move/rename files
MAX_CHARS_PER_DOC = 6000
MIN_NATIVE_PDF_CHARS = 50  # Below this, treat PDF as scanned and run OCR
PDF_OCR_SCALE = 2.0  # ~144 DPI; 2.5-3.0 helps on small receipt text
MAX_OCR_PAGES = 10
OCR_LANG = "eng"
OCR_MODE: Literal["receipt", "document"] = "receipt"
OCR_SCALE_FACTOR = 1.5
TESSERACT_CONFIG = "--psm 6"  # Uniform block of text; try "--psm 4" for multi-size columns


class FileClassification(BaseModel):
    category: ALLOWED_CATEGORIES
    suggested_filename: str = Field(
        description="Clean filename with original extension, no slashes or special symbols"
    )
    confidence: float = Field(ge=0.0, le=1.0)
    reason: str


class GrammarResult(BaseModel):
    corrected_text: str = Field(
        description="Grammatically clean, clear text preserving original meaning"
    )
    key_changes: list[str] = Field(
        default_factory=list,
        description="Brief notes on grammar, clarity, or punctuation fixes",
    )


class EmailDraft(BaseModel):
    subject: str = Field(description="Clear, concise email subject line")
    body: str = Field(
        description="Plain, well-structured email body with no placeholder brackets unless needed"
    )


class SopWriteup(BaseModel):
    title: str = Field(description="Clear title for the standard operating procedure")
    purpose: str = Field(description="Short statement of why this procedure exists")
    prerequisites: list[str] = Field(
        default_factory=list,
        description="Tools, access, or inputs needed before starting",
    )
    steps: list[str] = Field(
        description="Ordered, actionable steps written in clear imperative language"
    )
    notes_and_exceptions: list[str] = Field(
        default_factory=list,
        description="Edge cases, safety checks, or reminders mentioned in the notes",
    )


class StatusUpdateWriteup(BaseModel):
    headline: str = Field(description="Short status headline")
    summary: str = Field(description="Concise overview of current progress")
    completed: list[str] = Field(
        default_factory=list,
        description="Items finished based on the notes",
    )
    in_progress: list[str] = Field(
        default_factory=list,
        description="Items currently underway",
    )
    blockers_or_next_steps: list[str] = Field(
        default_factory=list,
        description="Blockers, risks, or immediate next actions from the notes",
    )


def ensure_dirs() -> None:
    for d in [INBOX_DIR, REVIEW_DIR, REPORTS_DIR, LOGS_DIR]:
        d.mkdir(parents=True, exist_ok=True)
    for cat in ["Invoices", "Contracts", "Reports", "Notes", "Other"]:
        (SORTED_DIR / cat).mkdir(parents=True, exist_ok=True)


def is_within_dir(target: Path, allowed_root: Path) -> bool:
    """Returns True only if target resolves strictly inside allowed_root."""
    resolved_target = target.resolve()
    resolved_root = allowed_root.resolve()
    try:
        resolved_target.relative_to(resolved_root)
        return resolved_target != resolved_root
    except ValueError:
        return False


def is_ignored_inbox_file(path: Path) -> bool:
    """Skips dotfiles, Office lock files, symlinks, and temporary/incomplete files."""
    name = path.name
    if not name or name.startswith(".") or name.startswith("~$"):
        return True
    if path.is_symlink():
        return True
    if path.suffix.lower() in IGNORED_SUFFIXES:
        return True
    return False


def safe_move_within_workspace(
    source: Path,
    dest: Path,
    *,
    inbox_root: Path = INBOX_DIR,
    workspace_root: Path = BASE_DIR,
    dry_run: bool = DRY_RUN,
) -> Path:
    """
    Validates source and destination boundaries inside the workspace and moves
    source only when not in dry-run mode.
    """
    if source.is_symlink() or dest.is_symlink():
        raise ValueError(f"Blocked symlink path during file move: {source} -> {dest}")

    resolved_src = source.resolve()
    resolved_dst = dest.resolve()

    if not is_within_dir(resolved_src, inbox_root):
        raise ValueError(f"Blocked source outside Inbox: {resolved_src}")

    if not is_within_dir(resolved_dst, workspace_root):
        raise ValueError(f"Blocked destination outside workspace: {resolved_dst}")

    if not dry_run:
        resolved_dst.parent.mkdir(parents=True, exist_ok=True)
        resolved_src.replace(resolved_dst)

    return resolved_dst


def sanitize_filename(name: str, fallback_ext: str) -> str:
    clean = Path(name).name
    clean = re.sub(r'[<>:"/\\|?*]+', "_", clean).strip()
    if not clean:
        clean = f"document{fallback_ext}"
    if not Path(clean).suffix and fallback_ext:
        clean += fallback_ext
    return clean


def preprocess_for_ocr(
    pil_img: Image.Image,
    *,
    mode: Literal["receipt", "document"] = "receipt",
    scale_factor: float = 1.5,
) -> Image.Image:
    """
    Preprocesses a PIL image with Pillow and OpenCV for Tesseract OCR.
    mode: "receipt" (uneven lighting/small print) or "document" (clean/flat scan)
    """
    oriented = ImageOps.exif_transpose(pil_img).convert("RGB")
    img = cv2.cvtColor(np.array(oriented), cv2.COLOR_RGB2BGR)

    if scale_factor > 1.0:
        h, w = img.shape[:2]
        if max(h, w) < 3500:
            new_w = max(1, int(w * scale_factor))
            new_h = max(1, int(h * scale_factor))
            img = cv2.resize(img, (new_w, new_h), interpolation=cv2.INTER_CUBIC)

    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)

    if mode == "receipt":
        denoised = cv2.bilateralFilter(gray, d=7, sigmaColor=50, sigmaSpace=50)
        bg = cv2.GaussianBlur(denoised, (51, 51), 0)
        leveled = cv2.divide(denoised, np.maximum(bg, 1), scale=255)
        processed = cv2.adaptiveThreshold(
            leveled,
            255,
            cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
            cv2.THRESH_BINARY,
            blockSize=31,
            C=12,
        )
    else:
        denoised = cv2.medianBlur(gray, 3)
        _, processed = cv2.threshold(
            denoised, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU
        )

    return Image.fromarray(processed)


def run_tesseract_on_pil(pil_img: Image.Image) -> str:
    prepped = preprocess_for_ocr(
        pil_img,
        mode=OCR_MODE,
        scale_factor=OCR_SCALE_FACTOR,
    )
    try:
        return (
            pytesseract.image_to_string(
                prepped,
                lang=OCR_LANG,
                config=TESSERACT_CONFIG,
            )
            or ""
        )
    finally:
        prepped.close()


def ocr_image_file(file_path: Path, max_chars: int = MAX_CHARS_PER_DOC) -> str:
    with Image.open(file_path) as img:
        text = run_tesseract_on_pil(img)
    return text.strip()[:max_chars]


def ocr_pdf_pages(file_path: Path, max_chars: int = MAX_CHARS_PER_DOC) -> str:
    """Renders PDF pages locally with pypdfium2, preprocesses them, and runs Tesseract."""
    chunks: list[str] = []
    pdf = pdfium.PdfDocument(str(file_path))
    try:
        page_count = min(len(pdf), MAX_OCR_PAGES)
        for idx in range(page_count):
            page = pdf[idx]
            bitmap = page.render(scale=PDF_OCR_SCALE)
            pil_img = bitmap.to_pil()
            try:
                page_text = run_tesseract_on_pil(pil_img)
                if page_text.strip():
                    chunks.append(f"[Page {idx + 1}]\n{page_text.strip()}")
            finally:
                pil_img.close()
                bitmap.close()
                page.close()

            if sum(len(c) for c in chunks) >= max_chars:
                break
    finally:
        pdf.close()

    return "\n\n".join(chunks).strip()[:max_chars]


def extract_text(file_path: Path, max_chars: int = MAX_CHARS_PER_DOC) -> tuple[str, str]:
    """
    Returns (extracted_text, extraction_method).
    Methods: 'text', 'ocr', 'ocr_fallback', 'none'.
    """
    suffix = file_path.suffix.lower()

    if suffix in {".txt", ".md", ".csv", ".log"}:
        text = file_path.read_text(encoding="utf-8", errors="ignore").strip()[:max_chars]
        return (text, "text" if text else "none")

    if suffix == ".docx":
        doc = Document(str(file_path))
        chunks: list[str] = []
        for p in doc.paragraphs:
            if p.text.strip():
                chunks.append(p.text.strip())
            if sum(len(c) for c in chunks) >= max_chars:
                break
        text = "\n".join(chunks).strip()[:max_chars]
        return (text, "text" if text else "none")

    if suffix == ".pdf":
        reader = PdfReader(str(file_path))
        native_chunks: list[str] = []
        for page in reader.pages:
            txt = (page.extract_text() or "").strip()
            if txt:
                native_chunks.append(txt)
            if sum(len(c) for c in native_chunks) >= max_chars:
                break
        native_text = "\n\n".join(native_chunks).strip()[:max_chars]

        if len(native_text) >= MIN_NATIVE_PDF_CHARS:
            return (native_text, "text")

        ocr_text = ocr_pdf_pages(file_path, max_chars=max_chars)
        if ocr_text:
            return (ocr_text, "ocr_fallback")
        return (native_text, "none")

    if suffix in IMAGE_EXTENSIONS:
        ocr_text = ocr_image_file(file_path, max_chars=max_chars)
        return (ocr_text, "ocr" if ocr_text else "none")

    return ("", "none")


def append_audit_log(row: dict[str, str]) -> None:
    log_file = LOGS_DIR / "file_actions.csv"
    write_header = not log_file.exists()
    fieldnames = [
        "timestamp",
        "source_path",
        "dest_path",
        "action",
        "extract_method",
        "category",
        "confidence",
        "reason",
    ]
    with log_file.open("a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        if write_header:
            writer.writeheader()
        writer.writerow(row)


PH_STRONG_SIGNALS = (
    r"\bphp\b",
    r"₱",
    r"\bbir\b",
    r"\btin\b",
    r"\brdo\b",
    r"\bofficial receipt\b",
    r"\bphilippines\b",
    r"\bbutuan\b",
    r"\bmanila\b",
    r"\bmakati\b",
    r"\bpasay\b",
    r"\bcebu\b",
    r"\bdavao\b",
    r"\blas piñas\b",
    r"\blas pinas\b",
)


def infer_currency_context(filename: str, text: str) -> tuple[str, str]:
    combined = f"{filename}\n{text}".lower()
    if any(re.search(pat, combined, flags=re.IGNORECASE) for pat in PH_STRONG_SIGNALS):
        return ("Likely Philippine document/transaction", "PHP (₱)")
    return (
        "Origin not explicitly identified as Philippine; use currency stated in the text",
        "Match source text only",
    )


def normalize_false_dollar_for_ph(report_text: str, source_text: str, is_ph_doc: bool) -> str:
    if not is_ph_doc or not report_text:
        return report_text
    if "$" in source_text:
        return report_text
    return re.sub(r"\$\s*(?=\d)", "PHP ", report_text)


def classify_file(file_path: Path, snippet: str, method: str) -> FileClassification:
    origin_hint, currency_hint = infer_currency_context(file_path.name, snippet)
    prompt = (
        "Classify this local file into one of: Invoices, Contracts, Reports, Notes, Other.\n"
        "Propose a clear, descriptive filename keeping the file extension.\n"
        f"Origin hint: {origin_hint}\n"
        f"Currency rule: {currency_hint}. Never invent '$' when currency is Philippine or '$' is absent from the source.\n"
        "Return JSON matching the requested schema.\n\n"
        f"Original filename: {file_path.name}\n"
        f"Text extraction method: {method}\n"
        f"Extracted text sample:\n{snippet or '[No extractable text]'}"
    )
    response = chat(
        model=MODEL_NAME,
        messages=[
            {
                "role": "system",
                "content": "You are a precise local file-sorting assistant. Output valid JSON only.",
            },
            {"role": "user", "content": prompt},
        ],
        format=FileClassification.model_json_schema(),
        options={"temperature": 0},
    )
    raw = response.message.content or "{}"
    return FileClassification.model_validate_json(raw)


def sort_inbox() -> list[tuple[Path, str, str]]:
    """Sorts safe non-temporary files in Inbox and returns [(final_or_planned_path, text, method), ...]."""
    processed: list[tuple[Path, str, str]] = []
    files = [
        p
        for p in INBOX_DIR.iterdir()
        if p.is_file() and not is_ignored_inbox_file(p)
    ]

    for file_path in files:
        if not is_within_dir(file_path, INBOX_DIR):
            continue

        snippet, method = extract_text(file_path)
        result = classify_file(file_path, snippet, method)
        safe_name = sanitize_filename(result.suggested_filename, file_path.suffix)

        if result.confidence >= CONFIDENCE_THRESHOLD:
            target_dir = SORTED_DIR / result.category
            action = "dry_run_move" if DRY_RUN else "moved"
        else:
            target_dir = REVIEW_DIR
            action = "dry_run_review" if DRY_RUN else "sent_to_review"

        dest_path = target_dir / safe_name
        if not DRY_RUN and dest_path.exists():
            stem = dest_path.stem
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            dest_path = target_dir / f"{stem}_{stamp}{dest_path.suffix}"

        final_dest = safe_move_within_workspace(
            file_path,
            dest_path,
            inbox_root=INBOX_DIR,
            workspace_root=BASE_DIR,
            dry_run=DRY_RUN,
        )

        append_audit_log(
            {
                "timestamp": datetime.now().isoformat(timespec="seconds"),
                "source_path": str(file_path.resolve()),
                "dest_path": str(final_dest),
                "action": action,
                "extract_method": method,
                "category": result.category,
                "confidence": f"{result.confidence:.2f}",
                "reason": result.reason,
            }
        )
        processed.append((final_dest, snippet, method))

    return processed


def generate_summary_report(items: list[tuple[Path, str, str]]) -> Path | None:
    """Summarizes each document first (map), then compiles a single report (reduce)."""
    text_items = [(path, txt, method) for path, txt, method in items if txt.strip()]
    if not text_items:
        return None

    doc_notes: list[str] = []
    for path, txt, method in text_items:
        ocr_note = (
            "Note: This text came from OCR; watch for minor character typos in numbers or names.\n\n"
            if "ocr" in method
            else ""
        )
        map_res = chat(
            model=MODEL_NAME,
            messages=[
                {
                    "role": "system",
                    "content": "Extract key facts, dates, figures, and action items concisely using plain language.",
                },
                {
                    "role": "user",
                    "content": f"Document: {path.name} (source: {method})\n\n{ocr_note}Content:\n{txt}",
                },
            ],
            options={"temperature": 0.2},
        )
        doc_notes.append(
            f"### Source: {path.name} (`{method}`)\n{(map_res.message.content or '').strip()}"
        )

    reduce_input = "\n\n---\n\n".join(doc_notes)
    report_res = chat(
        model=MODEL_NAME,
        messages=[
            {
                "role": "system",
                "content": (
                    "Create a clean Markdown summary report from the document notes. "
                    "Include: Executive Overview, Key Findings by Document, and Action Items. "
                    "Do not invent facts not present in the notes."
                ),
            },
            {"role": "user", "content": reduce_input},
        ],
        options={"temperature": 0.2},
    )

    report_path = REPORTS_DIR / f"summary_report_{datetime.now().strftime('%Y%m%d_%H%M%S')}.md"
    all_source_text = "\n".join(txt for _, txt, _ in text_items)
    any_ph_doc = any(
        infer_currency_context(p.name, t)[1] == "PHP (₱)" for p, t, _ in text_items
    )
    final_md = (report_res.message.content or "").strip()
    final_md = normalize_false_dollar_for_ph(final_md, all_source_text, any_ph_doc)
    report_path.write_text(final_md + "\n", encoding="utf-8")
    return report_path


def fix_grammar(
    text: str,
    *,
    model: str = MODEL_NAME,
    style_note: str = "Use clear, straightforward English without heavy idioms.",
) -> GrammarResult:
    """Fixes grammar and improves clarity while preserving the author's meaning."""
    cleaned = text.strip()
    if not cleaned:
        return GrammarResult(corrected_text="", key_changes=[])

    system_prompt = (
        "You are a careful writing editor. Fix grammar, spelling, and punctuation, "
        "and tighten awkward phrasing without changing the intended meaning. "
        "Do not add facts that are not in the input. "
        f"{style_note} Return JSON matching the requested schema."
    )

    response = chat(
        model=model,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": cleaned},
        ],
        format=GrammarResult.model_json_schema(),
        options={"temperature": 0.1},
    )
    raw = response.message.content or "{}"
    return GrammarResult.model_validate_json(raw)


def draft_email(
    rough_notes: str,
    *,
    recipient_context: str = "",
    goal: str = "",
    tone: EmailTone = "clear",
    sender_name: str = "",
    model: str = MODEL_NAME,
) -> EmailDraft:
    """Drafts a clear email from rough notes without inventing unstated facts."""
    notes = rough_notes.strip()
    if not notes:
        return EmailDraft(subject="", body="")

    tone_guidance = {
        "clear": "Direct, plain, and easy to scan.",
        "polite": "Courteous, warm, and clear without sounding wordy.",
        "firm": "Calm, direct, and unambiguous about expectations or next steps.",
    }[tone]

    context_lines: list[str] = []
    if recipient_context.strip():
        context_lines.append(f"Recipient / context: {recipient_context.strip()}")
    if goal.strip():
        context_lines.append(f"Primary goal: {goal.strip()}")
    if sender_name.strip():
        context_lines.append(f"Sign off as: {sender_name.strip()}")

    context_block = "\n".join(context_lines)
    system_prompt = (
        "You write clear, practical emails from rough notes. "
        "Use straightforward English without heavy idioms. "
        f"Tone: {tone_guidance} "
        "Only state facts or dates present in the notes or context; if a detail is missing, "
        "keep phrasing general rather than inventing numbers, deadlines, or promises. "
        "Return JSON matching the requested schema."
    )

    user_prompt = (
        f"{context_block}\n\n" if context_block else ""
    ) + f"Rough notes:\n{notes}"

    response = chat(
        model=model,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        format=EmailDraft.model_json_schema(),
        options={"temperature": 0.2},
    )
    raw = response.message.content or "{}"
    return EmailDraft.model_validate_json(raw)


def write_from_notes(
    rough_notes: str,
    *,
    format_type: WriteupFormat = "sop",
    context: str = "",
    model: str = MODEL_NAME,
) -> SopWriteup | StatusUpdateWriteup:
    """Turns rough notes into a clean SOP ('sop') or status update ('status')."""
    notes = rough_notes.strip()
    if not notes:
        if format_type == "status":
            return StatusUpdateWriteup(headline="", summary="")
        return SopWriteup(title="", purpose="", steps=[])

    context_prefix = f"Context / audience: {context.strip()}\n\n" if context.strip() else ""

    if format_type == "status":
        system_prompt = (
            "Convert rough notes into a clear, concise status update. "
            "Use straightforward English without heavy idioms. "
            "Only include facts, progress, or blockers present in the notes or context; "
            "do not invent percentages, dates, or tasks. "
            "Return JSON matching the requested schema."
        )
        schema = StatusUpdateWriteup.model_json_schema()
        response = chat(
            model=model,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": f"{context_prefix}Rough notes:\n{notes}"},
            ],
            format=schema,
            options={"temperature": 0.2},
        )
        return StatusUpdateWriteup.model_validate_json(response.message.content or "{}")

    system_prompt = (
        "Convert rough notes into a clear, step-by-step Standard Operating Procedure (SOP). "
        "Use straightforward English, short sentences, and action verbs. "
        "Only include tools, steps, or rules present in the notes or context; "
        "do not invent steps or compliance details. "
        "Return JSON matching the requested schema."
    )
    schema = SopWriteup.model_json_schema()
    response = chat(
        model=model,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": f"{context_prefix}Rough notes:\n{notes}"},
        ],
        format=schema,
        options={"temperature": 0.2},
    )
    return SopWriteup.model_validate_json(response.message.content or "{}")


def format_writeup_markdown(writeup: SopWriteup | StatusUpdateWriteup) -> str:
    """Renders a structured SOP or status writeup as clean Markdown."""
    if isinstance(writeup, StatusUpdateWriteup):
        lines = [f"# {writeup.headline}", "", writeup.summary]
        if writeup.completed:
            lines.extend(["", "## Completed", *(f"- {x}" for x in writeup.completed)])
        if writeup.in_progress:
            lines.extend(["", "## In Progress", *(f"- {x}" for x in writeup.in_progress)])
        if writeup.blockers_or_next_steps:
            lines.extend(
                ["", "## Blockers & Next Steps", *(f"- {x}" for x in writeup.blockers_or_next_steps)]
            )
        return "\n".join(lines).strip() + "\n"

    lines = [f"# {writeup.title}", "", "## Purpose", writeup.purpose]
    if writeup.prerequisites:
        lines.extend(["", "## Prerequisites", *(f"- {x}" for x in writeup.prerequisites)])
    if writeup.steps:
        lines.extend(["", "## Steps", *(f"{i}. {step}" for i, step in enumerate(writeup.steps, 1))])
    if writeup.notes_and_exceptions:
        lines.extend(
            ["", "## Notes & Exceptions", *(f"- {x}" for x in writeup.notes_and_exceptions)]
        )
    return "\n".join(lines).strip() + "\n"


def run_inbox_pipeline() -> None:
    ensure_dirs()
    processed = sort_inbox()
    print(f"Processed {len(processed)} file(s) (DRY_RUN={DRY_RUN}).")

    report_path = generate_summary_report(processed)
    if report_path:
        print(f"Report written to: {report_path}")
    else:
        print("No extractable text found in processed files to generate a report.")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Local offline document and writing agent.")
    subparsers = parser.add_subparsers(dest="command")

    subparsers.add_parser("inbox", help="Sort Inbox files (with OCR) and generate a report.")

    grammar_parser = subparsers.add_parser("grammar", help="Fix grammar in provided text.")
    grammar_parser.add_argument("--text", required=True, help="Text to polish.")

    email_parser = subparsers.add_parser("email", help="Draft an email from rough notes.")
    email_parser.add_argument("--notes", required=True, help="Rough notes for the email.")
    email_parser.add_argument("--recipient", default="", help="Recipient or context.")
    email_parser.add_argument("--goal", default="", help="Primary goal of the email.")
    email_parser.add_argument(
        "--tone",
        choices=["clear", "polite", "firm"],
        default="clear",
        help="Email tone.",
    )
    email_parser.add_argument("--sender", default="", help="Sender name for sign-off.")

    writeup_parser = subparsers.add_parser(
        "writeup", help="Turn rough notes into an SOP or status update."
    )
    writeup_parser.add_argument("--notes", required=True, help="Rough notes to convert.")
    writeup_parser.add_argument(
        "--format",
        choices=["sop", "status"],
        default="sop",
        help="Output format: 'sop' or 'status'.",
    )
    writeup_parser.add_argument(
        "--context", default="", help="Optional audience or operational context."
    )

    return parser.parse_args()


def main() -> None:
    args = parse_args()
    if args.command in (None, "inbox"):
        run_inbox_pipeline()
    elif args.command == "grammar":
        res = fix_grammar(args.text)
        print(res.corrected_text)
        if res.key_changes:
            print("\nChanges:")
            for item in res.key_changes:
                print(f"- {item}")
    elif args.command == "email":
        draft = draft_email(
            args.notes,
            recipient_context=args.recipient,
            goal=args.goal,
            tone=args.tone,
            sender_name=args.sender,
        )
        print(f"Subject: {draft.subject}\n")
        print(draft.body)
    elif args.command == "writeup":
        item = write_from_notes(
            args.notes,
            format_type=args.format,
            context=args.context,
        )
        print(format_writeup_markdown(item), end="")


if __name__ == "__main__":
    main()