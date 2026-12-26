#!/usr/bin/env python3
"""Standalone S3 integration smoke test for Hubive.

Tests the root .env loading, AWS credential chain (never hardcodes keys),
private bucket enforcement, upload, SigV4 presigned GET download, byte
verification, and cleanup — without requiring Supabase credentials.
"""

import os
import sys
import tempfile
import time
import urllib.error
import urllib.request

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from dotenv import load_dotenv

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENV_PATH = os.path.join(ROOT_DIR, ".env")


def get_s3_client(region: str):
    return boto3.client(
        "s3",
        region_name=region,
        endpoint_url=f"https://s3.{region}.amazonaws.com" if region != "us-east-1" else None,
        config=Config(signature_version="s3v4"),
    )


def main() -> int:
    env_loaded = load_dotenv(ENV_PATH)
    bucket = os.getenv("S3_BUCKET_NAME", "").strip()
    region = os.getenv("AWS_REGION", "").strip()

    print(f"Root .env path : {ENV_PATH} (loaded={env_loaded})")
    print(f"S3_BUCKET_NAME : {bucket}")
    print(f"AWS_REGION     : {region}")

    if not bucket or not region:
        print("FAIL: S3_BUCKET_NAME and AWS_REGION must be set in root .env")
        return 1

    sts = boto3.client("sts", region_name=region)
    identity = sts.get_caller_identity()
    print(f"Caller ARN     : {identity['Arn']}")

    s3 = get_s3_client(region)
    test_key = f"exports/_s3_smoke_test/hubive_test_{int(time.time())}.mp4"
    payload = f"hubive-s3-smoke-test-{int(time.time())}".encode("utf-8")
    tmp_path = None
    uploaded = False

    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=".mp4") as tmp:
            tmp.write(payload)
            tmp_path = tmp.name

        # 1. Upload
        print(f"1. Uploading test object to s3://{bucket}/{test_key} ...")
        s3.upload_file(
            tmp_path,
            bucket,
            test_key,
            ExtraArgs={"ContentType": "video/mp4"},
        )
        uploaded = True
        print("   PASS: Upload succeeded")

        # 2. Verify unauthenticated direct URL is blocked (private bucket)
        direct_url = f"https://{bucket}.s3.{region}.amazonaws.com/{test_key}"
        print("2. Verifying direct unsigned URL is blocked ...")
        try:
            with urllib.request.urlopen(direct_url, timeout=15) as resp:
                print(f"   FAIL: Bucket appears publicly readable (HTTP {resp.status})!")
                return 1
        except urllib.error.HTTPError as http_err:
            if http_err.code == 403:
                print("   PASS: Direct unsigned request denied (HTTP 403)")
            else:
                print(f"   WARN: Direct unsigned request returned HTTP {http_err.code}")

        # 3. Generate presigned GET URL & download
        print("3. Generating SigV4 presigned GET URL and downloading ...")
        presigned_url = s3.generate_presigned_url(
            "get_object",
            Params={"Bucket": bucket, "Key": test_key},
            ExpiresIn=120,
        )
        with urllib.request.urlopen(presigned_url, timeout=15) as resp:
            downloaded = resp.read()
            status = resp.status

        if status == 200 and downloaded == payload:
            print(f"   PASS: Presigned GET returned HTTP 200 with matching bytes ({len(downloaded)} bytes)")
        else:
            print(f"   FAIL: HTTP {status}, bytes matched={downloaded == payload}")
            return 1

    except (BotoCoreError, ClientError, urllib.error.URLError) as err:
        print(f"FAIL: {err}")
        return 1
    finally:
        if uploaded:
            try:
                print("4. Deleting temporary test object from S3 ...")
                s3.delete_object(Bucket=bucket, Key=test_key)
                print("   PASS: Test object deleted")
            except (BotoCoreError, ClientError) as del_err:
                print(f"   WARN: Failed to delete test object {test_key}: {del_err}")
        if tmp_path and os.path.exists(tmp_path):
            os.remove(tmp_path)

    print("\nALL S3 SMOKE TESTS PASSED.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
