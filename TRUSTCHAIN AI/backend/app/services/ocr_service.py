import logging
import shutil
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import Optional
from PIL import Image, ImageEnhance, ImageFilter, ImageOps

logger = logging.getLogger(__name__)


@dataclass
class OCRPageResult:
    text: str
    ocr_used: bool
    ocr_engine: Optional[str]
    confidence: Optional[float]
    warning: Optional[str] = None


class OCRService:
    """
    Modular OCR service with PIL image preprocessing (grayscale, autocontrast,
    contrast enhancement, noise reduction, and resizing).
    Supports pytesseract (when Tesseract binary + pytesseract are installed) and
    easyocr (when installed), with explicit warning reporting when unavailable.
    """

    def __init__(self) -> None:
        self._tesseract_available: Optional[bool] = None
        self._easyocr_reader = None
        self._easyocr_attempted = False

    def detect_backend(self) -> str:
        if self._has_tesseract():
            return "pytesseract"
        if self._get_easyocr() is not None:
            return "easyocr"
        return "unavailable"

    def _has_tesseract(self) -> bool:
        if self._tesseract_available is not None:
            return self._tesseract_available
        try:
            import pytesseract  # noqa: F401

            self._tesseract_available = shutil.which("tesseract") is not None
        except Exception:
            self._tesseract_available = False
        return self._tesseract_available

    def _get_easyocr(self):
        if self._easyocr_attempted:
            return self._easyocr_reader
        self._easyocr_attempted = True
        try:
            import easyocr

            self._easyocr_reader = easyocr.Reader(["en"], gpu=False, verbose=False)
        except Exception:
            self._easyocr_reader = None
        return self._easyocr_reader

    @staticmethod
    def preprocess_image(img: Image.Image) -> Image.Image:
        """
        Applies grayscale conversion, upscaling for small images, median noise
        reduction, autocontrast, and contrast enhancement.
        """
        gray = ImageOps.grayscale(img)
        w, h = gray.size
        if w < 1200:
            scale = max(1.5, 1200 / max(w, 1))
            gray = gray.resize((int(w * scale), int(h * scale)), Image.Resampling.LANCZOS)
        denoised = gray.filter(ImageFilter.MedianFilter(size=3))
        contrasted = ImageOps.autocontrast(denoised)
        enhanced = ImageEnhance.Contrast(contrasted).enhance(1.35)
        return enhanced

    def extract_text_from_image_bytes(self, image_bytes: bytes, page_number: int = 1) -> OCRPageResult:
        try:
            img = Image.open(BytesIO(image_bytes))
            processed = self.preprocess_image(img)
        except Exception as exc:
            return OCRPageResult(
                text="",
                ocr_used=False,
                ocr_engine=None,
                confidence=None,
                warning=f"Page {page_number}: Failed to decode image for OCR ({exc}).",
            )

        return self._run_ocr_on_pil(processed, page_number)

    def extract_text_from_image_file(self, file_path: Path) -> OCRPageResult:
        return self.extract_text_from_image_bytes(file_path.read_bytes(), page_number=1)

    def _run_ocr_on_pil(self, img: Image.Image, page_number: int) -> OCRPageResult:
        if self._has_tesseract():
            try:
                import pytesseract

                data = pytesseract.image_to_data(img, output_type=pytesseract.Output.DICT)
                words = [w for w in data.get("text", []) if w and w.strip()]
                confs = [float(c) for c in data.get("conf", []) if str(c).lstrip("-").isdigit() and float(c) >= 0]
                avg_conf = round(sum(confs) / len(confs), 1) if confs else None
                text = " ".join(words).strip()
                return OCRPageResult(
                    text=text,
                    ocr_used=True,
                    ocr_engine="pytesseract",
                    confidence=avg_conf,
                    warning=None if text else f"Page {page_number}: OCR completed but no readable text was detected.",
                )
            except Exception as exc:
                logger.warning("Tesseract OCR failed on page %s: %s", page_number, exc)

        reader = self._get_easyocr()
        if reader is not None:
            try:
                import numpy as np

                results = reader.readtext(np.array(img))
                texts = [r[1] for r in results if len(r) >= 2]
                confs = [float(r[2]) * 100 for r in results if len(r) >= 3]
                avg_conf = round(sum(confs) / len(confs), 1) if confs else None
                text = " ".join(texts).strip()
                return OCRPageResult(
                    text=text,
                    ocr_used=True,
                    ocr_engine="easyocr",
                    confidence=avg_conf,
                    warning=None if text else f"Page {page_number}: EasyOCR completed but no readable text was detected.",
                )
            except Exception as exc:
                logger.warning("EasyOCR failed on page %s: %s", page_number, exc)

        return OCRPageResult(
            text="",
            ocr_used=False,
            ocr_engine=None,
            confidence=None,
            warning=(
                f"Page {page_number}: Scanned/image content detected, but no OCR engine "
                "(Tesseract or EasyOCR) is installed in this environment."
            ),
        )


ocr_service = OCRService()
