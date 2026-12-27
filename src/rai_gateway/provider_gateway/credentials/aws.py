"""AWS credentials and SigV4 signing for the Bedrock upstream.

Credentials come from the standard AWS chain (environment, shared config, web identity,
ECS task role, EC2 instance role), or from a role the gateway assumes. They are
refreshed by botocore, stay in the process and never reach a client.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)

_ROLE_ARN = re.compile(r"^arn:aws[a-z-]*:iam::\d{12}:role/[\w+=,.@/-]+$")
# The instance metadata lookup takes seconds when there is none: do not repeat it for
# every request.
_RETRY_AFTER_FAILURE_SECONDS = 30.0


class AwsCredentialError(Exception):
    """No usable AWS credential. The message is fixed text, never a secret."""


@dataclass(frozen=True)
class AwsSigner:
    """Signs one request with the credentials that were current when it was resolved."""

    region: str
    credentials: Any = field(repr=False)
    service: str = "bedrock"

    def sign(
        self, method: str, url: str, headers: Mapping[str, str], body: bytes
    ) -> dict[str, str]:
        """Return ``headers`` with the SigV4 headers added."""
        from botocore.auth import SigV4Auth
        from botocore.awsrequest import AWSRequest

        request = AWSRequest(method=method, url=url, data=body, headers=dict(headers))
        SigV4Auth(self.credentials, self.service, self.region).add_auth(request)
        return dict(request.headers.items())


class AwsCredentialProvider:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._base: Any = None
        self._roles: dict[str, Any] = {}
        self._failed_at: float | None = None

    def signer(self, region: str, *, role_arn: str | None = None) -> AwsSigner:
        from botocore.exceptions import BotoCoreError, ClientError

        try:
            with self._lock:
                source = (
                    self._role(role_arn, region)
                    if role_arn is not None
                    else self._default()
                )
            return AwsSigner(region, source.get_frozen_credentials())
        except (BotoCoreError, ClientError) as exc:
            logger.warning("AWS credential lookup failed: %s", type(exc).__name__)
            raise AwsCredentialError("AWS credentials could not be obtained") from exc

    def reset(self) -> None:
        with self._lock:
            self._base, self._roles, self._failed_at = None, {}, None

    def _default(self) -> Any:
        if self._base is not None:
            return self._base
        if (
            self._failed_at is not None
            and time.monotonic() - self._failed_at < _RETRY_AFTER_FAILURE_SECONDS
        ):
            raise AwsCredentialError("No AWS credentials found")
        from botocore.session import get_session

        self._base = get_session().get_credentials()
        if self._base is None:
            self._failed_at = time.monotonic()
            raise AwsCredentialError("No AWS credentials found")
        return self._base

    def _role(self, role_arn: str, region: str) -> Any:
        if role_arn in self._roles:
            return self._roles[role_arn]
        if not _ROLE_ARN.match(role_arn):
            raise AwsCredentialError("Not an IAM role ARN")
        from botocore.credentials import (
            AssumeRoleCredentialFetcher,
            DeferredRefreshableCredentials,
        )
        from botocore.session import get_session

        def client(service: str, **kwargs: Any) -> Any:
            return get_session().create_client(
                service, **{"region_name": region, **kwargs}
            )

        fetcher = AssumeRoleCredentialFetcher(
            client,
            self._default(),
            role_arn,
            extra_args={"RoleSessionName": "rai-gateway"},
        )
        self._roles[role_arn] = DeferredRefreshableCredentials(
            method="assume-role", refresh_using=fetcher.fetch_credentials
        )
        return self._roles[role_arn]


aws_credential_provider = AwsCredentialProvider()
