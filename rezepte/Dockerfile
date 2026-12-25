FROM python:3.13-alpine
LABEL io.hass.version="1.1.0" io.hass.type="app" io.hass.arch="aarch64|amd64"
ENV PYTHONUNBUFFERED=1
WORKDIR /app
COPY server.py index.html seed.json ./
CMD ["python3", "/app/server.py"]
