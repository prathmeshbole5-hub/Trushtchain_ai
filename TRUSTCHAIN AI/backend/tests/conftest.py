"""
Pytest test isolation safeguards: prevent developer backend/.env S3/Supabase
settings from triggering unintended live storage calls during offline unit/integration tests.
"""

import os

for _key, _default in (
    ("STORAGE_BACKEND", "local"),
    ("STORAGE_PROVIDER", "local"),
    ("S3_ENDPOINT_URL", ""),
    ("S3_BUCKET", ""),
    ("S3_BUCKET_NAME", ""),
    ("S3_ACCESS_KEY", ""),
    ("S3_ACCESS_KEY_ID", ""),
    ("S3_SECRET_KEY", ""),
    ("S3_SECRET_ACCESS_KEY", ""),
    ("S3_REGION", "us-east-1"),
):
    os.environ.setdefault(_key, _default)
