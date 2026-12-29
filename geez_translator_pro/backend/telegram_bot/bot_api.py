import hashlib
import hmac
import json
import logging
import time
from typing import Any
from urllib.parse import parse_qsl

import requests
from django.conf import settings

logger = logging.getLogger(__name__)

TELEGRAM_API_BASE = "https://api.telegram.org"
TELEGRAM_MESSAGE_LIMIT = 4096


class TelegramAPIError(RuntimeError):
    pass


def _token() -> str:
    token = getattr(settings, 'TELEGRAM_BOT_TOKEN', '') or ''
    if not token:
        raise TelegramAPIError('TELEGRAM_BOT_TOKEN is not configured')
    return token


def api_url(method: str) -> str:
    return f"{TELEGRAM_API_BASE}/bot{_token()}/{method}"


def call_api(method: str, payload: dict[str, Any] | None = None, files: dict[str, Any] | None = None, timeout: int = 30) -> dict[str, Any]:
    """Call Telegram Bot API and return the `result` payload."""
    response = requests.post(api_url(method), data=payload or {}, files=files, timeout=timeout)
    try:
        data = response.json()
    except ValueError as exc:
        raise TelegramAPIError(f"Telegram {method} returned non-JSON response: {response.status_code}") from exc

    if not response.ok or not data.get('ok'):
        description = data.get('description') or response.text[:300]
        raise TelegramAPIError(f"Telegram {method} failed: {description}")
    return data.get('result')


