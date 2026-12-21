"""Read-only source inventory, quality assessment, and provenance snapshots."""

from routing.source_intelligence.contracts import QualityRules, SourceLimits, SourceSpec
from routing.source_intelligence.inventory import (
    SourceInventory, SourceInventoryError, parse_source_content,
)
from routing.source_intelligence.manifest import SourceManifestError, parse_source_manifest
from routing.source_intelligence.quality import (
    QualityStatus, SourceAssessment, SourceBaseline, assess_source_quality,
)
from routing.source_intelligence.snapshot import (
    build_source_snapshot, render_source_snapshot,
)

__all__ = [
    "QualityRules", "QualityStatus", "SourceAssessment", "SourceBaseline",
    "SourceInventory", "SourceInventoryError", "SourceLimits",
    "SourceManifestError", "SourceSpec", "assess_source_quality",
    "build_source_snapshot", "parse_source_content", "parse_source_manifest",
    "render_source_snapshot",
]
