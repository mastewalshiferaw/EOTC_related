from django.db import models
from django.utils import timezone


class TelegramUser(models.Model):
    """Tracks a Telegram chat's preferences and rate-limit state."""

    LANG_CHOICES = [
        ('Amharic', 'Amharic'),
        ('English', 'English'),
        ("Ge'ez", "Ge'ez"),
    ]

    chat_id = models.BigIntegerField(unique=True, db_index=True)
    username = models.CharField(max_length=255, blank=True, default='')
    first_name = models.CharField(max_length=255, blank=True, default='')
    target_lang = models.CharField(max_length=20, choices=LANG_CHOICES, default='Amharic')
    is_blocked = models.BooleanField(default=False)
    request_count_window = models.PositiveIntegerField(default=0)
    window_started_at = models.DateTimeField(null=True, blank=True)
    last_seen_at = models.DateTimeField(auto_now=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def reset_window_if_needed(self, window_seconds=3600):
        now = timezone.now()
        if not self.window_started_at or (now - self.window_started_at).total_seconds() >= window_seconds:
            self.window_started_at = now
            self.request_count_window = 0
            return True
        return False

    def can_make_request(self, limit=10, window_seconds=3600):
        self.reset_window_if_needed(window_seconds=window_seconds)
        return self.request_count_window < limit

    def record_request(self, window_seconds=3600):
        self.reset_window_if_needed(window_seconds=window_seconds)
        self.request_count_window += 1
        self.save(update_fields=['request_count_window', 'window_started_at', 'last_seen_at'])

    def __str__(self):
        label = self.username or self.first_name or str(self.chat_id)
        return f"TelegramUser({label})"


class BotRequest(models.Model):
    """Audit log for bot interactions. Never stores image bytes."""

    STATUS_CHOICES = [
        ('received', 'received'),
        ('ocr_empty', 'ocr_empty'),
        ('translated', 'translated'),
        ('saved', 'saved'),
        ('rate_limited', 'rate_limited'),
        ('error', 'error'),
        ('ignored', 'ignored'),
    ]

    user = models.ForeignKey(TelegramUser, on_delete=models.CASCADE, related_name='requests')
    telegram_update_id = models.BigIntegerField(null=True, blank=True, db_index=True)
    message_kind = models.CharField(max_length=32, blank=True, default='')
    source_lang = models.CharField(max_length=32, blank=True, default="Ge'ez")
    target_lang = models.CharField(max_length=32, blank=True, default='Amharic')
    telegram_file_id = models.CharField(max_length=255, blank=True, default='')
    ocr_text = models.TextField(blank=True, default='')
    translation_text = models.TextField(blank=True, default='')
    input_char_count = models.PositiveIntegerField(default=0)
    output_char_count = models.PositiveIntegerField(default=0)
    provider = models.CharField(max_length=32, blank=True, default='')
    status = models.CharField(max_length=32, choices=STATUS_CHOICES, default='received')
    error_message = models.TextField(blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"BotRequest({self.user_id}, {self.status}, {self.created_at:%Y-%m-%d %H:%M})"
