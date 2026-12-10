import json
import uuid
from urllib.parse import quote

from django.conf import settings as django_settings
from django.shortcuts import render, get_object_or_404, redirect
from django.urls import reverse
from django.http import Http404, HttpResponse
from django.contrib.auth import authenticate, login as auth_login, logout as auth_logout
from django.contrib import messages

from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.utils.translation import gettext_lazy as _
from accounts.email_safety import (
    acquire_email_cooldown,
    check_email_action,
    csrf_origin_allowed,
    fingerprint,
    get_client_ip,
    is_honeypot_filled,
    normalize_email_address,
    safe_send_mail,
    turnstile_required,
    validate_header_value,
    validate_message_text,
    validate_recipient_email,
    verify_turnstile,
)
from business_menu.models import Restaurant, MenuItem, RestaurantSettings, MenuTheme, Order, BusinessAdmin
from business_menu.hours_utils import (
    is_within_opening_hours,
    is_datetime_within_hours,
    get_open_days,
    get_slots_for_day,
)
from business_menu.public_menu import build_public_menu_collections, get_restaurant_public_media
from business_menu.subscription_services import resolve_subscription_entitlement
from business_menu.reservation_services import (
    DAY_NAMES,
    get_reservation_policy,
    reservation_local_today,
    reservation_slots,
)


def _restaurant_payload(restaurant_slug="orange-bistro"):
    restaurant = {
        "id": 101,
        "name": "Orange Bistro",
        "slug": restaurant_slug,
        "address": "123 Main St, Midtown",
        "phone": "+1 (555) 128-9981",
        "hours": "09:00 - 23:00",
        "rating": 4.8,
    }

    categories = [
        {"id": 1, "name": "Starters", "slug": "starters"},
        {"id": 2, "name": "Main Dishes", "slug": "main-dishes"},
        {"id": 3, "name": "Desserts", "slug": "desserts"},
        {"id": 4, "name": "Drinks", "slug": "drinks"},
    ]

    menu_items = [
        {
            "id": 1,
            "name": "Truffle Fries",
            "price": 8.50,
            "category_slug": "starters",
            "image_url": "https://picsum.photos/seed/fries/640/480",
            "tags": ["Popular", "Vegetarian"],
        },
        {
            "id": 2,
            "name": "Bruschetta",
            "price": 7.00,
            "category_slug": "starters",
            "image_url": "https://picsum.photos/seed/bruschetta/640/480",
            "tags": ["Vegan"],
        },
        {
            "id": 3,
            "name": "Grilled Salmon",
            "price": 18.90,
            "category_slug": "main-dishes",
            "image_url": "https://picsum.photos/seed/salmon/640/480",
            "tags": ["Chef Choice"],
        },
        {
            "id": 4,
            "name": "Steak Frites",
            "price": 24.00,
            "category_slug": "main-dishes",
            "image_url": "https://picsum.photos/seed/steak/640/480",
            "tags": ["High Protein"],
        },
        {
            "id": 5,
            "name": "Chocolate Lava Cake",
            "price": 9.00,
            "category_slug": "desserts",
            "image_url": "https://picsum.photos/seed/lava/640/480",
            "tags": ["Sweet"],
        },
        {
            "id": 6,
            "name": "Iced Latte",
            "price": 5.50,
            "category_slug": "drinks",
            "image_url": "https://picsum.photos/seed/latte/640/480",
            "tags": ["Cold Brew"],
        },
    ]

    cart_items = [
        {"id": 1, "name": "Truffle Fries", "qty": 1, "price": 8.50},
        {"id": 6, "name": "Iced Latte", "qty": 2, "price": 5.50},
    ]
    cart_subtotal = round(sum(item["qty"] * item["price"] for item in cart_items), 2)

    return {
        "restaurant": restaurant,
        "categories": categories,
        "menu_items": menu_items,
        "cart_items": cart_items,
        "cart_subtotal": cart_subtotal,
    }


def landing(request):
    testimonials = [
        {"name": "Nina Park", "role": _("Owner, Basil House"), "quote": _("We increased table turnover with faster ordering.")},
        {"name": "Armin Cole", "role": _("Manager, South Fork"), "quote": _("Campaigns helped us fill off-peak hours.")},
        {"name": "Lara Kim", "role": _("Founder, Luna Cafe"), "quote": _("Our staff now spends less time taking manual orders.")},
    ]
    features = [
        _("AI menu import"),
        _("Multilingual menus"),
        _("QR code generation"),
        _("Order management"),
        _("Campaign engine"),
        _("Daily analytics"),
        _("Category controls"),
        _("Live availability"),
        _("POS-ready payloads"),
        _("Mobile-first pages"),
        _("Role-ready panel"),
        _("Conversion focused UI"),
    ]
    return render(
        request,
        "pages/landing.html",
        {"testimonials": testimonials, "features": features},
    )


