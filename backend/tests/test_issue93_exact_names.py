# ruff: noqa: F811
"""Issue #93 owner clarification: every visible name is the EXACT value saved in the Admin.

Admin save → database → bot texts, Home title, service screens, QR caption, payment page and
Admin profile show the saved value unchanged, also right after an edit; a customer-chosen
service label wins for that service's title while the plan/TestOffer name stays exact; a new
value that names the project is refused with the explained code `internal_name`.
"""

from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_admin_core import key
from test_issue93_brand_guard import _offer, _trial
from test_phase4a_bot import phase_data  # noqa: F401

from flexvpn import catalog, service_labels, test_offers
from flexvpn.models import Product, ProvisioningProfile, TestOfferVersion
from flexvpn.telegram_bot.dashboard import customer_title

pytestmark = pytest.mark.integration
INTERNAL = "Flex" + "VPN"


def _brand(browser, name, revision):
    saved = browser.post(
        "/admin/brand", headers=key(), json={"brand": {"name": name}, "expected_revision": revision}
    )
    assert saved.status_code == 200, saved.text
    return saved.json()["revision"]


def test_brand_is_shown_exactly_everywhere_and_follows_every_edit(phase_data, phase2_browser):
    domain = phase_data.domain
    # Unconfigured: neutral wording, never the internal name and never an invented brand.
    assert domain.texts(("dashboard_title",))["dashboard_title"] == "داشبورد"
    assert phase2_browser.get("/public/brand").json()["name"] == ""
    revision = None
    for name in ("آزومی‌نت", "Azumi VPN", "نت یار"):
        revision = _brand(phase2_browser, name, revision)
        # Exactly the saved value, immediately (no cache serves the previous brand).
        assert domain.texts(("dashboard_title",))["dashboard_title"] == f"داشبورد {name}"
        assert phase2_browser.get("/public/brand").json()["name"] == name
        assert phase2_browser.get("/admin/me").json()["brand"] == name
        assert domain.dashboard(phase_data.actor).brand == name  # Home image title / cache key
        assert customer_title(name) == name


def test_plan_and_test_offer_names_are_exact_and_follow_admin_renames(
    engine, phase_data, phase2_owner
):
    domain, actor = phase_data.domain, phase_data.actor
    first, second = phase_data.first_service, phase_data.second_service
    with Session(engine) as s:
        original = s.get(Product, phase_data.product_id).name
    assert domain.service(actor, first).label == original
    assert domain.service(actor, second).label == f"{original}-2"  # owner decision A suffix
    # The customer names the second service; the plan name stays the Admin's.
    with Session(engine) as s, s.begin():
        proposal = service_labels.propose_label(s, actor, second, "خانه")
    with Session(engine) as s, s.begin():
        service_labels.confirm_label(s, actor, proposal.id)
    renamed = "پلن طلایی ۳۰ روزه"
    with Session(engine) as s, s.begin():
        catalog.update_product(
            s, phase2_owner.principal, phase_data.product_id, catalog.ProductInput(name=renamed)
        )
    one, two = domain.service(actor, first), domain.service(actor, second)
    assert (one.label, one.plan_name) == (renamed, renamed)  # automatic label follows exactly
    assert (two.label, two.plan_name) == ("خانه", renamed)  # customer's choice preserved
    assert domain.qr_name(actor, first) == renamed and domain.qr_name(actor, second) == "خانه"
    assert renamed in {
        plan.name for c in domain.categories(actor) for plan in domain.plans(actor, c.id)
    }

    # A TestOffer: the service shows the offer's current name; earlier versions stay history.
    offer = _offer(engine, phase2_owner, "تست آلمان")
    trial = _trial(engine, actor.user_id, offer)
    assert (domain.service(actor, trial).label, domain.service(actor, trial).plan_name) == (
        "تست آلمان",
        "تست آلمان",
    )
    with Session(engine) as s, s.begin():
        profile = s.scalar(select(ProvisioningProfile.id).limit(1))
        test_offers.publish_terms(
            s,
            phase2_owner.principal,
            offer,
            test_offers.TermsInput(
                display_name="تست ویژهٔ هلند",
                profile_id=profile,
                traffic_bytes=2_000_000_000,
                duration_seconds=86400,
            ),
        )
    view = domain.service(actor, trial)
    assert (view.label, view.plan_name) == ("تست ویژهٔ هلند", "تست ویژهٔ هلند")
    assert [o.name for o in domain.test_offer_views(actor)] == []  # already claimed
    with Session(engine) as s:
        history = s.scalars(
            select(TestOfferVersion.display_name)
            .where(TestOfferVersion.offer_id == offer)
            .order_by(TestOfferVersion.version_number)
        ).all()
    assert history == ["تست آلمان", "تست ویژهٔ هلند"]


def test_legacy_unsafe_name_is_neutral_until_the_admin_renames_it(engine, phase_data, phase2_owner):
    """An older stored «تست FlexVPN» is shown without the name; once the Admin saves a new
    name, the service shows exactly that name (owner-controlled remediation)."""
    domain, actor = phase_data.domain, phase_data.actor
    offer = _offer(engine, phase2_owner, f"تست {INTERNAL}")
    trial = _trial(engine, actor.user_id, offer)
    view = domain.service(actor, trial)
    assert (view.label, view.plan_name) == ("تست", "تست")
    with Session(engine) as s, s.begin():
        profile = s.scalar(select(ProvisioningProfile.id).limit(1))
        test_offers.publish_terms(
            s,
            phase2_owner.principal,
            offer,
            test_offers.TermsInput(
                display_name="تست رایگان آزومی",
                profile_id=profile,
                traffic_bytes=1_000_000_000,
                duration_seconds=86400,
            ),
        )
    view = domain.service(actor, trial)
    assert (view.label, view.plan_name) == ("تست رایگان آزومی", "تست رایگان آزومی")


def test_new_admin_values_naming_the_project_are_refused_with_an_explained_code(
    phase_data, phase2_browser
):
    category = phase2_browser.post(
        "/admin/catalog/categories", headers=key(), json={"name": "ویژه"}
    ).json()["id"]
    requests = [
        ("/admin/brand", {"brand": {"name": INTERNAL}, "expected_revision": None}),
        ("/admin/brand", {"brand": {"name": "آزومی", "short_description": "ربات فلکس"}}),
        ("/admin/catalog/categories", {"name": f"پلن‌های {INTERNAL}"}),
        (f"/admin/catalog/categories/{category}/products", {"name": "Flex OS ماهانه"}),
        (
            "/admin/test-offers",
            {
                "terms": {
                    "display_name": f"تست {INTERNAL}",
                    "profile_id": str(uuid4()),
                    "traffic_bytes": 1,
                    "duration_seconds": 1,
                }
            },
        ),
        ("/admin/content/texts/welcome", {"text": f"به {INTERNAL} خوش آمدید"}),
        ("/admin/customer-controls/support", {"label": "پشتیبانی فلکس", "message": ""}),
    ]
    for path, body in requests:
        response = phase2_browser.post(path, headers=key(), json=body)
        assert (response.status_code, response.json()) == (409, {"detail": "internal_name"}), path
    # The same values without the name are saved exactly as typed.
    saved = phase2_browser.post(
        f"/admin/catalog/categories/{category}/products",
        headers=key(),
        json={"name": "آزومی ماهانه"},
    )
    assert saved.status_code == 201 and saved.json()["name"] == "آزومی ماهانه"
