import json
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.core.files.uploadedfile import SimpleUploadedFile

from translator.models import GezDocument

from .bot_api import chunk_text
from .models import BotRequest, TelegramUser
from .pipeline import process_update


def _photo_update(chat_id=1001, update_id=1, file_id='photo-file-1', text=None):
    msg = {
        'message_id': 10,
        'from': {'id': chat_id, 'is_bot': False, 'first_name': 'Test', 'username': 'tester'},
        'chat': {'id': chat_id, 'type': 'private', 'first_name': 'Test', 'username': 'tester'},
        'photo': [
            {'file_id': 'small', 'file_size': 100, 'width': 90, 'height': 90},
            {'file_id': file_id, 'file_size': 1000, 'width': 800, 'height': 800},
        ],
    }
    if text:
        msg['text'] = text
    return {'update_id': update_id, 'message': msg}


def _text_update(chat_id=1001, update_id=1, text='/start'):
    return {
        'update_id': update_id,
        'message': {
            'message_id': 11,
            'from': {'id': chat_id, 'is_bot': False, 'first_name': 'Test', 'username': 'tester'},
            'chat': {'id': chat_id, 'type': 'private', 'first_name': 'Test', 'username': 'tester'},
            'text': text,
        },
    }


def _callback_update(chat_id=1001, update_id=2, data='lang:Amharic', message_id=99):
    return {
        'update_id': update_id,
        'callback_query': {
            'id': 'cbq-1',
            'from': {'id': chat_id, 'is_bot': False, 'first_name': 'Test', 'username': 'tester'},
            'data': data,
            'message': {
                'message_id': message_id,
                'chat': {'id': chat_id, 'type': 'private', 'first_name': 'Test', 'username': 'tester'},
            },
        },
    }


class ChunkTextTests(TestCase):
    def test_short_text_single_chunk(self):
        self.assertEqual(chunk_text('hello', limit=100), ['hello'])

    def test_long_text_splits(self):
        text = ('word ' * 300).strip()
        chunks = chunk_text(text, limit=100)
        self.assertTrue(len(chunks) > 1)
        self.assertTrue(all(len(c) <= 100 for c in chunks))
        self.assertEqual(' '.join(chunks).split(), text.split())


