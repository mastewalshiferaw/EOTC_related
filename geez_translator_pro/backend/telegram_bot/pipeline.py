import json
import logging
import os
import threading
import time
from io import BytesIO

from django.conf import settings
from django.core.files.base import ContentFile
from django.utils import timezone

from translator.canonical import find_canonical_match
from translator.models import GezDocument
from translator.services import perform_hybrid_ocr
from translator.translation_service import translate_flexible

from .bot_api import (
    TELEGRAM_MESSAGE_LIMIT,
    answer_callback_query,
    chunk_text,
    delete_message,
    download_file,
    edit_message_text,
    get_file,
    send_chat_action,
    send_document,
    send_message,
)
from .models import BotRequest, TelegramUser

logger = logging.getLogger(__name__)

SUPPORTED_TARGET_LANGS = ['Amharic', 'English', "Ge'ez"]
MIN_OCR_CHARS = 5
MAX_FILE_BYTES = 10 * 1024 * 1024  # 10 MB guardrail


def _rate_limit() -> int:
    return int(getattr(settings, 'TELEGRAM_RATE_LIMIT_PER_HOUR', 10) or 10)


def _window_seconds() -> int:
    return int(getattr(settings, 'TELEGRAM_RATE_LIMIT_WINDOW_SECONDS', 3600) or 3600)


def _allowed_chat_ids() -> set[str]:
    raw = (getattr(settings, 'TELEGRAM_ALLOWED_CHAT_IDS', '') or '').strip()
    if not raw:
        return set()
    return {part.strip() for part in raw.split(',') if part.strip()}


def is_chat_allowed(chat_id: int | str) -> bool:
    allowed = _allowed_chat_ids()
    if not allowed:
        return True
    return str(chat_id) in allowed


def get_or_create_user(message: dict) -> TelegramUser:
    chat = message.get('chat', {})
    from_user = message.get('from', {}) or {}
    chat_id = chat.get('id')
    user, _ = TelegramUser.objects.get_or_create(
        chat_id=chat_id,
        defaults={
            'username': (from_user.get('username') or '')[:255],
            'first_name': (from_user.get('first_name') or '')[:255],
        },
    )
    # Keep profile fresh (lightweight).
    changed = False
    username = (from_user.get('username') or '')[:255]
    first_name = (from_user.get('first_name') or '')[:255]
    if username and user.username != username:
        user.username = username
        changed = True
    if first_name and user.first_name != first_name:
        user.first_name = first_name
        changed = True
    if changed:
        user.save(update_fields=['username', 'first_name', 'last_seen_at'])
    return user


def _mini_app_url() -> str:
    return (getattr(settings, 'TELEGRAM_MINI_APP_URL', '') or '').strip()


def _lang_keyboard(selected: str | None = None) -> dict:
    buttons = []
    for lang in SUPPORTED_TARGET_LANGS:
        label = f"✓ {lang}" if lang == selected else lang
        buttons.append({'text': label, 'callback_data': f'lang:{lang}'})
    rows = [buttons]
    mini_app_url = _mini_app_url()
    if mini_app_url:
        rows.append([{'text': 'Crop & Edit Mini App', 'web_app': {'url': mini_app_url}}])
    return {'inline_keyboard': rows}


def _result_keyboard(request_id: int, current_target: str) -> dict:
    other_langs = [lang for lang in SUPPORTED_TARGET_LANGS if lang != current_target]
    rows = [[{'text': f'To {lang}', 'callback_data': f'trans:{request_id}:{lang}'} for lang in other_langs]]
    rows.append([
        {'text': 'Save to workspace', 'callback_data': f'save:{request_id}'},
    ])
    return {'inline_keyboard': rows}


