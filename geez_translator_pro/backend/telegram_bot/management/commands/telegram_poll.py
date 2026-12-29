import time

from django.conf import settings
from django.core.management.base import BaseCommand

from telegram_bot.bot_api import delete_webhook, get_updates, set_chat_menu_button
from telegram_bot.pipeline import process_update


class Command(BaseCommand):
    help = "Run the Telegram bot in long-polling mode (local development)."

    def add_arguments(self, parser):
        parser.add_argument('--timeout', type=int, default=25, help='Long-poll timeout seconds (default: 25)')
        parser.add_argument('--once', action='store_true', help='Fetch and process one batch then exit')

    def handle(self, *args, **options):
        timeout = options['timeout']
        once = options['once']

        # Polling and webhook cannot be active at the same time.
        try:
            delete_webhook(drop_pending_updates=False)
            self.stdout.write(self.style.WARNING('Webhook deleted (polling mode requires no webhook).'))
        except Exception as exc:
            self.stdout.write(self.style.WARNING(f'Could not delete webhook (continuing): {exc}'))

        mini_app_url = (getattr(settings, 'TELEGRAM_MINI_APP_URL', '') or '').strip()
        if mini_app_url.startswith('https://'):
            try:
                set_chat_menu_button(mini_app_url=mini_app_url)
                self.stdout.write(self.style.SUCCESS(f'Chat menu button set to Mini App ({mini_app_url}).'))
            except Exception as exc:
                self.stdout.write(self.style.WARNING(f'Could not set chat menu button (continuing): {exc}'))

        self.stdout.write(self.style.SUCCESS('Telegram polling started. Press Ctrl+C to stop.'))
        offset = None

        while True:
            try:
                updates = get_updates(offset=offset, timeout=timeout)
                for update in updates:
                    offset = update.get('update_id', offset) + 1
                    self.stdout.write(f"Processing update {update.get('update_id')}")
                    try:
                        process_update(update)
                    except Exception as exc:
                        # process_update should already be safe, but never kill the loop.
                        self.stderr.write(self.style.ERROR(f"Update {update.get('update_id')} failed: {exc}"))
            except KeyboardInterrupt:
                self.stdout.write(self.style.WARNING('Polling stopped.'))
                break
            except Exception as exc:
                self.stderr.write(self.style.ERROR(f"Polling error: {exc}"))
                time.sleep(2)

            if once:
                break