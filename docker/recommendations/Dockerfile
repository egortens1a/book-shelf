FROM python:3.11-slim

WORKDIR /app
ARG APT_MIRROR=mirrors.tuna.tsinghua.edu.cn
ARG PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple

# Системные зависимости для сборки C-расширений.
# Debian 13/trixie хранит источники в deb822-формате, отсюда два sed.
RUN sed -i "s|deb.debian.org|${APT_MIRROR}|g" /etc/apt/sources.list.d/debian.sources 2>/dev/null || \
    sed -i "s|deb.debian.org|${APT_MIRROR}|g" /etc/apt/sources.list; \
    apt-get update && apt-get install -y --no-install-recommends gcc \
    && rm -rf /var/lib/apt/lists/*

# Зависимости отдельным слоем до кода: правка src/ не сбрасывает кэш pip.
# Ниже проект ставится с --no-deps, поэтому без этого шага образ не запустится.
COPY requirements.txt .
COPY docker/recommendations/requirements.txt ./requirements-recommendations.txt
RUN pip install --no-cache-dir --index-url "${PIP_INDEX_URL}" \
    -r requirements.txt -r requirements-recommendations.txt

COPY pyproject.toml .
COPY src/ ./src/
RUN pip install --no-cache-dir --no-deps --index-url "${PIP_INDEX_URL}" .

EXPOSE 50051
CMD ["python", "-m", "recsys.server"]
