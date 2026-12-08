"""Compatibility alias for the former Claude-only helper."""

import sys

from application.ai import llm

sys.modules[__name__] = llm
