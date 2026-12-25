# Local dependency inventory

From the project root, use the development environment created by `uv sync --locked --extra api`. The inventory command runs offline. It uses the packaging utilities included in the locked development tools and writes CycloneDX 1.6 JSON to standard output.

```sh
.venv/bin/python scripts/inventory.py > sbom.json
.venv/bin/python -m pytest -q tests/test_inventory.py
```

The script starts at the application in `uv.lock`, follows runtime dependencies and the API extra, and evaluates environment markers locally. Each external component includes its normalized name, version, package URL and declared SPDX license expression when available. The dependency graph links the application, direct requirements and transitive packages. Generate a fresh inventory for each target environment.

The companion test validates the document against the bundled CycloneDX schema and compares its components with the active entries in `requirements-api.txt`. Development dependencies, the OS, the Python interpreter and container base layers are outside this inventory. The script checks installed versions against the lock. It does not verify file contents or perform vulnerability scanning.

## Before distribution

1. Check the command's exit status before retaining the output. Exit 2 means the inventory could not be reconciled. Check the lock export, installed versions and dependency sources. Unsupported nested extras and ambiguous lock entries need review.
2. Inspect components with `capacity:license-review` set to `required`. These lack a recognized SPDX expression. Resolve each against the distributed package and its license files. Missing or unrecognized metadata never implies permission to distribute.
3. Review required notices for the chosen artifacts and keep the report private with the reviewed revision. The script excludes installation paths, host identifiers, author fields, raw license text and repository URLs. Its output intentionally omits timestamps and serial numbers for reproducible comparison.
