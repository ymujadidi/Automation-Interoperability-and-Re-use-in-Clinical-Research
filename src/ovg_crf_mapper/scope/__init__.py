"""Pre-retrieval scope routing.

Decides, before the clinical catalogue is searched, whether the clinical catalogue is the
right place to look for a field at all. See design decision DL-083 and DL-084.
"""

from ovg_crf_mapper.scope.clinical_routing import (
    SCOPE_ROUTING_VERSION,
    ScopeEvidenceView,
    ScopeRouteDecision,
    route_occurrence,
    view_for,
)

__all__ = [
    "SCOPE_ROUTING_VERSION",
    "ScopeEvidenceView",
    "ScopeRouteDecision",
    "route_occurrence",
    "view_for",
]
