from __future__ import annotations

import pytest

from desktop_reply_agent.product_home import (
    LightFieldMotionModel,
    ProductSelectionHome,
    ProductSurface,
    ProductSurfaceCatalog,
)


def test_product_home_surfaces_have_strictly_separated_visible_pages() -> None:
    catalog = ProductSurfaceCatalog()

    conversation = catalog.visible_tab_titles(ProductSurface.CONVERSATION)
    job_seeker = catalog.visible_tab_titles(ProductSurface.JOB_SEEKER)

    assert job_seeker == ("求职中心",)
    assert not any("招聘运营" in title or "自动面试控制台" in title for title in job_seeker)
    assert not any("HR招聘" in title or "求职" in title for title in conversation)
    assert set(conversation).isdisjoint(job_seeker)
    with pytest.raises(ValueError, match="unknown product surface"):
        catalog.get("hr_recruitment")


def test_product_home_hides_modules_outside_the_entitlement() -> None:
    catalog = ProductSurfaceCatalog(
        enabled_surfaces=(ProductSurface.CONVERSATION, ProductSurface.JOB_SEEKER)
    )

    assert tuple(item.surface for item in catalog.definitions) == (
        ProductSurface.CONVERSATION,
        ProductSurface.JOB_SEEKER,
    )


def test_product_home_rejects_unknown_surface() -> None:
    with pytest.raises(ValueError, match="unknown product surface"):
        ProductSurfaceCatalog().get("customer_and_hr_mixed")


def test_customer_service_surface_is_owned_by_the_standalone_product() -> None:
    with pytest.raises(ValueError, match="unknown product surface"):
        ProductSurfaceCatalog().get("korean_fandom_customer_service")


def test_product_home_uses_neutral_brand_until_product_name_is_decided() -> None:
    assert ProductSelectionHome.WINDOW_TITLE == "智能工作台"
    assert "NARA" not in ProductSelectionHome.WINDOW_TITLE


def test_product_home_light_field_is_real_motion_not_a_static_picture() -> None:
    first = LightFieldMotionModel.frame(720, 640, 0.0)
    second = LightFieldMotionModel.frame(720, 640, 0.8)

    assert len(first.curves) == 18
    assert all(len(curve) == 34 for curve in first.curves)
    assert len(first.particles) == 7
    assert first != second
    assert first.orb_center != second.orb_center
