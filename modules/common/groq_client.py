from functools import lru_cache

from groq import Groq

from modules.common.config import GROQ_API_KEY


@lru_cache(maxsize=1)
def get_groq_client() -> Groq:
    if not GROQ_API_KEY:
        raise RuntimeError("GROQ_API_KEY must be set to use AI features.")
    return Groq(api_key=GROQ_API_KEY)
