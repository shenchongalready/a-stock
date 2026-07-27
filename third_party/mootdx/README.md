# mootdx A-stock compatibility artifact

This directory contains an internal, audited compatibility wheel for the
project's raw-TCP `mootdx.quotes` provider path.

- Upstream: `mootdx==0.11.7`
- Upstream SHA256: `eab475f1d08b1c71ea51212c8b1b1038c4739798f7d95ad1a6fb7bb26e348ef2`
- Internal version: `0.11.7+astock.1`
- Artifact SHA256: `6d57d5e86a526e33f85a12cbb9a4e078c56aa3de9c2057981771916968863810`
- License: MIT

All runtime package files are byte-identical to the official upstream wheel.
Only distribution metadata changes: the local version suffix is added and the
unused `httpx` and `tenacity` requirements are removed. This artifact must not
be uploaded to public PyPI or used for other mootdx import surfaces.

Regenerate from the exact official wheel:

```bash
python deploy/supply_chain/build_mootdx_compat.py \
  --upstream-wheel /path/to/mootdx-0.11.7-py3-none-any.whl \
  --output-dir /tmp/mootdx-compat
```

Verify `PROVENANCE.json`, `METADATA.diff`, `UPSTREAM-SOURCE.sha256`, the SPDX
SBOM, wheel `RECORD`, package import smoke, and `uv pip check` before release.
