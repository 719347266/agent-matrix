from pathlib import Path
from typing import Protocol, BinaryIO
import os


class Storage(Protocol):
    def upload_target(
        self, key: str, size: int, content_type: str, expires: int
    ) -> dict: ...
    def staged_size(self, key: str) -> int: ...
    def finalize(self, key: str) -> None: ...
    def size(self, key: str) -> int: ...
    def open(self, key: str) -> BinaryIO: ...
    def delete(self, key: str) -> None: ...
    def delete_staging(self, key: str) -> None: ...


class LocalStorage:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def path(self, key):
        path = (self.root / key).resolve()
        if not path.is_relative_to(self.root) or path == self.root:
            raise ValueError("附件路径无效")
        return path

    def upload_target(self, key, size, content_type, expires):
        return {
            "method": "PUT",
            "headers": {"Content-Type": content_type, "Content-Length": str(size)},
            "requires_bearer": True,
        }

    def staged_size(self, key):
        staged = self.path("pending/" + key)
        return staged.stat().st_size if staged.exists() else self.size(key)

    def finalize(self, key):
        target, staged = self.path(key), self.path("pending/" + key)
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            os.replace(staged, target)
        elif staged.exists():
            staged.unlink()

    def size(self, key):
        return self.path(key).stat().st_size

    def open(self, key):
        return self.path(key).open("rb")

    def delete(self, key):
        self.path(key).unlink(missing_ok=True)
        self.delete_staging(key)

    def delete_staging(self, key):
        self.path("pending/" + key).unlink(missing_ok=True)


class S3Storage:
    """只操作私有桶；预签名只准上传到临时键，完成后复制为不可变正式对象。"""

    def __init__(self, settings, client=None):
        if not settings.s3_bucket:
            raise ValueError("请设置 CLOUD_S3_BUCKET")
        if client is None:
            import boto3

            client = boto3.client(
                "s3",
                endpoint_url=settings.s3_endpoint or None,
                region_name=settings.s3_region or None,
                aws_access_key_id=settings.s3_access_key or None,
                aws_secret_access_key=settings.s3_secret_key or None,
            )
        self.client, self.bucket = client, settings.s3_bucket

    def upload_target(self, key, size, content_type, expires):
        target = self.client.generate_presigned_post(
            self.bucket,
            "pending/" + key,
            Fields={"Content-Type": content_type},
            Conditions=[
                ["content-length-range", size, size],
                {"Content-Type": content_type},
            ],
            ExpiresIn=expires,
        )
        return {
            "method": "POST",
            "url": target["url"],
            "fields": target["fields"],
            "requires_bearer": False,
        }

    def staged_size(self, key):
        return self.client.head_object(Bucket=self.bucket, Key="pending/" + key)[
            "ContentLength"
        ]

    def finalize(self, key):
        self.client.copy_object(
            Bucket=self.bucket,
            Key=key,
            CopySource={"Bucket": self.bucket, "Key": "pending/" + key},
        )
        # 保留临时键直到授权过期，数据库提交失败后仍可重试完成上传。

    def size(self, key):
        return self.client.head_object(Bucket=self.bucket, Key=key)["ContentLength"]

    def open(self, key):
        return self.client.get_object(Bucket=self.bucket, Key=key)["Body"]

    def delete(self, key):
        self.client.delete_object(Bucket=self.bucket, Key=key)
        self.delete_staging(key)

    def delete_staging(self, key):
        self.client.delete_object(Bucket=self.bucket, Key="pending/" + key)