def send_message(chat_id: int | str, text: str, reply_markup: dict | None = None, parse_mode: str | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {
        'chat_id': chat_id,
        'text': text,
        'disable_web_page_preview': True,
    }
    if parse_mode:
        payload['parse_mode'] = parse_mode
    if reply_markup is not None:
        import json
        payload['reply_markup'] = json.dumps(reply_markup)
    return call_api('sendMessage', payload=payload)


def edit_message_text(chat_id: int | str, message_id: int, text: str, reply_markup: dict | None = None, parse_mode: str | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {
        'chat_id': chat_id,
        'message_id': message_id,
        'text': text,
        'disable_web_page_preview': True,
    }
    if parse_mode:
        payload['parse_mode'] = parse_mode
    if reply_markup is not None:
        import json
        payload['reply_markup'] = json.dumps(reply_markup)
    return call_api('editMessageText', payload=payload)


def answer_callback_query(callback_query_id: str, text: str = '', show_alert: bool = False) -> bool:
    payload = {
        'callback_query_id': callback_query_id,
        'text': text,
        'show_alert': show_alert,
    }
    return bool(call_api('answerCallbackQuery', payload=payload))


def delete_message(chat_id: int | str, message_id: int) -> bool:
    return bool(call_api('deleteMessage', payload={'chat_id': chat_id, 'message_id': message_id}))


def send_chat_action(chat_id: int | str, action: str = 'typing') -> bool:
    return bool(call_api('sendChatAction', payload={'chat_id': chat_id, 'action': action}))


def send_document(chat_id: int | str, filename: str, content: bytes, caption: str = '') -> dict[str, Any]:
    payload: dict[str, Any] = {'chat_id': chat_id}
    if caption:
        payload['caption'] = caption[:1024]
    files = {'document': (filename, content, 'text/plain; charset=utf-8')}
    return call_api('sendDocument', payload=payload, files=files, timeout=60)


def get_file(file_id: str) -> dict[str, Any]:
    return call_api('getFile', payload={'file_id': file_id})


def download_file(file_path: str, timeout: int = 60) -> bytes:
    url = f"{TELEGRAM_API_BASE}/file/bot{_token()}/{file_path.lstrip('/')}"
    response = requests.get(url, timeout=timeout)
    response.raise_for_status()
    return response.content


def set_webhook(url: str, secret_token: str = '', drop_pending_updates: bool = False) -> dict[str, Any]:
    payload: dict[str, Any] = {
        'url': url,
        'drop_pending_updates': str(drop_pending_updates).lower(),
        'allowed_updates': '["message","callback_query"]',
    }
    if secret_token:
        payload['secret_token'] = secret_token
    return call_api('setWebhook', payload=payload)


def delete_webhook(drop_pending_updates: bool = False) -> dict[str, Any]:
    return call_api('deleteWebhook', payload={'drop_pending_updates': str(drop_pending_updates).lower()})


def set_chat_menu_button(mini_app_url: str | None = None, text: str = 'Crop & Edit') -> dict[str, Any]:
    """Configure the bot's chat menu button to launch the Telegram Mini App (or reset to default)."""
    if mini_app_url:
        menu_button = {
            'type': 'web_app',
            'text': text[:64],
            'web_app': {'url': mini_app_url},
        }
    else:
        menu_button = {'type': 'default'}

    return call_api('setChatMenuButton', payload={'menu_button': json.dumps(menu_button)})


def verify_telegram_init_data(
    init_data: str,
    bot_token: str | None = None,
    max_age_seconds: int = 86400,
) -> dict[str, Any]:
    """Verify Telegram WebApp initData HMAC-SHA256 signature and return parsed payload."""
    if not init_data or not isinstance(init_data, str):
        raise ValueError('Missing Telegram initData')

    token = (bot_token if bot_token is not None else getattr(settings, 'TELEGRAM_BOT_TOKEN', '') or '').strip()
    if not token:
        raise ValueError('TELEGRAM_BOT_TOKEN is not configured')

    pairs = parse_qsl(init_data, keep_blank_values=True)
    data = dict(pairs)
    received_hash = data.pop('hash', None)
    if not received_hash:
        raise ValueError('Missing Telegram initData hash')

    data_check_string = '\n'.join(f'{k}={v}' for k, v in sorted(data.items()))
    secret_key = hmac.new(b'WebAppData', token.encode('utf-8'), hashlib.sha256).digest()
    expected_hash = hmac.new(secret_key, data_check_string.encode('utf-8'), hashlib.sha256).hexdigest()

    if not hmac.compare_digest(expected_hash, received_hash):
        raise ValueError('Invalid Telegram initData signature')

    if max_age_seconds > 0 and 'auth_date' in data:
        try:
            auth_date = int(data['auth_date'])
        except (TypeError, ValueError) as exc:
            raise ValueError('Invalid auth_date in Telegram initData') from exc
        if int(time.time()) - auth_date > max_age_seconds:
            raise ValueError('Telegram initData expired')

    user: dict[str, Any] = {}
    if 'user' in data:
        try:
            parsed_user = json.loads(data['user'])
            if isinstance(parsed_user, dict):
                user = parsed_user
        except ValueError as exc:
            raise ValueError('Invalid user JSON in Telegram initData') from exc

    return {'user': user, 'data': data}


def get_updates(offset: int | None = None, timeout: int = 25) -> list[dict[str, Any]]:
    payload: dict[str, Any] = {'timeout': timeout, 'allowed_updates': '["message","callback_query"]'}
    if offset is not None:
        payload['offset'] = offset
    result = call_api('getUpdates', payload=payload, timeout=timeout + 10)
    return result if isinstance(result, list) else []


def chunk_text(text: str, limit: int = TELEGRAM_MESSAGE_LIMIT) -> list[str]:
    """Split text into Telegram-safe chunks, preferring line boundaries."""
    if not text:
        return ['']
    if len(text) <= limit:
        return [text]

    chunks: list[str] = []
    remaining = text
    while remaining:
        if len(remaining) <= limit:
            chunks.append(remaining)
            break
        # Prefer splitting at a newline, then a space.
        split_at = remaining.rfind('\n', 0, limit)
        if split_at < limit // 2:
            split_at = remaining.rfind(' ', 0, limit)
        if split_at < limit // 2:
            split_at = limit
        chunks.append(remaining[:split_at].rstrip())
        remaining = remaining[split_at:].lstrip('\n')
    return [c for c in chunks if c] or ['']
