from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional
import re
import zipfile
import xml.etree.ElementTree as ET
import fitz  # PyMuPDF
from app.core.config import settings
from app.services.ocr_service import ocr_service


@dataclass
class ExtractedPage:
    page_number: int
    text: str
    char_count: int


@dataclass
class ExtractedChunk:
    chunk_index: int
    page_number: Optional[int]
    section_title: Optional[str]
    text: str
    char_count: int


@dataclass
class StructuredDocument:
    document_id: str
    file_name: str
    file_type: str
    page_count: int
    extracted_text: str
    pages: list[ExtractedPage] = field(default_factory=list)
    tables: list[dict[str, Any]] = field(default_factory=list)
    chunks: list[ExtractedChunk] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)


class DocumentService:
    """
    Extracts structured, page-aware content from PDF, DOCX, and TXT files.
    """

    CHUNK_MAX_CHARS = 550
    CHUNK_OVERLAP_SENTENCES = 1

    def process_file(self, document_id: str, file_path: Path, file_name: str, file_type: str) -> StructuredDocument:
        ext = file_type.lower().lstrip(".")
        if ext == "pdf":
            return self._extract_pdf(document_id, file_path, file_name)
        if ext == "docx":
            return self._extract_docx(document_id, file_path, file_name)
        if ext == "txt":
            return self._extract_txt(document_id, file_path, file_name)
        if ext in ("png", "jpg", "jpeg"):
            return self._extract_image(document_id, file_path, file_name, ext)
        raise ValueError(f"Unsupported file type: {file_type}")

    def _extract_image(self, document_id: str, file_path: Path, file_name: str, ext: str) -> StructuredDocument:
        ocr_res = ocr_service.extract_text_from_image_file(file_path)
        text = self._normalize_whitespace(ocr_res.text)
        pages = [ExtractedPage(page_number=1, text=text, char_count=len(text))] if text else [
            ExtractedPage(page_number=1, text="", char_count=0)
        ]
        chunks = self._build_chunks(pages)
        warnings = [ocr_res.warning] if ocr_res.warning else []
        extraction_quality = {
            "ocr_used": ocr_res.ocr_used,
            "ocr_engine": ocr_res.ocr_engine,
            "ocr_pages": [1] if ocr_res.ocr_used else [],
            "tables_extracted": 0,
            "warnings": warnings,
            "pages_detail": [
                {
                    "page_number": 1,
                    "method": f"ocr:{ocr_res.ocr_engine}" if ocr_res.ocr_used else "ocr_unavailable",
                    "ocr_used": ocr_res.ocr_used,
                    "ocr_confidence": ocr_res.confidence,
                    "char_count": len(text),
                }
            ],
        }
        return StructuredDocument(
            document_id=document_id,
            file_name=file_name,
            file_type=ext,
            page_count=1,
            extracted_text=f"[Page 1]\n{text}" if text else "",
            pages=pages,
            tables=[],
            chunks=chunks,
            metadata={
                "total_chars": len(text),
                "total_chunks": len(chunks),
                "extraction_quality": extraction_quality,
            },
        )

    def _extract_pdf(self, document_id: str, file_path: Path, file_name: str) -> StructuredDocument:
        pages: list[ExtractedPage] = []
        full_parts: list[str] = []
        metadata: dict[str, Any] = {}
        tables: list[dict[str, Any]] = []
        ocr_pages: list[int] = []
        warnings: list[str] = []
        pages_detail: list[dict[str, Any]] = []
        ocr_engine_used: Optional[str] = None

        with fitz.open(str(file_path)) as doc:
            raw_meta = doc.metadata or {}
            metadata = {k: v for k, v in raw_meta.items() if v}
            for idx, page in enumerate(doc, start=1):
                raw_text = (page.get_text("text") or "").strip()
                text = self._normalize_whitespace(raw_text)
                page_ocr_used = False
                page_ocr_conf: Optional[float] = None
                method = "pymupdf_text"

                if settings.OCR_ENABLED and len(text) < settings.OCR_MIN_TEXT_CHARS:
                    pix = page.get_pixmap(dpi=180)
                    ocr_res = ocr_service.extract_text_from_image_bytes(pix.tobytes("png"), page_number=idx)
                    if ocr_res.ocr_used and ocr_res.text:
                        text = self._normalize_whitespace(ocr_res.text)
                        page_ocr_used = True
                        page_ocr_conf = ocr_res.confidence
                        ocr_engine_used = ocr_res.ocr_engine
                        method = f"ocr:{ocr_res.ocr_engine}"
                        ocr_pages.append(idx)
                    if ocr_res.warning:
                        warnings.append(ocr_res.warning)

                # Lightweight PDF table detection via PyMuPDF find_tables when available
                try:
                    if hasattr(page, "find_tables"):
                        found = page.find_tables()
                        for t_i, tbl in enumerate(found.tables, start=1):
                            extracted_rows = tbl.extract()
                            if extracted_rows:
                                tables.append({"page": idx, "table_index": t_i, "rows": extracted_rows})
                except Exception:
                    pass

                pages_detail.append(
                    {
                        "page_number": idx,
                        "method": method,
                        "ocr_used": page_ocr_used,
                        "ocr_confidence": page_ocr_conf,
                        "char_count": len(text),
                    }
                )
                pages.append(ExtractedPage(page_number=idx, text=text, char_count=len(text)))
                if text:
                    full_parts.append(f"[Page {idx}]\n{text}")

        extracted_text = "\n\n".join(full_parts)
        chunks = self._build_chunks(pages)
        extraction_quality = {
            "ocr_used": len(ocr_pages) > 0,
            "ocr_engine": ocr_engine_used,
            "ocr_pages": ocr_pages,
            "tables_extracted": len(tables),
            "warnings": warnings,
            "pages_detail": pages_detail,
        }
        return StructuredDocument(
            document_id=document_id,
            file_name=file_name,
            file_type="pdf",
            page_count=len(pages),
            extracted_text=extracted_text,
            pages=pages,
            tables=tables,
            chunks=chunks,
            metadata={
                **metadata,
                "total_chars": len(extracted_text),
                "total_chunks": len(chunks),
                "extraction_quality": extraction_quality,
            },
        )

    def _extract_docx(self, document_id: str, file_path: Path, file_name: str) -> StructuredDocument:
        paragraphs: list[str] = []
        tables: list[dict[str, Any]] = []
        metadata: dict[str, Any] = {}

        try:
            from docx import Document as DocxDocument  # lazy import in case lxml is blocked by OS policy

            doc = DocxDocument(str(file_path))
            for p in doc.paragraphs:
                t = p.text.strip()
                if t:
                    paragraphs.append(t)

            for t_idx, table in enumerate(doc.tables, start=1):
                rows_data: list[list[str]] = []
                for row in table.rows:
                    cells = [self._normalize_whitespace(c.text.strip()) for c in row.cells]
                    if any(cells):
                        rows_data.append(cells)
                if rows_data:
                    tables.append({"table_index": t_idx, "rows": rows_data})
                    table_text = "\n".join([" | ".join(r) for r in rows_data])
                    paragraphs.append(f"[Table {t_idx}]\n{table_text}")

            core = doc.core_properties
            metadata = {
                "author": core.author or None,
                "title": core.title or None,
                "paragraph_count": len(doc.paragraphs),
                "table_count": len(tables),
            }
        except Exception:
            # Standard-library XML fallback for DOCX when lxml DLL is blocked
            ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
            with zipfile.ZipFile(str(file_path)) as zf:
                if "word/document.xml" in zf.namelist():
                    root = ET.fromstring(zf.read("word/document.xml"))
                    for p in root.findall(".//w:body/w:p", ns):
                        texts = [t.text or "" for t in p.findall(".//w:t", ns)]
                        joined = self._normalize_whitespace("".join(texts))
                        if joined:
                            paragraphs.append(joined)
                    for t_idx, tbl in enumerate(root.findall(".//w:body/w:tbl", ns), start=1):
                        rows_data = []
                        for tr in tbl.findall(".//w:tr", ns):
                            cells = []
                            for tc in tr.findall(".//w:tc", ns):
                                cell_text = "".join(t.text or "" for t in tc.findall(".//w:t", ns))
                                cells.append(self._normalize_whitespace(cell_text))
                            if any(cells):
                                rows_data.append(cells)
                        if rows_data:
                            tables.append({"table_index": t_idx, "rows": rows_data})
                            paragraphs.append(f"[Table {t_idx}]\n" + "\n".join(" | ".join(r) for r in rows_data))
            metadata = {"paragraph_count": len(paragraphs), "table_count": len(tables)}

        pages = self._paginate_blocks(paragraphs, chars_per_page=2200)
        extracted_text = "\n\n".join(f"[Page {p.page_number}]\n{p.text}" for p in pages if p.text)
        chunks = self._build_chunks(pages)
        metadata.update(
            {
                "page_reference_note": "DOCX pages are estimated by logical section/character blocks.",
                "total_chars": len(extracted_text),
                "total_chunks": len(chunks),
            }
        )
        return StructuredDocument(
            document_id=document_id,
            file_name=file_name,
            file_type="docx",
            page_count=len(pages),
            extracted_text=extracted_text,
            pages=pages,
            tables=tables,
            chunks=chunks,
            metadata={k: v for k, v in metadata.items() if v is not None},
        )

    def _extract_txt(self, document_id: str, file_path: Path, file_name: str) -> StructuredDocument:
        raw_text = file_path.read_text(encoding="utf-8", errors="replace")
        # Support explicit [Page N] or --- Page N --- markers if present, otherwise paginate cleanly
        page_splits = re.split(r"(?:^|\n)(?:\[Page\s+(\d+)\]|---\s*Page\s+(\d+)\s*---)\s*\n", raw_text, flags=re.IGNORECASE)
        pages: list[ExtractedPage] = []

        if len(page_splits) > 1:
            # Explicit page markers found
            prefix = page_splits[0].strip()
            if prefix:
                pages.append(ExtractedPage(page_number=1, text=self._normalize_whitespace(prefix), char_count=len(prefix)))
            i = 1
            while i < len(page_splits):
                p_num = int(page_splits[i] or page_splits[i + 1] or (len(pages) + 1))
                body = self._normalize_whitespace(page_splits[i + 2].strip())
                if body:
                    pages.append(ExtractedPage(page_number=p_num, text=body, char_count=len(body)))
                i += 3
        else:
            blocks = [b.strip() for b in re.split(r"\n\s*\n", raw_text) if b.strip()]
            pages = self._paginate_blocks(blocks, chars_per_page=2000)

        if not pages:
            cleaned = self._normalize_whitespace(raw_text)
            pages = [ExtractedPage(page_number=1, text=cleaned, char_count=len(cleaned))]

        extracted_text = "\n\n".join(f"[Page {p.page_number}]\n{p.text}" for p in pages if p.text)
        chunks = self._build_chunks(pages)
        return StructuredDocument(
            document_id=document_id,
            file_name=file_name,
            file_type="txt",
            page_count=len(pages),
            extracted_text=extracted_text,
            pages=pages,
            tables=[],
            chunks=chunks,
            metadata={
                "total_chars": len(extracted_text),
                "total_chunks": len(chunks),
            },
        )

    def _paginate_blocks(self, blocks: list[str], chars_per_page: int = 2000) -> list[ExtractedPage]:
        pages: list[ExtractedPage] = []
        current_parts: list[str] = []
        current_len = 0
        page_num = 1

        for block in blocks:
            if current_len + len(block) > chars_per_page and current_parts:
                page_text = "\n\n".join(current_parts)
                pages.append(ExtractedPage(page_number=page_num, text=page_text, char_count=len(page_text)))
                page_num += 1
                current_parts = [block]
                current_len = len(block)
            else:
                current_parts.append(block)
                current_len += len(block)

        if current_parts:
            page_text = "\n\n".join(current_parts)
            pages.append(ExtractedPage(page_number=page_num, text=page_text, char_count=len(page_text)))

        return pages

    def _build_chunks(self, pages: list[ExtractedPage]) -> list[ExtractedChunk]:
        chunks: list[ExtractedChunk] = []
        chunk_idx = 1

        for page in pages:
            if not page.text:
                continue
            sentences = self._split_sentences(page.text)
            current_section: Optional[str] = None
            buf: list[str] = []
            buf_len = 0

            for sent in sentences:
                # Detect simple headings
                if len(sent) < 90 and (sent.isupper() or sent.endswith(":")) and not any(ch.isdigit() for ch in sent[:10]):
                    current_section = sent.rstrip(":")

                if buf_len + len(sent) > self.CHUNK_MAX_CHARS and buf:
                    chunk_text = " ".join(buf).strip()
                    chunks.append(
                        ExtractedChunk(
                            chunk_index=chunk_idx,
                            page_number=page.page_number,
                            section_title=current_section,
                            text=chunk_text,
                            char_count=len(chunk_text),
                        )
                    )
                    chunk_idx += 1
                    overlap = buf[-self.CHUNK_OVERLAP_SENTENCES :] if self.CHUNK_OVERLAP_SENTENCES else []
                    buf = [*overlap, sent]
                    buf_len = sum(len(s) for s in buf)
                else:
                    buf.append(sent)
                    buf_len += len(sent) + 1

            if buf:
                chunk_text = " ".join(buf).strip()
                chunks.append(
                    ExtractedChunk(
                        chunk_index=chunk_idx,
                        page_number=page.page_number,
                        section_title=current_section,
                        text=chunk_text,
                        char_count=len(chunk_text),
                    )
                )
                chunk_idx += 1

        return chunks

    @staticmethod
    def _split_sentences(text: str) -> list[str]:
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        sentences: list[str] = []
        for line in lines:
            parts = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9₹$€£(])", line)
            for p in parts:
                p = p.strip()
                if p:
                    sentences.append(p)
        return sentences

    @staticmethod
    def _normalize_whitespace(text: str) -> str:
        text = re.sub(r"[ \t]+", " ", text)
        text = re.sub(r"\n{3,}", "\n\n", text)
        return text.strip()


document_service = DocumentService()
