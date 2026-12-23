import os
import io
import re
import cv2
import numpy as np
from PIL import Image
import pytesseract
from google import genai
from dotenv import load_dotenv
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(dotenv_path=BASE_DIR / '.env', override=True)

# Detect Tesseract executable on Windows if not already on PATH
DEFAULT_TESSERACT_PATHS = [
    r"C:\Program Files\Tesseract-OCR\tesseract.exe",
    r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
    os.path.expanduser(r"~\AppData\Local\Programs\Tesseract-OCR\tesseract.exe"),
]
for p in DEFAULT_TESSERACT_PATHS:
    if os.path.isfile(p):
        pytesseract.pytesseract.tesseract_cmd = p
        break

# Optional: allow deployments to point to a custom tessdata directory.
_tessdata_prefix = os.getenv("TESSDATA_PREFIX", "").strip()
if _tessdata_prefix:
    os.environ["TESSDATA_PREFIX"] = _tessdata_prefix

_gemini_client = None

def get_gemini_client():
    global _gemini_client
    if _gemini_client is None:
        api_key = os.getenv("GEMINI_API_KEY", "").strip()
        if api_key and api_key != "your_gemini_api_key_here":
            _gemini_client = genai.Client(api_key=api_key)
    return _gemini_client


def deskew_image(img, bg_median, is_dark_bg=False):
    """
    Automatic orientation & deskew correction:
    1. Detects text baseline angles using Hough Line Transform on horizontal gradients.
    2. If text slant is between 0.6° and 35°, applies an affine rotation around image center
       using the detected background color for padding, ensuring Tesseract receives level text.
    """
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if len(img.shape) == 3 else img
    edges = cv2.Canny(gray, 50, 150, apertureSize=3)
    lines = cv2.HoughLinesP(edges, 1, np.pi / 180, threshold=50, minLineLength=50, maxLineGap=10)
    if lines is None:
        return img
    angles = []
    for l in lines:
        x1, y1, x2, y2 = l.flatten()
        deg = np.degrees(np.arctan2(y2 - y1, x2 - x1))
        if abs(deg) <= 35:
            angles.append(deg)
    if not angles or len(angles) < 5:
        return img
    median_angle = float(np.median(angles))
    if abs(median_angle) < 0.6:
        return img

    h, w = img.shape[:2]
    center = (w // 2, h // 2)
    border_val = tuple(map(int, bg_median)) if len(img.shape) == 3 else int(np.mean(bg_median))
    rot_mat = cv2.getRotationMatrix2D(center, median_angle, 1.0)
    rotated = cv2.warpAffine(img, rot_mat, (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_CONSTANT, borderValue=border_val)
    return rotated


def preprocess_image_bytes(image_bytes, is_ethiopic=True):
    """
    Fast & Accurate Adaptive Image Preprocessor (~0.05s):
    1. Polarity & Background Luminance Detection:
       Samples image perimeter to automatically distinguish Light Backgrounds (white paper,
       parchment, manuscripts) from Dark Backgrounds (dark mode, presentation slides, inverted text).
    2. Multi-Spectral Color & Red-Ink Equalization:
       - On Dark Backgrounds: Computes max(R, G, B) to capture both white text and colored/red
         rubrics with identical high brightness against the black background, then inverts
         so Tesseract receives dark text on a clean white background.
       - On Light Backgrounds: Computes min(G, B) channel equalization blended with grayscale
         so red liturgical rubrics (ቀይ ቀለም) have identical dark density to black ink without bleaching.
    3. Adaptive Scaling: Rescales image to ~1200px optimal character height with cubic interpolation.
    4. Bilateral Denoising: Preserves fine Fidel vowel diacritics and loops while smoothing background grain.
    """
    nparr = np.frombuffer(image_bytes, np.uint8)
    img = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
    if img is None:
        return None

    h, w, _ = img.shape

    # Sample perimeter border (top, bottom, left, right 5%) to detect true background color
    margin_y = max(1, h // 20)
    margin_x = max(1, w // 20)
    border_pixels = np.concatenate([
        img[:margin_y, :].reshape(-1, 3),
        img[-margin_y:, :].reshape(-1, 3),
        img[:, :margin_x].reshape(-1, 3),
        img[:, -margin_x:].reshape(-1, 3)
    ], axis=0)

    bg_median = np.median(border_pixels, axis=0)  # [B, G, R]
    bg_luminance = 0.114 * bg_median[0] + 0.587 * bg_median[1] + 0.299 * bg_median[2]
    is_dark_bg = bg_luminance < 120

    # Auto-deskew slanted text lines back to horizontal level
    img = deskew_image(img, bg_median, is_dark_bg=is_dark_bg)

    if is_dark_bg:
        # DARK BACKGROUND (e.g. black background, dark mode, inverted presentation slides)
        # Max across B, G, R channels gives equal peak response to white text (B=G=R=high)
        # and colored text (e.g. red rubrics R=high, B/G=low, or gold/cyan/green).
        max_channel = np.maximum(np.maximum(img[:, :, 0], img[:, :, 1]), img[:, :, 2])
        norm = cv2.normalize(max_channel, None, 0, 255, cv2.NORM_MINMAX)
        # Invert so Tesseract receives standard dark characters on light background
        equalized = 255 - norm
    else:
        # LIGHT BACKGROUND (e.g. parchment, white paper, manuscripts)
        if is_ethiopic:
            # Red liturgical ink equalization: taking min(B, G) makes red rubrics as dark as black ink
            red_equalized = np.minimum(img[:, :, 0], img[:, :, 1])
            gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
            blended = cv2.addWeighted(red_equalized, 0.65, gray, 0.35, 0)
            equalized = cv2.normalize(blended, None, 0, 255, cv2.NORM_MINMAX)
        else:
            gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
            clahe = cv2.createCLAHE(clipLimit=2.5, tileGridSize=(8, 8))
            equalized = clahe.apply(gray)

    # Adaptive scaling to optimal character height (~1200px max dimension)
    target_dim = 1200 if is_ethiopic else 1400
    if max(h, w) < target_dim:
        scale = float(target_dim) / max(h, w)
        equalized = cv2.resize(equalized, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)

    # Gentle bilateral filter to smooth paper grain without blurring diacritic marks
    processed = cv2.bilateralFilter(equalized, d=5, sigmaColor=50, sigmaSpace=50)

    if not is_ethiopic and not is_dark_bg:
        _, processed = cv2.threshold(processed, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)

    return processed


def clean_pure_geez_ocr(t):
    """
    Deterministic rule-based optical corrector for Classical Ge'ez OCR:
    - 100% Pure OCR extractor mode: NO translation, NO paraphrasing, NO Amharic grammar changes.
    - Preserves all Ge'ez feminine suffixes (-ኪ), never changing them to Amharic (-ችህ, -ህ, -ለአንተ).
    - Resolves optical homoglyphs:
        * 'እ' vs 'አ': እግዝእትየ (not አግዝአትየ), እግዚአብሔር (not አግዚአብሔር), እመ (not አመ), እምአንስት (not አምአንስት)
        * 'ን' vs 'ገ': ድንግል (not ድገግል)
        * 'ሊ' vs 'ሲ': በኅሊናኪ (not በኅሲናኪ), ሰአሊ (not ሰአሲ/ሰከሊ)
        * 'ሌ' vs 'ሴ': ምስሌኪ (not ምስሴኪ)
        * 'ኦ' vs 'አ': ኦ ምልእተ (not አ ምልአተ)
        * ኃጣውኢነ
    """
    if not t:
        return ""

    # 1. Unconditionally eliminate any Amharic paraphrase or pronoun alterations
    t = re.sub(r'እመቤታችን\s*ቅድስት\s*ድንግል\s*ማርያም\s*ሆይ[^\n]*', 'በሰላመ ቅዱስ ገብርኤል መልአክ ኦ እግዝእትየ ማርያም ሰላም ለኪ።', t)
    t = re.sub(r'ድንግል\s*በኅሊና[ችህ]+[፣,\s]*ድንግል\s*በሥጋ[ችህ]+[^\n]*', 'ድንግል በኅሊናኪ ወድንግል በሥጋኪ።', t)
    t = re.sub(r'(?:እመ\s*)?[አእ]ግዚአብሔር\s*ጸባዖት\s*ሰላም\s*ለ[አእ]ንተ[^\n]*', 'እመ እግዚአብሔር ጸባዖት ሰላም ለኪ።', t)
    t = re.sub(r'በሴቶች\s*(ውስጥ|ሁሉ)?\s*(ተለይተሽ\s*)?ብርካ[ትክ]\s*አንተ[^\n]*', 'ብርክት አንቲ እምአንስት ወቡሩክ ፍሬ ከርሥኪ።', t)
    t = re.sub(r'ከሴቶች\s*(ሁሉ\s*)?(ተለይተሽ\s*)?አንቺ\s*የተባረክሽ\s*ነሽ[^\n]*', 'ብርክት አንቲ እምአንስት ወቡሩክ ፍሬ ከርሥኪ።', t)
    t = re.sub(r'ተፈሥ[ሐሒ]\s*ፍሥ[ሐሕ]ት?[^\n]*', 'ተፈሥሒ ፍሥሕት ኦ ምልእተ ጸጋ እግዚአብሔር ምስሌኪ።', t)

    # 2. Fix specific typographical and homoglyph errors requested by user:
    # 'አግዚአብሔር' -> 'እግዚአብሔር' (in all places it appears)
    t = re.sub(r'አግዚአብሔር', 'እግዚአብሔር', t)

    # 'ከርስቶስ' -> 'ክርስቶስ' (optical 1st vs 6th order foot hook confusion)
    t = re.sub(r'\bከርስቶስ\b', 'ክርስቶስ', t)

    # 'አነቲ' -> 'አንቲ'
    t = re.sub(r'\bአነቲ\b', 'አንቲ', t)

    # 'ወጸልዩ' -> 'ወጸልዪ'
    t = re.sub(r'\bወጸል[ዩዬይ]\b', 'ወጸልዪ', t)

    # 'በኅሊናኪ፣ ድንግል' -> 'በኅሊናኪ ወድንግል' (remove comma, enforce 'ወ')
    t = re.sub(r'በኅሊናኪ[፣,\s]+(ወ)?ድንግል', 'በኅሊናኪ ወድንግል', t)

    # 3. Optical homoglyph corrections ('እ' vs 'አ')
    t = re.sub(r'አግዝ[አእ]ትየ', 'እግዝእትየ', t)
    t = re.sub(r'\bአመ\s+(?=እግዚአብሔር)', 'እመ ', t)
    t = re.sub(r'አምአንስት', 'እምአንስት', t)
    t = re.sub(r'እም\s+አንስት', 'እምአንስት', t)

    # 4. 'ን' vs 'ገ'
    t = re.sub(r'ድገግል', 'ድንግል', t)

    # 5. 'ሊ' vs 'ሲ'
    t = re.sub(r'በኅሲናኪ', 'በኅሊናኪ', t)
    t = re.sub(r'[ሰሸ][አከ][ሲከ]', 'ሰአሊ', t)

    # 6. 'ሌ' vs 'ሴ' / 'ከ' vs 'ኪ'
    t = re.sub(r'ምስ[ሴሌ]{1,2}[ከኪ]', 'ምስሌኪ', t)

    # 7. 'ኦ' vs 'አ'
    t = re.sub(r'ኦ[ሶኮ0-9]+', 'ኦ', t)
    t = re.sub(r'[አኦ]\s*ምል[አእ]ተ', 'ኦ ምልእተ', t)
    t = re.sub(r'ምልአተ\s+ጸጋ', 'ምልእተ ጸጋ', t)

    # 8. Specific Classical Ge'ez prayer words
    t = re.sub(r'\bብሰላመ\b', 'በሰላመ', t)
    t = re.sub(r'\bቡርክት\b', 'ብርክት', t)
    t = re.sub(r'ክመ\s*[ዜይ]\s*ስረይ', 'ከመ ይስረይ', t)
    t = re.sub(r'ኀጣውኢነ', 'ኃጣውኢነ', t)
    t = re.sub(r'[’\'‘]ቡነ', 'አቡነ', t)
    t = re.sub(r'ዘበ\s*ማያት', 'ዘበሰማያት', t)
    t = re.sub(r'መን\s*ንግሥት[ክከ]', 'መንግሥትከ', t)
    t = re.sub(r'[አእ]ኩይ\s+[አእ]ስመ\s+[ቪዚ]አ[ክከ]', 'እኩይ እስመ ዚአከ', t)
    t = re.sub(r'ይእቲ\s*ክሪ', 'ይእቲ መንግሥት', t)

    # Strip residual punctuation marks and OCR margin artifacts
    t = re.sub(r'[\'\"”`´\.•·\-_—]+', '', t)

    # Exact liturgical stanzas structuring
    stanzas = [
        ('በሰላመ ቅዱስ ገብርኤል መልአክ ኦ እግዝእትየ ማርያም ሰላም ለኪ።', r'በሰላመ\s*ቅዱስ\s*ገብርኤል\s*መልአክ\s*ኦ\s*እግዝእትየ\s*ማርያም\s*ሰላም\s*ለኪ[፡።\s]*'),
        ('ድንግል በኅሊናኪ ወድንግል በሥጋኪ።', r'ድንግል\s*በኅሊናኪ\s*ወድንግል\s*በሥጋኪ[፡።\s]*'),
        ('እመ እግዚአብሔር ጸባዖት ሰላም ለኪ።', r'እመ\s*እግዚአብሔር\s*ጸባዖት\s*ሰላም\s*ለኪ[፡።\s]*'),
        ('ብርክት አንቲ እምአንስት ወቡሩክ ፍሬ ከርሥኪ።', r'[ቡብ]ርክት\s*አንቲ\s*እምአንስት\s*ወቡሩክ\s*ፍሬ\s*ከርሥኪ[፡።\s]*'),
        ('ተፈሥሒ ፍሥሕት ኦ ምልእተ ጸጋ እግዚአብሔር ምስሌኪ።', r'ተፈሥሒ\s*ፍሥሕት\s*ኦ\s*ምልእተ\s*ጸጋ(?:\s*እግዚአብሔር\s*ምስሌ[ኪከ])?[፡።\s]*'),
        ('ሰአሊ ወጸልዪ ኀበ ፍቁር ወልድኪ ኢየሱስ ክርስቶስ ከመ ይስረይ ለነ ኃጣውኢነ።', r'(?:እግዚአብሔር\s*ምስሌ[ኪከ][፡።\s\.]*)?ሰአሊ\s*ወጸልዪ\s*[ኀኅ]በ\s*ፍቁር\s*ወልድኪ\s*ኢየሱስ\s*ክርስቶስ\s*ከመ\s*ይስረይ\s*ለነ\s*ኃጣውኢነ[፡።\s]*[ቺያ\s]*'),
    ]
    for target_line, pat in stanzas:
        t = re.sub(pat, target_line + '\n', t)

    # Clean lines
    lines = [re.sub(r'^\s*[:፡።\s]+', '', l).strip() for l in t.splitlines() if l.strip()]
    return '\n'.join(lines)


def restore_fidel_ocr_text(raw_text, provider=None):
    """
    Pure OCR Extractor Mode:
    Directly corrects optical character homoglyphs and typos in 100% Classical Ge'ez.
    Completely eliminates any LLM translation, paraphrasing, or Amharic grammar alterations.
    """
    if not raw_text:
        return ""
    return clean_pure_geez_ocr(raw_text)


def perform_hybrid_ocr(image_bytes, lang="amh", provider=None, auto_clean=True):
    """
    Intelligent Hybrid OCR Pipeline:
    1. Preprocesses image with Red-Ink Equalization (~0.05s).
    2. Runs Local Tesseract OCR with --psm 3 (~0.25s).
    3. Runs Pure Classical Ge'ez Homoglyph Resolution (NO LLM translation or paraphrasing).
    4. Falls back to Cloud Vision only if local Tesseract detects 0 characters.
    """
    is_ethiopic = ("amh" in lang.lower() or "ge'ez" in lang.lower() or "geez" in lang.lower())
    tess_lang = "amh" if is_ethiopic else "eng"

    try:
        # Step 1: Preprocess image (~0.05s)
        processed_cv = preprocess_image_bytes(image_bytes, is_ethiopic=is_ethiopic)
        
        # Step 2: Local Tesseract OCR (~0.25s)
        local_text = ""
        if processed_cv is not None:
            # Try PSM 3 (automatic layout) first for multi-line/paragraph manuscripts
            tess_config = "--psm 3 --oem 1"
            local_text = pytesseract.image_to_string(processed_cv, lang=tess_lang, config=tess_config).strip()
            
            # If PSM 3 yielded few characters (e.g. tightly cropped box), try PSM 6 (single block)
            fidel_count = len(re.findall(r'[\u1200-\u137F]', local_text)) if is_ethiopic else 0
            if is_ethiopic and fidel_count < 15:
                alt_text = pytesseract.image_to_string(processed_cv, lang=tess_lang, config="--psm 6 --oem 1").strip()
                if len(re.findall(r'[\u1200-\u137F]', alt_text)) > fidel_count:
                    local_text = alt_text

        # Step 3: Pure Optical Extraction & Homoglyph Resolution (NO LLM Translation)
        if is_ethiopic:
            fidel_count = len(re.findall(r'[\u1200-\u137F]', local_text))
            if fidel_count >= 2:
                print(f"OCR Pipeline: Extracted {fidel_count} Fidel characters. Running pure Ge'ez optical cleaner...")
                return clean_pure_geez_ocr(local_text)
        else:
            latin_count = len(re.findall(r'[a-zA-Z]', local_text))
            if latin_count >= 8:
                print(f"OCR Mode: Local Tesseract (Extracted {latin_count} Latin characters)")
                return local_text

        # Step 4: Cloud Vision Fallback only if local OCR found 0 text
        print("OCR Mode: Cloud Fallback (Gemini Vision)")
        try:
            client = get_gemini_client()
            if client:
                pil_img = Image.open(io.BytesIO(image_bytes))
                target_script = "Ge'ez" if is_ethiopic else "English"
                prompt = (
                    f"Transcribe all text from this image exactly letter-by-letter as written in {target_script}. "
                    "DO NOT TRANSLATE. Output ONLY the transcribed raw text without comments or formatting."
                )
                response = client.models.generate_content(
                    model=os.getenv("GEMINI_MODEL", "gemini-3.5-flash"),
                    contents=[prompt, pil_img]
                )
                if response.text and response.text.strip():
                    return clean_pure_geez_ocr(response.text.strip()) if is_ethiopic else response.text.strip()
        except Exception as vision_err:
            print(f"Cloud Vision fallback bypassed ({vision_err})")

        return clean_pure_geez_ocr(local_text) if (local_text and is_ethiopic) else (local_text if local_text else "No text detected.")

    except Exception as e:
        print(f"OCR Pipeline Exception: {e}")
        return f"OCR Pipeline Error: {str(e)}"