def _help_text() -> str:
    return (
        "አስተርእየ ቃል — Ge'ez Translator Bot\n\n"
        "Send Ge'ez text directly, OR a clear, tightly cropped photo of a Ge'ez manuscript line/column.\n\n"
        "What I do:\n"
        "1. Read Ge'ez text (typed text or OCR from a photo)\n"
        "2. Translate it to your chosen language\n"
        "3. Let you save the result to your workspace\n\n"
        "Commands:\n"
        "/start - show this message\n"
        "/app - open the Crop & Edit Mini App\n"
        "/lang - choose target language (Amharic/English/Ge'ez)\n"
        "/help - usage & privacy\n\n"
        "Tips: crop close to the text, avoid shadows, and send one column at a time for best OCR.\n\n"
        "Privacy: images are processed to extract text and are not logged. "
        "Images are only stored if you tap 'Save to workspace'."
    )


def handle_start(chat_id: int | str, user: TelegramUser) -> None:
    send_message(chat_id, _help_text(), reply_markup=_lang_keyboard(user.target_lang))


def handle_help(chat_id: int | str, user: TelegramUser) -> None:
    send_message(chat_id, _help_text(), reply_markup=_lang_keyboard(user.target_lang))


def handle_lang(chat_id: int | str, user: TelegramUser) -> None:
    send_message(
        chat_id,
        f"Choose target language (current: {user.target_lang}):",
        reply_markup=_lang_keyboard(user.target_lang),
    )


def handle_app(chat_id: int | str) -> None:
    mini_app_url = _mini_app_url()
    if not mini_app_url:
        send_message(
            chat_id,
            "The Crop & Edit Mini App is not configured yet (TELEGRAM_MINI_APP_URL is empty).",
        )
        return
    send_message(
        chat_id,
        "Open the Mini App to crop your manuscript photo, review & edit the extracted Ge'ez text, and translate:",
        reply_markup={'inline_keyboard': [[{'text': 'Open Crop & Edit Mini App', 'web_app': {'url': mini_app_url}}]]},
    )


def _set_language(user: TelegramUser, lang: str) -> str:
    if lang not in SUPPORTED_TARGET_LANGS:
        return f"Unsupported language: {lang}"
    user.target_lang = lang
    user.save(update_fields=['target_lang', 'last_seen_at'])
    return f"Target language set to {lang}."


def _pick_largest_photo(photos: list[dict]) -> dict | None:
    if not photos:
        return None
    # Telegram gives multiple sizes; last is usually largest, but be explicit.
    return max(photos, key=lambda p: (p.get('file_size') or 0, p.get('width') or 0))


def _download_telegram_photo(file_id: str) -> bytes:
    file_info = get_file(file_id)
    file_path = file_info.get('file_path')
    if not file_path:
        raise ValueError('Telegram did not return a file_path for this photo')
    file_size = file_info.get('file_size') or 0
    if file_size and file_size > MAX_FILE_BYTES:
        raise ValueError('Image is too large. Please send a smaller/cropped image (max 10 MB).')
    content = download_file(file_path)
    if len(content) > MAX_FILE_BYTES:
        raise ValueError('Image is too large. Please send a smaller/cropped image (max 10 MB).')
    return content


def _format_translation_reply(ocr_text: str, translation: str, target_lang: str) -> str:
    header = "Ge'ez (OCR):\n"
    mid = f"\n\n{target_lang} translation:\n"
    return f"{header}{ocr_text}{mid}{translation}"


def _send_long_reply(chat_id: int | str, text: str, reply_markup: dict | None = None) -> None:
    chunks = chunk_text(text, limit=TELEGRAM_MESSAGE_LIMIT)
    for i, chunk in enumerate(chunks):
        # Only attach buttons to the last chunk.
        markup = reply_markup if i == len(chunks) - 1 else None
        send_message(chat_id, chunk, reply_markup=markup)


def _start_typing_ticker(chat_id: int | str, stop_event: threading.Event, interval: float = 4.0) -> threading.Thread:
    """Keep Telegram 'typing...' indicator alive until stop_event is set."""
    def _run():
        while not stop_event.is_set():
            try:
                send_chat_action(chat_id, 'typing')
            except Exception:
                # Never let background ticker break the flow/tests.
                return
            # Sleep in short increments so the thread exits promptly when stopped.
            for _ in range(max(1, int(interval * 10))):
                if stop_event.is_set():
                    return
                time.sleep(0.1)

    thread = threading.Thread(target=_run, daemon=True)
    thread.start()
    return thread


