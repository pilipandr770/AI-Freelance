from .base import ConnectionData, OAuthError, PublishError
from .meta import MetaProvider
from .threads import ThreadsProvider
from .linkedin import LinkedInProvider
from .x import XProvider

PROVIDERS = {
    "meta": MetaProvider,
    "threads": ThreadsProvider,
    "x": XProvider,
    "linkedin": LinkedInProvider,
}

__all__ = ["PROVIDERS", "ConnectionData", "OAuthError", "PublishError"]
