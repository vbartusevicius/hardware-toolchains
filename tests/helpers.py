import subprocess


def run(*cmd: str, cwd: str | None = None) -> str:
    """Run a command and return its output; show the output when it fails."""
    p = subprocess.run(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, check=False)
    assert p.returncode == 0, f"{' '.join(cmd)} exited {p.returncode}\n{p.stdout[-4000:]}"
    return p.stdout
