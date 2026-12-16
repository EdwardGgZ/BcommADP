FROM python:3.12-slim

ARG BOCOM_WHEEL_INDEX=""

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    ENV=sit \
    HOST=0.0.0.0 \
    PORT=8012 \
    PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple

WORKDIR /app

# Debian 官方源在国内易 502：换清华镜像 + 失败自动重试（参考 Design_Agent_Platform）
RUN for f in /etc/apt/sources.list.d/debian.sources /etc/apt/sources.list; do \
        if [ -f "$f" ]; then \
            sed -i 's|http://deb.debian.org|https://mirrors.tuna.tsinghua.edu.cn|g; s|http://security.debian.org|https://mirrors.tuna.tsinghua.edu.cn|g' "$f"; \
        fi; \
    done \
    && apt-get update -o Acquire::Retries=5 \
    && apt-get install -y --no-install-recommends -o Acquire::Retries=5 \
        gcc libffi-dev curl \
    && rm -rf /var/lib/apt/lists/*

COPY config/sdk-requirements.txt ./config/
COPY wheels/ ./wheels/

RUN pip install --no-cache-dir \
        --find-links=/app/wheels \
        ${BOCOM_WHEEL_INDEX:+--extra-index-url $BOCOM_WHEEL_INDEX} \
        -r /app/config/sdk-requirements.txt \
    && pip install --no-cache-dir "fastapi>=0.115" "uvicorn>=0.34" "httpx>=0.28" \
        "python-docx>=1.1" "openpyxl>=3.1" "python-pptx>=1.0" \
        "reportlab>=4.2" "pandas>=2.2" "matplotlib>=3.9"

COPY pyproject.toml README.md ./
COPY src ./src
COPY runtime ./runtime

RUN pip install --no-deps -e .

EXPOSE 8012

CMD ["python", "runtime/main.py"]
