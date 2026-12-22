FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends nodejs npm git ca-certificates
WORKDIR /srv
COPY . .
RUN pip install --no-cache-dir -r backend/requirements.txt
CMD ["python3", "start.py"]
