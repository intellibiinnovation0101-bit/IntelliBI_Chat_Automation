"""Open an IntelliBI compliance export (.ibexport). Usage: python open_export.py <file.ibexport> [output_folder]. The passphrase is asked for on screen (never put on the command line)."""
import getpass, io, os, sys, zipfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "chat_app"))
from chat.compliance import decrypt_export


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__); return 2
    src = sys.argv[1]
    out = sys.argv[2] if len(sys.argv) > 2 else os.path.splitext(src)[0]
    blob = open(src, "rb").read()
    try:
        data = decrypt_export(blob, getpass.getpass("Passphrase: ").strip())
    except Exception:
        print("That passphrase does not open this file (or the file is damaged)."); return 1
    os.makedirs(out, exist_ok=True)
    zipfile.ZipFile(io.BytesIO(data)).extractall(out)
    print("Opened into", out, "- handle it as confidential.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
