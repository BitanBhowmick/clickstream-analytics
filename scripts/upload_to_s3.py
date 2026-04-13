"""
upload_to_s3.py
---------------
Uploads all generated .jsonl files from ./data/ to your S3 bucket.

Prerequisites:
    pip install boto3
    aws configure   (or set env vars: AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY, AWS_DEFAULT_REGION)

Usage:
    python scripts/upload_to_s3.py --bucket YOUR_BUCKET_NAME [--prefix clickstream/raw/]
"""

import argparse
import os
import sys

try:
    import boto3
    from botocore.exceptions import NoCredentialsError, ClientError
except ImportError:
    sys.exit("boto3 not installed. Run:  pip install boto3")


def upload_files(bucket: str, prefix: str, data_dir: str):
    s3 = boto3.client("s3")
    files = sorted(f for f in os.listdir(data_dir) if f.endswith(".jsonl"))

    if not files:
        print(f"No .jsonl files found in {data_dir}")
        return

    print(f"\nUploading {len(files)} file(s) to s3://{bucket}/{prefix}\n")

    for filename in files:
        local_path = os.path.join(data_dir, filename)
        s3_key = prefix + filename

        try:
            s3.upload_file(
                local_path, bucket, s3_key,
                ExtraArgs={"ContentType": "application/json"}
            )
            print(f"  ✓  s3://{bucket}/{s3_key}")
        except NoCredentialsError:
            sys.exit("\nAWS credentials not found. Run  aws configure  or set env vars.")
        except ClientError as e:
            print(f"  ✗  {filename} — {e.response['Error']['Message']}")

    print("\nUpload complete.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Upload clickstream JSONL files to S3")
    parser.add_argument("--bucket", required=True, help="S3 bucket name")
    parser.add_argument("--prefix", default="clickstream/raw/", help="S3 key prefix (folder path)")
    args = parser.parse_args()

    data_dir = os.path.join(os.path.dirname(__file__), "..", "data")
    upload_files(args.bucket, args.prefix, data_dir)
