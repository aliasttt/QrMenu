from datetime import timedelta
from unittest.mock import Mock, patch
from types import SimpleNamespace

from django.contrib.auth.hashers import make_password
from django.contrib.auth.models import User
from django.core import mail
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from .models import AppSignupRateLimit, BusinessAdmin, PendingEmailVerification, Restaurant


@override_settings(SECURE_SSL_REDIRECT=False, EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
                   STORAGES={'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
                             'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'}})
class NativeSignupTests(TestCase):
    signup_url = '/api/business-menu/signup/'
    send_url = '/api/business-menu/admin/email/send-code/'
    verify_url = '/api/business-menu/admin/email/verify/'

    def setUp(self):
        self.client = APIClient()
        self.payload = {'email': '  Native@Example.COM ', 'phone': '+49 30 5550043',
                        'password': ' Native-secret-pass-43 ', 'accept_terms': True,
                        'b2b_confirmation': True, 'source': 'app', 'platform': 'ios', 'language': 'en'}

    def signup(self, **changes):
        return self.client.post(self.signup_url, {**self.payload, **changes}, format='json')

    def login(self):
        response = self.signup()
        self.assertEqual(response.status_code, 200, response.data)
        self.client.credentials(HTTP_AUTHORIZATION='Bearer ' + response.data['access'])
        return BusinessAdmin.objects.get(), response.data

    def test_signup_creates_session_owner_and_fourteen_day_trial_without_email_or_captcha(self):
        with patch('business_menu.views.verify_captcha_response') as captcha, patch('business_menu.app_signup.safe_send_mail') as send:
            admin, data = self.login()
        captcha.assert_not_called()
        send.assert_not_called()
        self.assertFalse(PendingEmailVerification.objects.exists())
        self.assertEqual(data['user']['email'], 'native@example.com')
        self.assertFalse(data['user']['email_verified'])
        self.assertEqual(data['restaurant']['name'], '')
        self.assertEqual(admin.restaurant.pk, data['restaurant']['id'])
        self.assertTrue(admin.auth_user.check_password(self.payload['password']))
        self.assertEqual(data['subscription']['state'], 'trial')
        self.assertTrue(data['subscription']['is_entitled'])
        self.assertEqual(data['subscription']['providers'], [])
        self.assertAlmostEqual((admin.trial_ends_at - timezone.now()).total_seconds(), 14*86400, delta=10)
        self.assertEqual(self.client.get('/api/business-menu/update-profile/').status_code, 200)
        login = self.client.post('/api/business-menu/login/', {'email': admin.email, 'password': self.payload['password']}, format='json')
        self.assertEqual(login.status_code, 200)
        self.assertFalse(login.data['user']['email_verified'])

    def test_android_and_supported_languages(self):
        for language in ('en', 'de', 'ar', 'tr'):
            with self.subTest(language=language):
                AppSignupRateLimit.objects.all().delete()
                BusinessAdmin.objects.all().delete()
                response = self.signup(language=language, platform='android')
                self.assertEqual(response.status_code, 200)

    def test_validation_errors_are_coded_and_never_create_accounts(self):
        cases = [('email', 'bad', 'email_invalid'), ('phone', '0305550043', 'phone_invalid'),
                 ('accept_terms', False, 'terms_required'), ('b2b_confirmation', False, 'b2b_required'), ('platform', 'web', 'request_invalid'),
                 ('language', 'fa', 'request_invalid')]
        for field, value, code in cases:
            with self.subTest(field=field):
                AppSignupRateLimit.objects.all().delete()
                response = self.signup(**{field: value})
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.data['code'], code)
                self.assertIn(field, response.data['errors'])
                self.assertFalse(BusinessAdmin.objects.exists())

    def test_short_password_signs_up_and_empty_password_is_rejected(self):
        with override_settings(AUTH_PASSWORD_VALIDATORS=[{'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'}]):
            response = self.signup(password='1234')
        self.assertEqual(response.status_code, 200, response.data)
        admin = BusinessAdmin.objects.get()
        self.assertTrue(admin.auth_user.check_password('1234'))
        self.assertNotIn('password_weak', response.data)
        self.client.credentials()
        AppSignupRateLimit.objects.all().delete()
        response = self.signup(password='')
        self.assertEqual(response.status_code, 400)
        self.assertIn('password', response.data['errors'])
        self.assertNotIn('password_weak', response.data.get('code', ''))
        AppSignupRateLimit.objects.all().delete()
        response = self.client.post(self.signup_url, {k: v for k, v in self.payload.items() if k != 'password'}, format='json')
        self.assertEqual(response.status_code, 400)
        self.assertIn('password', response.data['errors'])
        self.client.cookies['django_language'] = 'en'
        for language in ('de', 'ar', 'tr'):
            AppSignupRateLimit.objects.all().delete()
            response = self.client.post(self.signup_url, {**self.payload, 'email': 'bad'}, format='json', HTTP_ACCEPT_LANGUAGE=language)
            self.assertNotEqual(response.data['message'], 'Enter a valid email address.')

    def test_duplicate_email_and_phone_return_standard_errors(self):
        self.login()
        self.client.credentials()
        self.assertEqual(self.signup().data['code'], 'email_taken')
        self.assertEqual(self.signup(email='different@example.com').data['code'], 'phone_taken')

    def test_signup_throttles_attempts_and_returns_retry_after(self):
        for _ in range(3):
            self.assertEqual(self.signup(email='bad').status_code, 400)
        response = self.signup(email='bad')
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response.data['code'], 'rate_limited')
        self.assertGreater(response.data['retry_after'], 0)
        self.assertEqual(response['Retry-After'], str(response.data['retry_after']))

    def test_ip_limit_applies_across_email_addresses(self):
        for i in range(5):
            self.assertEqual(self.signup(email=f'invalid-{i}').status_code, 400)
        self.assertEqual(self.signup(email='another-invalid').status_code, 429)

    def test_account_creation_rolls_back_if_restaurant_creation_fails(self):
        with patch('business_menu.views.Restaurant.objects.create', side_effect=RuntimeError('test')):
            response = self.signup()
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.data['code'], 'signup_unavailable')
        self.assertNotIn('RuntimeError', str(response.data))
        self.assertFalse(BusinessAdmin.objects.exists())
        self.assertFalse(User.objects.exists())

    def test_send_and_verify_preserve_leading_zero_and_update_login(self):
        admin, _data = self.login()
        with patch('business_menu.app_signup.secrets.randbelow', return_value=123):
            sent = self.client.post(self.send_url, {}, format='json')
        self.assertEqual(sent.data, {'success': True, 'retry_after': 60})
        self.assertIn('000123', mail.outbox[-1].body)
        admin.refresh_from_db()
        self.assertNotEqual(admin.email_code_hash, '000123')
        verified = self.client.post(self.verify_url, {'code': '000123'}, format='json')
        self.assertEqual(verified.data, {'success': True, 'email_verified': True})
        login = self.client.post('/api/business-menu/login/', {'email': admin.email, 'password': self.payload['password']}, format='json')
        self.assertTrue(login.data['user']['email_verified'])
        self.assertTrue(self.client.get('/api/business-menu/update-profile/').data['admin']['email_verified'])
        self.assertEqual(self.client.post(self.send_url, {}, format='json').data['code'], 'already_verified')

    def test_resend_cooldown_send_limit_and_expiration(self):
        admin, _data = self.login()
        for _ in range(3):
            admin.email_code_sent_at = timezone.now() - timedelta(seconds=61)
            admin.save(update_fields=['email_code_sent_at'])
            self.assertEqual(self.client.post(self.send_url, {}, format='json').status_code, 200)
        response = self.client.post(self.send_url, {}, format='json')
        self.assertEqual(response.data['code'], 'resend_cooldown')
        admin.email_code_sent_at = timezone.now() - timedelta(seconds=61)
        admin.save(update_fields=['email_code_sent_at'])
        self.assertEqual(self.client.post(self.send_url, {}, format='json').data['code'], 'rate_limited')
        admin.email_code_expires_at = timezone.now() - timedelta(seconds=1)
        admin.save(update_fields=['email_code_expires_at'])
        self.assertEqual(self.client.post(self.verify_url, {'code': '123456'}, format='json').data['code'], 'code_expired')

    def test_five_wrong_attempts_block_even_correct_code(self):
        admin, _data = self.login()
        admin.email_code_hash = make_password('000123')
        admin.email_code_expires_at = timezone.now() + timedelta(minutes=10)
        admin.save()
        for _ in range(4):
            self.assertEqual(self.client.post(self.verify_url, {'code': 123}, format='json').data['code'], 'code_invalid')
        self.assertEqual(self.client.post(self.verify_url, {'code': '111111'}, format='json').data['code'], 'code_too_many_attempts')
        self.assertEqual(self.client.post(self.verify_url, {'code': '000123'}, format='json').data['code'], 'code_too_many_attempts')

    def test_verification_requires_authenticated_owner_and_ignores_foreign_admin_id(self):
        self.assertIn(self.client.post(self.send_url, {}, format='json').status_code, (401, 403))
        admin, _data = self.login()
        other_user = User.objects.create_user('other')
        other = BusinessAdmin.objects.create(auth_user=other_user, phone='+49305550044', email='other@example.com', name='Other')
        self.client.post(self.send_url, {'admin_id': other.pk}, format='json')
        other.refresh_from_db()
        self.assertIsNone(other.email_code_sent_at)
        admin.refresh_from_db()
        self.assertIsNotNone(admin.email_code_sent_at)
        self.client.force_authenticate(user=User.objects.create_user('unlinked'))
        self.assertEqual(self.client.post(self.send_url, {}, format='json').status_code, 404)

    def test_email_change_resets_verification_and_sends_exactly_once(self):
        admin, _data = self.login()
        admin.email_verified = True
        admin.email_code_hash = make_password('123456')
        admin.email_code_expires_at = timezone.now() + timedelta(minutes=10)
        admin.save()
        with patch('business_menu.app_signup.safe_send_mail', return_value=1) as send:
            response = self.client.patch('/api/business-menu/update-profile/', {'email': ' New@Example.com '}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertFalse(response.data['admin']['email_verified'])
        self.assertFalse(response.data['email_verified'])
        self.assertEqual(send.call_count, 1)
        self.assertEqual(send.call_args.kwargs['recipient_list'], ['new@example.com'])
        self.assertEqual(self.client.post(self.verify_url, {'code': '123456'}, format='json').data['code'], 'code_invalid')
        with patch('business_menu.app_signup.safe_send_mail') as send:
            self.client.patch('/api/business-menu/update-profile/', {'email': 'NEW@example.com'}, format='json')
        send.assert_not_called()

    def test_email_delivery_failure_is_safe_and_cannot_bypass_cooldown(self):
        self.login()
        with patch('business_menu.app_signup.safe_send_mail', side_effect=RuntimeError('smtp secret')):
            response = self.client.post(self.send_url, {}, format='json')
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.data['code'], 'email_unavailable')
        self.assertNotIn('smtp secret', str(response.data))
        self.assertEqual(self.client.post(self.send_url, {}, format='json').status_code, 429)

    def test_trial_gets_read_only_stripe_status_without_store_purchase_or_stripe_configuration(self):
        admin, _data = self.login()
        with override_settings(STRIPE_SECRET_KEY=''), patch('stripe.StripeClient') as retrieve:
            response = self.client.get(f'/api/business-menu/stripe-connect/{admin.restaurant.pk}/')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data, {'success': True, 'connected': False, 'business_profile': None})
        retrieve.assert_not_called()
        admin.refresh_from_db()
        self.assertFalse(admin.stripe_account_id)
        self.assertEqual(admin.restaurant.display_name, 'Restaurant')

    def test_stripe_status_profile_is_suggestion_only_and_owner_scoped(self):
        admin, _data = self.login()
        admin.stripe_account_id = 'acct_fixture'
        admin.save(update_fields=['stripe_account_id'])
        account = {'details_submitted': True, 'charges_enabled': True, 'capabilities': {'transfers': 'active'},
                   'business_type': 'company', 'company': {'name': 'Suggested', 'address': {'line1': 'Street', 'country': 'DE'}}}
        with override_settings(STRIPE_SECRET_KEY='sk_test_fake', STRIPE_PUBLISHABLE_KEY='pk_test_fake'), patch('stripe.StripeClient', return_value=SimpleNamespace(accounts=SimpleNamespace(retrieve=Mock(return_value=account)))):
            response = self.client.get(f'/api/business-menu/stripe-connect/{admin.restaurant.pk}/')
        self.assertTrue(response.data['connected'])
        self.assertEqual(response.data['business_profile']['name'], 'Suggested')
        self.assertEqual(Restaurant.objects.get(pk=admin.restaurant.pk).name, '')
        self.client.force_authenticate(user=User.objects.create_user('foreign'))
        self.assertEqual(self.client.get(f'/api/business-menu/stripe-connect/{admin.restaurant.pk}/').status_code, 403)

    def test_status_requires_owner_and_entitlement_and_missing_profile_is_safe(self):
        admin, _data = self.login()
        path = f'/api/business-menu/stripe-connect/{admin.restaurant.pk}/'
        self.client.credentials()
        self.assertIn(self.client.get(path).status_code, (401, 403))
        self.client.force_authenticate(user=admin.auth_user)
        admin.trial_ends_at = timezone.now() - timedelta(seconds=1)
        admin.save(update_fields=['trial_ends_at'])
        self.assertEqual(self.client.get(path).data['code'], 'subscription_required')
        admin.trial_ends_at = timezone.now() + timedelta(days=1)
        admin.stripe_account_id = 'acct_fixture'
        admin.save(update_fields=['trial_ends_at', 'stripe_account_id'])
        with override_settings(STRIPE_SECRET_KEY='sk_test_fake', STRIPE_PUBLISHABLE_KEY='pk_test_fake'), patch('stripe.StripeClient', return_value=SimpleNamespace(accounts=SimpleNamespace(retrieve=Mock(return_value={'details_submitted': False})))):
            self.assertEqual(self.client.get(path).data['business_profile'], None)

    def test_non_object_json_is_rejected_without_creating_accounts(self):
        response = self.client.post(self.signup_url, [], format='json')
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data['code'], 'request_invalid')
        self.assertFalse(BusinessAdmin.objects.exists())

    def test_existing_browser_session_does_not_require_csrf_for_native_signup(self):
        user = User.objects.create_user('old-session')
        self.client = APIClient(enforce_csrf_checks=True)
        self.client.force_login(user)
        response = self.signup()
        self.assertEqual(response.status_code, 200)
        self.assertNotEqual(BusinessAdmin.objects.get().auth_user_id, user.pk)

    def test_email_change_invalidates_code_even_when_new_delivery_fails(self):
        admin, _data = self.login()
        admin.email_verified = True
        admin.email_code_hash = make_password('123456')
        admin.email_code_expires_at = timezone.now() + timedelta(minutes=10)
        admin.save()
        with patch('business_menu.app_signup.safe_send_mail', return_value=0):
            response = self.client.patch('/api/business-menu/update-profile/', {'email': 'new@example.com'}, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['email_verification']['code'], 'email_unavailable')
        admin.refresh_from_db()
        self.assertFalse(admin.email_verified)
        self.assertEqual(admin.email, 'new@example.com')
        self.assertEqual(self.client.post(self.verify_url, {'code': '123456'}, format='json').data['code'], 'code_invalid')

    def test_empty_restaurant_name_renders_public_menu_fallback(self):
        admin, _data = self.login()
        response = self.client.get(f'/restaurants/{admin.restaurant.pk}/menu/')
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'Restaurant |', response.content)
        self.assertEqual(Restaurant.objects.get(pk=admin.restaurant.pk).name, '')

    def test_blocked_ip_cannot_create_unbounded_email_counter_rows(self):
        for i in range(5):
            self.signup(email=f'invalid-{i}')
        count = AppSignupRateLimit.objects.count()
        for i in range(5):
            self.assertEqual(self.signup(email=f'blocked-{i}').status_code, 429)
        self.assertEqual(AppSignupRateLimit.objects.count(), count)
