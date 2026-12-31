FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    ENV=sit \
    HOST=0.0.0.0 \
    PORT=8012

WORKDIR /app

RUN apt-get update -o Acquire::Retries=5 \
    && apt-get install -y --no-install-recommends -o Acquire::Retries=5 \
        gcc libffi-dev curl ca-certificates ripgrep \
    && rm -rf /var/lib/apt/lists/*

COPY config/sdk-requirements.txt ./config/
COPY wheels/ ./wheels/
COPY pyproject.toml README.md ./
COPY src ./src
COPY runtime ./runtime

# SDK 基线从仓库本地 wheels/ 安装；其余依赖走默认公网源（外网构建）
RUN pip install --no-cache-dir "setuptools>=68" wheel \
    && pip install --no-cache-dir \
        --find-links=/app/wheels \
        /app/wheels/bocom_euvd_bocomagent-1.3.5-py3-none-any.whl \
        -c /app/config/sdk-requirements.txt \
    && pip install --no-cache-dir \
        --find-links=/app/wheels \
        --no-build-isolation \
        -c /app/config/sdk-requirements.txt \
        -e .

EXPOSE 8012

CMD ["python", "runtime/main.py"]
