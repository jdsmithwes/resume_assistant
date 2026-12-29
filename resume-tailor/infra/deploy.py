"""Create or update the Resume Tailor hosting stack, then upload the site.

usage: python resume-tailor/infra/deploy.py

Reads the n8n address from site/config.js. Uses your default AWS credentials.
"""

import re
from pathlib import Path

import boto3
from botocore.exceptions import ClientError

STACK = "resume-tailor-site"
HERE = Path(__file__).parent
SITE = HERE.parent / "site"
FILES = {
    "index.html": "text/html; charset=utf-8",
    "style.css": "text/css; charset=utf-8",
    "app.js": "text/javascript; charset=utf-8",
    "checks.js": "text/javascript; charset=utf-8",
    "evidence.js": "text/javascript; charset=utf-8",
    "docx.js": "text/javascript; charset=utf-8",
    "pdf.js": "text/javascript; charset=utf-8",
    "vendor/pdf.min.mjs": "text/javascript; charset=utf-8",
    "vendor/pdf.worker.min.mjs": "text/javascript; charset=utf-8",
    "vendor/pdfjs-LICENSE.txt": "text/plain; charset=utf-8",
    "config.js": "text/javascript; charset=utf-8",
}


def main() -> None:
    config = SITE / "config.js"
    if not config.exists():
        raise SystemExit("Copy site/config.example.js to site/config.js and add your n8n address first.")
    origin = re.search(r"https://[A-Za-z0-9.-]+", config.read_text()).group()

    cfn = boto3.client("cloudformation", region_name="us-east-1")
    stack = dict(
        StackName=STACK,
        TemplateBody=(HERE / "site.yaml").read_text(),
        Parameters=[{"ParameterKey": "ApiOrigin", "ParameterValue": origin}],
        Tags=[{"Key": "project", "Value": "resume-tailor"}],
    )
    try:
        cfn.create_stack(**stack)
        print("Creating the hosting. This usually takes a few minutes...", flush=True)
        cfn.get_waiter("stack_create_complete").wait(StackName=STACK, WaiterConfig={"Delay": 10})
    except cfn.exceptions.AlreadyExistsException:
        try:
            cfn.update_stack(**stack)
            print("Updating the hosting...", flush=True)
            cfn.get_waiter("stack_update_complete").wait(StackName=STACK, WaiterConfig={"Delay": 10})
        except ClientError as e:
            if "No updates are to be performed" not in str(e):
                raise

    outputs = {o["OutputKey"]: o["OutputValue"] for o in cfn.describe_stacks(StackName=STACK)["Stacks"][0]["Outputs"]}
    s3 = boto3.client("s3", region_name="us-east-1")
    for name, content_type in FILES.items():
        # no-cache makes browsers and CloudFront check for a newer version, so updates show right away.
        s3.put_object(Bucket=outputs["BucketName"], Key=name, Body=(SITE / name).read_bytes(),
                      ContentType=content_type, CacheControl="no-cache")
    print(f"Uploaded {len(FILES)} files. The site is at {outputs['SiteUrl']}")


if __name__ == "__main__":
    main()
