import os
import boto3
from dotenv import load_dotenv

load_dotenv()

endpoint_url = os.getenv("S3_ENDPOINT_URL")
access_key = os.getenv("S3_ACCESS_KEY_ID")
secret_key = os.getenv("S3_SECRET_ACCESS_KEY")
bucket_name = os.getenv("S3_BUCKET_NAME")

if not all([endpoint_url, access_key, secret_key, bucket_name]):
    print("Error: Missing one or more S3 credentials in .env (S3_ENDPOINT_URL, S3_ACCESS_KEY_ID, S3_SECRET_ACCESS_KEY, S3_BUCKET_NAME)")
    exit(1)

s3 = boto3.client(
    "s3",
    endpoint_url=endpoint_url,
    aws_access_key_id=access_key,
    aws_secret_access_key=secret_key,
    region_name="auto",
)

cors_configuration = {
    "CORSRules": [
        {
            "AllowedHeaders": ["*"],
            "AllowedMethods": ["GET", "HEAD", "PUT"],
            "AllowedOrigins": [
                "http://127.0.0.1:8000",
                "http://localhost:8000",
                "http://localhost:3000",
                "http://20.87.214.0",
            ],
            "ExposeHeaders": ["ETag"],
            "MaxAgeSeconds": 3600,
        }
    ]
}

try:
    s3.put_bucket_cors(Bucket=bucket_name, CORSConfiguration=cors_configuration)
    print(f"Successfully applied CORS configuration to bucket '{bucket_name}' (methods: GET, HEAD, PUT).")
except Exception as e:
    print(f"Failed to set CORS configuration: {e}")
    exit(1)