def _safe_delete_message(chat_id: int | str, message_id: int | None) -> None:
    if not message_id:
        return
    try:
        delete_message(chat_id, message_id)
    except Exception:
        pass


def _provider_for(source_text: str, target_lang: str) -> str:
    """Record canonical provenance when the reply came from an approved passage."""
    if find_canonical_match(source_text, "Ge'ez", target_lang):
        return 'canonical'
    return os.getenv('LLM_PROVIDER', 'gemini')


def process_photo_message(message: dict, user: TelegramUser) -> None:
    chat_id = message['chat']['id']
    photos = message.get('photo') or []
    photo = _pick_largest_photo(photos)
    if not photo:
        send_message(chat_id, "I couldn't read that photo. Please send an image.")
        return

    # Rate limit
    if not user.can_make_request(limit=_rate_limit(), window_seconds=_window_seconds()):
        BotRequest.objects.create(
            user=user,
            telegram_update_id=message.get('message_id'),
            message_kind='photo',
            target_lang=user.target_lang,
            status='rate_limited',
        )
        send_message(chat_id, "Rate limit reached. Please try again later (limit resets hourly).")
        return

    req = BotRequest.objects.create(
        user=user,
        telegram_update_id=message.get('message_id'),
        message_kind='photo',
        source_lang="Ge'ez",
        target_lang=user.target_lang,
        telegram_file_id=photo.get('file_id', ''),
        status='received',
    )

    status_message_id = None
    stop_typing = threading.Event()
    try:
        try:
            status_msg = send_message(chat_id, "⏳ Got your photo. Reading Ge'ez text...")
            status_message_id = (status_msg or {}).get('message_id')
        except Exception:
            status_message_id = None

        _start_typing_ticker(chat_id, stop_typing)
        image_bytes = _download_telegram_photo(photo['file_id'])

        # OCR (deterministic pipeline, no LLM inside OCR by default auto_clean uses existing behavior)
        ocr_text = perform_hybrid_ocr(image_bytes, lang="Ge'ez", auto_clean=True) or ''
        ocr_text = ocr_text.strip()
        req.input_char_count = len(ocr_text)
        req.ocr_text = ocr_text

        if ocr_text.startswith('OCR Pipeline Error:') or ocr_text.startswith('OCR error:'):
            stop_typing.set()
            req.status = 'error'
            req.error_message = ocr_text[:1000]
            req.save(update_fields=['input_char_count', 'ocr_text', 'status', 'error_message'])
            _safe_delete_message(chat_id, status_message_id)
            send_message(
                chat_id,
                "OCR failed on the server (Tesseract language/config issue). Please contact the admin.\n\n"
                "Admin hint: install Amharic tessdata (amh.traineddata) and make sure Tesseract can find it.",
            )
            return

        if len(ocr_text) < MIN_OCR_CHARS:
            stop_typing.set()
            req.status = 'ocr_empty'
            req.save(update_fields=['input_char_count', 'ocr_text', 'status'])
            user.record_request(window_seconds=_window_seconds())
            _safe_delete_message(chat_id, status_message_id)
            send_message(
                chat_id,
                "No readable Ge'ez text detected. Please send a closer, well-lit crop of the text (one column/section).",
                reply_markup=_lang_keyboard(user.target_lang),
            )
            return

        if status_message_id:
            try:
                edit_message_text(chat_id, status_message_id, "⏳ Text found. Translating, please wait...")
            except Exception:
                pass

        translation = translate_flexible(ocr_text, "Ge'ez", user.target_lang) or ''
        translation = translation.strip()

        req.translation_text = translation
        req.output_char_count = len(translation)
        req.status = 'translated'
        req.provider = _provider_for(ocr_text, user.target_lang)
        req.save(update_fields=['input_char_count', 'ocr_text', 'translation_text', 'output_char_count', 'status', 'provider'])
        user.record_request(window_seconds=_window_seconds())

        stop_typing.set()
        _safe_delete_message(chat_id, status_message_id)

        reply = _format_translation_reply(ocr_text, translation, user.target_lang)
        # If very long, also send as document for convenience.
        if len(reply) > TELEGRAM_MESSAGE_LIMIT * 2:
            _send_long_reply(chat_id, reply[:TELEGRAM_MESSAGE_LIMIT * 2], reply_markup=_result_keyboard(req.id, user.target_lang))
            doc = f"Ge'ez (OCR):\n{ocr_text}\n\n{user.target_lang} translation:\n{translation}\n".encode('utf-8')
            send_document(chat_id, f"translation_{req.id}.txt", doc, caption="Full text")
        else:
            _send_long_reply(chat_id, reply, reply_markup=_result_keyboard(req.id, user.target_lang))

    except Exception as exc:
        stop_typing.set()
        _safe_delete_message(chat_id, status_message_id)
        logger.exception("Telegram photo processing failed")
        req.status = 'error'
        req.error_message = str(exc)[:1000]
        req.save(update_fields=['status', 'error_message'])
        send_message(chat_id, f"Sorry, I couldn't process that image. ({str(exc)[:200]})")