def features(request):
    feature_list = [
        {"title": _("AI menu import"), "desc": _("Upload a PDF or photo and we extract your dishes and prices automatically."), "icon": "<svg class=\"h-6 w-6\" fill=\"none\" stroke=\"currentColor\" viewBox=\"0 0 24 24\"><path stroke-linecap=\"round\" stroke-linejoin=\"round\" stroke-width=\"2\" d=\"M9 12h6m-6 4h6m2 5H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z\"/></svg>"},
        {"title": _("Multilingual menus"), "desc": _("Serve your menu in multiple languages and switch by customer preference."), "icon": "<svg class=\"h-6 w-6\" fill=\"none\" stroke=\"currentColor\" viewBox=\"0 0 24 24\"><path stroke-linecap=\"round\" stroke-linejoin=\"round\" stroke-width=\"2\" d=\"M3 5h12M9 3v2m1.048 9.5A18.022 18.022 0 016.412 9m6.088 9h7M11 21l5-10 5 10M12.751 5C11.783 10.77 8.07 15.61 3 18m8.129-8.5A18.022 18.022 0 0119.588 9\"/></svg>"},
        {"title": _("QR code generation"), "desc": _("Generate and download QR codes for tables, takeaway, and delivery."), "icon": "<svg class=\"h-6 w-6\" fill=\"none\" stroke=\"currentColor\" viewBox=\"0 0 24 24\"><path stroke-linecap=\"round\" stroke-linejoin=\"round\" stroke-width=\"2\" d=\"M12 4v1m6 11h2m-6 0h-2v4m0-11v3m0 0h.01M12 12h4.01M16 20h4M4 12h4m12 0h.01M5 8h2a1 1 0 001-1V5a1 1 0 00-1-1H5a1 1 0 00-1 1v2a1 1 0 001 1zm12 0h2a1 1 0 001-1V5a1 1 0 00-1-1h-2a1 1 0 00-1 1v2a1 1 0 001 1zM5 20h2a1 1 0 001-1v-2a1 1 0 00-1-1H5a1 1 0 00-1 1v2a1 1 0 001 1z\"/></svg>"},
        {"title": _("Order management"), "desc": _("Receive, track, and fulfill orders from one dashboard with status updates."), "icon": "<svg class=\"h-6 w-6\" fill=\"none\" stroke=\"currentColor\" viewBox=\"0 0 24 24\"><path stroke-linecap=\"round\" stroke-linejoin=\"round\" stroke-width=\"2\" d=\"M9 5H7a2 2 0 00-2 2v12a2 2 0 002 2h10a2 2 0 002-2V7a2 2 0 00-2-2h-2M9 5a2 2 0 002 2h2a2 2 0 002-2M9 5a2 2 0 012-2h2a2 2 0 012 2m-3 7h3m-3 4h3m-6-4h.01M9 16h.01\"/></svg>"},
        {"title": _("Campaign engine"), "desc": _("Create time-based discounts, happy hours, and target specific categories."), "icon": "<svg class=\"h-6 w-6\" fill=\"none\" stroke=\"currentColor\" viewBox=\"0 0 24 24\"><path stroke-linecap=\"round\" stroke-linejoin=\"round\" stroke-width=\"2\" d=\"M15 5v2m0 4v2m0 4v2M5 5a2 2 0 00-2 2v3a2 2 0 110 4v3a2 2 0 002 2h14a2 2 0 002-2v-3a2 2 0 110-4V7a2 2 0 00-2-2H5z\"/></svg>"},
        {"title": _("Daily analytics"), "desc": _("View orders, revenue, and top items with simple charts and exports."), "icon": "<svg class=\"h-6 w-6\" fill=\"none\" stroke=\"currentColor\" viewBox=\"0 0 24 24\"><path stroke-linecap=\"round\" stroke-linejoin=\"round\" stroke-width=\"2\" d=\"M9 19v-6a2 2 0 00-2-2H5a2 2 0 00-2 2v6a2 2 0 002 2h2a2 2 0 002-2zm0 0V9a2 2 0 012-2h2a2 2 0 012 2v10m-6 0a2 2 0 002 2h2a2 2 0 002-2m0 0V5a2 2 0 012-2h2a2 2 0 012 2v14a2 2 0 01-2 2h-2a2 2 0 01-2-2z\"/></svg>"},
        {"title": _("Category controls"), "desc": _("Organize items into categories and reorder with drag-and-drop."), "icon": "<svg class=\"h-6 w-6\" fill=\"none\" stroke=\"currentColor\" viewBox=\"0 0 24 24\"><path stroke-linecap=\"round\" stroke-linejoin=\"round\" stroke-width=\"2\" d=\"M4 6h16M4 10h16M4 14h16M4 18h16\"/></svg>"},
        {"title": _("Live availability"), "desc": _("Mark items as out of stock and hide or show sections by schedule."), "icon": "<svg class=\"h-6 w-6\" fill=\"none\" stroke=\"currentColor\" viewBox=\"0 0 24 24\"><path stroke-linecap=\"round\" stroke-linejoin=\"round\" stroke-width=\"2\" d=\"M12 8v4l3 3m6-3a9 9 0 11-18 0 9 9 0 0118 0z\"/></svg>"},
        {"title": _("POS-ready payloads"), "desc": _("Send orders to your POS or kitchen display via webhooks or API."), "icon": "<svg class=\"h-6 w-6\" fill=\"none\" stroke=\"currentColor\" viewBox=\"0 0 24 24\"><path stroke-linecap=\"round\" stroke-linejoin=\"round\" stroke-width=\"2\" d=\"M10.325 4.317c.426-1.756 2.924-1.756 3.35 0a1.724 1.724 0 002.573 1.066c1.543-.94 3.31.826 2.37 2.37a1.724 1.724 0 001.065 2.572c1.756.426 1.756 2.924 0 3.35a1.724 1.724 0 00-1.066 2.573c.94 1.543-.826 3.31-2.37 2.37a1.724 1.724 0 00-2.572 1.065c-.426 1.756-2.924 1.756-3.35 0a1.724 1.724 0 00-2.573-1.066c-1.543.94-3.31-.826-2.37-2.37a1.724 1.724 0 00-1.065-2.572c-1.756-.426-1.756-2.924 0-3.35a1.724 1.724 0 001.066-2.573c-.94-1.543.826-3.31 2.37-2.37.996.608 2.296.07 2.572-1.065z\"/><path stroke-linecap=\"round\" stroke-linejoin=\"round\" stroke-width=\"2\" d=\"M15 12a3 3 0 11-6 0 3 3 0 016 0z\"/></svg>"},
        {"title": _("Mobile-first pages"), "desc": _("Menus and checkout are optimized for phones and tablets."), "icon": "<svg class=\"h-6 w-6\" fill=\"none\" stroke=\"currentColor\" viewBox=\"0 0 24 24\"><path stroke-linecap=\"round\" stroke-linejoin=\"round\" stroke-width=\"2\" d=\"M12 18h.01M8 21h8a2 2 0 002-2V5a2 2 0 00-2-2H8a2 2 0 00-2 2v14a2 2 0 002 2z\"/></svg>"},
        {"title": _("Role-ready panel"), "desc": _("Invite staff with roles: admin, manager, or view-only."), "icon": "<svg class=\"h-6 w-6\" fill=\"none\" stroke=\"currentColor\" viewBox=\"0 0 24 24\"><path stroke-linecap=\"round\" stroke-linejoin=\"round\" stroke-width=\"2\" d=\"M12 4.354a4 4 0 110 5.292M15 21H3v-1a6 6 0 0112 0v1zm0 0h6v-1a6 6 0 00-9-5.197M13 7a4 4 0 11-8 0 4 4 0 018 0z\"/></svg>"},
        {"title": _("Conversion focused UI"), "desc": _("Clean design and clear CTAs to maximize add-to-cart and checkout."), "icon": "<svg class=\"h-6 w-6\" fill=\"none\" stroke=\"currentColor\" viewBox=\"0 0 24 24\"><path stroke-linecap=\"round\" stroke-linejoin=\"round\" stroke-width=\"2\" d=\"M13 10V3L4 14h7v7l9-11h-7z\"/></svg>"},
    ]
    faqs = [
        {"q": _("Can I use my own domain?"), "a": _("Yes. You can connect a custom domain (e.g. menu.yourrestaurant.com) from the settings panel.")},
        {"q": _("Is there a mobile app for staff?"), "a": _("The panel is fully responsive; you can use it from any browser. Native apps are on our roadmap.")},
        {"q": _("How do I print QR codes?"), "a": _("Generate QR codes from the dashboard and download as PNG or SVG. Print on table tents or stickers.")},
        {"q": _("Do you integrate with POS?"), "a": _("We support webhooks and an API so you can push orders to your POS or kitchen display system.")},
    ]
    return render(request, "pages/features.html", {"feature_list": feature_list, "faqs": faqs})


