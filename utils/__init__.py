"""Shared utility package.

Keep package initialization side-effect free: desktop and LAN-client entry points
import ``utils.version`` without loading Flask or SQLAlchemy.  The convenience
names that older callers used from ``utils`` remain available lazily.
"""
from importlib import import_module


_LAZY_EXPORTS = {
    "login_required": "utils.decorators",
    "admin_required": "utils.decorators",
    "permission_required": "utils.decorators",
    "log_operation": "utils.helpers",
    "get_dict_items": "utils.helpers",
    "export_excel": "utils.helpers",
    "import_excel_template_year": "utils.helpers",
    "json_response": "utils.helpers",
    "paginate_query": "utils.helpers",
    "get_dict_value": "utils.helpers",
}


def __getattr__(name):
    module_name = _LAZY_EXPORTS.get(name)
    if module_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(import_module(module_name), name)
    globals()[name] = value
    return value


def __dir__():
    return sorted(set(globals()) | set(_LAZY_EXPORTS))
