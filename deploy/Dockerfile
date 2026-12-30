FROM python:3.12-slim

# 内外网同一套平台代码，仅 SDK 发行名与源不同：
#   内网（默认）：bocom-euvd-bocomagent==1.3.5 + 内网 PyPI
#   外网：--build-arg SDK_PACKAGE=bocomagent \
#         --build-arg BOCOM_WHEEL_INDEX=https://pypi.tuna.tsinghua.edu.cn/simple \
#         --build-arg BOCOM_WHEEL_TRUSTED_HOST=pypi.tuna.tsinghua.edu.cn
ARG SDK_PACKAGE=bocom-euvd-bocomagent
ARG SDK_VERSION=1.3.5
ARG BOCOM_WHEEL_INDEX="http://afty.bocomm.tst/repo/api/pypi/pypi-public/simple"
ARG BOCOM_WHEEL_TRUSTED_HOST="afty.bocomm.tst"

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    ENV=sit \
    HOST=0.0.0.0 \
    PORT=8012 \
    PIP_INDEX_URL=${BOCOM_WHEEL_INDEX} \
    PIP_TRUSTED_HOST=${BOCOM_WHEEL_TRUSTED_HOST}

WORKDIR /app

# Debian 官方源在国内易 502：换清华镜像 + 失败自动重试（参考 Design_Agent_Platform）
RUN for f in /etc/apt/sources.list.d/debian.sources /etc/apt/sources.list; do \
        if [ -f "$f" ]; then \
            sed -i 's|http://deb.debian.org|https://mirrors.tuna.tsinghua.edu.cn|g; s|http://security.debian.org|https://mirrors.tuna.tsinghua.edu.cn|g' "$f"; \
        fi; \
    done \
    && apt-get update -o Acquire::Retries=5 \
    && apt-get install -y --no-install-recommends -o Acquire::Retries=5 \
        gcc libffi-dev curl ca-certificates ripgrep \
    && rm -rf /var/lib/apt/lists/*

COPY config/sdk-requirements.txt ./config/
COPY wheels/ ./wheels/
COPY pyproject.toml README.md ./
COPY src ./src
COPY runtime ./runtime

# 先装固定 SDK 基线（1.3.5），再按 pyproject.toml 安装平台运行依赖并安装平台包
RUN sed -i "s/^bocom-euvd-bocomagent==.*/${SDK_PACKAGE}==${SDK_VERSION}/" /app/config/sdk-requirements.txt \
    && sed -i "s/\"bocom-euvd-bocomagent==[^\"]*\"/\"${SDK_PACKAGE}==${SDK_VERSION}\"/" /app/pyproject.toml \
    && pip install --no-cache-dir \
        --find-links=/app/wheels \
        -r /app/config/sdk-requirements.txt \
    && pip install --no-cache-dir \
        --find-links=/app/wheels \
        -e .

EXPOSE 8012

CMD ["python", "runtime/main.py"]
