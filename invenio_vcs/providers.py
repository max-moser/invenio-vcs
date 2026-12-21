# SPDX-FileCopyrightText: 2025 CERN.
# SPDX-License-Identifier: MIT

"""Abstract classes to be implemented for each provider."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Generator
from urllib.parse import urlparse

from invenio_i18n import gettext as _
from invenio_oauth2server.models import Token as ProviderToken
from invenio_oauthclient import current_oauthclient
from invenio_oauthclient.models import RemoteAccount, RemoteToken
from urllib3 import HTTPResponse
from werkzeug.utils import cached_property

from invenio_vcs.errors import MultipleWebhooksError, RemoteAccountDataNotSet
from invenio_vcs.generic_models import (
    GenericContributor,
    GenericOwner,
    GenericRelease,
    GenericRepository,
    GenericUser,
    GenericWebhook,
)
class RepositoryServiceProviderFactory(ABC):
    """
    A factory to create user-specific VCS providers.

    This class is instantiated once per instance,
    usually in the `invenio.cfg` file. It contains general settings and methods that are impossible
    to generalise and must be specified on a provider-specific level.

    All methods within this class (except the constructor and update_config_override) should be pure functions.
    """

    def __init__(
        self,
        provider: type["RepositoryServiceProvider"],
        base_url: str,
        webhook_receiver_url: str,
        id: str,
        name: str,
        description: str,
        icon: str,
        credentials_key: str,
        repository_name: str,
        repository_name_plural: str,
        release_docs_link: str,
        repo_list_message: str | None = None,
        repo_list_info_link: str | None = None,
    ):
        """Initialize the repository service provider factory."""
        self.provider = provider
        self.base_url = base_url
        self.webhook_receiver_url = webhook_receiver_url
        self.id = id
        self.name = name
        self.description = description
        self.icon = icon
        self.credentials_key = credentials_key
        self.repository_name = repository_name
        self.repository_name_plural = repository_name_plural
        self.release_docs_link = release_docs_link
        self.repo_list_message = repo_list_message
        self.repo_list_info_link = repo_list_info_link

    def update_config_with_override(self, config_override: dict):
        """After the application is initialised, this method is called to override the provider configuration using VCS_PROVIDER_CONFIG_DICT if specified.

        This cannot happen in the constructor, as we don't have access to other config variables there yet since the app is not initialised.
        """
        self.base_url = config_override.get("base_url", self.base_url)
        self.webhook_receiver_url = config_override.get(
            "webhook_receiver_url", self.webhook_receiver_url
        )
        self.name = config_override.get("name", self.name)
        self.description = config_override.get("description", self.description)
        self.icon = config_override.get("icon", self.icon)
        self.credentials_key = config_override.get(
            "credentials_key", self.credentials_key
        )
        self.repository_name = config_override.get(
            "repository_name", self.repository_name
        )
        self.repository_name_plural = config_override.get(
            "repository_name_plural", self.repository_name_plural
        )
        self.release_docs_link = config_override.get(
            "release_docs_links", self.release_docs_link
        )
        self.repo_list_message = config_override.get(
            "repo_list_message", self.repo_list_message
        )
        self.repo_list_info_link = config_override.get(
            "repo_list_info_link", self.repo_list_info_link
        )

    @cached_property
    def oauth_remote(self):
        """The corresponding ``RemoteApp`` registered with the oauthclient.

        The reworked oauthclient stores registered apps in
        ``current_oauthclient.clients`` keyed by name (Authlib's ``oauth.remote_apps``
        holds the low-level authlib clients, not our ``RemoteApp`` instances).
        """
        return current_oauthclient.clients[self.id]

    @abstractmethod
    def build_oauth_remote_app(self, **kwargs):
        """Build the ``RemoteApp`` instance for this provider.

        The returned object is placed in ``OAUTHCLIENT_REMOTE_APPS`` (as a list
        entry) so the oauthclient registers it on app init.
        """
        raise NotImplementedError

    @property
    @abstractmethod
    def provider_specific_config(self) -> dict:
        """Returns a configuration dictionary with special options that are specific to a given provider.

        The value could, for example, be passed through the constructor. Provider classes can use this value
        internally. The structure is heavily provider-dependent so it should not be used externally except
        in very specific cases.
        """
        raise NotImplementedError

    @abstractmethod
    def url_for_repository(self, repository_name: str) -> str:
        """Generates the URL for the UI homepage of a repository."""
        raise NotImplementedError

    @abstractmethod
    def url_for_release(
        self, repository_name: str, release_id: str, release_tag: str
    ) -> str:
        """Generates the URL for the UI page of the details of a release."""
        raise NotImplementedError

    @abstractmethod
    def url_for_tag(self, repository_name: str, tag_name: str) -> str:
        """
        Generates the URL for the UI page showing the file tree for the latest commit with a given named tag.

        If the VCS does not implement a separate page for the release details and its tree, then `url_for_release` may
        return the same value as `url_for_tag`.
        """
        raise NotImplementedError

    @abstractmethod
    def url_for_new_release(self, repository_name: str) -> str:
        """Generates the URL for the UI page through which the user can create a new release for a specific repository."""
        raise NotImplementedError

    @abstractmethod
    def url_for_new_file(
        self, repository_name: str, branch_name: str, file_name: str
    ) -> str:
        """
        Generates the URL for the UI pages through which a new file with a specific name on a specific branch in a specific repository can be created.

        Usually, this allows the user to type the file contents directly or upload an existing file.
        """
        raise NotImplementedError

    @abstractmethod
    def url_for_new_repo(self) -> str:
        """Generates the URL for the UI page through which a new repository can be created."""
        raise NotImplementedError

    @abstractmethod
    def webhook_is_create_release_event(self, event_payload: dict[str, Any]):
        """
        Returns whether the raw JSON payload of a webhook event is an event corresponding to the publication of a webhook.

        Returning False will end further processing of the event.
        """
        raise NotImplementedError

    @abstractmethod
    def webhook_event_to_generic_release(
        self, event_payload: dict[str, Any]
    ) -> GenericRelease:
        """Returns the data of the release as extracted from the raw JSON payload of a webhook event, in generic form.

        The repository is not returned since VCS providers might not include this in the payload, and some only include
        partial fields. To get the full repository, it needs to be queried separately.
        """
        raise NotImplementedError

    def for_user(self, user_id: int):
        """Creates a provider for a specific user, taking the access token from the DB."""
        return self.provider(self, user_id)

    def for_access_token(self, user_id: int, access_token: str):
        """Creates a provider for a specific user, taking the access token directly as an argument."""
        return self.provider(self, user_id, access_token=access_token)

    @property
    def vocabulary(self):
        """UI terminology (and icon) for the provider."""
        return {
            "id": self.id,
            "name": self.name,
            "repository_name": self.repository_name,
            "repository_name_plural": self.repository_name_plural,
            "release_docs_link": self.release_docs_link,
            "repo_list_message": self.repo_list_message,
            "repo_list_info_link": self.repo_list_info_link,
            "icon": self.icon,
        }


class RepositoryServiceProvider(ABC):
    """
    The methods to interact with the API of a VCS provider.

    This class is user-specific and is always created from a `RepositoryServiceProviderFactory`.

    While some of the default method implementations (such as `access_token`) make access to
    the DB, overrides of the unimplemented methods should avoid doing so to minimise
    unexpected behaviour. Interaction should be solely with the API of the VCS provider.

    Providers must currently support all of these operations.
    """

    def __init__(
        self, factory: RepositoryServiceProviderFactory, user_id: int, access_token=None
    ) -> None:
        """
        Internal method for constructing the provider.

        It's recommended to use `for_user` in the factory instead of calling this constructor directly,
        as this ensures the VCS configuration is correctly present (e.g. the correct factory class is
        being used) and that the user ID / access token are passed in a clear and readable way.

        For example:

            GitHubProviderFactory().for_user(user_id)
        """
        self.factory = factory
        self.user_id = user_id
        self._access_token = access_token

    @cached_property
    def oauth_remote_account(self):
        """Returns the OAuth Remote Account corresponding to the user's authentication with the provider."""
        return RemoteAccount.get(self.user_id, self.factory.oauth_remote.client_id)

    @cached_property
    def oauth_remote_token(self):
        """Return OAuth remote token model."""
        return self.get_remote_token()

    def get_remote_token(self, refresh_if_needed=True):
        """
        Get the access token and refresh it if it is expired and `refresh_if_needed` is True.

        Prefer using the cached `oauth_remote_token` instead of calling this method directly,
        unless you want to stop a refresh from happening.
        """
        if self._access_token is not None:
            return self._access_token

        token = RemoteToken.get(self.user_id, self.factory.oauth_remote.client_id)

        if token is None:
            return None

        if token.is_expired and refresh_if_needed:
            # The old ``RemoteToken.refresh_access_token()`` no longer exists in the
            # reworked oauthclient. Refresh through the remote app's Authlib client
            # (whose ``update_token`` callback persists the refreshed token).
            remote_app = current_oauthclient.clients[self.factory.id]
            if remote_app.client is not None and token.refresh_token:
                remote_app.refresh_token(token.refresh_token)

        return token

    @cached_property
    def webhook_url(self):
        """
        Returns a formatted version of the webhook receiver URL specified in the provider factory.

        The `{token}` variable in this URL string is replaced with the user-specific
        webhook token.
        """
        if not self.oauth_remote_account.extra_data.get("tokens", {}).get("webhook"):
            raise RemoteAccountDataNotSet(
                self.user_id,
                _(
                    "Webhook data not found for user's token. Please disconnect and reconnect the account again."
                ),
            )

        webhook_token = ProviderToken.query.filter_by(
            id=self.oauth_remote_account.extra_data["tokens"]["webhook"]
        ).first()
        if webhook_token:
            return self.factory.webhook_receiver_url.format(
                token=webhook_token.access_token
            )

    def is_configured_webhook(self, url: str | None):
        """Check if webhook url is valid.

        The webhook url is valid if it has the same host as the configured webhook url.

        :param str url: The webhook url to be checked.
        :returns: True if the webhook url is valid, False otherwise.
        """
        if not url:
            return False
        configured_host = urlparse(self.webhook_url).netloc
        url_host = urlparse(url).netloc
        if not (configured_host and url_host):
            return False
        return configured_host == url_host

    @abstractmethod
    def list_repositories(self) -> dict[str, GenericRepository] | None:
        """
        Returns a dictionary of {repository_id: GenericRepository} for the current user.

        This should return _all_ repositories for which the user has permission
        to create and delete webhooks.

        This means this function could return extremely large dictionaries in some cases,
        but it will only be called during irregular sync events and stored in the DB.
        """
        raise NotImplementedError

    @abstractmethod
    def list_repository_webhooks(
        self, repository_id: str
    ) -> list[GenericWebhook] | None:
        """
        Returns an arbitrarily ordered list of the current webhooks of a repository.

        This list should only include active webhooks which generate events for which
        the corresponding `RepositoryServiceProviderFactory.webhook_is_create_release_event`
        would return True.
        """
        raise NotImplementedError

    def get_configured_webhook(self, repository_id: str) -> GenericWebhook | None:
        """Get the webhook for which `is_configured_webhook` is true.

        Repositories should only have one valid configured webhook for this Invenio instance.
        This method will check all registered webhooks for the `repository_id`. If there are
        multiple, a `MultipleWebhooksError` will be raised.
        """
        webhooks = self.list_repository_webhooks(repository_id)
        if webhooks is None:
            return None
        found_hook = None
        for hook in webhooks:
            if self.is_configured_webhook(hook.url):
                if found_hook is not None:
                    # Raise an error if this is not the first matching webhook.
                    raise MultipleWebhooksError(repository_id)

                found_hook = hook
        return found_hook

    @abstractmethod
    def get_repository(self, repository_id: str) -> GenericRepository | None:
        """Returns the details of a specific repository by ID, or None if the repository does not exist or the user has no permission to view it."""
        raise NotImplementedError

    @abstractmethod
    def list_repository_contributors(
        self, repository_id: str, max: int | None = None
    ) -> list[GenericContributor] | None:
        """
        Returns the list of entities that have contributed to a given repository.

        This list may contain entities that are not currently or have never been
        registered users of the VCS provider (e.g. in the case of repos imported
        from a remote source). The list may include non-human contributors
        (e.g. automated tools or organisations).

        The list must be returned in order of descending number of commits. If
        this is not possible (e.g. due to a limitation of the VCS API), it may
        be returned in an arbitrary order.

        Returns None if the repository does not exist or the user has no permission
        to view it or its contributors.
        """
        raise NotImplementedError

    @abstractmethod
    def list_repository_user_ids(self, repository_id: str) -> list[str] | None:
        """
        Returns a list of the IDs of valid users registered with the VCS provider that have sufficient permission to create/delete webhooks on the given repository.

        This list should contain all users for which the corresponding
        repo would be included in a `list_repositories` call.

        Returns None if the repository does not exist or the user has no permission
        to view it or its member users.
        """
        raise NotImplementedError

    @abstractmethod
    def get_repository_owner(self, repository_id: str) -> GenericOwner | None:
        """
        Returns the 'owner' of a repository, which is either a user or a group/organization.

        Returns None if the repository does not exist or the user does not have permission
        to find out its owner.
        """
        raise NotImplementedError

    @abstractmethod
    def create_webhook(self, repository_id: str) -> str | None:
        """
        Creates a new webhook for a given repository, triggerred by a "create release" event.

        The URL destination is specified by `RepositoryServiceProvider.webhook_url`.
        Events must be delivered via an HTTP POST request with a JSON payload.

        Returns the ID of the new webhook as returned by the provider, or None if the
        creation failed due to the repository not existing or the user not having permission
        to create a webhook.
        """
        raise NotImplementedError

    @abstractmethod
    def delete_webhook(self, repository_id: str, hook_id: str | None = None) -> bool:
        """
        Deletes a webhook from the specified repository.

        If `hook_id` is specified, the webhook with that ID must be deleted.
        Otherwise, all webhooks with URLs for which `is_valid_webhook` would return
        True should be deleted.

        Returns True if the deletion was successful, and False if it failed due to
        the repository not existing or the user not having permission to delete its
        webhooks.
        """
        raise NotImplementedError

    @abstractmethod
    def update_webhook(self, repository_id: str, hook_id: str) -> bool:
        """
        Updates a webhook from the specified repository.

        Edits a webhook with the given `hook_id` in `repository_id` by changing its
        metadata to match what they would be if the hook had been freshly created by `create_webhook`.

        Raises an exception if user does not have permission to modify the repository/hook.
        Returns False if the repository does not exist.
        Returns True if the webhook is successfully updated or no updated is needed.
        """
        raise NotImplementedError

    @abstractmethod
    def get_own_user(self) -> GenericUser | None:
        """
        Returns information about the user for which this class has been instantiated, or None if the user does not exist.

        For example, if the user ID is incorrectly specified.
        """
        raise NotImplementedError

    @abstractmethod
    def resolve_release_zipball_url(self, release_zipball_url: str) -> str | None:
        """Applies any additional transformation to the zipball URL, for example choosing between multiple file versions.

        The behaviour of this is specific to the VCS provider. In many cases, it might not be necessary whatsoever,
        in which case it can be configured as a no-op (by simply returning the original `release_zipball_url`).
        """
        raise NotImplementedError

    @abstractmethod
    def fetch_release_zipball(
        self, release_zipball_url: str, timeout: int
    ) -> Generator[HTTPResponse]:
        """
        Returns the HTTP response for downloading the contents of a zipball from a given release.

        This is provider-specific functionality as it will require attaching an auth token
        to the request for private repos (and even public repos to avoid rate limits sometimes).
        """
        raise NotImplementedError

    @abstractmethod
    def retrieve_remote_file(
        self, repository_id: str, ref_name: str, file_name: str
    ) -> bytes | None:
        """
        Downloads the contents of a specific file in a repo for a given ref (which could be a tag, a commit ref, a branch name, etc).

        Returns the raw bytes, or None if the repo/file does not exist or the user doesn't have permission to view it.
        """
        raise NotImplementedError

    @abstractmethod
    def revoke_token(self, access_token: str):
        """Revoke the validity of a specific access token permanently."""
        raise NotImplementedError
