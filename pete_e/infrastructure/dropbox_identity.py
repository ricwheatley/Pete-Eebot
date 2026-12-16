"""Dropbox identifiers are opaque strings. Never coerce absent fields to strings."""

import re


def account_identity(account):
    account_id = getattr(account, "account_id", None)
    namespace = getattr(getattr(account, "root_info", None), "root_namespace_id", None)
    if not (
        isinstance(account_id, str)
        and re.fullmatch(r"dbid:[A-Za-z0-9_-]{35}", account_id)
        and isinstance(namespace, str)
        and re.fullmatch(r"[0-9]+", namespace)
    ):
        raise ValueError("Invalid Dropbox identity")
    return account_id, namespace


def folder_id(folder):
    value = getattr(folder, "id", None)
    if not isinstance(value, str) or not re.fullmatch(r"id:[A-Za-z0-9_-]+", value):
        raise ValueError("Invalid Dropbox folder ID")
    return value
