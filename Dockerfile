FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8080

WORKDIR /app

# Install lean runtime dependencies only (omits heavy offline eval packages like ragas/datasets)
COPY requirements-prod.txt .
RUN pip install --no-cache-dir -r requirements-prod.txt

# Copy application source and PWA assets
COPY app.py auth_helper.py calendar_api.py config_secrets.py extractor.py ical_helper.py pwa_setup.py ./
COPY static ./static

# Generate 192/512 PNG icons and register /manifest.json + /sw.js in Streamlit's root static directory
RUN python pwa_setup.py

# Run as unprivileged user
RUN useradd --create-home --shell /bin/bash appuser && chown -R appuser:appuser /app
USER appuser

EXPOSE 8080

CMD ["sh", "-c", "streamlit run app.py --server.port=${PORT:-8080} --server.address=0.0.0.0 --server.headless=true --server.enableStaticServing=true --server.maxUploadSize=10 --client.showErrorDetails=none --server.enableWebsocketCompression=false --browser.gatherUsageStats=false"]
