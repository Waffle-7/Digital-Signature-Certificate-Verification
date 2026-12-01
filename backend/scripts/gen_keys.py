"""
Generate RSA-2048 keypair for the university issuer.

Writes PEM files under backend/keys/ by default.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.crypto_ops import dump_private_key_pem, dump_public_key_pem, generate_rsa_keypair


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=ROOT / "keys",
        help="Directory for private.pem and public.pem",
    )
    args = parser.parse_args()
    args.out_dir.mkdir(parents=True, exist_ok=True)
    priv, pub = generate_rsa_keypair(2048)
    priv_path = args.out_dir / "private.pem"
    pub_path = args.out_dir / "public.pem"
    priv_path.write_bytes(dump_private_key_pem(priv))
    pub_path.write_bytes(dump_public_key_pem(pub))
    print(f"Wrote {priv_path} and {pub_path}")


if __name__ == "__main__":
    main()