def how_it_works(request):
    steps = [
        {"num": 1, "title": _("Set up your menu"), "desc": _("Create categories, add dishes with prices and photos, and set availability."), "detail": _("Drag-and-drop reorder, bulk edit, or import from spreadsheet.")},
        {"num": 2, "title": _("Generate your QR"), "desc": _("Print QR codes for each table or area. Customers scan to open your menu."), "detail": _("Download PNG or SVG, print on table tents or stickers.")},
        {"num": 3, "title": _("Get online orders"), "desc": _("Customers browse, add to cart, and checkout. You receive and fulfill orders."), "detail": _("Optional: connect to POS or kitchen display.")},
    ]
    return render(request, "pages/how_it_works.html", {"steps": steps})


def pricing(request):
    """Single annual plan: €200 + 19% VAT = €238 total. Motivating benefits for restaurant owners."""
    plan = {
        "price_eur": "200",
        "price_with_vat_eur": "238",
        "features": [
            _("QR menu — customers scan and browse your menu on their phone"),
            _("Unlimited menu items and categories"),
            _("Unlimited QR codes for tables and takeaway"),
            _("Online ordering — guests order and pay from the same link"),
            _("Customizable themes to match your brand"),
            _("Campaigns & discounts (happy hour, daily specials)"),
            _("Multilingual menu support"),
            _("Real-time updates — change prices and availability instantly"),
            _("Basic analytics — see what sells"),
            _("Email & WhatsApp support"),
        ],
    }
    benefits = [
        {"title": _("Win more orders"), "text": _("Guests order directly from the QR menu. No waiting for staff—faster turnover and higher revenue.")},
        {"title": _("Look professional"), "text": _("A clean digital menu and your own domain build trust. Stand out from competitors still using paper.")},
        {"title": _("One subscription, everything included"), "text": _("No per-order fees or hidden costs. One annual fee covers menu, ordering, and support.")},
        {"title": _("Launch in minutes"), "text": _("Add your dishes, print a QR code, and go live. No IT or design skills needed.")},
    ]
    faqs = [
        {"q": _("What is included in the price?"), "a": _("Everything: QR menu, online ordering, unlimited items and QR codes, campaigns, custom domain option, themes, and support. One annual subscription, no per-order fees.")},
        {"q": _("Is there a free trial?"), "a": _("Yes. Start with a free trial to build your menu and test ordering. No card required until you go live.")},
        {"q": _("Why 19% VAT?"), "a": _("We are VAT-registered in the EU. If you are in the EU and liable for VAT, a 19 percent VAT charge is added at checkout (total €238/year). If you are outside the EU or VAT-exempt, the amount may differ.")},
    ]
    get_started_url = None
    if request.user.is_authenticated:
        admin = BusinessAdmin.objects.filter(auth_user=request.user).first()
        if admin:
            get_started_url = f"/business-menu/subscribe/checkout/?admin_id={admin.id}"
    if not get_started_url:
        from django.urls import reverse
        get_started_url = reverse("register")
    return render(request, "pages/pricing.html", {"plan": plan, "benefits": benefits, "faqs": faqs, "get_started_url": get_started_url})


def privacy_policy(request):
    return render(request, "pages/privacy_policy.html")


def terms_conditions(request):
    return render(request, "pages/terms_conditions.html")


def impressum(request):
    return render(request, "pages/impressum.html")


def account_delete(request):
    return render(request, "pages/account_delete.html")


def contact(request):
    turnstile_site_key = getattr(django_settings, "TURNSTILE_SITE_KEY", "")
    if request.method != "POST":
        return render(request, "pages/contact.html", {"turnstile_site_key": turnstile_site_key})

    data = request.POST
    ip = get_client_ip(request)
    if not csrf_origin_allowed(request):
        messages.error(request, _("Security check failed. Please reload the page and try again."))
        return HttpResponse("security_check_failed", status=403)
    if is_honeypot_filled(data):
        messages.success(request, _("Thanks. If your message needs a reply, we will contact you."))
        return HttpResponse("ok", status=200)
    if turnstile_required() and not verify_turnstile(data.get("cf-turnstile-response", ""), remoteip=ip):
        messages.error(request, _("Security check failed. Please try again."))
        return HttpResponse("security_check_failed", status=400)

    try:
        sender_email = validate_recipient_email(data.get("email", ""))
        name = validate_header_value(data.get("name", ""), max_length=120)
        subject = validate_header_value(data.get("subject", ""), max_length=140)
        message = validate_message_text(data.get("message", ""), max_length=3000)
    except Exception:
        messages.error(request, _("Please check the form fields and try again."))
        return render(request, "pages/contact.html", {"turnstile_site_key": turnstile_site_key}, status=400)
    if not name or not subject or not message:
        messages.error(request, _("Please complete all fields."))
        return render(request, "pages/contact.html", {"turnstile_site_key": turnstile_site_key}, status=400)

    allowed, reason = check_email_action("contact_support", normalize_email_address(sender_email), request=request)
    if not allowed:
        messages.error(request, _("Too many messages. Please try again later."))
        return render(request, "pages/contact.html", {"turnstile_site_key": turnstile_site_key}, status=429)
    if not acquire_email_cooldown("contact_support", sender_email):
        messages.error(request, _("Please wait before sending another message."))
        return render(request, "pages/contact.html", {"turnstile_site_key": turnstile_site_key}, status=429)

    admin_email = validate_recipient_email(getattr(django_settings, "CONTACT_ADMIN_EMAIL", "qrmenu@mybonusberlin.com"))
    body = "\n".join([
        "New contact form message",
        "",
        f"Name: {name}",
        f"Email: {sender_email}",
        f"IP fingerprint: {fingerprint(ip, 'ip')}",
        "",
        message,
    ])
    safe_send_mail(
        action="contact_support",
        subject=f"Contact form: {subject}",
        message=body,
        from_email=getattr(django_settings, "BONUS_FROM_EMAIL", getattr(django_settings, "DEFAULT_FROM_EMAIL", "")),
        recipient_list=[admin_email],
        fail_silently=False,
    )
    messages.success(request, _("Thanks. If your message needs a reply, we will contact you."))
    return render(request, "pages/contact.html", {"turnstile_site_key": turnstile_site_key})


