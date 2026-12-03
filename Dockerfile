FROM python:3.12-slim
WORKDIR /app
COPY requirements.lock .
RUN pip install --no-cache-dir -r requirements.lock
COPY pyproject.toml .
COPY src src
RUN pip install --no-deps . && useradd --uid 10001 --create-home rulebook \
    && mkdir -p /app/data/raw /app/data/models && chown -R rulebook:rulebook /app/data
COPY examples examples
COPY evaluation evaluation
USER rulebook
EXPOSE 8000
HEALTHCHECK --interval=20s --timeout=5s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/readyz',timeout=3)"
CMD ["sh", "-c", "rulebook migrate && rulebook download-model && rulebook demo && rulebook refresh-jobs examples/placements.json && rulebook serve --host 0.0.0.0"]
