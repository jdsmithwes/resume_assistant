"""Daily limits on Claude-powered actions, so one person (or a bot) can't drain the API credits.

Three counters per UTC day, kept in the DynamoDB table (items expire on their own via TTL):

    USAGE#user#<cognito sub>   signed-in person      DAILY_LIMIT_USER  (default 10)
    USAGE#ip#<hashed address>  visitor not signed in DAILY_LIMIT_ANON  (default 3)
    USAGE#site                 everyone together     DAILY_LIMIT_SITE  (default 200)

Each counter only goes up if it is still under its limit (a conditional update), so concurrent
requests can't overshoot. Network addresses are stored only as a salted hash.
Limits are off when DATA_TABLE is unset (local runs) or USAGE_LIMITS=off.
"""

from __future__ import annotations

import hashlib
import os
import time
from datetime import datetime, timezone

import boto3
from botocore.exceptions import ClientError


class LimitReached(Exception):
    """Message is safe to show to the person."""


def enabled() -> bool:
    return bool(os.getenv("DATA_TABLE")) and os.getenv("USAGE_LIMITS", "on").lower() != "off"


def limits() -> dict[str, int]:
    return {"user": int(os.getenv("DAILY_LIMIT_USER", "10")),
            "anon": int(os.getenv("DAILY_LIMIT_ANON", "3")),
            "site": int(os.getenv("DAILY_LIMIT_SITE", "200"))}


def _table():
    return boto3.resource("dynamodb", region_name=os.getenv("AWS_REGION", "us-east-1")).Table(os.environ["DATA_TABLE"])


def _day() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _who(user_id: str | None, client_ip: str | None) -> tuple[str, int]:
    if user_id:
        return f"user#{user_id}", limits()["user"]
    salt = os.getenv("APP_SECRET", "resume-assistant")
    hashed = hashlib.sha256(f"{salt}|{client_ip or 'unknown'}".encode()).hexdigest()[:32]
    return f"ip#{hashed}", limits()["anon"]


def _bump(key: str, limit: int, by: int = 1) -> int | None:
    """Add `by` to today's counter if that keeps it within `limit`. Returns the new count, or None if full."""
    try:
        r = _table().update_item(
            Key={"pk": f"USAGE#{key}", "sk": f"DAY#{_day()}"},
            UpdateExpression="ADD #c :by SET expires_at = :ttl",
            ConditionExpression="attribute_not_exists(#c) OR #c <= :max",
            ExpressionAttributeNames={"#c": "count"},
            ExpressionAttributeValues={":by": by, ":max": limit - by, ":ttl": int(time.time()) + 3 * 86400},
            ReturnValues="UPDATED_NEW",
        )
        return int(r["Attributes"]["count"])
    except ClientError as e:
        if e.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            return None
        raise


def _release(key: str) -> None:
    try:
        _table().update_item(Key={"pk": f"USAGE#{key}", "sk": f"DAY#{_day()}"},
                             UpdateExpression="ADD #c :minus", ConditionExpression="#c > :zero",
                             ExpressionAttributeNames={"#c": "count"},
                             ExpressionAttributeValues={":minus": -1, ":zero": 0})
    except ClientError:
        pass


def charge(user_id: str | None, client_ip: str | None) -> int | None:
    """Count one action. Returns how many this person has left today (None when limits are off).
    Raises LimitReached with a friendly message when a limit is hit."""
    if not enabled():
        return None
    who, mine = _who(user_id, client_ip)
    used = _bump(who, mine)
    if used is None:
        if user_id:
            raise LimitReached(f"You've used today's {mine} free actions. They reset at midnight UTC - "
                               "please come back tomorrow!")
        raise LimitReached(f"You've used the {mine} free actions for visitors today. Sign in on the "
                           f"👤 Account tab for {limits()['user']} a day, or come back tomorrow.")
    if _bump("site", limits()["site"]) is None:
        _release(who)
        raise LimitReached("Today's free capacity for everyone has been used up. Please try again tomorrow.")
    return mine - used


def refund(user_id: str | None, client_ip: str | None) -> None:
    """Give an action back when the Claude call itself failed."""
    if not enabled():
        return
    who, _ = _who(user_id, client_ip)
    _release(who)
    _release("site")


def remaining(user_id: str | None, client_ip: str | None) -> int | None:
    if not enabled():
        return None
    who, mine = _who(user_id, client_ip)
    item = _table().get_item(Key={"pk": f"USAGE#{who}", "sk": f"DAY#{_day()}"}).get("Item") or {}
    return max(0, mine - int(item.get("count", 0)))