SERVICE_PAGES = [
    {
        "slug": "ai-menu-import",
        "title": _("AI Menu Import"),
        "tagline": _("Turn paper menus into digital menus in minutes."),
        "summary": _("Upload a photo or PDF and let AI extract dish names, descriptions, and prices automatically."),
        "hero_image": "https://images.unsplash.com/photo-1489515217757-5fd1be406fef?w=1400&q=80",
        "benefits": [
            _("Save hours of manual typing"),
            _("Launch your QR menu faster"),
            _("Reduce human data-entry errors"),
        ],
    },
    {
        "slug": "customizable-themes",
        "title": _("Customizable Themes"),
        "tagline": _("Match your menu design to your restaurant brand."),
        "summary": _("Choose from modern themes and customize colors, typography, and layout in a few clicks."),
        "hero_image": "https://images.unsplash.com/photo-1558655146-9f40138edfeb?w=1400&q=80",
        "benefits": [
            _("Consistent brand identity"),
            _("Better visual experience for guests"),
            _("Faster edits with pre-built styles"),
        ],
    },
    {
        "slug": "dedicated-support",
        "title": _("Dedicated Support"),
        "tagline": _("Real help when you need it most."),
        "summary": _("Our team helps with setup, menu updates, and optimization so your staff can focus on service."),
        "hero_image": "https://images.unsplash.com/photo-1521737604893-d14cc237f11d?w=1400&q=80",
        "benefits": [
            _("Priority support for urgent issues"),
            _("Faster onboarding for new branches"),
            _("Better uptime and smoother operations"),
        ],
    },
    {
        "slug": "menu-creation",
        "title": _("Menu Creation"),
        "tagline": _("Build clean, organized menus your guests love."),
        "summary": _("Create categories, add dish photos, set prices, and reorder items with a simple dashboard."),
        "hero_image": "https://images.unsplash.com/photo-1517248135467-4c7edcad34c4?w=1400&q=80",
        "benefits": [
            _("Unlimited menu items"),
            _("Quick editing for daily changes"),
            _("Clear structure for better ordering"),
        ],
    },
    {
        "slug": "multi-service-management",
        "title": _("Multi-Service Management"),
        "tagline": _("Run dine-in, takeaway, and delivery from one panel."),
        "summary": _("Manage service types, availability, and order flow in one place without switching tools."),
        "hero_image": "https://images.unsplash.com/photo-1556742049-0cfed4f6a45d?w=1400&q=80",
        "benefits": [
            _("One dashboard for all channels"),
            _("Less staff confusion"),
            _("Higher operational speed"),
        ],
    },
    {
        "slug": "multilingual-support",
        "title": _("Multilingual Support"),
        "tagline": _("Serve local and international guests better."),
        "summary": _("Offer your menu in multiple languages and let customers switch language instantly."),
        "hero_image": "https://images.unsplash.com/photo-1455390582262-044cdead277a?w=1400&q=80",
        "benefits": [
            _("Better guest experience for tourists"),
            _("Fewer ordering mistakes"),
            _("Higher conversion on the menu page"),
        ],
    },
    {
        "slug": "online-ordering",
        "title": _("Online Ordering"),
        "tagline": _("Take orders directly from the QR menu."),
        "summary": _("Guests browse, add to cart, and checkout from their phone with a smooth mobile-first flow."),
        "hero_image": "https://images.unsplash.com/photo-1522202176988-66273c2fd55f?w=1400&q=80",
        "benefits": [
            _("Increase average order value"),
            _("Reduce table waiting time"),
            _("Capture more takeaway orders"),
        ],
    },
    {
        "slug": "pdf-export",
        "title": _("PDF Export"),
        "tagline": _("Keep digital and printed menus in sync."),
        "summary": _("Export your latest menu as PDF for table cards, flyers, and offline sharing."),
        "hero_image": "https://images.unsplash.com/photo-1517842645767-c639042777db?w=1400&q=80",
        "benefits": [
            _("Ready-to-print output"),
            _("Consistent branding across channels"),
            _("Simple backup of menu data"),
        ],
    },
    {
        "slug": "real-time-updates",
        "title": _("Real-Time Updates"),
        "tagline": _("Update prices and stock instantly."),
        "summary": _("Publish menu changes live in seconds so guests always see accurate information."),
        "hero_image": "https://images.unsplash.com/photo-1460925895917-afdab827c52f?w=1400&q=80",
        "benefits": [
            _("No stale menu data"),
            _("Fewer customer complaints"),
            _("Faster reaction to peak-hour demand"),
        ],
    },
    {
        "slug": "secure-payment-processing",
        "title": _("Secure Payment Processing"),
        "tagline": _("Accept payments safely and confidently."),
        "summary": _("Support secure online checkout with trusted gateways and encrypted transaction flow."),
        "hero_image": "https://images.unsplash.com/photo-1563013544-824ae1b704d3?w=1400&q=80",
        "benefits": [
            _("Safer transactions"),
            _("More trust from customers"),
            _("Higher checkout completion"),
        ],
    },
    {
        "slug": "smart-order-management",
        "title": _("Smart Order Management"),
        "tagline": _("Track every order in one clean queue."),
        "summary": _("Filter by status, prioritize prep, and keep front-of-house and kitchen fully synchronized."),
        "hero_image": "https://images.unsplash.com/photo-1461344577544-4e5dc9487184?w=1400&q=80",
        "benefits": [
            _("Clear workflow for staff"),
            _("Faster fulfillment"),
            _("Improved customer satisfaction"),
        ],
    },
]


def services(request):
    """Services hub page with cards linking to each dedicated service page."""
    return render(request, "pages/services.html", {"service_pages": SERVICE_PAGES})


def service_detail(request, service_slug):
    """Dedicated marketing page for a single service."""
    service = next((item for item in SERVICE_PAGES if item["slug"] == service_slug), None)
    if not service:
        raise Http404("Service not found")
    return render(
        request,
        "pages/service_detail.html",
        {"service": service, "service_pages": SERVICE_PAGES},
    )


