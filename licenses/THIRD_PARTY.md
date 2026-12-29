# Third-party notices

This task package contains only original code and synthetic data produced for the
task (root LICENSE: MIT, Copyright 2026 Halcyon). Nothing third-party is vendored.
The following components are installed or pulled at image build time by
~requirements.txt~ and ~environment/Dockerfile~, from public registries:

| Component | Version | License | Source | Used for | Redistributed here |
| --- | --- | --- | --- | --- | --- |
| Python | 3.11 (python:3.11-slim) | PSF-2.0 | Docker Hub official image | runtime | no (base image) |
| PostgreSQL | 16 (postgres:16) | PostgreSQL License | Docker Hub official image | canonical store | no (service image) |
| PuLP | 3.3.2 | MIT | PyPI | LP model builder | no (pip at build) |
| COIN-OR CBC (bundled in PuLP wheel) | as shipped in PuLP 3.3.2 | EPL-1.0 | PyPI / COIN-OR | LP solver | no (pip at build) |
| psycopg / psycopg-binary | 3.2.3 | LGPL-3.0 | PyPI | PostgreSQL driver | no (pip at build) |
| pytest | 8.3.4 | MIT | PyPI | hidden grading suite | no (pip at build) |
| tzdata | 2025.1 | Apache-2.0 | PyPI | IANA timezone database | no (pip at build) |

License texts or notices are collected in this directory. The task data is fully
synthetic and contains no real grid, market, customer or personal data.
