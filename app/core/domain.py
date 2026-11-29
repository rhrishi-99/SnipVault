"""Business limits and enums from the spec, shared by API schemas and database models.

One definition, enforced twice: Pydantic at the API edge (clear 422 errors) and
CHECK constraints in Postgres (no code path can store invalid data).
"""

from __future__ import annotations

import enum

TITLE_MAX_LENGTH = 200
DESCRIPTION_MAX_LENGTH = 2000
CODE_MAX_BYTES = 100 * 1024
LANGUAGE_MAX_LENGTH = 32
LANGUAGE_PATTERN = r"^[a-z0-9][a-z0-9+#._-]{0,31}$"
TAG_MAX_LENGTH = 32
TAG_PATTERN = r"^[a-z0-9-]{1,32}$"
TAGS_PER_SNIPPET_MAX = 10
PAGE_SIZE_DEFAULT = 20
SHARE_LINK_MIN_HOURS = 1
SHARE_LINK_MAX_HOURS = 7 * 24
PAGE_SIZE_MAX = 100


class Visibility(enum.StrEnum):
    PRIVATE = "private"
    PUBLIC = "public"
