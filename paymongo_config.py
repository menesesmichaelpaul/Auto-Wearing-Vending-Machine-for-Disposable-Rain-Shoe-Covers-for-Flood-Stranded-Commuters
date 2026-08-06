import os
import re
from functools import lru_cache

PAYMONGO_API_BASE = "https://api.paymongo.com/v1"
_KEY_PATTERN = re.compile(r'^(sk_live_|sk_test_)[A-Za-z0-9]{24}$')


@lru_cache(maxsize=1)
def get_paymongo_secret_key() -> str:
    key = os.environ.get("PAYMONGO_SECRET_KEY", "sk_live_WLCpGs66PbqcMjBaMVsuK5k6").strip()

    if not key:
        raise EnvironmentError(
            "PAYMONGO_SECRET_KEY is not set. "
            "Add it to your .env file or deployment secrets manager."
        )

    if not _KEY_PATTERN.match(key):
        raise ValueError(
            "PAYMONGO_SECRET_KEY is invalid. "
            "It must start with 'sk_live_' or 'sk_test_' followed by exactly 24 alphanumeric characters."
        )

    return key