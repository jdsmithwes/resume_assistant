"""Email-based accounts backed by an Amazon Cognito user pool.

Cognito stores and checks passwords and emails the verification codes; this app
never sees a password hash. The calls used here are Cognito's public (unsigned)
user APIs, so no AWS credentials are needed for sign-up / sign-in.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

import boto3
from botocore import UNSIGNED
from botocore.config import Config
from botocore.exceptions import ClientError


class AccountError(Exception):
    """A message that is safe to show to the user."""


@dataclass
class User:
    user_id: str        # Cognito `sub` - stable, unique, never reused
    email: str
    access_token: str
    refresh_token: str


def enabled() -> bool:
    return bool(os.getenv("COGNITO_CLIENT_ID"))


def _client():
    region = os.getenv("AWS_REGION", "us-east-1")
    return boto3.client("cognito-idp", region_name=region, config=Config(signature_version=UNSIGNED))


def _client_id() -> str:
    cid = os.getenv("COGNITO_CLIENT_ID")
    if not cid:
        raise AccountError("Accounts aren't configured. Set COGNITO_CLIENT_ID in .env.")
    return cid


_MESSAGES = {
    "UsernameExistsException": "An account with that email already exists. Sign in instead.",
    "InvalidPasswordException": "Password must be at least 8 characters with an upper-case letter, a lower-case letter and a number.",
    "CodeMismatchException": "That code isn't right. Check the email and try again.",
    "ExpiredCodeException": "That code has expired. Request a new one.",
    "NotAuthorizedException": "Incorrect email or password.",
    "UserNotConfirmedException": "Confirm your email first - enter the code we sent you.",
    "UserNotFoundException": "Incorrect email or password.",
    "LimitExceededException": "Too many attempts. Wait a few minutes and try again.",
    "TooManyRequestsException": "Too many attempts. Wait a few minutes and try again.",
    "InvalidParameterException": "Check the email address and try again.",
}


def _wrap(e: ClientError) -> AccountError:
    code = e.response.get("Error", {}).get("Code", "")
    return AccountError(_MESSAGES.get(code, e.response.get("Error", {}).get("Message", "Account error.")))


def _clean_email(email: str) -> str:
    email = (email or "").strip().lower()
    if "@" not in email or "." not in email.split("@")[-1]:
        raise AccountError("Enter a valid email address.")
    return email


def sign_up(email: str, password: str) -> None:
    try:
        _client().sign_up(ClientId=_client_id(), Username=_clean_email(email), Password=password or "",
                          UserAttributes=[{"Name": "email", "Value": _clean_email(email)}])
    except ClientError as e:
        raise _wrap(e) from None


def confirm_sign_up(email: str, code: str) -> None:
    try:
        _client().confirm_sign_up(ClientId=_client_id(), Username=_clean_email(email), ConfirmationCode=(code or "").strip())
    except ClientError as e:
        raise _wrap(e) from None


def resend_code(email: str) -> None:
    try:
        _client().resend_confirmation_code(ClientId=_client_id(), Username=_clean_email(email))
    except ClientError as e:
        raise _wrap(e) from None


def forgot_password(email: str) -> None:
    try:
        _client().forgot_password(ClientId=_client_id(), Username=_clean_email(email))
    except ClientError as e:
        raise _wrap(e) from None


def confirm_forgot_password(email: str, code: str, new_password: str) -> None:
    try:
        _client().confirm_forgot_password(ClientId=_client_id(), Username=_clean_email(email),
                                          ConfirmationCode=(code or "").strip(), Password=new_password or "")
    except ClientError as e:
        raise _wrap(e) from None


def sign_in(email: str, password: str) -> User:
    c = _client()
    try:
        r = c.initiate_auth(ClientId=_client_id(), AuthFlow="USER_PASSWORD_AUTH",
                            AuthParameters={"USERNAME": _clean_email(email), "PASSWORD": password or ""})
    except ClientError as e:
        raise _wrap(e) from None
    auth = r.get("AuthenticationResult")
    if not auth:
        raise AccountError("Sign-in needs an extra step this app doesn't support yet.")
    return _user_from_tokens(c, auth["AccessToken"], auth.get("RefreshToken", ""))


def refresh(refresh_token: str) -> User:
    """Sign back in on a later visit using the saved refresh token (valid 30 days)."""
    if not refresh_token:
        raise AccountError("No saved sign-in.")
    c = _client()
    try:
        r = c.initiate_auth(ClientId=_client_id(), AuthFlow="REFRESH_TOKEN_AUTH",
                            AuthParameters={"REFRESH_TOKEN": refresh_token})
    except ClientError as e:
        raise _wrap(e) from None
    auth = r["AuthenticationResult"]
    # Cognito may rotate the refresh token; keep the old one if it doesn't.
    return _user_from_tokens(c, auth["AccessToken"], auth.get("RefreshToken") or refresh_token)


def _user_from_tokens(c, access_token: str, refresh_token: str) -> User:
    # Ask Cognito who the token belongs to, so the user id comes from Cognito,
    # never from anything the browser sent. The id (`sub`) is permanent, which is
    # what ties every future sign-in to the same saved sessions.
    try:
        me = c.get_user(AccessToken=access_token)
    except ClientError as e:
        raise _wrap(e) from None
    attrs = {a["Name"]: a["Value"] for a in me["UserAttributes"]}
    return User(user_id=attrs["sub"], email=attrs.get("email", ""), access_token=access_token,
                refresh_token=refresh_token)


def sign_out(user: User) -> None:
    """Revoke the refresh token and invalidate the access token everywhere."""
    try:
        _client().global_sign_out(AccessToken=user.access_token)
    except ClientError:
        pass  # token already expired/revoked - nothing to do
