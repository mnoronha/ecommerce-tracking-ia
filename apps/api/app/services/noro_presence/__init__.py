"""
noro_presence — AI Presence diagnostic engine (scoring, coverage, checks, findings).
"""

from .engine import run_presence_audit, run_weekly_presence_audits
from .scoring import compute_scores

__all__ = ["run_presence_audit", "run_weekly_presence_audits", "compute_scores"]
