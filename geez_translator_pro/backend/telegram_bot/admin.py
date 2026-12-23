from django.contrib import admin

from .models import BotRequest, TelegramUser


@admin.register(TelegramUser)
class TelegramUserAdmin(admin.ModelAdmin):
    list_display = ('chat_id', 'username', 'first_name', 'target_lang', 'is_blocked', 'request_count_window', 'last_seen_at')
    list_filter = ('target_lang', 'is_blocked')
    search_fields = ('chat_id', 'username', 'first_name')


@admin.register(BotRequest)
class BotRequestAdmin(admin.ModelAdmin):
    list_display = ('id', 'user', 'status', 'message_kind', 'target_lang', 'provider', 'input_char_count', 'output_char_count', 'created_at')
    list_filter = ('status', 'target_lang', 'provider')
    search_fields = ('user__username', 'user__chat_id', 'error_message')
    readonly_fields = ('created_at',)