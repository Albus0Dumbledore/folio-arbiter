"""Pure prompt/context builders for Bull & Bear researchers."""

from ._prompt_utils import format_opposing_case, serialize_evidence_bundle
from .bear_researcher import BearResearcher, build_bear_messages
from .bull_researcher import BullResearcher, build_bull_messages

__all__ = [
    "BearResearcher",
    "BullResearcher",
    "build_bear_messages",
    "build_bull_messages",
    "format_opposing_case",
    "serialize_evidence_bundle",
]
