"""دفترچه‌ی اسم Endpointها. Sequence فقط اسم را نگه می‌دارد."""


class RegistryError(Exception):
    """اسم خواسته‌شده در Registry نیست."""


class Registry:
    def __init__(self):
        self._endpoints = {}

    def register(self, name, endpoint):
        if not isinstance(name, str) or not name.strip():
            raise RegistryError("اسم Endpoint خالی است.")
        if not hasattr(endpoint, "send"):
            raise RegistryError("فقط Endpoint را می‌توان در Registry گذاشت.")
        self._endpoints[name] = endpoint

    def get(self, name):
        try:
            return self._endpoints[name]
        except KeyError:
            raise RegistryError(f"Endpoint «{name}» در Registry نیست.") from None
