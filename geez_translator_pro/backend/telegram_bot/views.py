import json
import logging
import threading

from django.conf import settings
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from .bot_api import verify_telegram_init_data
from .pipeline import get_or_create_user, is_chat_allowed, process_update, save_mini_app_submission

logger = logging.getLogger(__name__)


class TelegramWebhookView(APIView):
    """
    Telegram webhook endpoint.
    - Validates the secret token (when configured).
    - Returns 200 quickly so Telegram doesn't retry.
    - Processes the update in a background thread.
    """

    authentication_classes = []
    permission_classes = []

    def post(self, request):
        expected_secret = (getattr(settings, 'TELEGRAM_WEBHOOK_SECRET', '') or '').strip()
        if expected_secret:
            provided = request.headers.get('X-Telegram-Bot-Api-Secret-Token', '')
            if provided != expected_secret:
                return Response({'ok': False, 'error': 'invalid secret'}, status=status.HTTP_403_FORBIDDEN)

        try:
            update = request.data if isinstance(request.data, dict) else json.loads(request.body.decode('utf-8'))
        except Exception:
            return Response({'ok': False, 'error': 'invalid payload'}, status=status.HTTP_400_BAD_REQUEST)

        # Process asynchronously so we respond to Telegram within its timeout.
        thread = threading.Thread(target=_safe_process_update, args=(update,), daemon=True)
        thread.start()

        return Response({'ok': True}, status=status.HTTP_200_OK)

    def get(self, request):
        # Convenience for humans checking the endpoint.
        return Response({'ok': True, 'service': 'telegram-webhook'}, status=status.HTTP_200_OK)


def _safe_process_update(update: dict) -> None:
    try:
        process_update(update)
    except Exception:
        logger.exception("Unhandled error while processing Telegram update")


class TelegramMiniAppSubmitView(APIView):
    """
    Endpoint called by the Telegram Mini App (/tg) to send a reviewed translation
    back to the user's Telegram chat and/or save it to the workspace.
    Authenticated via Telegram WebApp `initData` HMAC-SHA256 verification.
    """

    authentication_classes = []
    permission_classes = []

    def post(self, request):
        data = request.data if isinstance(request.data, dict) else {}
        init_data = (data.get('initData') or '').strip()
        try:
            verified = verify_telegram_init_data(init_data)
        except ValueError as exc:
            return Response({'ok': False, 'error': str(exc)}, status=status.HTTP_403_FORBIDDEN)

        tg_user = verified.get('user') or {}
        chat_id = tg_user.get('id')
        if not chat_id:
            return Response({'ok': False, 'error': 'Missing Telegram user id'}, status=status.HTTP_400_BAD_REQUEST)
        if not is_chat_allowed(chat_id):
            return Response({'ok': False, 'error': 'Chat is not allowed'}, status=status.HTTP_403_FORBIDDEN)

        user = get_or_create_user({'chat': {'id': chat_id}, 'from': tg_user})
        if user.is_blocked:
            return Response({'ok': False, 'error': 'User is blocked'}, status=status.HTTP_403_FORBIDDEN)

        source_text = (data.get('source_text') or '').strip()
        translation = (data.get('translation') or '').strip()
        source_lang = (data.get('source_lang') or "Ge'ez").strip()
        target_lang = (data.get('target_lang') or user.target_lang or 'Amharic').strip()
        action = (data.get('action') or 'send').strip().lower()

        if not source_text or not translation:
            return Response(
                {'ok': False, 'error': 'Both source_text and translation are required'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if action not in ('send', 'save', 'both'):
            return Response(
                {'ok': False, 'error': 'Invalid action; expected send, save, or both'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        result = save_mini_app_submission(
            user=user,
            source_lang=source_lang,
            target_lang=target_lang,
            source_text=source_text,
            translation=translation,
            action=action,
        )
        return Response({'ok': True, **result}, status=status.HTTP_200_OK)
