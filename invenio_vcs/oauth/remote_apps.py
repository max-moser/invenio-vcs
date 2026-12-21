# SPDX-FileCopyrightText: 2026 CERN.
# SPDX-License-Identifier: MIT

"""``RemoteApp`` subclasses that tie the OAuth client to the VCS logic.

The reworked ``invenio-oauthclient`` (Authlib-based) no longer uses the old
``signup_handler``/``disconnect_handler`` dict-based API. Custom behavior is now
expressed as methods on a ``RemoteApp`` subclass: ``update_user_info`` is called
on every successful login and ``handle_disconnect`` on unlink. These classes
implement the VCS-specific parts on top of the generic provider ``RemoteApp``s.
"""

from flask import current_app
from flask_login import current_user
from invenio_accounts.errors import AlreadyLinkedError
from invenio_db import db
from invenio_oauth2server.models import Token as ProviderToken
from invenio_oauthclient.data import ServerMetadata, UserInfo
from invenio_oauthclient.remote_apps.base import RemoteApp
from invenio_oauthclient.remote_apps.contrib import GitHubRemoteApp

from invenio_vcs.service import VCSService
from invenio_vcs.tasks import disconnect_provider


class _VCSRemoteAppMixin:
    """Shared VCS plumbing for the GitHub/GitLab remote apps.

    The reworked oauthclient invokes ``update_user_info`` on every login (so the
    VCS account setup must be idempotent) and ``handle_disconnect`` on unlink
    (the UI view deletes the ``RemoteAccount``/``UserIdentity`` afterwards, so
    only VCS-specific state is torn down here).
    """

    def update_user_info(self, user, user_info, access_token):
        """Run on every login: set up (once) the VCS account and sync repos.

        Replaces the old ``signup_handler["setup"] = account_setup_handler``.
        """
        try:
            svc = VCSService(self._provider_factory.for_user(user.id))
            account = svc.provider.oauth_remote_account
            if account is None or not account.extra_data.get("tokens", {}).get(
                "webhook"
            ):
                svc.init_account()
            else:
                # One-time reauth flag consumed; keep the existing webhook token.
                account.extra_data.pop("needs_scope_reauth", None)
            svc.sync()
            db.session.commit()
        except AlreadyLinkedError:
            raise
        except Exception as exc:  # noqa: BLE001 - mirror the old warning behaviour
            current_app.logger.warning(str(exc), exc_info=True)

    def handle_disconnect(self, remote_account):
        """VCS teardown on unlink.

        The UI view deletes the ``RemoteAccount``/``UserIdentity`` afterwards, so
        only the VCS-specific state is cleaned up here (and the external id is not
        unlinked here either).
        """
        if remote_account is None or not current_user.is_authenticated:
            return

        webhook_token_id = remote_account.extra_data.get("tokens", {}).get("webhook")
        if webhook_token_id:
            ProviderToken.query.filter_by(id=webhook_token_id).delete()

        provider = self._provider_factory.for_user(current_user.id)
        can_clean_up_remotely, token = True, None
        try:
            token = provider.oauth_remote_token
        except Exception as exc:
            current_app.logger.warning(str(exc), exc_info=True)
            token = provider.get_remote_token(refresh_if_needed=False)
            can_clean_up_remotely = False

        if token:
            svc = VCSService(provider)
            repos = svc.user_enabled_repositories.all()
            repos_with_hooks = []
            for repo in repos:
                if repo.enabled:
                    repos_with_hooks.append((repo.provider_id, repo.hook))
                svc.mark_repo_disabled(repo)
            db.session.commit()
            if can_clean_up_remotely:
                disconnect_provider.delay(
                    self._provider_factory.id,
                    current_user.id,
                    token.access_token,
                    repos_with_hooks,
                )
            # NOTE: do NOT delete RemoteAccount/UserIdentity here; the view does it.


class GitHubVCSRemoteApp(_VCSRemoteAppMixin, GitHubRemoteApp):
    """GitHub remote app that also drives the repository-sync/webhook logic."""

    def __init__(self, provider_factory, **kwargs):
        """Configure the app from a VCS provider factory."""
        self._provider_factory = provider_factory
        kwargs.setdefault("name", provider_factory.id)
        kwargs.setdefault("title", provider_factory.name)
        kwargs.setdefault("description", provider_factory.description)
        kwargs.setdefault("icon", f"fa fa-{provider_factory.icon}")
        kwargs.setdefault(
            "scope", "read:user,user:email,admin:repo_hook,read:org,repo"
        )
        super().__init__(**kwargs)


class GitLabVCSRemoteApp(_VCSRemoteAppMixin, RemoteApp):
    """GitLab remote app (link-only) that also drives the VCS logic."""

    def __init__(self, provider_factory, **kwargs):
        """Configure the app from a VCS provider factory."""
        self._provider_factory = provider_factory
        self._base_url = provider_factory.base_url
        kwargs.setdefault("name", provider_factory.id)
        kwargs.setdefault("title", provider_factory.name)
        kwargs.setdefault("description", provider_factory.description)
        kwargs.setdefault("icon", f"fa fa-{provider_factory.icon}")
        kwargs.setdefault("link_only", True)  # no sign-up/anon login
        super().__init__(
            server_metadata=ServerMetadata(
                access_token_url=f"{self._base_url}/oauth/token",
                authorize_url=f"{self._base_url}/oauth/authorize",
                api_base_url=f"{self._base_url}/api/v4/",
            ),
            **kwargs,
        )

    def get_more_user_info(self, access_token):
        """Fetch the user profile using the ``python-gitlab`` client."""
        import gitlab

        gl = gitlab.Gitlab(self._base_url, oauth_token=access_token)
        gl.auth()
        user = gl.user.attributes
        return {
            "email": user["email"],
            "username": user["username"],
            "name": user["name"],
            "id": str(user["id"]),
        }

    def parse_user_info(self, id_token, extra_user_info):
        """Build the Invenio user info from the GitLab profile."""
        return UserInfo(
            user={
                "email": extra_user_info["email"],
                "profile": {
                    "username": extra_user_info["username"],
                    "full_name": extra_user_info["name"],
                },
            },
            external_id=extra_user_info["id"],
            external_method=self.name,
            extra_data={},
        )
