import importlib


def load_plugin(name):
    # The target module is only known at runtime.
    return importlib.import_module("services.plugins." + name)


def load_audit():
    return importlib.import_module("services.core.users")
