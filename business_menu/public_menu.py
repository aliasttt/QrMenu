from urllib.parse import urlsplit

from django.utils.translation import gettext
import json

from .models import Category

# EU allergen table (Annex II, A–N)
# name  = English (fallback), name_de = German
_ALLERGEN_TABLE = {
    "A": {"name": "Cereals containing gluten",    "name_de": "Glutenhaltiges Getreide"},
    "B": {"name": "Crustaceans",                   "name_de": "Krebstiere"},
    "C": {"name": "Eggs",                          "name_de": "Eier"},
    "D": {"name": "Fish",                          "name_de": "Fisch"},
    "E": {"name": "Peanuts",                       "name_de": "Erdnüsse"},
    "F": {"name": "Soybeans",                      "name_de": "Soja"},
    "G": {"name": "Milk (incl. lactose)",          "name_de": "Milch (inkl. Laktose)"},
    "H": {"name": "Nuts",                          "name_de": "Schalenfrüchte"},
    "I": {"name": "Celery",                        "name_de": "Sellerie"},
    "J": {"name": "Mustard",                       "name_de": "Senf"},
    "K": {"name": "Sesame seeds",                  "name_de": "Sesam"},
    "L": {"name": "Sulphur dioxide / sulphites",   "name_de": "Schwefeldioxid / Sulfite"},
    "M": {"name": "Lupin",                         "name_de": "Lupinen"},
    "N": {"name": "Molluscs",                      "name_de": "Weichtiere"},
}

# Translations for the four supported UI languages
_ALLERGEN_NAMES_BY_LANG = {
    "de": {k: v["name_de"] for k, v in _ALLERGEN_TABLE.items()},
    "en": {k: v["name"] for k, v in _ALLERGEN_TABLE.items()},
    "tr": {
        "A": "Gluten içeren tahıllar",
        "B": "Kabuklu deniz ürünleri",
        "C": "Yumurta",
        "D": "Balık",
        "E": "Yer fıstığı",
        "F": "Soya",
        "G": "Süt (laktoz dahil)",
        "H": "Sert kabuklu yemişler",
        "I": "Kereviz",
        "J": "Hardal",
        "K": "Susam",
        "L": "Kükürt dioksit / sülfitler",
        "M": "Acı bakla (lupin)",
        "N": "Yumuşakçalar",
    },
    "ar": {
        "A": "حبوب تحتوي على الغلوتين",
        "B": "القشريات",
        "C": "البيض",
        "D": "الأسماك",
        "E": "الفول السوداني",
        "F": "فول الصويا",
        "G": "الحليب (بما فيه اللاكتوز)",
        "H": "المكسرات",
        "I": "الكرفس",
        "J": "الخردل",
        "K": "السمسم",
        "L": "ثاني أكسيد الكبريت / الكبريتيت",
        "M": "الترمس",
        "N": "الرخويات",
    },
}


def allergen_details_for_codes(codes, lang="en"):
    """Return list of {code, name, name_de} for the given codes list."""
    lang_map = _ALLERGEN_NAMES_BY_LANG.get(lang, _ALLERGEN_NAMES_BY_LANG["en"])
    return [
        {
            "code": c,
            "name": lang_map.get(c, _ALLERGEN_TABLE.get(c, {}).get("name", c)),
            "name_de": _ALLERGEN_TABLE.get(c, {}).get("name_de", c),
        }
        for c in codes
        if c in _ALLERGEN_TABLE
    ]


def _public_image_url(value):
    if not isinstance(value, str):
        return ""
    value = value.strip()
    if value.startswith("/"):
        return value
    try:
        parsed = urlsplit(value)
    except ValueError:
        return ""
    return value if parsed.scheme in {"http", "https"} and parsed.netloc else ""


def get_restaurant_public_media(restaurant):
    logo_url = ""
    logo = getattr(restaurant, "logo", None)
    if logo:
        try:
            logo_url = _public_image_url(logo.url)
        except Exception:
            logo_url = ""

    raw_gallery = (
        restaurant.gallery if isinstance(restaurant.gallery, (list, tuple)) else []
    )
    valid_gallery = [
        (index, url)
        for index, raw_url in enumerate(raw_gallery)
        if (url := _public_image_url(raw_url))
    ]

    try:
        cover_index = (
            -1
            if isinstance(restaurant.cover_image_index, bool)
            else int(restaurant.cover_image_index)
        )
    except (TypeError, ValueError):
        cover_index = -1

    cover = next((entry for entry in valid_gallery if entry[0] == cover_index), None)
    if cover is None and valid_gallery:
        cover = valid_gallery[0]

    cover_url = cover[1] if cover else ""
    gallery_urls = []
    if cover:
        gallery_urls.append(cover_url)
        gallery_urls.extend(url for index, url in valid_gallery if index != cover[0])

    return {
        "logo_url": logo_url,
        "gallery_urls": gallery_urls,
        "cover_url": cover_url,
        "card_image_url": cover_url or logo_url,
    }


def build_public_menu_collections(
    request, restaurant, menu_items, show_images=True, stock_fallback=""
):
    # Detect language for allergen names
    lang = "en"
    if request is not None:
        accept_lang = getattr(request, "LANGUAGE_CODE", None) or (
            request.META.get("HTTP_ACCEPT_LANGUAGE", "") if hasattr(request, "META") else ""
        )
        if accept_lang:
            code = str(accept_lang).split(",")[0].split(";")[0].strip().lower()[:2]
            if code in ("de", "en", "tr", "ar"):
                lang = code

    active_categories = list(
        Category.objects.filter(restaurant=restaurant, is_active=True).order_by(
            "order", "name"
        )
    )
    sections = {
        category.id: {"id": str(category.id), "name": category.name, "items": []}
        for category in active_categories
    }
    other_items = []
    menu_cards = []

    for item in menu_items:
        category = item.category
        if category is not None:
            if category.restaurant_id != restaurant.id or category.id not in sections:
                continue

        image_url = ""
        if show_images:
            first_image = item.images.first()
            if first_image:
                image_url = first_image.get_image_url(request=request) or ""

        # allergens
        item_allergens = item.allergens if isinstance(item.allergens, list) else []
        item_allergens = [c for c in item_allergens if isinstance(c, str) and c]

        card = {
            "id": item.id,
            "name": item.name,
            "description": item.description or "",
            "price": item.price,
            "image_url": image_url,
            "category_id": str(category.id) if category else "other",
            "category_name": category.name if category else gettext("Other"),
            "serial": item.serial or "",
            "stock": (item.stock or "").strip() or stock_fallback,
            "allergens": item_allergens,
            "allergen_details": allergen_details_for_codes(item_allergens, lang=lang),
        }
        menu_cards.append(card)
        card['allergen_details_json'] = json.dumps(card['allergen_details'])
        if category:
            sections[category.id]["items"].append(card)
        else:
            other_items.append(card)

    menu_sections = [section for section in sections.values() if section["items"]]
    if other_items:
        menu_sections.append({"id": "other", "name": gettext("Other"), "items": other_items})

    category_list = [
        {"id": section["id"], "name": section["name"], "count": len(section["items"])}
        for section in menu_sections
    ]
    return menu_cards, menu_sections, category_list
