from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from telegram_bot.bot_api import delete_webhook, set_chat_menu_button, set_webhook


class Command(BaseCommand):
    help = "Register or remove the Telegram webhook for this deployment."

    def add_arguments(self, parser):
        parser.add_argument('--url', help='Public HTTPS webhook URL, e.g. https://example.com/api/telegram/webhook/')
        parser.add_argument('--mini-app-url', help='Public HTTPS Mini App URL, e.g. https://example.com/tg (defaults to TELEGRAM_MINI_APP_URL)')
        parser.add_argument('--delete', action='store_true', help='Delete the current webhook instead of setting one')
        parser.add_argument('--drop-pending-updates', action='store_true', help='Drop pending updates when setting/deleting webhook')

    def handle(self, *args, **options):
        if options['delete']:
            result = delete_webhook(drop_pending_updates=options['drop_pending_updates'])
            self.stdout.write(self.style.SUCCESS(f"Webhook deleted: {result}"))
            return

        url = (options.get('url') or '').strip()
        if not url:
            raise CommandError('Provide --url https://<your-host>/api/telegram/webhook/')

        if not url.startswith('https://'):
            raise CommandError('Telegram webhook URL must start with https://')

        secret = (getattr(settings, 'TELEGRAM_WEBHOOK_SECRET', '') or '').strip()
        result = set_webhook(url=url, secret_token=secret, drop_pending_updates=options['drop_pending_updates'])
        self.stdout.write(self.style.SUCCESS(f"Webhook set: {result}"))
        if not secret:
            self.stdout.write(self.style.WARNING('TELEGRAM_WEBHOOK_SECRET is empty; webhook requests will not be verified.'))

        mini_app_url = (options.get('mini_app_url') or getattr(settings, 'TELEGRAM_MINI_APP_URL', '') or '').strip()
        if mini_app_url:
            if not mini_app_url.startswith('https://'):
                raise CommandError('Mini App URL must start with https://')
            menu_res = set_chat_menu_button(mini_app_url=mini_app_url)
            self.stdout.write(self.style.SUCCESS(f"Chat menu button set to Mini App ({mini_app_url}): {menu_res}"))