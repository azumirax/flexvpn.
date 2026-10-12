"""Drive an interactive command through a pseudo-terminal and record the transcript.

Usage: drive.py TRANSCRIPT -- COMMAND... < script.json
script.json is a list of [expected_substring, answer] pairs, consumed in order.
Used by the end-to-end tests for prompts that must stay interactive (typed confirmations).
"""

import json
import os
import pty
import select
import sys
import time


def main() -> int:
    transcript_path = sys.argv[1]
    command = sys.argv[sys.argv.index("--") + 1 :]
    steps = json.load(sys.stdin)
    pid, fd = pty.fork()
    if pid == 0:
        os.environ["COLUMNS"] = "110"
        os.execvp(command[0], command)
    output = b""
    position = 0
    deadline = time.monotonic() + 1800
    while True:
        ready, _, _ = select.select([fd], [], [], 1)
        if ready:
            try:
                chunk = os.read(fd, 65536)
            except OSError:
                break
            if not chunk:
                break
            output += chunk
        if steps and steps[0][0].encode() in output[position:]:
            position = output.index(steps[0][0].encode(), position) + len(steps[0][0])
            time.sleep(0.2)
            os.write(fd, (steps.pop(0)[1] + "\n").encode())
        if time.monotonic() > deadline:
            break
    _, status = os.waitpid(pid, 0)
    with open(transcript_path, "wb") as handle:
        handle.write(output)
    if steps:
        print(f"unconsumed steps: {steps}", file=sys.stderr)
    return os.waitstatus_to_exitcode(status)


if __name__ == "__main__":
    sys.exit(main())
