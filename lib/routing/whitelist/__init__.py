"""Client Whitelist and DLC expansion primitives.

Re-exports resolve on first access (PEP 562). Eager imports here made every
``routing.whitelist.dlc`` import also load the Panel-facing ``api`` module.
"""
from importlib import import_module

_SUBMODULES = ("api", "dlc", "renderers")
_EXPORTS = {
    "DLCExpansionError": "dlc",
    "ExpandedClientList": "dlc",
    "expand_client_whitelist": "dlc",
    "expand_dlc_tags": "dlc",
    "load_source_manifest": "dlc",
    "verify_dlc_checkout": "dlc",
    "validate_ru_zone_overlap": "dlc",
    "write_expansion": "dlc",
    "load_generated_expansion": "dlc",
    "RendererError": "renderers",
    "RenderedSingbox": "renderers",
    "render_xray_template": "renderers",
    "render_singbox_template": "renderers",
    "render_yaml_template": "renderers",
    "render_mihomo_template": "renderers",
    "render_stash_template": "renderers",
    "render_clash_template": "renderers",
    "WhitelistAPIError": "api",
    "WhitelistApplyCancelled": "api",
    "discover_templates": "api",
    "load_template_selectors": "api",
    "preview_client_whitelist": "api",
    "apply_client_whitelist": "api",
}


def __getattr__(name):
    if name in _EXPORTS:
        value = getattr(import_module(f"{__name__}.{_EXPORTS[name]}"), name)
    elif name in _SUBMODULES:
        value = import_module(f"{__name__}.{name}")
    else:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    globals()[name] = value
    return value


def __dir__():
    return sorted({*globals(), *_EXPORTS, *_SUBMODULES})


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
