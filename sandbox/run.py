"""Container entrypoint. Bound captured output and terminate slow commands."""

import json
import subprocess
import sys
import tempfile


def main():
    request = json.load(sys.stdin)
    args = {"python": ["python", "-B", "-"], "shell": ["/bin/sh", "-s"]}[
        request["tool"]
    ]
    with tempfile.TemporaryFile() as out:
        try:
            code = subprocess.run(
                args,
                input=request["source"].encode(),
                stdout=out,
                stderr=subprocess.STDOUT,
                timeout=12,
            ).returncode
        except subprocess.TimeoutExpired:
            code = 124
        out.seek(0)
        data = out.read(8193)
    print(
        json.dumps(
            dict(
                exit_code=code,
                output=data[:8192].decode(errors="replace"),
                truncated=len(data) > 8192,
            )
        )
    )


if __name__ == "__main__":
    main()
