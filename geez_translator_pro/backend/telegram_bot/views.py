import json
import logging
import threading

from django.conf import settings
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from .pipeline import process_update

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
