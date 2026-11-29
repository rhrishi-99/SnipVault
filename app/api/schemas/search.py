"""Response model for autocomplete."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel


class SuggestionItem(BaseModel):
    text: str
    kind: Literal["tag", "title"]


class SuggestResponse(BaseModel):
    suggestions: list[SuggestionItem]
