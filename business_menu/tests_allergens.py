import json
from html.parser import HTMLParser

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from .models import BusinessAdmin, MenuItem, Restaurant
from .serializers import parse_and_validate_allergens
from rest_framework.exceptions import ValidationError


@override_settings(
    SECURE_SSL_REDIRECT=False,
    STORAGES={
        'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
        'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
    },
)
class MenuAllergenTests(TestCase):
    def setUp(self):
        user = User.objects.create_user(username='allergen-owner')
        admin = BusinessAdmin.objects.create(
            auth_user=user, phone='+493012345609', email='allergen@example.test'
        )
        self.restaurant = Restaurant.objects.create(admin=admin, name='Allergen menu')
        self.item = MenuItem.objects.create(
            restaurant=self.restaurant, name='Soup', price='9.50', allergens=['A', 'G']
        )
        self.api = APIClient()
        self.api.force_authenticate(user)
        self.url = f'/api/business-menu/menu-items/{self.item.pk}/'

    def test_parser_normalizes_supported_formats_and_rejects_unknown_codes(self):
        for value in ('["g", "A", "A"]', ['g', 'A', 'A'], 'g,A,A'):
            self.assertEqual(parse_and_validate_allergens(value), ['A', 'G'])
        with self.assertRaises(ValidationError):
            parse_and_validate_allergens(['Z'])

    def test_create_accepts_json_array_and_multipart_repeated_fields(self):
        for request_format in ('json', 'multipart'):
            response = self.api.post('/api/business-menu/menu-items/', {
                'restaurant': self.restaurant.pk, 'name': 'Bread', 'price': '3.50',
                'allergens': ['g', 'A', 'A'],
            }, format=request_format)
            self.assertEqual(response.status_code, 201, response.data)
            self.assertEqual(response.data['menu_item']['allergens'], ['A', 'G'])

    def test_patch_preserves_omitted_allergens_and_clears_explicit_empty_array(self):
        response = self.api.patch(self.url, {'name': 'New soup'}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.item.refresh_from_db()
        self.assertEqual(self.item.allergens, ['A', 'G'])
        response = self.api.patch(self.url, {'allergens': []}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.item.refresh_from_db()
        self.assertEqual(self.item.allergens, [])

    def test_invalid_patch_does_not_change_item(self):
        response = self.api.patch(self.url, {'allergens': ['Z']}, format='json')
        self.assertEqual(response.status_code, 400, response.data)
        self.item.refresh_from_db()
        self.assertEqual(self.item.allergens, ['A', 'G'])

    def test_list_returns_allergens(self):
        response = self.api.get('/api/business-menu/menu-items/', {
            'restaurant_id': self.restaurant.pk,
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data[0]['allergens'], ['A', 'G'])

    def test_public_menu_keeps_modal_attributes_intact(self):
        response = self.client.get(f'/restaurants/{self.restaurant.pk}/menu/', HTTP_ACCEPT_LANGUAGE='de')
        self.assertEqual(response.status_code, 200)
        card = response.context['menu_cards'][0]
        self.assertEqual(json.loads(card['allergen_details_json'])[0]['code'], 'A')
        class Buttons(HTMLParser):
            def __init__(self):
                super().__init__()
                self.expressions = []
            def handle_starttag(self, tag, attrs):
                expression = dict(attrs).get('@click', '')
                if expression.startswith('openModal('):
                    self.expressions.append(expression)
        parser = Buttons()
        parser.feed(response.content.decode())
        self.assertTrue(parser.expressions)
        for expression in parser.expressions:
            self.assertIn('JSON.parse(', expression)
            self.assertTrue(expression.endswith('})'), expression)