def process_text_message(message: dict, user: TelegramUser) -> None:
    """Translate text typed/sent directly in Telegram (source defaults to Ge'ez)."""
    chat_id = message['chat']['id']
    source_text = (message.get('text') or '').strip()

    if not source_text:
        return

    if not user.can_make_request(limit=_rate_limit(), window_seconds=_window_seconds()):
        BotRequest.objects.create(
            user=user,
            telegram_update_id=message.get('message_id'),
            message_kind='text',
            source_lang="Ge'ez",
            target_lang=user.target_lang,
            input_char_count=len(source_text),
            status='rate_limited',
        )
        send_message(chat_id, "Rate limit reached. Please try again later (limit resets hourly).")
        return

    req = BotRequest.objects.create(
        user=user,
        telegram_update_id=message.get('message_id'),
        message_kind='text',
        source_lang="Ge'ez",
        target_lang=user.target_lang,
        ocr_text=source_text,
        input_char_count=len(source_text),
        status='received',
    )

    status_message_id = None
    stop_typing = threading.Event()
    try:
        try:
            status_msg = send_message(chat_id, f"⏳ Translating to {user.target_lang}, please wait...")
            status_message_id = (status_msg or {}).get('message_id')
        except Exception:
            status_message_id = None

        _start_typing_ticker(chat_id, stop_typing)
        translation = translate_flexible(source_text, "Ge'ez", user.target_lang) or ''
        translation = translation.strip()

        req.translation_text = translation
        req.output_char_count = len(translation)
        req.status = 'translated'
        req.provider = _provider_for(source_text, user.target_lang)
        req.save(update_fields=['translation_text', 'output_char_count', 'status', 'provider'])
        user.record_request(window_seconds=_window_seconds())

        stop_typing.set()
        _safe_delete_message(chat_id, status_message_id)

        reply = f"Ge'ez (sent text):\n{source_text}\n\n{user.target_lang} translation:\n{translation}"
        _send_long_reply(chat_id, reply, reply_markup=_result_keyboard(req.id, user.target_lang))

    except Exception as exc:
        stop_typing.set()
        _safe_delete_message(chat_id, status_message_id)
        logger.exception("Telegram text translation failed")
        req.status = 'error'
        req.error_message = str(exc)[:1000]
        req.save(update_fields=['status', 'error_message'])
        send_message(chat_id, f"Sorry, I couldn't translate that text. ({str(exc)[:200]})")


