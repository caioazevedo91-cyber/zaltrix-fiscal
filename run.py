"""Roda o sistema no seu computador: python run.py  e abra http://localhost:5000"""
import os
from pathlib import Path

# Lê o arquivo .env (se existir) sem precisar de biblioteca extra.
_env = Path(__file__).resolve().parent / ".env"
if _env.exists():
    for linha in _env.read_text(encoding="utf-8").splitlines():
        linha = linha.strip()
        if linha and not linha.startswith("#") and "=" in linha:
            chave, valor = linha.split("=", 1)
            os.environ.setdefault(chave.strip(), valor.strip())

from app import create_app  # noqa: E402

app = create_app()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)), debug=os.environ.get("DEBUG") == "1")
