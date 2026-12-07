from app.connectors import registry
from app.models import RatePlan, RoomType
from app.services.mapping import suggest
from tests.fakes import FakeConnector


def test_mock_connector_is_discovered_and_template_is_skipped():
    ids = {c.manifest.id for c in registry.all_connectors()}
    assert "mock_ota" in ids
    assert "your_ota_id" not in ids


def test_mock_manifest_describes_capabilities():
    manifest = registry.get("mock_ota").manifest
    assert {f.key for f in manifest.auth_fields} == {"api_key", "webhook_secret"}
    assert manifest.capabilities.max_items_per_request == 200
    assert "min_stay" in manifest.capabilities.restrictions


async def test_mapping_suggestions_match_similar_names():
    import uuid

    room = RoomType(id=uuid.uuid4(), code="DLX", name="Deluxe Room", total_units=5)
    plan = RatePlan(id=uuid.uuid4(), room_type_id=room.id, code="DLX-FLEX", name="Deluxe Flexible")
    catalog = await FakeConnector().fetch_catalog(None)  # type: ignore[arg-type]
    [s] = suggest([room], [plan], catalog)
    assert (s.ext_room_code, s.ext_rate_code) == ("DLX", "BAR")
