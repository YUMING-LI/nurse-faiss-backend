# === Base image ===
FROM python:3.11-slim

WORKDIR /app

# 安裝系統依賴
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    curl && \
    rm -rf /var/lib/apt/lists/*

# 安裝依賴
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# 複製程式碼
COPY . .

# 環境變數
ENV PYTHONUNBUFFERED=1
ENV PORT=80

# 啟動目前的 Flask app.py
CMD ["python", "app.py"]