def restaurants_list(request):
    """صفحهٔ لیست رستوران‌ها / کافه‌ها به صورت کارت."""
    restaurants = list(Restaurant.objects.filter(is_active=True).order_by("name"))
    for restaurant in restaurants:
        restaurant.public_media = get_restaurant_public_media(restaurant)
    return render(request, "pages/restaurants_list.html", {"restaurants": restaurants})


def _ensure_restaurant_settings_columns():
    """اگر ستون‌های has_delivery و ... در جدول نباشند (مایگریشن روی سرور اجرا نشده)، با raw SQL اضافه می‌کند."""
    from django.db import connection
    vendor = connection.vendor
    if vendor != "postgresql":
        return
    with connection.cursor() as cursor:
        cursor.execute("""
            SELECT column_name FROM information_schema.columns
            WHERE table_name = 'business_menu_restaurantsettings' AND column_name = 'has_delivery';
        """)
        if cursor.fetchone():
            return
        for col, default in [
            ("has_delivery", "false"),
            ("allow_payment_cash", "true"),
            ("allow_payment_online", "true"),
        ]:
            cursor.execute(
                f"ALTER TABLE business_menu_restaurantsettings ADD COLUMN IF NOT EXISTS {col} boolean DEFAULT {default} NOT NULL;"
            )


def build_restaurant_menu_context(request, restaurant, restaurant_id: int) -> dict:
    """Shared template context for production menu pages (by numeric id or resolved public_slug)."""
    settings_obj, _ = RestaurantSettings.objects.get_or_create(
        restaurant=restaurant,
        defaults={
            "show_prices": True,
            "show_images": True,
            "show_descriptions": True,
            "show_serial": False,
            "has_delivery": False,
            "allow_payment_cash": True,
            "allow_payment_online": True,
        },
    )
    if settings_obj.menu_theme_id is None:
        classic = MenuTheme.objects.filter(slug="classic", is_active=True).first()
        if classic:
            settings_obj.menu_theme = classic
            settings_obj.save(update_fields=["menu_theme"])
    theme_slug = "theme--classic"
    if settings_obj.menu_theme and getattr(settings_obj.menu_theme, "slug", None):
        theme_slug = f"theme--{settings_obj.menu_theme.slug}"

    items = (
        MenuItem.objects.filter(restaurant=restaurant, is_available=True)
        .select_related("category")
        .prefetch_related("images", "images__cloudinary_image")
    )
    if getattr(settings_obj, "show_serial", False):
        if items.exclude(serial__isnull=True).exclude(serial="").exists():
            items = items.order_by("serial", "order", "name")
        else:
            items = items.order_by("order", "name")
    else:
        items = items.order_by("order", "name")
    show_images = getattr(settings_obj, "show_images", True)
    menu_cards, menu_sections, category_list = build_public_menu_collections(
        request, restaurant, list(items), show_images=show_images
    )
    public_media = get_restaurant_public_media(restaurant)

    restaurant_hours = getattr(settings_obj, "opening_hours", None) or getattr(restaurant, "hours", None) or ""
    is_within_hours = is_within_opening_hours(settings_obj)
    scheduled_for = (request.GET.get("scheduled_for") or "").strip()
    # If customer chose a future time from schedule page, allow ordering even when "now" is closed
    if scheduled_for:
        from datetime import datetime
        try:
            dt = datetime.fromisoformat(scheduled_for.replace("Z", "+00:00").split("+")[0].split(".")[0])
            if dt > datetime.now() and is_datetime_within_hours(settings_obj, dt):
                is_within_hours = True
            else:
                scheduled_for = ""
        except (ValueError, TypeError):
            scheduled_for = ""
    # سبد و گزینه‌های سفارش برای پنل Orders (همان کلید سشن business_menu)
    cart_key = f"cart_restaurant_{restaurant.id}"
    cart_items = list(request.session.get(cart_key, []))
    stripe_ok = bool(getattr(django_settings, "STRIPE_SECRET_KEY", None))
    configured_online = bool(
        getattr(settings_obj, "allow_payment_online", True)
        or getattr(settings_obj, "online_payment_enabled", False)
        or getattr(settings_obj, "card_payment_enabled", False)
    )
    allow_online = configured_online and stripe_ok
    delivery_enabled = bool(
        getattr(settings_obj, "has_delivery", False)
        or getattr(settings_obj, "delivery_enabled", False)
    )
    reservation_policy = get_reservation_policy(restaurant)
    order_options = {
        "has_delivery": delivery_enabled,
        "allow_payment_cash": getattr(settings_obj, "allow_payment_cash", True),
        "allow_payment_online": allow_online,
        "online_ordering_enabled": bool(allow_online),
        "reservation_enabled": reservation_policy.enabled,
    }
    if (
        getattr(restaurant, "public_slug", "")
        and getattr(getattr(request, "resolver_match", None), "url_name", "") == "public_menu"
    ):
        reservation_url = reverse(
            "restaurant_reservation_slug", kwargs={"restaurant_slug": restaurant.public_slug}
        )
    else:
        reservation_url = reverse("restaurant_reservation", kwargs={"restaurant_id": restaurant_id})
    has_location = bool(getattr(restaurant, "has_map_location", False))
    google_maps_link = (restaurant.google_maps_url or "") if has_location else ""
    lat_s = ""
    lng_s = ""
    if has_location and restaurant.latitude is not None and restaurant.longitude is not None:
        lat_s = str(restaurant.latitude)
        lng_s = str(restaurant.longitude)
    apple_maps_link = ""
    if has_location and lat_s and lng_s:
        apple_maps_link = (
            f"https://maps.apple.com/?ll={lat_s},{lng_s}&q={quote(restaurant.name)}"
        )
    parts = [p for p in [restaurant.address, restaurant.postal_code, restaurant.city] if (p or "").strip()]
    location_address = ", ".join(parts) if parts else (restaurant.address or "")
    gmaps_key = getattr(django_settings, "GOOGLE_MAPS_API_KEY", "") or ""

    # Allergen legend: collect all codes that appear anywhere on this menu
    from business_menu.public_menu import allergen_details_for_codes as _allergen_details
    _all_codes_seen: set = set()
    for _card in menu_cards:
        for _c in (_card.get("allergens") or []):
            _all_codes_seen.add(_c)
    _lang = "en"
    if hasattr(request, "LANGUAGE_CODE") and request.LANGUAGE_CODE:
        _lc = str(request.LANGUAGE_CODE).lower()[:2]
        if _lc in ("de", "en", "tr", "ar"):
            _lang = _lc
    allergen_legend = _allergen_details(sorted(_all_codes_seen), lang=_lang)

    return {
        "restaurant": restaurant,
        "restaurant_hours": restaurant_hours,
        "is_within_hours": is_within_hours,
        "scheduled_for": scheduled_for,
        "schedule_url": f"/restaurants/{restaurant_id}/schedule/",
        "reservation_url": reservation_url,
        "orders_url": f"/restaurants/{restaurant_id}/orders/",
        "menu_cards": menu_cards,
        "menu_sections": menu_sections,
        "category_list": category_list,
        "banner_images": public_media["gallery_urls"],
        **public_media,
        "theme_slug": theme_slug,
        "settings": settings_obj,
        "packages": [],
        "cart_items": cart_items,
        "order_options": order_options,
        "has_location": has_location,
        "location_address": location_address,
        "google_maps_link": google_maps_link,
        "apple_maps_link": apple_maps_link,
        "embed_latitude": lat_s,
        "embed_longitude": lng_s,
        "google_maps_api_key": gmaps_key,
        "allergen_legend": allergen_legend,
        "menu_lang": _lang,
    }


