FROM python:3.13-slim

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY toadbot/ toadbot/

USER nobody
CMD ["python", "-u", "-m", "toadbot"]
