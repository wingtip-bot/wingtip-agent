"""Build and verify a platform-only view of the shipped immutable catalog."""
from hermes_cli.plugin_catalog import get_catalog_dir, load_catalog, _read_yaml

root = get_catalog_dir()
index = root.with_name("platform-catalog-index")
index.mkdir()
expected = [entry for entry in load_catalog() if entry.category == "platform"]
for path in root.glob("*.yaml"):
    if path.name == "removed.yaml":
        continue
    raw = _read_yaml(path)
    if raw and isinstance(raw, dict) and raw.get("category") == "platform":
        (index / path.name).symlink_to(path)
if not expected or load_catalog(index) != expected:
    raise RuntimeError("platform index differs from bundled catalog")
print(f"Indexed {len(expected)} platform plugins")
