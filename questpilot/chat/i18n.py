from questpilot.chat.translations import TRANSLATIONS

LANGUAGES = frozenset({"en", *TRANSLATIONS})


def chat_language():
    from questpilot.utils import load_toml_as_dict

    value = str(load_toml_as_dict("cfg/general_config.toml").get("language", "en")).lower()
    return value if value in LANGUAGES else "en"


def tr(text, *, locale=None, **values):
    translated = TRANSLATIONS.get(locale or chat_language(), {}).get(text, text)
    if not values:
        return translated
    return translated.format(**values)
