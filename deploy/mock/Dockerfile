FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /mock

RUN pip install --no-cache-dir "fastapi>=0.115" "uvicorn>=0.34" "httpx>=0.28"

COPY . /mock

EXPOSE 9200 9300 9400 9401 9090 8080

CMD ["python", "mock_faq_server.py", "--host", "0.0.0.0", "--port", "9400"]
