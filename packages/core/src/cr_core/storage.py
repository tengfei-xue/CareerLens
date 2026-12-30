import boto3
from botocore.config import Config

from cr_core.config import Settings


def storage_client(settings: Settings):
    return boto3.client(
        "s3",
        endpoint_url=settings.minio_endpoint,
        aws_access_key_id=settings.minio_access_key.get_secret_value(),
        aws_secret_access_key=settings.minio_secret_key.get_secret_value(),
        # MinIO 固定使用 us-east-1，无需作为配置项暴露。
        region_name="us-east-1",
        config=Config(
            connect_timeout=3,
            read_timeout=5,
            # One total attempt, including the initial request. A lost PUT response
            # must not cause an SDK replay against a service allowing overwrites.
            retries={"mode": "standard", "total_max_attempts": 1},
            s3={"addressing_style": "path"},
        ),
    )
