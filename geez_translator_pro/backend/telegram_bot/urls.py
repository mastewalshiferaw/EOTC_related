from django.urls import path

from .views import TelegramMiniAppSubmitView, TelegramWebhookView

urlpatterns = [
    path('telegram/webhook/', TelegramWebhookView.as_view(), name='telegram-webhook'),
    path('telegram/mini-app/submit/', TelegramMiniAppSubmitView.as_view(), name='telegram-mini-app-submit'),
]
