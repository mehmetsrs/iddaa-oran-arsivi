FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir fastapi uvicorn
COPY iddaa_arsiv ./iddaa_arsiv
ENV DB_PATH=/data/iddaa_arsiv.sqlite EXPORT_DIR=/data/exports BACKUP_DIR=/data/backups \
    PYTHONUNBUFFERED=1
VOLUME ["/data"]
EXPOSE 8000
# Varsayılan: paneli aç. Toplama için: docker run ... iddaa-arsiv collect
ENTRYPOINT ["python", "-m", "iddaa_arsiv"]
CMD ["serve", "--host", "0.0.0.0", "--port", "8000"]