@override_settings(TELEGRAM_BOT_TOKEN='test-token', TELEGRAM_WEBHOOK_SECRET='secret123', TELEGRAM_ALLOWED_CHAT_IDS='', TELEGRAM_RATE_LIMIT_PER_HOUR=10)
class TelegramWebhookViewTests(TestCase):
    def test_rejects_invalid_secret(self):
        response = self.client.post(
            '/api/telegram/webhook/',
            data=json.dumps({'update_id': 1}),
            content_type='application/json',
            HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN='wrong',
        )
        self.assertEqual(response.status_code, 403)

    def test_accepts_valid_secret_and_returns_ok(self):
        with patch('telegram_bot.views.threading.Thread') as mock_thread:
            instance = mock_thread.return_value
            response = self.client.post(
                '/api/telegram/webhook/',
                data=json.dumps({'update_id': 1, 'message': {'chat': {'id': 1, 'type': 'private'}, 'text': '/start'}}),
                content_type='application/json',
                HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN='secret123',
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['ok'], True)
        self.assertTrue(mock_thread.called)
        instance.start.assert_called_once()

    def test_get_returns_ok(self):
        response = self.client.get('/api/telegram/webhook/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['ok'], True)


@override_settings(TELEGRAM_BOT_TOKEN='test-token', TELEGRAM_WEBHOOK_SECRET='', TELEGRAM_ALLOWED_CHAT_IDS='', TELEGRAM_RATE_LIMIT_PER_HOUR=10)
class TelegramPipelineTests(TestCase):
    def test_start_command_sends_help(self):
        with patch('telegram_bot.pipeline.send_message') as mock_send:
            process_update(_text_update(text='/start'))
        self.assertTrue(mock_send.called)
        args, kwargs = mock_send.call_args
        self.assertIn("Send Ge'ez text directly", args[1])
        self.assertIn('reply_markup', kwargs)

    def test_lang_command_sends_keyboard(self):
        with patch('telegram_bot.pipeline.send_message') as mock_send:
            process_update(_text_update(text='/lang'))
        args, kwargs = mock_send.call_args
        self.assertIn('Choose target language', args[1])
        self.assertTrue(kwargs['reply_markup']['inline_keyboard'])

    def test_lang_callback_updates_preference(self):
        TelegramUser.objects.create(chat_id=1001, target_lang='Amharic')
        with patch('telegram_bot.pipeline.answer_callback_query') as mock_answer, \
             patch('telegram_bot.pipeline.edit_message_text') as mock_edit:
            process_update(_callback_update(data='lang:English'))
        user = TelegramUser.objects.get(chat_id=1001)
        self.assertEqual(user.target_lang, 'English')
        mock_answer.assert_called_once()
        self.assertTrue(mock_edit.called)

    def test_photo_message_ocr_translate_and_reply(self):
        with patch('telegram_bot.pipeline.send_chat_action'), \
             patch('telegram_bot.pipeline.download_file', return_value=b'fake-image-bytes'), \
             patch('telegram_bot.pipeline.get_file', return_value={'file_path': 'photos/a.jpg', 'file_size': 123}), \
             patch('telegram_bot.pipeline.perform_hybrid_ocr', return_value='ሰላም ለኪ') as mock_ocr, \
             patch('telegram_bot.pipeline.translate_flexible', return_value='ሰላም ልጄ') as mock_translate, \
             patch('telegram_bot.pipeline.send_message') as mock_send:
            process_update(_photo_update())

        mock_ocr.assert_called_once()
        mock_translate.assert_called_once_with('ሰላም ለኪ', "Ge'ez", 'Amharic')
        # Final reply is the translation message
        sent_texts = [call.args[1] for call in mock_send.call_args_list]
        self.assertTrue(any("Ge'ez (OCR):" in t and 'ሰላም ልጄ' in t for t in sent_texts))

        req = BotRequest.objects.get()
        self.assertEqual(req.status, 'translated')
        self.assertEqual(req.ocr_text, 'ሰላም ለኪ')
        self.assertEqual(req.translation_text, 'ሰላም ልጄ')
        self.assertEqual(req.target_lang, 'Amharic')

    def test_short_ocr_does_not_call_translation(self):
        with patch('telegram_bot.pipeline.send_chat_action'), \
             patch('telegram_bot.pipeline.download_file', return_value=b'fake-image-bytes'), \
             patch('telegram_bot.pipeline.get_file', return_value={'file_path': 'photos/a.jpg', 'file_size': 123}), \
             patch('telegram_bot.pipeline.perform_hybrid_ocr', return_value='ሰላ') as mock_ocr, \
             patch('telegram_bot.pipeline.translate_flexible') as mock_translate, \
             patch('telegram_bot.pipeline.send_message') as mock_send:
            process_update(_photo_update())

        mock_ocr.assert_called_once()
        mock_translate.assert_not_called()
        sent_texts = [call.args[1] for call in mock_send.call_args_list]
        self.assertTrue(any('No readable Ge\'ez text detected' in t for t in sent_texts))
        req = BotRequest.objects.get()
        self.assertEqual(req.status, 'ocr_empty')

    def test_rate_limit_blocks_after_limit(self):
        user = TelegramUser.objects.create(chat_id=1001, target_lang='Amharic')
        # Exhaust window
        from django.utils import timezone
        user.window_started_at = timezone.now()
        user.request_count_window = 10
        user.save(update_fields=['window_started_at', 'request_count_window'])

        with patch('telegram_bot.pipeline.send_chat_action'), \
             patch('telegram_bot.pipeline.perform_hybrid_ocr') as mock_ocr, \
             patch('telegram_bot.pipeline.translate_flexible') as mock_translate, \
             patch('telegram_bot.pipeline.send_message') as mock_send:
            process_update(_photo_update())

        mock_ocr.assert_not_called()
        mock_translate.assert_not_called()
        sent_texts = [call.args[1] for call in mock_send.call_args_list]
        self.assertTrue(any('Rate limit reached' in t for t in sent_texts))
        req = BotRequest.objects.get()
        self.assertEqual(req.status, 'rate_limited')

    def test_save_callback_creates_gez_document(self):
        user = TelegramUser.objects.create(chat_id=1001, target_lang='Amharic')
        req = BotRequest.objects.create(
            user=user,
            message_kind='photo',
            source_lang="Ge'ez",
            target_lang='Amharic',
            telegram_file_id='photo-file-1',
            ocr_text='ሰላም ለኪ',
            translation_text='ሰላም ልጄ',
            status='translated',
        )

        with patch('telegram_bot.pipeline.answer_callback_query') as mock_answer, \
             patch('telegram_bot.pipeline.get_file', return_value={'file_path': 'photos/a.jpg', 'file_size': 123}), \
             patch('telegram_bot.pipeline.download_file', return_value=b'fake-image-bytes'), \
             patch('telegram_bot.pipeline.send_message') as mock_send:
            process_update(_callback_update(data=f'save:{req.id}'))

        self.assertTrue(mock_answer.called)
        doc = GezDocument.objects.get()
        self.assertEqual(doc.extracted_geez_text, 'ሰላም ለኪ')
        self.assertEqual(doc.translated_text, 'ሰላም ልጄ')
        self.assertTrue(doc.file.name)
        req.refresh_from_db()
        self.assertEqual(req.status, 'saved')
        sent_texts = [call.args[1] for call in mock_send.call_args_list]
        self.assertTrue(any('Saved to workspace' in t for t in sent_texts))

    def test_retranslate_callback_uses_stored_ocr_text(self):
        user = TelegramUser.objects.create(chat_id=1001, target_lang='Amharic')
        req = BotRequest.objects.create(
            user=user,
            message_kind='photo',
            source_lang="Ge'ez",
            target_lang='Amharic',
            telegram_file_id='photo-file-1',
            ocr_text='ሰላም ለኪ',
            translation_text='ሰላም ልጄ',
            status='translated',
        )

        with patch('telegram_bot.pipeline.answer_callback_query'), \
             patch('telegram_bot.pipeline.send_chat_action'), \
             patch('telegram_bot.pipeline.translate_flexible', return_value='Peace to you') as mock_translate, \
             patch('telegram_bot.pipeline.send_message') as mock_send:
            process_update(_callback_update(data=f'trans:{req.id}:English'))

        mock_translate.assert_called_once_with('ሰላም ለኪ', "Ge'ez", 'English')
        self.assertEqual(BotRequest.objects.filter(message_kind='callback_retranslate').count(), 1)
        sent_texts = [call.args[1] for call in mock_send.call_args_list]
        self.assertTrue(any('Peace to you' in t for t in sent_texts))

    def test_unauthorized_chat_is_ignored(self):
        with override_settings(TELEGRAM_ALLOWED_CHAT_IDS='9999'), \
             patch('telegram_bot.pipeline.send_message') as mock_send:
            process_update(_text_update(chat_id=1001, text='/start'))
        mock_send.assert_not_called()

    def test_text_message_is_translated(self):
        with patch('telegram_bot.pipeline.send_chat_action'), \
             patch('telegram_bot.pipeline.delete_message'), \
             patch('telegram_bot.pipeline.translate_flexible', return_value='ሰላም ልጄ') as mock_translate, \
             patch('telegram_bot.pipeline.send_message') as mock_send:
            process_update(_text_update(text='ሰላም ለኪ'))

        mock_translate.assert_called_once_with('ሰላም ለኪ', "Ge'ez", 'Amharic')
        sent_texts = [call.args[1] for call in mock_send.call_args_list]
        self.assertTrue(any('Ge\'ez (sent text):' in t and 'ሰላም ልጄ' in t for t in sent_texts))
        req = BotRequest.objects.get()
        self.assertEqual(req.message_kind, 'text')
        self.assertEqual(req.ocr_text, 'ሰላም ለኪ')
        self.assertEqual(req.translation_text, 'ሰላም ልጄ')
        self.assertEqual(req.status, 'translated')

    def test_unknown_command_prompts_user(self):
        with patch('telegram_bot.pipeline.send_message') as mock_send:
            process_update(_text_update(text='/unknown'))
        sent_texts = [call.args[1] for call in mock_send.call_args_list]
        self.assertTrue(any('Unknown command' in t for t in sent_texts))

    def test_app_command_with_mini_app_url(self):
        with override_settings(TELEGRAM_MINI_APP_URL='https://example.com/tg'), \
             patch('telegram_bot.pipeline.send_message') as mock_send:
            process_update(_text_update(text='/app'))
        mock_send.assert_called_once()
        markup = mock_send.call_args.kwargs['reply_markup']
        self.assertEqual(
            markup['inline_keyboard'][0][0]['web_app'],
            {'url': 'https://example.com/tg'},
        )

    def test_app_command_without_mini_app_url(self):
        with override_settings(TELEGRAM_MINI_APP_URL=''), \
             patch('telegram_bot.pipeline.send_message') as mock_send:
            process_update(_text_update(text='/app'))
        mock_send.assert_called_once()
        self.assertIn('not configured', mock_send.call_args.args[1])

    def test_start_includes_mini_app_button_when_configured(self):
        with override_settings(TELEGRAM_MINI_APP_URL='https://example.com/tg'), \
             patch('telegram_bot.pipeline.send_message') as mock_send:
            process_update(_text_update(text='/start'))
        markup = mock_send.call_args.kwargs['reply_markup']
        self.assertEqual(len(markup['inline_keyboard']), 2)
        self.assertEqual(
            markup['inline_keyboard'][1][0]['web_app'],
            {'url': 'https://example.com/tg'},
        )

    def test_web_app_data_saves_request_and_replies(self):
        update = {
            'update_id': 99,
            'message': {
                'message_id': 15,
                'chat': {'id': 111222, 'type': 'private'},
                'from': {'id': 111222, 'first_name': 'Abebe', 'username': 'abebe'},
                'web_app_data': {
                    'data': json.dumps({
                        'source_lang': "Ge'ez",
                        'target_lang': 'Amharic',
                        'source_text': 'ሰላም ለኪ',
                        'translation': 'ሰላም ላንቺ',
                    }),
                    'button_text': 'Open App',
                },
            },
        }
        with patch('telegram_bot.pipeline.send_message') as mock_send:
            process_update(update)

        mock_send.assert_called_once()
        req = BotRequest.objects.get()
        self.assertEqual(req.message_kind, 'mini_app')
        self.assertEqual(req.ocr_text, 'ሰላም ለኪ')
        self.assertEqual(req.translation_text, 'ሰላም ላንቺ')


def _signed_init_data(user_dict: dict, bot_token: str = 'test-bot-token') -> str:
    import hashlib
    import hmac
    import time
    from urllib.parse import urlencode

    fields = {
        'auth_date': str(int(time.time())),
        'query_id': 'AAHdF6IQAAAAAN0XohDhrOrc',
        'user': json.dumps(user_dict, separators=(',', ':')),
    }
    data_check_string = '\n'.join(f'{k}={v}' for k, v in sorted(fields.items()))
    secret_key = hmac.new(b'WebAppData', bot_token.encode('utf-8'), hashlib.sha256).digest()
    fields['hash'] = hmac.new(secret_key, data_check_string.encode('utf-8'), hashlib.sha256).hexdigest()
    return urlencode(fields)


class TelegramMiniAppTests(TestCase):
    def test_verify_telegram_init_data_valid_and_tampered(self):
        from telegram_bot.bot_api import verify_telegram_init_data

        init_data = _signed_init_data({'id': 111222, 'first_name': 'Abebe', 'username': 'abebe'})
        parsed = verify_telegram_init_data(init_data, bot_token='test-bot-token')
        self.assertEqual(parsed['user']['id'], 111222)

        with self.assertRaises(ValueError):
            verify_telegram_init_data(init_data + 'tamper', bot_token='test-bot-token')

        with self.assertRaises(ValueError):
            verify_telegram_init_data('user=%7B%7D', bot_token='test-bot-token')

    def test_mini_app_submit_send_and_save(self):
        init_data = _signed_init_data({'id': 111222, 'first_name': 'Abebe', 'username': 'abebe'})
        with override_settings(TELEGRAM_BOT_TOKEN='test-bot-token', TELEGRAM_ALLOWED_CHAT_IDS=''), \
             patch('telegram_bot.pipeline.send_message') as mock_send:
            res_send = self.client.post(
                '/api/telegram/mini-app/submit/',
                data=json.dumps({
                    'initData': init_data,
                    'source_lang': "Ge'ez",
                    'target_lang': 'Amharic',
                    'source_text': 'ሰላም ለኪ',
                    'translation': 'ሰላም ላንቺ',
                    'action': 'send',
                }),
                content_type='application/json',
            )
            self.assertEqual(res_send.status_code, 200)
            self.assertTrue(res_send.json()['sent_to_chat'])
            mock_send.assert_called_once()

            res_save = self.client.post(
                '/api/telegram/mini-app/submit/',
                data=json.dumps({
                    'initData': init_data,
                    'source_lang': "Ge'ez",
                    'target_lang': 'Amharic',
                    'source_text': 'በስመ አብ',
                    'translation': 'በአብ ስም',
                    'action': 'save',
                }),
                content_type='application/json',
            )
            self.assertEqual(res_save.status_code, 200)
            self.assertIsNotNone(res_save.json()['document_id'])
            self.assertEqual(GezDocument.objects.count(), 1)
            self.assertEqual(BotRequest.objects.count(), 2)

    def test_mini_app_submit_rejects_invalid_init_data(self):
        with override_settings(TELEGRAM_BOT_TOKEN='test-bot-token'):
            res = self.client.post(
                '/api/telegram/mini-app/submit/',
                data=json.dumps({
                    'initData': 'auth_date=1&hash=deadbeef',
                    'source_text': 'ሰላም',
                    'translation': 'ሰላም',
                }),
                content_type='application/json',
            )
        self.assertEqual(res.status_code, 403)
