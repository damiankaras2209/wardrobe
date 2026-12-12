from tests.helpers import call, drain, png


def setup_profile(base, name):
    pid = call(base, "POST", "/api/profiles", {"name": name})[1]["id"]
    ids = []
    for n, cat in [("Shirt", "top"), ("Jeans", "bottom"), ("Boots", "shoes")]:
        ids.append(call(base, "POST", f"/api/profiles/{pid}/items", fields={"name": n, "category": cat}, photo=png())[1]["id"])
    return pid, ids


def test_outfit_crud(base):
    drain(base)
    pid, (shirt, jeans, boots) = setup_profile(base, "Outfit CRUD")
    s, o = call(base, "POST", f"/api/profiles/{pid}/outfits", {"name": "Casual", "item_ids": [shirt, jeans, shirt]})
    assert s == 201 and o["name"] == "Casual"
    assert [i["name"] for i in o["items"]] == ["Shirt", "Jeans"]  # duplicates dropped, order kept
    assert o["items"][0]["thumb_url"].endswith(".webp")

    s, o2 = call(base, "PATCH", f"/api/outfits/{o['id']}", {"item_ids": [boots, jeans]})
    assert s == 200 and [i["name"] for i in o2["items"]] == ["Boots", "Jeans"] and o2["name"] == "Casual"
    assert call(base, "PATCH", f"/api/outfits/{o['id']}", {"name": "Evening"})[1]["name"] == "Evening"
    assert len(call(base, "GET", f"/api/profiles/{pid}/outfits")[1]) == 1

    assert call(base, "DELETE", f"/api/outfits/{o['id']}")[0] == 204
    assert call(base, "GET", f"/api/profiles/{pid}/outfits")[1] == []
    assert call(base, "DELETE", f"/api/outfits/{o['id']}")[0] == 404
    assert call(base, "PATCH", "/api/outfits/9999", {"name": "x"})[0] == 404


def test_outfit_validation(base):
    drain(base)
    pid, (shirt, *_) = setup_profile(base, "Outfit validation")
    other, (foreign, *_) = setup_profile(base, "Outfit other")
    path = f"/api/profiles/{pid}/outfits"
    assert call(base, "POST", path, {"item_ids": []})[0] == 400
    assert call(base, "POST", path, {"name": "x"})[0] == 400
    assert call(base, "POST", path, {"item_ids": ["abc"]})[0] == 400
    assert call(base, "POST", path, {"item_ids": [foreign]})[0] == 400  # another profile's item
    assert call(base, "POST", path, {"item_ids": [shirt, 99999]})[0] == 400
    assert call(base, "POST", path, {"item_ids": list(range(1, 40))})[0] == 400
    assert call(base, "POST", "/api/profiles/9999/outfits", {"item_ids": [shirt]})[0] == 404
    assert call(base, "GET", path)[1] == []  # nothing half-saved


def test_deleting_item_or_profile_updates_outfits(base):
    drain(base)
    pid, (shirt, jeans, _) = setup_profile(base, "Outfit cascade")
    o = call(base, "POST", f"/api/profiles/{pid}/outfits", {"item_ids": [shirt, jeans]})[1]
    call(base, "DELETE", f"/api/items/{shirt}")
    assert [i["name"] for i in call(base, "GET", f"/api/profiles/{pid}/outfits")[1][0]["items"]] == ["Jeans"]
    call(base, "DELETE", f"/api/profiles/{pid}")
    assert call(base, "GET", f"/api/profiles/{pid}/outfits")[0] == 404
    assert call(base, "DELETE", f"/api/outfits/{o['id']}")[0] == 404  # gone with the profile
