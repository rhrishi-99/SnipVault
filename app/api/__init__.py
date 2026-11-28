from __future__ import annotations

# Every versioned router is created as APIRouter(prefix=V1_PREFIX + "/...").
# The prefix belongs on the router itself, not on include_router(): only then
# does each route's own `path` hold the full template ("/v1/snippets/{id}"),
# which the request middleware uses as the metrics/log label.
V1_PREFIX = "/v1"
