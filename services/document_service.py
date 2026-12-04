"""Turn an uploaded job document (PDF or DOCX) into role text.

Accepted documents: job descriptions, client reqs, project briefs.

PDF strategy, adapted from GradeFlow's document parsing:

1. Try local text extraction with pypdf. It is fast, free, and deterministic, and
   works for PDFs exported from Word or Google Docs.
2. If that yields too little text (a scanned or image-only PDF), send the PDF itself
   to Gemini, which can read scanned pages.

DOCX files always contain real text, so they are read locally with python-docx,
including tables (job descriptions often list requirements in tables).

The resulting text is fed to analyze_role() like a typed role description, so the
rest of the search pipeline is unchanged.
"""

import io
import os
import zipfile

from docx import Document as load_docx
from docx.opc.exceptions import PackageNotFoundError
from docx.table import Table
from dotenv import load_dotenv
from google import genai
from google.genai import types
from pypdf import PdfReader
from pypdf.errors import PdfReadError

from services.api_keys import gemini_key
from services.gemini_service import MODEL_NAME


load_dotenv()


# Keep in sync with server.maxUploadSize in .streamlit/config.toml.
MAX_FILE_BYTES = 10 * 1024 * 1024

SUPPORTED_EXTENSIONS = ["pdf", "docx"]
MAX_PAGES = 30
MAX_TEXT_CHARS = 20000

# Below this many characters, local extraction probably failed (scanned PDF).
MIN_USEFUL_CHARS = 200


GEMINI_TRANSCRIBE_PROMPT = """
You are helping a construction recruiter. The attached PDF describes a construction
role or hiring need (for example a job description, client requisition, or project brief).

Transcribe the text that matters for finding candidates:
job title, company type, project types and market sectors, project size or value,
scope and construction methods, responsibilities, required and preferred experience,
certifications and licenses, job site location or region, travel, and union status.

Rules:
- Use only what the document says. Do not invent requirements.
- Skip boilerplate such as EEO statements, benefits, and application instructions.
- Return plain text, not JSON or markdown.
"""


class DocumentError(ValueError):
    """Raised when an uploaded document cannot be used. The message is safe to show."""


def _extract_with_pypdf(pdf_bytes: bytes) -> tuple[str, int]:

    try:
        reader = PdfReader(io.BytesIO(pdf_bytes))

        if reader.is_encrypted:
            # Many "protected" PDFs open with an empty password.
            if not reader.decrypt(""):
                raise DocumentError(
                    "This PDF is password protected. "
                    "Remove the password and upload it again."
                )

        page_count = len(reader.pages)

        page_texts = []

        for page in reader.pages[:MAX_PAGES]:
            page_texts.append(page.extract_text() or "")

    except DocumentError:
        raise

    except (PdfReadError, ValueError, KeyError) as error:
        raise DocumentError(
            "This file could not be read as a PDF."
        ) from error

    return "\n\n".join(page_texts).strip(), page_count


def _extract_with_gemini(pdf_bytes: bytes) -> str:

    api_key = gemini_key()

    if not api_key:
        raise DocumentError(
            "This PDF looks scanned and needs Gemini to read it, "
            "but reading scanned files isn't set up on this site yet. "
            "Upload a text-based PDF or .docx, or type the requirements."
        )

    client = genai.Client(api_key=api_key)

    response = client.models.generate_content(
        model=MODEL_NAME,
        contents=[
            types.Part.from_bytes(
                data=pdf_bytes,
                mime_type="application/pdf"
            ),
            GEMINI_TRANSCRIBE_PROMPT
        ],
        config=types.GenerateContentConfig(
            temperature=0.1
        )
    )

    return (response.text or "").strip()


