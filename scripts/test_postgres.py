"""Run pytest against a fresh disposable PostgreSQL cluster only."""

import os
import subprocess
import sys
import tempfile
from pathlib import Path


def main():
    os.environ["LC_ALL"] = "C"
    import pgserver

    with tempfile.TemporaryDirectory(dir="/tmp") as directory:
        with pgserver.get_server(Path(directory) / "db") as server:
            url = server.get_uri()
            env = dict(
                os.environ,
                TEST_DATABASE_URL=url,
                APP_DATABASE_URL=url,
                RAG_DATABASE_URL=url,
            )
            return subprocess.call(
                [
                    sys.executable,
                    "-m",
                    "pytest",
                    "test",
                    "-q",
                    "--tb=short",
                    *sys.argv[1:],
                ],
                env=env,
            )


if __name__ == "__main__":
    sys.exit(main())