def restaurant_menu(request, restaurant_id):
    """صفحهٔ منوی یک رستوران — تنظیمات و تم از اپ اعمال می‌شود."""
    try:
        _ensure_restaurant_settings_columns()
    except Exception:
        pass
    restaurant = get_object_or_404(
        Restaurant.objects.select_related("admin", "settings", "settings__menu_theme"),
        pk=restaurant_id,
        is_active=True,
    )
    return render(
        request,
        "pages/restaurant_menu.html",
        build_restaurant_menu_context(request, restaurant, restaurant_id),
    )


def restaurant_orders(request, restaurant_id):
    """Public order tracker page for a restaurant guest."""
    try:
        _ensure_restaurant_settings_columns()
    except Exception:
        pass
    restaurant = get_object_or_404(
        Restaurant.objects.select_related("admin", "settings", "settings__menu_theme"),
        pk=restaurant_id,
        is_active=True,
    )
    context = build_restaurant_menu_context(request, restaurant, restaurant_id)
    context["menu_url"] = f"/restaurants/{restaurant_id}/menu/"
    return render(request, "pages/restaurant_orders.html", context)


def public_menu(request, restaurant_slug):
    """Production menu when `public_slug` matches; otherwise demo payload for /m/<slug>/."""
    try:
        _ensure_restaurant_settings_columns()
    except Exception:
        pass
    db_restaurant = (
        Restaurant.objects.filter(is_active=True, public_slug=restaurant_slug)
        .select_related("admin", "settings", "settings__menu_theme")
        .first()
    )
    if db_restaurant:
        return render(
            request,
            "pages/restaurant_menu.html",
            build_restaurant_menu_context(request, db_restaurant, db_restaurant.id),
        )
    payload = _restaurant_payload(restaurant_slug)
    payload["checkout_url"] = f"/m/{restaurant_slug}/checkout/"
    payload["cart_items_json"] = json.dumps(payload["cart_items"])
    return render(request, "pages/public_menu.html", payload)


def checkout(request, restaurant_slug):
    payload = _restaurant_payload(restaurant_slug)
    payload["cart_items_json"] = json.dumps(payload["cart_items"])
    return render(request, "pages/checkout.html", payload)


def login_view(request):
    """GET: show login form. POST: email + password → authenticate restaurant owner, session login, redirect to panel."""
    if request.method == "POST":
        email = (request.POST.get("email") or "").strip()
        password = request.POST.get("password") or ""
        if not email or not password:
            return render(
                request,
                "pages/auth/login.html",
                {"error": "Email and password are required.", "email": email},
            )
        # Find BusinessAdmin by email, then get linked User
        admin = BusinessAdmin.objects.filter(email__iexact=email).first()
        if not admin:
            from django.contrib.auth.models import User
            user_by_email = User.objects.filter(email__iexact=email).first()
            if user_by_email:
                try:
                    admin = user_by_email.business_menu_admin
                except BusinessAdmin.DoesNotExist:
                    admin = None
        if not admin:
            return render(
                request,
                "pages/auth/login.html",
                {"error": "No restaurant account found with this email.", "email": email},
            )
        user = admin.auth_user
        if not user:
            return render(
                request,
                "pages/auth/login.html",
                {"error": "Account not set up. Please contact support.", "email": email},
            )
        auth_user = authenticate(request, username=user.username, password=password)
        if auth_user is not None:
            auth_login(request, auth_user)
            admin_id = admin.id
            return redirect(f"/panel/?admin_id={admin_id}")
        return render(
            request,
            "pages/auth/login.html",
            {"error": "Invalid password.", "email": email},
        )
    return render(request, "pages/auth/login.html", {})


def logout_view(request):
    """Log out the user and redirect to home."""
    auth_logout(request)
    return redirect("landing")


def payment_success_view(request):
    """Shown after successful Stripe Checkout redirect (preismenu.de/payment-success?session_id=...)."""
    session_id = request.GET.get("session_id", "")
    return render(request, "pages/payment_success.html", {"session_id": session_id})


def payment_cancel_view(request):
    """Shown when user cancels Stripe Checkout (preismenu.de/payment-cancel)."""
    return render(request, "pages/payment_cancel.html")


def forgot_password_view(request):
    """Forgot password: 3 steps (email → code → new password). Rendered as single page with JS steps."""
    return render(request, "pages/auth/forgot_password.html")


def register_view(request):
    from django.conf import settings
    from business_menu.models import PendingEmailVerification
    if request.GET.get("source") == "app":
        request.session["owner_signup_source"] = "app"
    signup_from_app = request.session.get("owner_signup_source") == "app"
    pending = None
    if signup_from_app and request.session.get("owner_signup_pending_id"):
        pending = PendingEmailVerification.objects.filter(
            pk=request.session["owner_signup_pending_id"], expires_at__gt=timezone.now(),
        ).first()
    return render(request, "pages/auth/register.html", {
        "turnstile_site_key": getattr(settings, "TURNSTILE_SITE_KEY", "") or "",
        "signup_from_app": signup_from_app,
        "signup_return_query": "?source=app" if signup_from_app else "",
        "signup_pending_email": pending.email if pending else "",
    })


