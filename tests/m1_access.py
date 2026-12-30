"""Run the B01 integration suite against the project's local MySQL only."""
import json
import os
import secrets
import shutil
import subprocess

from scripts.services import env, load_accounts

if __name__ == "__main__":
    space = "acl" + secrets.token_hex(8)
    users, passwords = load_accounts(space)
    subprocess.run(
        [shutil.which("mvn") or "mvn", "-B", "-f", "backend/pom.xml", "-Dtest=AccessIT", "test"],
        env=dict(
            os.environ,
            DF_SPACE=space,
            DF_IDENTITIES=json.dumps(users),
            DF_ACCOUNTS=json.dumps(passwords),
            DF_PASSWORD=env["DF_PASSWORD"],
            DF_WORKER_TOKEN=secrets.token_hex(),
            DF_AI_TOKEN=secrets.token_hex(),
        ),
        check=True,
    )
