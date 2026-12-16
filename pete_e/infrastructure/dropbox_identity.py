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


READ_SCOPES = ["account_info.read", "files.metadata.read", "files.content.read"]


class InsufficientScope(Exception):
    """The token endpoint returned a narrower grant than the requested subset."""


def scoped_session(scopes):
    """Check the OAuth response before the SDK discards its scope field."""
    import dropbox

    session = dropbox.create_session()

    def check_grant(response, **kwargs):
        if response.url.endswith("/oauth2/token") and response.status_code == 200:
            data = response.json()
            # RFC 6749 §5.1 permits omission when unchanged from the request.
            if "scope" in data and (
                not isinstance(data["scope"], str)
                or not set(scopes).issubset(data["scope"].split())
            ):
                raise InsufficientScope("Dropbox API permissions insufficient.")
        return response

    session.hooks["response"].append(check_grant)
    return session


def private(entry):
    return not any(
        getattr(entry, key, None)
        for key in (
            "sharing_info",
            "shared_folder_id",
            "parent_shared_folder_id",
            "symlink_info",
            "has_explicit_shared_members",
            "is_team_folder",
            "is_inside_team_folder",
        )
    )


def source_folder_id(entry, path):
    from dropbox.files import FolderMetadata

    if (
        not isinstance(entry, FolderMetadata)
        or not private(entry)
        or entry.path_lower != path
    ):
        raise ValueError("Invalid Dropbox source folder")
    return folder_id(entry)
