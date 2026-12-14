"""Exercise the built image with the shipped catalog, no network or customer profiles."""
import os
from types import SimpleNamespace
from unittest.mock import patch

from gateway.config import Platform
from gateway.platform_registry import platform_registry
from gateway.run_platform_reconcile import GatewayPlatformReconcileMixin
from hermes_cli.catalog_platforms import _catalog_entries
from hermes_cli.plugin_catalog import load_catalog

assert os.environ["HERMES_LAZY_DASHBOARD"] == "1"
assert os.environ["HERMES_INDEXED_PLATFORMS"] == "1"
full = load_catalog()
platforms = [e for e in full if e.category == "platform"]
assert platforms and len(platforms) < len(full)
assert _catalog_entries(allow_network=False) == platforms
with patch.dict(os.environ, HERMES_INDEXED_PLATFORMS="0"):
    assert _catalog_entries(allow_network=False) == full
cached = [object()]
with patch("hermes_cli.plugin_catalog.load_catalog_cached", return_value=cached):
    assert _catalog_entries(allow_network=False) is cached
with patch("hermes_cli.plugin_catalog.load_catalog_live", return_value=cached):
    assert _catalog_entries(allow_network=True) is cached

runner = SimpleNamespace(config=SimpleNamespace(platforms={}))
late = GatewayPlatformReconcileMixin._plugin_platform_unknown_to_boot_config
entries = [SimpleNamespace(name="telegram", source="plugin"),
           SimpleNamespace(name="internal", source="builtin")]


def lookup(wanted):
    assert not wanted("telegram") and wanted("test_external")
    return entries


assert "telegram" in Platform._bundled_plugin_platforms()[0]
with patch.object(platform_registry, "configured_entries", side_effect=lookup):
    assert not late(runner)
    entries.append(SimpleNamespace(name="test_external", source="plugin"))
    assert late(runner)
    runner.config.platforms = [SimpleNamespace(value="test_external")]
    assert not late(runner)
print(f"OK. {len(platforms)} platforms, {len(full)} catalog entries, late registration preserved")
