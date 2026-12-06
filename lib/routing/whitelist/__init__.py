"""Client Whitelist and DLC expansion primitives."""
from .dlc import (
    DLCExpansionError,
    ExpandedClientList,
    expand_client_whitelist,
    expand_dlc_tags,
    load_source_manifest,
    verify_dlc_checkout,
    validate_ru_zone_overlap,
    write_expansion,
    load_generated_expansion,
)
from .renderers import (
    RendererError,
    RenderedSingbox,
    render_xray_template,
    render_singbox_template,
    render_yaml_template,
    render_mihomo_template,
    render_stash_template,
    render_clash_template,
)
from .api import (
    WhitelistAPIError,
    WhitelistApplyCancelled,
    discover_templates,
    load_template_selectors,
    preview_client_whitelist,
    apply_client_whitelist,
)

__all__ = [
    "DLCExpansionError", "ExpandedClientList", "expand_client_whitelist",
    "expand_dlc_tags", "load_source_manifest", "verify_dlc_checkout",
    "validate_ru_zone_overlap", "write_expansion", "load_generated_expansion",
    "RendererError", "RenderedSingbox",
    "render_xray_template", "render_singbox_template", "render_yaml_template",
    "render_mihomo_template", "render_stash_template", "render_clash_template",
    "WhitelistAPIError", "WhitelistApplyCancelled", "discover_templates",
    "load_template_selectors", "preview_client_whitelist", "apply_client_whitelist",
]
