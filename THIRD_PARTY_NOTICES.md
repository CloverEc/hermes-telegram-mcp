# Third-Party Notices

hermes-telegram-mcp is MIT-licensed (see `LICENSE`). It depends on, but does
not vendor or modify, the packages below. License data was verified against
the upstream LICENSE files and wheel METADATA of the locked versions
(mcp v2.3.0, Telethon v1.46.0). No runtime dependency is GPL/AGPL/LGPL, and
none ships a NOTICE file. MIT/BSD/Apache terms require retaining copyright and
license notices when redistributing copies (for example a bundled venv,
container or wheel); a plain `pip install` retains them.

Paired versions apply to python <3.11 / >=3.11. `pywin32` is Windows-only and
`httpx2-jsfetch` is Emscripten-only. Entries marked UNVERIFIED could not be
confirmed from the upstream license text.

## Runtime dependency closure

| Package | Version | SPDX | Upstream URL | Copyright line |
|---|---|---|---|---|
| annotated-types | 0.8.0 | MIT | https://github.com/annotated-types/annotated-types | Copyright (c) 2022 the contributors |
| anyio | 4.16.0 | MIT | https://github.com/agronholm/anyio | Copyright (c) 2018 Alex Grönholm |
| attrs | 26.1.0 | MIT | https://github.com/python-attrs/attrs | Copyright (c) 2015 Hynek Schlawack and the attrs contributors |
| cffi | 2.1.1 | MIT-0 | https://github.com/python-cffi/cffi | UNVERIFIED (LICENSE has no copyright line) |
| click | 8.5.1 | BSD-3-Clause | https://github.com/pallets/click | Copyright 2014 Pallets |
| cryptography | 51.0.1 | Apache-2.0 OR BSD-3-Clause | https://github.com/pyca/cryptography | Copyright 2013-2026 The Python Cryptographic Authority and individual contributors |
| exceptiongroup | 1.3.2 | MIT | https://github.com/agronholm/exceptiongroup | Copyright (c) 2022 Alex Grönholm |
| h11 | 0.16.0 | MIT | https://github.com/python-hyper/h11 | Copyright (c) 2016 Nathaniel J. Smith <njs@pobox.com> and other contributors |
| httpcore2 | 2.14.0 / 2.18.1 | BSD-3-Clause | https://github.com/pydantic/httpx2 | Copyright © 2026 to present Pydantic Services Inc. and individual contributors; Copyright © 2020 Encode OSS Ltd |
| httpx2 | 2.14.0 / 2.18.1 | BSD-3-Clause | https://github.com/pydantic/httpx2 | Copyright © 2026 to present Pydantic Services Inc. and individual contributors; Copyright © 2019 Encode OSS Ltd |
| httpx2-jsfetch | 1.0 | BSD-3-Clause | https://github.com/pydantic/httpx2 | Copyright © 2026 to present Pydantic Services Inc. and individual contributors; Copyright © 2019 Encode OSS Ltd |
| idna | 3.22 | BSD-3-Clause | https://github.com/kjd/idna | Copyright (c) 2013-2026, Kim Davies and contributors. |
| jsonschema | 4.26.0 | MIT | https://github.com/python-jsonschema/jsonschema | Copyright (c) 2013 Julian Berman |
| jsonschema-specifications | 2025.9.1 | MIT | https://github.com/python-jsonschema/jsonschema-specifications | Copyright (c) 2022 Julian Berman |
| mcp | 2.3.0 | MIT | https://github.com/modelcontextprotocol/python-sdk | Copyright (c) 2024 Anthropic, PBC |
| mcp-types | 2.3.0 | MIT | https://github.com/modelcontextprotocol/python-sdk | Copyright (c) 2024 Anthropic, PBC |
| opentelemetry-api | 1.46.1 | Apache-2.0 | https://github.com/open-telemetry/opentelemetry-python | Copyright The OpenTelemetry Authors |
| pyaes | 1.6.1 | MIT | https://github.com/ricmoo/pyaes | Copyright (c) 2014 Richard Moore |
| pyasn1 | 0.6.5 | BSD-2-Clause | https://github.com/pyasn1/pyasn1 | Copyright (c) 2005-2020, Ilya Etingof <etingof@gmail.com> |
| pycparser | 3.11 / 3.12 | BSD-3-Clause | https://github.com/eliben/pycparser | Copyright (c) 2008-2027, Eli Bendersky |
| pydantic | 2.14.4 | MIT | https://github.com/pydantic/pydantic | Copyright (c) 2017 to present Pydantic Services Inc. and individual contributors. |
| pydantic-core | 2.50.5 | MIT | https://github.com/pydantic/pydantic/tree/main/pydantic-core | Copyright (c) 2022 Samuel Colvin |
| pyjwt | 2.15.1 | MIT | https://github.com/jpadilla/pyjwt | Copyright (c) 2015-2022 José Padilla |
| python-multipart | 0.0.32 / 0.0.34 | Apache-2.0 | https://github.com/Kludex/python-multipart | Copyright 2012, Andrew Dunham |
| pywin32 | 312 | UNVERIFIED (metadata PSF; bundled terms BSD-3-Clause-like + MIT) | https://github.com/mhammond/pywin32 | Copyright (c) 1994-2008, Mark Hammond |
| referencing | 0.37.0 | MIT | https://github.com/python-jsonschema/referencing | Copyright (c) 2022 Julian Berman |
| rpds-py | 0.30.0 / 2026.9.1 | MIT | https://github.com/crate-py/rpds | Copyright (c) 2023 Julian Berman |
| rsa | 4.9.1 | Apache-2.0 | https://github.com/sybrenstuvel/python-rsa | Copyright 2011 Sybren A. Stüvel <sybren@stuvel.eu> |
| sse-starlette | 3.5.1 / 3.8.0 | BSD-3-Clause | https://github.com/sysid/sse-starlette | Copyright © 2020, sysid |
| starlette | 1.7.0 / 1.10.0 | BSD-3-Clause | https://github.com/Kludex/starlette | Copyright © 2018, Encode OSS Ltd |
| telethon | 1.46.0 | MIT | https://codeberg.org/Lonami/Telethon | Copyright (c) 2016-Present LonamiWebs |
| truststore | 0.10.5 | MIT | https://github.com/sethmlarson/truststore | Copyright (c) 2022 Seth Michael Larson |
| typing-extensions | 4.16.0 | PSF-2.0 | https://github.com/python/typing_extensions | UNVERIFIED (PSF-2.0 LICENSE has historical notices, no single copyright line) |
| typing-inspection | 0.4.5 | MIT | https://github.com/pydantic/typing-inspection | Copyright (c) Pydantic Services Inc. 2025 to present |
| uvicorn | 0.54.0 / 0.56.0 | BSD-3-Clause | https://github.com/Kludex/uvicorn | Copyright © 2017-present, Encode OSS Ltd |

## Notes

- `pywin32` (win32 only): package metadata says PSF; the bundled terms read as
  BSD-3-Clause-like plus MIT components. UNVERIFIED; not installed on macOS/Linux.
- Development-only tools (pytest, ruff, mypy, pytest-asyncio, pathspec, ...) are
  not distributed. `pathspec` is MPL-2.0 (weak copyleft) and dev-only.
