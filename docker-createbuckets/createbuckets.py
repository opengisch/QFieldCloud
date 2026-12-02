#!/usr/bin/env python3
import os
import subprocess

ALIAS = "default"

endpoint_url = os.environ["STORAGE_ENDPOINT_URL"]
access_key = os.environ["STORAGE_ACCESS_KEY_ID"]
secret_key = os.environ["STORAGE_SECRET_ACCESS_KEY"]
bucket_name = os.environ["STORAGE_BUCKET_NAME"]

print(f"Creating bucket: {bucket_name}", flush=True)

subprocess.run(
    ["/usr/bin/rc", "alias", "set", ALIAS, endpoint_url, access_key, secret_key],
    check=True,
)

subprocess.run(
    ["/usr/bin/rc", "mb", "--ignore-existing", f"{ALIAS}/{bucket_name}"],
    check=True,
)

subprocess.run(
    ["/usr/bin/rc", "anonymous", "set", "public", f"{ALIAS}/{bucket_name}/users"],
    check=True,
)

subprocess.run(
    ["/usr/bin/rc", "version", "enable", f"{ALIAS}/{bucket_name}"],
    check=True,
)