def panel_dashboard(request):
    """Simple panel: plan status, payment/Stripe, app download links. Use ?admin_id=X to identify owner."""
    admin_id = request.GET.get("admin_id")
    if not admin_id and request.user.is_authenticated:
        admin = BusinessAdmin.objects.filter(auth_user=request.user).first()
        if admin:
            return redirect(f"/panel/?admin_id={admin.id}")
    if admin_id:
        try:
            admin = BusinessAdmin.objects.get(id=int(admin_id))
        except (ValueError, BusinessAdmin.DoesNotExist):
            admin = None
        if admin:
            entitlement = resolve_subscription_entitlement(admin)
            payment_status = admin.payment_status
            trial_active = entitlement["state"] == "trial" and entitlement["is_entitled"]
            subscription_active = entitlement["state"] == "active" and entitlement["is_entitled"]
            plan_active = entitlement["is_entitled"]
            expires_at = parse_datetime(entitlement["current_period_end"]) if entitlement["current_period_end"] else None
            from business_menu.stripe_views import connect_account_ready
            return render(
                request,
                "pages/panel/dashboard_simple.html",
                {
                    "admin": admin,
                    "admin_id": admin.id,
                    "restaurant_name": getattr(admin.restaurant, "name", "") if hasattr(admin, "restaurant") and admin.restaurant else "",
                    "plan_active": plan_active,
                    "payment_status": payment_status,
                    "trial_active": trial_active,
                    "subscription_active": subscription_active,
                    "expires_at": expires_at,
                    "stripe_connected": connect_account_ready(admin),
                    "subscribe_url": f"/business-menu/subscribe/checkout/?admin_id={admin.id}",
                    "connect_stripe_url": "/business-menu/connect/",
                },
            )
    # Fallback: show minimal dashboard without admin (e.g. link to login/register)
    return render(
        request,
        "pages/panel/dashboard_simple.html",
        {
            "admin": None,
            "admin_id": None,
            "restaurant_name": "",
            "plan_active": False,
            "payment_status": "",
            "trial_active": False,
            "subscription_active": False,
            "expires_at": None,
            "stripe_connected": False,
            "subscribe_url": "",
            "connect_stripe_url": "",
        },
    )


def panel_settings(request):
    admin = None
    if request.user.is_authenticated:
        admin = BusinessAdmin.objects.filter(auth_user=request.user).select_related("restaurant").first()
    if not admin:
        aid = request.GET.get("admin_id")
        if aid:
            try:
                admin = BusinessAdmin.objects.select_related("restaurant").get(id=int(aid))
            except (ValueError, BusinessAdmin.DoesNotExist):
                admin = None
    restaurant = getattr(admin, "restaurant", None) if admin else None
    profile_url = ""
    if restaurant:
        profile_url = f"/api/business-menu/restaurant-profile/{restaurant.id}/"
    return render(
        request,
        "pages/panel/settings.html",
        {
            "settings_crumbs": [{"label": "Panel", "url": "/panel/"}, {"label": "Settings", "url": ""}],
            "restaurant": restaurant,
            "google_maps_api_key": getattr(django_settings, "GOOGLE_MAPS_API_KEY", "") or "",
            "restaurant_profile_api_url": profile_url,
        },
    )


def panel_categories(request):
    payload = _restaurant_payload()
    payload["categories_crumbs"] = [{"label": "Panel", "url": "/panel/"}, {"label": "Categories", "url": ""}]
    return render(request, "pages/panel/categories.html", payload)


def panel_menu_items(request):
    payload = _restaurant_payload()
    payload["menu_items_crumbs"] = [{"label": "Panel", "url": "/panel/"}, {"label": "Menu Items", "url": ""}]
    return render(request, "pages/panel/menu_items_list.html", payload)


def panel_menu_item_form(request, item_id=None):
    payload = _restaurant_payload()
    selected_item = None
    if item_id is not None:
        selected_item = next((item for item in payload["menu_items"] if item["id"] == item_id), None)
    payload["item"] = selected_item
    payload["menu_item_form_crumbs"] = [
        {"label": "Panel", "url": "/panel/"},
        {"label": "Menu Items", "url": "/panel/menu-items/"},
        {"label": "Edit Item" if selected_item else "New Item", "url": ""},
    ]
    return render(request, "pages/panel/menu_item_form.html", payload)


def panel_campaigns(request):
    campaigns = [
        {"name": "Lunch Combo 20% Off", "status": "Active", "dates": "Mar 1 - Mar 20", "discount": "20%", "target": "Main Dishes"},
        {"name": "Happy Hour Drinks", "status": "Scheduled", "dates": "Mar 10 - Mar 30", "discount": "15%", "target": "Drinks"},
        {"name": "Dessert Friday", "status": "Expired", "dates": "Feb 1 - Feb 28", "discount": "10%", "target": "Desserts"},
    ]
    return render(
        request,
        "pages/panel/campaigns.html",
        {
            "campaigns": campaigns,
            "campaigns_crumbs": [{"label": "Panel", "url": "/panel/"}, {"label": "Campaigns", "url": ""}],
        },
    )


def restaurant_schedule(request, restaurant_id):
    """Schedule page: pick a future date/time when restaurant is open (for ordering when currently closed)."""
    restaurant = get_object_or_404(Restaurant, pk=restaurant_id, is_active=True)
    settings_obj, _ = RestaurantSettings.objects.get_or_create(
        restaurant=restaurant,
        defaults={
            "show_prices": True,
            "show_images": True,
            "show_descriptions": True,
            "show_serial": False,
            "has_delivery": False,
            "allow_payment_cash": True,
            "allow_payment_online": True,
        },
    )
    restaurant_hours = getattr(settings_obj, "opening_hours", None) or ""
    hours_json = getattr(settings_obj, "opening_hours_json", None) or []
    open_days = get_open_days(settings_obj) if hours_json else set(range(7))
    from datetime import datetime, date, timedelta, time as dt_time

    # Build next 14 days with their slots (simplified: one slot per day = first open/close)
    days_with_slots = []
    today = date.today()
    for i in range(14):
        d = today + timedelta(days=i)
        wd = d.weekday()
        if wd not in open_days:
            continue
        slots = get_slots_for_day(settings_obj, wd)
        if not slots:
            continue
        options = []
        for open_t, close_t in slots[:2]:
            start_dt = datetime.combine(d, open_t)
            end_dt = datetime.combine(d, close_t)
            if end_dt <= start_dt:
                end_dt += timedelta(days=1)
            t = start_dt
            while t < end_dt and len(options) < 12:
                if t > datetime.now():
                    options.append((t.isoformat(), t.strftime("%H:%M")))
                t += timedelta(minutes=60)
        if options:
            days_with_slots.append({"date": d, "date_label": d.strftime("%A, %b %d"), "options": options})
    return render(
        request,
        "pages/restaurant_schedule.html",
        {
            "restaurant": restaurant,
            "restaurant_hours": restaurant_hours,
            "days_with_slots": days_with_slots,
            "menu_url": f"/restaurants/{restaurant_id}/menu/",
        },
    )


