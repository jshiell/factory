"""Exit 1, listing the paths, if the working tree has untracked or modified files; run after the tests in CI."""
import subprocess
import sys


def dirty_paths() -> list[str]:
    status = subprocess.run(["git", "status", "--porcelain", "--untracked-files=all"],
                            capture_output=True, text=True, check=True)
    return status.stdout.splitlines()


def main() -> int:
    if dirty := dirty_paths():
        print("the tests left the working tree dirty:")
        print("\n".join(dirty))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
