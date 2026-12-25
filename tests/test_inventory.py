"""Check local release metadata with no package registry access."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from cyclonedx.schema import SchemaVersion
from cyclonedx.validation.json import JsonStrictValidator
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

from scripts import inventory


def test_cyclonedx_matches_active_runtime_export(capsys: pytest.CaptureFixture[str]):
    assert inventory.main() == 0
    raw = capsys.readouterr().out
    assert JsonStrictValidator(SchemaVersion.V1_6).validate_str(raw) is None
    report = json.loads(raw)
    pins = {}
    for line in Path("requirements-api.txt").read_text().splitlines():
        if not line.strip() or line.startswith((" ", "#")):
            continue
        requirement = Requirement(line.removesuffix(" \\"))
        if not requirement.marker or requirement.marker.evaluate():
            pins[canonicalize_name(requirement.name)] = str(requirement.specifier)
    assert {c["name"]: "==" + c["version"] for c in report["components"]} == pins
    assert {"httpx", "fastapi", "uvicorn"} <= pins.keys()
    assert "pytest" not in pins
    assert len(report["dependencies"]) == len(pins) + 1
    assert report == inventory.inventory(Path("uv.lock"))


@pytest.mark.parametrize(
    "license_text",
    [
        None,
        "UNKNOWN",
        "LicenseRef-internal",
        "MIT\nlocal notes",
        "custom terms",
        "x" * 257,
    ],
)
def test_unsafe_or_unknown_licenses_are_not_echoed(license_text: str | None):
    assert inventory._license(license_text) is None


@pytest.fixture
def lock(tmp_path: Path) -> Path:
    path = tmp_path / "uv.lock"
    path.write_text("""
[[package]]
name = "service-capacity-kit"
version = "0.1.0"
dependencies = [{name="demo"}, {name="ignored", marker="python_version < '0'"}]
[package.optional-dependencies]
api = [{name="demo"}]
[[package]]
name = "demo"
version = "1.0"
source = {registry="https://pypi.org/simple"}
""")
    return path


def test_unknown_license_gets_manual_review(
    lock: Path, monkeypatch: pytest.MonkeyPatch
):
    dist = SimpleNamespace(
        version="1.0",
        metadata={"License": "unspecified text", "Author": "private-value"},
    )
    monkeypatch.setattr(inventory, "distribution", lambda name: dist)
    result = inventory.inventory(lock)
    (component,) = result["components"]
    assert component["properties"] == [
        {"name": "capacity:license-review", "value": "required"}
    ]
    assert "private-value" not in json.dumps(result)
    assert "unspecified text" not in json.dumps(result)
    dist.metadata["License"] = "BSD-3-Clause"
    assert inventory.inventory(lock)["components"][0]["licenses"] == [
        {"expression": "BSD-3-Clause"}
    ]


def test_mismatched_install_fails_without_metadata_leak(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    monkeypatch.setattr(
        inventory, "distribution", lambda name: SimpleNamespace(version="0+internal")
    )
    assert inventory.main() == 2
    io = capsys.readouterr()
    assert not io.out and "internal" not in io.err


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ('1.0"\nsource', '1.0+dev"\nsource'),
        ("pypi.org", "example.invalid"),
        ('api = [{name="demo"}]', 'api = [{name="demo",extra=["nested"]}]'),
        ('api = [{name="demo"}]', 'api = [{name="unlocked"}]'),
    ],
)
def test_unresolved_metadata_fails_closed(
    lock: Path, monkeypatch: pytest.MonkeyPatch, old: str, new: str
):
    monkeypatch.setattr(
        inventory,
        "distribution",
        lambda name: SimpleNamespace(version="1.0", metadata={}),
    )
    lock.write_text(lock.read_text().replace(old, new))
    with pytest.raises(ValueError):
        inventory.inventory(lock)