def process_callback_query(callback_query: dict) -> None:
    callback_id = callback_query.get('id')
    from_user = callback_query.get('from', {}) or {}
    message = callback_query.get('message', {}) or {}
    chat = message.get('chat', {}) or {}
    chat_id = chat.get('id')
    data = (callback_query.get('data') or '').strip()

    # Build a minimal message-like object for user lookup.
    user = get_or_create_user({'chat': chat, 'from': from_user})
    if not is_chat_allowed(chat_id):
        answer_callback_query(callback_id, "Not authorized.", show_alert=True)
        return

    try:
        if data.startswith('lang:'):
            lang = data.split(':', 1)[1]
            msg = _set_language(user, lang)
            answer_callback_query(callback_id, msg)
            # Update the keyboard to reflect selection when possible.
            try:
                if message.get('message_id'):
                    edit_message_text(chat_id, message['message_id'], f"Target language: {user.target_lang}", reply_markup=_lang_keyboard(user.target_lang))
            except Exception:
                pass
            return

        if data.startswith('trans:'):
            _, req_id_str, target_lang = data.split(':', 2)
            req_id = int(req_id_str)
            if target_lang not in SUPPORTED_TARGET_LANGS:
                answer_callback_query(callback_id, "Unsupported language.", show_alert=True)
                return
            original = BotRequest.objects.filter(id=req_id, user=user).first()
            if not original or not original.ocr_text.strip():
                answer_callback_query(callback_id, "Original text not found.", show_alert=True)
                return
            answer_callback_query(callback_id, f"Translating to {target_lang}...")
            status_message_id = None
            stop_typing = threading.Event()
            try:
                status_msg = send_message(chat_id, f"⏳ Translating to {target_lang}, please wait...")
                status_message_id = (status_msg or {}).get('message_id')
            except Exception:
                status_message_id = None
            _start_typing_ticker(chat_id, stop_typing)
            try:
                translation = translate_flexible(original.ocr_text, "Ge'ez", target_lang).strip()
            finally:
                stop_typing.set()
                _safe_delete_message(chat_id, status_message_id)

            new_req = BotRequest.objects.create(
                user=user,
                message_kind='callback_retranslate',
                source_lang="Ge'ez",
                target_lang=target_lang,
                telegram_file_id=original.telegram_file_id,
                ocr_text=original.ocr_text,
                translation_text=translation,
                input_char_count=len(original.ocr_text),
                output_char_count=len(translation),
                provider=_provider_for(original.ocr_text, target_lang),
                status='translated',
            )
            reply = _format_translation_reply(original.ocr_text, translation, target_lang)
            _send_long_reply(chat_id, reply, reply_markup=_result_keyboard(new_req.id, target_lang))
            return

        if data.startswith('save:'):
            req_id = int(data.split(':', 1)[1])
            original = BotRequest.objects.filter(id=req_id, user=user).first()
            if not original or not original.ocr_text.strip():
                answer_callback_query(callback_id, "Nothing to save.", show_alert=True)
                return
            answer_callback_query(callback_id, "Saving to workspace...")
            title = f"Telegram OCR {timezone.now().strftime('%Y-%m-%d %H:%M')}"
            doc = GezDocument(title=title, extracted_geez_text=original.ocr_text, translated_text=original.translation_text)

            # Best-effort: attach the original image if we can download it now.
            if original.telegram_file_id:
                try:
                    image_bytes = _download_telegram_photo(original.telegram_file_id)
                    doc.file.save(f"telegram_{original.id}.jpg", ContentFile(image_bytes), save=False)
                except Exception:
                    # Image attachment is optional; text save still succeeds.
                    logger.warning("Could not re-download Telegram image for save; saving text only")

            # GezDocument.file is required by model; if we couldn't download, store a tiny placeholder text file.
            if not doc.file:
                doc.file.save(f"telegram_{original.id}.txt", ContentFile(original.ocr_text.encode('utf-8')), save=False)

            doc.save()
            original.status = 'saved'
            original.save(update_fields=['status'])
            send_message(chat_id, f"Saved to workspace as document #{doc.id}: {doc.title}")
            return

        answer_callback_query(callback_id, "Unknown action.")
    except Exception as exc:
        logger.exception("Telegram callback handling failed")
        try:
            answer_callback_query(callback_id, "Action failed.", show_alert=True)
        except Exception:
            pass
        send_message(chat_id, f"Sorry, that action failed. ({str(exc)[:200]})")


