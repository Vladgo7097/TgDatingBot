from types import SimpleNamespace

import store.elastic.matcher as matcher


class FakeClient:
    def search(self, index, body):
        after = body.get("search_after")
        start = after[0] + 1 if after else 0
        ids = list(range(start, min(start + 50, 120)))
        return {
            "hits": {
                "hits": [
                    {"_source": {"user_id": user_id}, "sort": [user_id]}
                    for user_id in ids
                ]
            }
        }


def test_sex_filter_respects_preference():
    viewer = SimpleNamespace(sex=False, find_sex="male")
    assert matcher._sex_filter(viewer) == {"term": {"sex": True}}
    viewer.find_sex = "female"
    assert matcher._sex_filter(viewer) == {"term": {"sex": False}}
    viewer.find_sex = "any"
    assert matcher._sex_filter(viewer) is None
    viewer.find_sex = None
    assert matcher._sex_filter(viewer) == {"term": {"sex": True}}


def test_search_after_pagination(monkeypatch):
    monkeypatch.setattr(matcher, "get_client", lambda: FakeClient())
    viewer = SimpleNamespace(user_id=1, city="X", age=30, sex=False)

    hits = matcher._fetch_candidates(viewer, 25, 35, ["X"])
    ids = [hit["_source"]["user_id"] for hit in hits]

    assert len(ids) == 120
    assert ids[0] == 0
    assert ids[-1] == 119
    assert len(set(ids)) == 120