def restaurant_reservation(request, restaurant_id=None, restaurant_slug=None):
    """Reservation page: pick date, time, guests; optional pre-order from cart. Shown only if reservation_enabled."""
    lookup = {"public_slug": restaurant_slug} if restaurant_slug else {"pk": restaurant_id}
    restaurant = get_object_or_404(
        Restaurant.objects.select_related("admin", "settings", "reservation_settings"),
        is_active=True,
        **lookup,
    )
    policy = get_reservation_policy(restaurant)
    if not policy.enabled:
        raise Http404("Reservations are not enabled for this restaurant.")
    try:
        settings_obj = restaurant.settings
    except RestaurantSettings.DoesNotExist:
        settings_obj = None
    restaurant_hours = getattr(settings_obj, "opening_hours", None) or ""
    from datetime import timedelta
    today = reservation_local_today(policy)
    calendar_days = []
    if today is not None:
        for i in range(policy.advance_days + 1):
            d = today + timedelta(days=i)
            date_value = d.isoformat()
            slots = reservation_slots(policy, d)
            reason = ""
            if date_value in policy.blocked_dates:
                reason = _("Holiday")
            elif d == today and policy.closed_today:
                reason = _("Closed today")
            elif not slots:
                reason = _("Closed")
            calendar_days.append({
                "date": date_value,
                "day": d.strftime("%a"),
                "label": d.strftime("%b %d"),
                "enabled": bool(slots),
                "reason": reason,
            })
    days_available = [day for day in calendar_days if day["enabled"]]
    first_reservation_date = days_available[0]["date"] if days_available else ""
    schedule_rows = []
    if isinstance(policy.schedule, dict):
        for day_name in DAY_NAMES:
            value = policy.schedule.get(day_name) or {}
            enabled = isinstance(value, dict) and value.get("enabled") is True
            schedule_rows.append({
                "day": _(day_name.capitalize()),
                "hours": f'{value.get("start", "")}–{value.get("end", "")}' if enabled else _("Closed"),
                "enabled": enabled,
            })
    floor_plan_image = ""
    try:
        if restaurant.reservation_settings.floor_plan_image:
            floor_plan_image = restaurant.reservation_settings.floor_plan_image.url
    except Exception:
        pass
    cart_key = f"cart_restaurant_{restaurant.id}"
    cart_items = list(request.session.get(cart_key, []))
    cart_items_json = json.dumps(cart_items)
    stripe_ok = bool(getattr(django_settings, "STRIPE_SECRET_KEY", None))
    allow_online = getattr(settings_obj, "allow_payment_online", True) and stripe_ok
    menu_url = (
        reverse("public_menu", kwargs={"restaurant_slug": restaurant.public_slug})
        if restaurant_slug
        else reverse("restaurant_menu", kwargs={"restaurant_id": restaurant.id})
    )
    return render(
        request,
        "pages/restaurant_reservation.html",
        {
            "restaurant": restaurant,
            "restaurant_hours": restaurant_hours,
            "days_available": days_available,
            "calendar_days": calendar_days,
            "schedule_rows": schedule_rows,
            "floor_plan_image": floor_plan_image,
            "total_tables": policy.capacity,
            "max_guests_per_reservation": policy.max_guests,
            "cart_items_json": cart_items_json,
            "allow_payment_online": allow_online,
            "menu_url": menu_url,
            "first_reservation_date": first_reservation_date,
            "reservation_configuration_error": "" if today is not None else _("Online reservation is temporarily unavailable. Please contact the restaurant."),
            "reservation_request_id": str(uuid.uuid4()),
        },
    )


def order_payment(request, restaurant_id, order_id):
    """Stripe Connect payment page for an order. Online payment only if restaurant has Stripe Connect."""
    restaurant = get_object_or_404(
        Restaurant.objects.select_related("admin"),
        pk=restaurant_id,
        is_active=True,
    )
    order = get_object_or_404(Order, pk=order_id, restaurant=restaurant)
    if not request.session.session_key or order.session_key != request.session.session_key:
        raise Http404
    if order.payment_method != "online":
        return render(
            request,
            "pages/order_payment.html",
            {"restaurant": restaurant, "order": order, "error": "This order is not for online payment."},
            status=400,
        )
    if str(order.status) not in ("pending", "paid"):
        return render(
            request,
            "pages/order_payment.html",
            {"restaurant": restaurant, "order": order, "error": "This order is already completed or cancelled."},
            status=400,
        )
    admin = getattr(restaurant, "admin", None)
    stripe_connected = bool(admin and getattr(admin, "stripe_account_id", None))
    stripe_configured = bool(getattr(django_settings, "STRIPE_SECRET_KEY", None))
    stripe_accepts_order_payments = stripe_configured
    checkout_session_id = request.GET.get("session_id", "")
    if checkout_session_id and stripe_configured:
        try:
            from business_menu.stripe_views import _verify_checkout_session
            _verify_checkout_session(order, checkout_session_id)
        except Exception:
            import logging
            logging.getLogger(__name__).warning("Order payment verification failed for order %s", order.id, exc_info=True)
    payment_success = order.payments.filter(status="succeeded").exists()
    delivery_phone = ""
    delivery_address = ""
    for line in (order.notes or "").splitlines():
        if line.startswith("Delivery phone: "):
            delivery_phone = line.partition(": ")[2]
        elif line.startswith("Delivery address: "):
            delivery_address = line.partition(": ")[2]
    return render(
        request,
        "pages/order_payment.html",
        {
            "restaurant": restaurant,
            "order": order,
            "order_items": order.items_json if getattr(order, "items_json", None) else [],
            "total_amount": order.total_amount,
            "currency": order.currency or "EUR",
            "payment_success": payment_success,
            "payment_cancel": request.GET.get("payment") == "cancel",
            "checkout_session_id": checkout_session_id,
            "delivery_phone": delivery_phone,
            "delivery_address": delivery_address,
            "stripe_connected": stripe_connected,
            "stripe_accepts_order_payments": stripe_accepts_order_payments,
            "stripe_configured": stripe_configured,
            "stripe_publishable_key": getattr(django_settings, "STRIPE_PUBLISHABLE_KEY", "") or "",
            "create_payment_intent_url": "/api/business-menu/api/create-order-payment-intent/",
            "create_checkout_session_url": "/api/business-menu/api/create-order-checkout-session/",
        },
    )


def error_404(request, exception):
    return render(request, "errors/404.html", status=404)


def error_500(request):
    return render(request, "errors/500.html", status=500)
