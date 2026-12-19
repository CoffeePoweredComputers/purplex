"""The SPLICE catalog entry template (docs/integrations/splice-catalog-entry.json)
has the shape the catalog's upload validation accepts.

Mirrors CreateSLCItemDTO and the upload grouping of the SPLICE catalog
(CSSPLICE/splice-catalog, src/dtos/SLCItemDTO.ts and
src/controllers/ReviewController.ts, main at commit 18ea9c5, read
2026-12-19): items are picked by ``catalog_type == "SLCItem"``, the listed
fields are required non-empty strings or non-empty string arrays, and
``iframe_url`` must be a URL. Placeholders (``REPLACE...``) are filled in by
hand before an upload (docs/integrations/SPLICE.md).
"""

import json
import re
from urllib.parse import urlparse

import pytest
from django.urls import resolve

from tests.unit.test_settings_hygiene import REPO_ROOT

pytestmark = pytest.mark.unit

ENTRY = REPO_ROOT / "docs" / "integrations" / "splice-catalog-entry.json"

REQUIRED_STRINGS = {
    "catalog_type",
    "persistentID",
    "platform_name",
    "iframe_url",
    "description",
    "title",
}
REQUIRED_ARRAYS = {"author", "institution", "keywords", "features", "natural_language"}
OPTIONAL_STRINGS = {"license"}
OPTIONAL_ARRAYS = {"programming_language", "protocol", "protocol_url"}


@pytest.fixture(scope="module")
def items():
    data = json.loads(ENTRY.read_text(encoding="utf-8"))
    assert isinstance(data, list) and data, "the upload is a JSON array of items"
    return data


def test_every_item_has_the_catalog_fields(items):
    known = REQUIRED_STRINGS | REQUIRED_ARRAYS | OPTIONAL_STRINGS | OPTIONAL_ARRAYS
    for item in items:
        assert item["catalog_type"] == "SLCItem"
        assert set(item) <= known, set(item) - known
        for field in REQUIRED_STRINGS:
            assert isinstance(item[field], str) and item[field].strip(), field
        for field in REQUIRED_ARRAYS:
            values = item[field]
            assert isinstance(values, list) and values, field
            assert all(isinstance(v, str) and v.strip() for v in values), field
        for field in OPTIONAL_STRINGS & set(item):
            assert isinstance(item[field], str), field
        for field in OPTIONAL_ARRAYS & set(item):
            assert all(isinstance(v, str) for v in item[field]), field


def test_the_address_is_an_https_embed_page_speaking_splice(items):
    for item in items:
        url = urlparse(item["iframe_url"])
        assert url.scheme == "https" and url.netloc
        match = resolve(url.path)
        assert match.url_name == "embed_page"
        assert re.fullmatch(r"[\w-]+", match.kwargs["public_id"])
        assert item["persistentID"] == item["iframe_url"]
        assert item["protocol"] == ["SPLICE"]
        assert item["protocol_url"] == [item["iframe_url"]]