def extract_pdf_text(pdf_bytes: bytes) -> dict:
    """Return {"text", "method", "page_count", "truncated"} for an uploaded PDF.

    method is "pypdf" (local text layer) or "gemini" (scanned PDF read by Gemini).
    Raises DocumentError with a recruiter-friendly message on failure.
    """

    if not pdf_bytes:
        raise DocumentError("The uploaded file is empty.")

    if len(pdf_bytes) > MAX_FILE_BYTES:
        raise DocumentError(
            f"Files must be under {MAX_FILE_BYTES // (1024 * 1024)} MB."
        )

    if not pdf_bytes.lstrip()[:5] == b"%PDF-":
        raise DocumentError("This file is not a PDF.")

    text, page_count = _extract_with_pypdf(pdf_bytes)
    method = "pypdf"

    if len(text) < MIN_USEFUL_CHARS:
        text = _extract_with_gemini(pdf_bytes)
        method = "gemini"

    if not text:
        raise DocumentError(
            "No readable text was found in this PDF."
        )

    truncated = len(text) > MAX_TEXT_CHARS

    return {
        "text": text[:MAX_TEXT_CHARS],
        "method": method,
        "page_count": page_count,
        "truncated": truncated or page_count > MAX_PAGES
    }


def _table_lines(table: Table) -> list[str]:

    lines = []

    for row in table.rows:
        cells = []

        for cell in row.cells:
            text = " ".join(cell.text.split())

            # Merged cells repeat across a row; keep one copy.
            if text and (not cells or cells[-1] != text):
                cells.append(text)

        if cells:
            lines.append(" | ".join(cells))

    return lines


def extract_docx_text(docx_bytes: bytes) -> dict:
    """Return {"text", "method", "page_count", "truncated"} for an uploaded DOCX.

    page_count is None: DOCX files have no fixed pages until rendered.
    Raises DocumentError with a recruiter-friendly message on failure.
    """

    if not docx_bytes:
        raise DocumentError("The uploaded file is empty.")

    if len(docx_bytes) > MAX_FILE_BYTES:
        raise DocumentError(
            f"Files must be under {MAX_FILE_BYTES // (1024 * 1024)} MB."
        )

    # .docx is a zip archive; legacy .doc and renamed files are not.
    if not docx_bytes.startswith(b"PK"):
        raise DocumentError(
            "This file is not a .docx document. If it is an older .doc file, "
            "open it in Word and save it as .docx or PDF."
        )

    try:
        document = load_docx(io.BytesIO(docx_bytes))

        lines = []

        for block in document.iter_inner_content():
            if isinstance(block, Table):
                lines.extend(_table_lines(block))
            else:
                text = block.text.strip()

                if text:
                    lines.append(text)

    except (PackageNotFoundError, zipfile.BadZipFile, KeyError, ValueError) as error:
        raise DocumentError(
            "This file could not be read as a Word document."
        ) from error

    text = "\n".join(lines).strip()

    if not text:
        raise DocumentError(
            "No readable text was found in this document. If it only contains "
            "images, export it as PDF and upload that instead."
        )

    return {
        "text": text[:MAX_TEXT_CHARS],
        "method": "docx",
        "page_count": None,
        "truncated": len(text) > MAX_TEXT_CHARS
    }


def extract_document_text(file_bytes: bytes, file_name: str) -> dict:
    """Extract role text from an uploaded PDF or DOCX, chosen by file extension."""

    extension = (file_name or "").rsplit(".", 1)[-1].lower()

    if extension == "pdf":
        return extract_pdf_text(file_bytes)

    if extension == "docx":
        return extract_docx_text(file_bytes)

    if extension == "doc":
        raise DocumentError(
            "Older .doc files are not supported. "
            "Save it as .docx or PDF and upload it again."
        )

    raise DocumentError("Please upload a PDF or .docx file.")


def build_role_description(
    typed_text: str,
    document_text: str,
    document_name: str = ""
) -> str:
    """Combine the recruiter's typed notes with text from an uploaded document.

    Typed notes come first and are marked as taking priority, so a recruiter can
    narrow or override a generic job description ("focus on tilt-up experience").
    """

    typed_text = (typed_text or "").strip()
    document_text = (document_text or "").strip()

    if typed_text and document_text:
        label = f" ({document_name})" if document_name else ""

        return (
            "Recruiter notes (take priority over the document if they conflict):\n"
            f"{typed_text}\n\n"
            f"Uploaded job document{label}:\n"
            f"{document_text}"
        )

    return typed_text or document_text
