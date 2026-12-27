"""Create/refresh Secret Manager secrets for the Cloud Run service without echoing values.

    python scripts/create_secrets.py <gcp-project>

- revive-openai-api-key   from OPENAI_API_KEY in .env
- revive-app-secret       random (signing + encryption at rest)
- revive-ops-password     random desk password, written to data/OPS_PASSWORD.txt (git-ignored) for you to share
- revive-tms-pilot-key    a fresh TMS sandbox tenant for the pilot feed (stable across restarts)
"""
import json
import secrets
import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PROJECT = sys.argv[1]
GCLOUD = "gcloud.cmd" if sys.platform == "win32" else "gcloud"


def env_value(name: str) -> str:
    for line in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
        if line.strip().startswith(name + "="):
            return line.split("=", 1)[1].strip().strip('"').strip("'")
    return ""


def exists(name: str) -> bool:
    r = subprocess.run([GCLOUD, "secrets", "describe", name, "--project", PROJECT], capture_output=True)
    return r.returncode == 0


def put(name: str, value: str, overwrite: bool = False) -> None:
    if exists(name):
        if not overwrite:
            print(f"{name}: exists, kept")
            return
        cmd = [GCLOUD, "secrets", "versions", "add", name, "--data-file=-", "--project", PROJECT]
    else:
        cmd = [GCLOUD, "secrets", "create", name, "--replication-policy=automatic", "--data-file=-", "--project", PROJECT]
    r = subprocess.run(cmd, input=value.encode(), capture_output=True)
    print(f"{name}: {'ok' if r.returncode == 0 else 'FAILED ' + r.stderr.decode()[:200]}")


def main():
    key = env_value("OPENAI_API_KEY")
    if not key:
        sys.exit("OPENAI_API_KEY missing in .env")
    put("revive-openai-api-key", key, overwrite=True)
    put("revive-app-secret", secrets.token_urlsafe(48))
    pw_file = ROOT / "data" / "OPS_PASSWORD.txt"
    if not exists("revive-ops-password"):
        pw = "revive-" + secrets.token_urlsafe(9)
        pw_file.parent.mkdir(exist_ok=True)
        pw_file.write_text(pw + "\n", encoding="utf-8")
        put("revive-ops-password", pw)
    else:
        print("revive-ops-password: exists, kept")
    if not exists("revive-tms-pilot-key"):
        req = urllib.request.Request("https://d2fx6o52qv8n2b.cloudfront.net/v1/sandbox/tenants",
                                     data=json.dumps({"name": "revive-pilot-cloudrun"}).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
        body = json.loads(urllib.request.urlopen(req, timeout=30).read())
        put("revive-tms-pilot-key", body["api_key"])
        print("pilot tenant:", body.get("tenant_id"))
    else:
        print("revive-tms-pilot-key: exists, kept")


if __name__ == "__main__":
    main()
