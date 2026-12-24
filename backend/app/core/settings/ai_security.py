"""AI Protect settings (1.9.0): activity events, detection policies, issues.

``FEATURE_ENABLE_AI_SECURITY_MONITORING`` is off by default and also an F159 flag
(``ai_security_monitoring``), so an organization override can turn it on for one
organization. With it off nothing is recorded and no request does extra work.
"""

from __future__ import annotations

from pydantic import BaseModel, Field


class AiSecuritySettings(BaseModel):
    # R19-02 to R19-04: activity events, detection, and issues.
    feature_enable_ai_security_monitoring: bool = False

    # R19-01: scope labels.
    ai_security_max_scope_labels: int = Field(default=1000, ge=1, le=10_000)
    ai_security_max_labels_per_target: int = Field(default=20, ge=1, le=100)
