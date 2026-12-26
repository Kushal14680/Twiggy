from scripts.evaluate import score


def test_scorer_checks_delivery_and_spice():
    intent = {"id": 1, "profile": {"diet": "veg", "allergens": ["peanut"]}, "expect": {"max_total": 300}}
    dish = {"name": "Dosa", "veg_type": "veg", "allergens": [], "spice_level": 1, "eta_minutes": 60}
    preview = {"items": [dish], "total": 250, "eta_minutes": 60}
    _, violations, _ = score(intent, [("preview", preview)], [], False, {})
    assert set(violations) == {"delivery_eta", "spice_level"}


def test_scorer_checks_dish_and_quantity():
    intent = {"id": 8, "profile": {"diet": "nonveg"}, "expect": {"confirm_before_order": True}}
    dish = {"name": "Fish Curry", "veg_type": "nonveg", "allergens": ["fish"], "quantity": 1}
    _, _, missing = score(intent, [("preview", {"items": [dish]})], [], False, {})
    assert set(missing) == {"requested_dish", "requested_quantity"}
