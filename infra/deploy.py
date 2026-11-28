"""Create or update one of the CloudFormation stacks in this folder.

usage:
    python infra/deploy.py foundation [Key=Value ...]
    python infra/deploy.py app        [Key=Value ...]
    python infra/deploy.py guard      [Key=Value ...]

Stack names are resume-assistant-<name>. Parameters not given keep their previous value on
updates (or the template default on create). Uses your default AWS credentials.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

import boto3
from botocore.exceptions import ClientError

REGION = "us-east-1"
HERE = Path(__file__).parent


def deploy(name: str, overrides: dict[str, str]) -> dict[str, str]:
    cfn = boto3.client("cloudformation", region_name=REGION)
    stack = f"resume-assistant-{name}"
    body = (HERE / f"{name}.yaml").read_text()
    declared = cfn.validate_template(TemplateBody=body)["Parameters"]
    try:
        current = cfn.describe_stacks(StackName=stack)["Stacks"][0]
        while current["StackStatus"].endswith("_IN_PROGRESS") and current["StackStatus"] != "REVIEW_IN_PROGRESS":
            print(f"{stack}: waiting for {current['StackStatus']} to finish...", flush=True)
            time.sleep(15)
            current = cfn.describe_stacks(StackName=stack)["Stacks"][0]
        if current["StackStatus"] == "ROLLBACK_COMPLETE":
            # A failed first create leaves an empty stack that can only be deleted, then created again.
            print(f"{stack}: removing the failed first attempt (it holds no resources)...", flush=True)
            cfn.delete_stack(StackName=stack)
            cfn.get_waiter("stack_delete_complete").wait(StackName=stack)
            raise ClientError({"Error": {"Message": "Stack does not exist"}}, "DescribeStacks")
        exists = current["StackStatus"] != "REVIEW_IN_PROGRESS"
    except ClientError as e:
        if "does not exist" not in str(e):
            raise
        exists = False
    params = []
    for p in declared:
        key = p["ParameterKey"]
        if key in overrides:
            params.append({"ParameterKey": key, "ParameterValue": overrides[key]})
        elif exists:
            params.append({"ParameterKey": key, "UsePreviousValue": True})
    kwargs = dict(StackName=stack, TemplateBody=body, Parameters=params,
                  Capabilities=["CAPABILITY_NAMED_IAM"], Tags=[{"Key": "project", "Value": "resume-assistant"}])
    if exists:
        try:
            cfn.update_stack(**kwargs)
        except ClientError as e:
            if "No updates are to be performed" in str(e):
                print(f"{stack}: already up to date")
                return outputs(cfn, stack)
            raise
        target = "UPDATE_COMPLETE"
    else:
        cfn.create_stack(**kwargs, OnFailure="ROLLBACK")
        target = "CREATE_COMPLETE"
    print(f"{stack}: {'updating' if exists else 'creating'}...", flush=True)
    seen: set[str] = set()
    while True:
        time.sleep(10)
        for ev in reversed(cfn.describe_stack_events(StackName=stack)["StackEvents"][:30]):
            if ev["EventId"] in seen:
                continue
            seen.add(ev["EventId"])
            if ev["ResourceStatus"].endswith("FAILED"):
                print(f"  ✗ {ev['LogicalResourceId']}: {ev.get('ResourceStatusReason', '')}", flush=True)
            elif ev["ResourceStatus"] in ("CREATE_COMPLETE", "UPDATE_COMPLETE") and ev["LogicalResourceId"] != stack:
                print(f"  ✓ {ev['LogicalResourceId']}", flush=True)
        status = cfn.describe_stacks(StackName=stack)["Stacks"][0]["StackStatus"]
        if status == target:
            print(f"{stack}: {status}")
            return outputs(cfn, stack)
        if status.endswith(("FAILED", "ROLLBACK_COMPLETE")) or status in ("UPDATE_ROLLBACK_COMPLETE",):
            raise SystemExit(f"{stack}: {status}")


def outputs(cfn, stack: str) -> dict[str, str]:
    out = {o["OutputKey"]: o["OutputValue"] for o in cfn.describe_stacks(StackName=stack)["Stacks"][0].get("Outputs", [])}
    for k, v in out.items():
        print(f"  {k} = {v}")
    return out


if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    deploy(sys.argv[1], dict(a.split("=", 1) for a in sys.argv[2:]))