def process_update(update: dict) -> None:
    """Route a single Telegram update. Safe to call from webhook or polling."""
    callback_query = update.get('callback_query')
    if callback_query:
        # Ignore unauthorized chats early.
        chat = ((callback_query.get('message') or {}).get('chat') or {})
        if chat and not is_chat_allowed(chat.get('id')):
            return
        process_callback_query(callback_query)
        return

    message = update.get('message') or update.get('edited_message')
    if not message:
        return

    chat = message.get('chat', {}) or {}
    chat_id = chat.get('id')
    if chat_id is None or not is_chat_allowed(chat_id):
        return

    # MVP: private chats only; skip group/channel noise.
    chat_type = chat.get('type')
    if chat_type and chat_type != 'private':
        return

    user = get_or_create_user(message)
    if user.is_blocked:
        return

    text = (message.get('text') or '').strip()

    if text.startswith('/start'):
        handle_start(chat_id, user)
        return
    if text.startswith('/help'):
        handle_help(chat_id, user)
        return
    if text.startswith('/lang'):
        handle_lang(chat_id, user)
        return
    if text.startswith('/app'):
        handle_app(chat_id)
        return

    if message.get('web_app_data'):
        process_web_app_data(message, user)
        return

    if message.get('photo'):
        process_photo_message(message, user)
        return

    # Handle image documents (common when users send as file)
    doc = message.get('document') or {}
    mime = (doc.get('mime_type') or '').lower()
    if mime.startswith('image/'):
        # Normalize to photo-like structure for reuse.
        fake_photo = [{'file_id': doc.get('file_id'), 'file_size': doc.get('file_size') or 0, 'width': 0}]
        message = dict(message)
        message['photo'] = fake_photo
        process_photo_message(message, user)
        return

    if text.startswith('/'):
        send_message(
            chat_id,
            "Unknown command. Send Ge'ez text or a photo to translate, or /help for tips.",
            reply_markup=_lang_keyboard(user.target_lang),
        )
        return

    if text:
        process_text_message(message, user)
        return
    # Ignore other message types silently.


def save_mini_app_submission(
    user: TelegramUser,
    source_lang: str,
    target_lang: str,
    source_text: str,
    translation: str,
    action: str = 'send',
) -> dict:
    """Persist a Mini App translation and optionally send it to chat and/or save to workspace."""
    req = BotRequest.objects.create(
        user=user,
        message_kind='mini_app',
        source_lang=source_lang,
        target_lang=target_lang,
        ocr_text=source_text,
        translation_text=translation,
        input_char_count=len(source_text),
        output_char_count=len(translation),
        provider=_provider_for(source_text, target_lang),
        status='translated',
    )

    doc_id = None
    if action in ('save', 'both'):
        title = f"Telegram Mini App {timezone.now().strftime('%Y-%m-%d %H:%M')}"
        doc = GezDocument(
            title=title,
            extracted_geez_text=source_text,
            translated_text=translation,
        )
        doc.file.save(
            f"telegram_miniapp_{req.id}.txt",
            ContentFile(source_text.encode('utf-8')),
            save=False,
        )
        doc.save()
        doc_id = doc.id
        req.status = 'saved'
        req.save(update_fields=['status'])

    sent_to_chat = False
    if action in ('send', 'both'):
        reply = _format_translation_reply(source_text, translation, target_lang)
        _send_long_reply(user.chat_id, reply, reply_markup=_result_keyboard(req.id, target_lang))
        sent_to_chat = True

    return {
        'request_id': req.id,
        'document_id': doc_id,
        'sent_to_chat': sent_to_chat,
    }


def process_web_app_data(message: dict, user: TelegramUser) -> None:
    """Handle Telegram Reply-Keyboard web_app_data payloads."""
    raw_data = ((message.get('web_app_data') or {}).get('data') or '').strip()
    if not raw_data:
        return
    try:
        payload = json.loads(raw_data)
    except ValueError:
        send_message(user.chat_id, "Could not parse Mini App payload.")
        return

    source_text = (payload.get('source_text') or '').strip()
    translation = (payload.get('translation') or '').strip()
    source_lang = (payload.get('source_lang') or "Ge'ez").strip()
    target_lang = (payload.get('target_lang') or user.target_lang or 'Amharic').strip()
    if not source_text or not translation:
        send_message(user.chat_id, "Mini App payload was missing text or translation.")
        return

    save_mini_app_submission(
        user=user,
        source_lang=source_lang,
        target_lang=target_lang,
        source_text=source_text,
        translation=translation,
        action='send',
    )
