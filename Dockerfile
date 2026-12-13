FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PORT=8000 DATABASE_PATH=/data/zaltrix_fiscal.db \
    TZ="<-03>3"
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
RUN useradd -m zaltrix && mkdir -p /data && chown -R zaltrix /data /app
USER zaltrix

EXPOSE 8000
# Com CRIAR_DEMO=1 a conta de demonstração é criada ao ligar (útil no plano grátis, que apaga os dados ao dormir).
CMD sh -c 'if [ "$CRIAR_DEMO" = "1" ]; then python scripts/demo.py; fi; exec gunicorn --bind 0.0.0.0:${PORT} --workers 2 --threads 4 --timeout 300 run:app'
