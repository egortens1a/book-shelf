FROM python:3.11-slim

WORKDIR /app
ARG PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple

COPY docker/notifications/requirements.txt .
RUN python -m pip install --no-cache-dir --index-url "${PIP_INDEX_URL}" -r requirements.txt

COPY src/notifications_service/ ./notifications_service/

EXPOSE 8001
CMD ["python", "-m", "notifications_service.main"]
