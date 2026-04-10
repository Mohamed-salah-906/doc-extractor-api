FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app_v2.py config.py extraction.py models.py prompts.py \
     pdf_utils.py qwen_client.py validation.py \
     database.py json_logger.py ./

EXPOSE 8080

CMD ["uvicorn", "app_v2:app", "--host", "0.0.0.0", "--port", "8080", "--timeout-keep-alive", "600"]
