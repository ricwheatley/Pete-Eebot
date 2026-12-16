"""Network-free Dropbox transport double shared by contract and database tests."""

from contextlib import nullcontext
from datetime import datetime
from types import SimpleNamespace

import dropbox
from dropbox.files import FolderMetadata, FileMetadata, ListFolderResult


def credentials(token):
    return dict(app_key="test", app_secret="test", refresh_token=token)


class Account(nullcontext):
    def __init__(self, letter):
        super().__init__(self)
        ns = str(ord(letter))
        self.account = dropbox.users.FullAccount(
            account_id="dbid:" + letter * 35,
            name=dropbox.users.Name(
                display_name="Alex Smith",
                given_name="Alex",
                surname="Smith",
                familiar_name="Alex",
                abbreviated_name="AS",
            ),
            email="same@example.invalid",
            root_info=dropbox.common.UserRootInfo(
                root_namespace_id=ns, home_namespace_id=ns
            ),
        )
        self.base = FolderMetadata(
            name="backups",
            id="id:folder" + letter,
            path_display="/Backups",
            path_lower="/backups",
        )
        self.entries = {}
        self.writes = []
        self.error = None
        self.export = b""
        self.rooted = False

    def close(self):
        pass

    def refresh_access_token(self, scope):
        assert set(scope) == {
            "account_info.read",
            "files.metadata.read",
            "files.content.read",
            "files.content.write",
        }
        if self.error:
            raise RuntimeError(self.error)

    def users_get_current_account(self):
        return self.account

    def with_path_root(self, root):
        assert root.get_root() == self.account.root_info.root_namespace_id
        self.rooted = True
        return self

    def files_get_metadata(self, path, **kwargs):
        if path.lower().startswith("/backups/"):
            assert kwargs["include_has_explicit_shared_members"]
            if path in self.entries:
                return self.entries[path]
            raise dropbox.exceptions.ApiError(
                "request",
                dropbox.files.GetMetadataError.path(
                    dropbox.files.LookupError.not_found
                ),
                None,
                None,
            )
        if path.lower() == "/backups":
            assert not self.rooted
            return self.base
        assert self.rooted and path in ("/health", "/workouts")
        return FolderMetadata(
            name=path[1:],
            id="id:" + path[1:] + self.account.account_id[-1],
            path_lower=path,
            path_display=path,
        )

    def files_list_folder(self, path, **kwargs):
        entries = []
        if path == "/health":
            name = "HealthAutoExport-same.json"
            entries.append(
                FileMetadata(
                    name=name,
                    path_display=path + "/" + name,
                    client_modified=datetime(2026, 9, 2),
                )
            )
        return ListFolderResult(entries=entries, has_more=False, cursor="next")

    def files_download(self, path):
        return None, SimpleNamespace(content=self.export)

    def users_get_space_usage(self):
        return SimpleNamespace(
            used=1,
            allocation=SimpleNamespace(
                is_individual=lambda: True,
                get_individual=lambda: SimpleNamespace(allocated=100),
            ),
        )

    def __getattr__(self, name):
        if not name.startswith(("files_upload", "files_create", "files_delete")):
            raise AttributeError(name)

        def unexpected(*args, **kwargs):
            self.writes.append(name)
            raise AssertionError(name)

        return unexpected


def accounts(monkeypatch):
    a, b = Account("A"), Account("B")
    tokens = {"a": a, "b": b, "renewed": a}
    monkeypatch.setattr(
        dropbox, "Dropbox", lambda **kw: tokens[kw["oauth2_refresh_token"]]
    )
    return a, b
