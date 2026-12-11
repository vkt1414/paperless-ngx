FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY sidecar.py .
VOLUME ["/data"]
EXPOSE 8899
CMD ["python", "sidecar.py"]
